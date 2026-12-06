import unittest
from unittest.mock import Mock, patch
from backend.app.services.index_admission import IndexAdmission, foreground_request
from backend.app.services import beta_bootstrap
from tests.test_import_search_headers import virtual_header_readers
from backend.app.services.import_search_headers import read_headers


class IndexAdmissionTests(unittest.TestCase):
    def test_startup_setup_and_overlapping_foreground_requests(self):
        clock = Mock(return_value=0.0)
        setup = Mock(return_value=False)
        gate = IndexAdmission(clock=clock, setup_ready=setup)
        self.assertFalse(gate.allowed())
        setup.assert_not_called()
        clock.return_value = 10.0
        self.assertFalse(gate.allowed())
        setup.return_value = True
        clock.return_value = 11.0
        self.assertTrue(gate.allowed())
        with gate.foreground():
            with gate.foreground():
                self.assertFalse(gate.allowed())
            self.assertFalse(gate.allowed())
        self.assertFalse(gate.allowed())
        clock.return_value = 12.0
        self.assertTrue(gate.allowed())
        self.assertEqual(setup.call_count, 2)

    def test_failed_request_releases_admission(self):
        clock = Mock(return_value=0.0)
        gate = IndexAdmission(clock=clock, startup_grace=0)
        with self.assertRaises(ValueError):
            with gate.foreground():
                raise ValueError("request failed")
        clock.return_value = 1.0
        self.assertTrue(gate.allowed())

    def test_polling_does_not_starve_index_but_navigation_does_yield(self):
        for path in ["/api/health", "/api/database/status", "/api/background-jobs", "/api/import-search/settings", "/api/analysis-updates"]:
            self.assertFalse(foreground_request(path), path)
        for path in ["/api/imports/browse", "/api/analyses/1/compute", "/api/tree", "/api/import-search/query", "/api/alpha-bootstrap/status"]:
            self.assertTrue(foreground_request(path), path)

    def test_refresh_marked_search_query_does_not_block_admission(self):
        from backend.app.services.index_admission import refresh_marked
        self.assertFalse(foreground_request("/api/import-search/query", refresh=True))
        self.assertTrue(foreground_request("/api/import-search/query"))
        self.assertTrue(foreground_request("/api/import-search/query", refresh=False))
        # The marker exempts only the search-list refresh, never other foreground paths.
        for path in ["/api/imports/browse", "/api/tree", "/api/analyses/1/compute"]:
            self.assertTrue(foreground_request(path, refresh=True), path)
        self.assertTrue(refresh_marked({"X-CellXplorer-Refresh": "1"}))
        self.assertFalse(refresh_marked({}))
        self.assertFalse(refresh_marked({"X-CellXplorer-Refresh": "0"}))

    def test_refresh_marked_query_through_middleware_keeps_admission(self):
        # Raw ASGI instead of fastapi.testclient.TestClient: TestClient needs
        # httpx, which is not a runtime dependency (see tests/test_app_startup.py).
        import asyncio
        import json
        from backend.app import main
        from backend.app.services import index_admission

        def post(path, body, headers=None):
            raw = [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()]
            scope = {
                "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
                "method": "POST", "path": path, "raw_path": path.encode(), "query_string": b"",
                "headers": raw + [(b"host", b"127.0.0.1"), (b"content-type", b"application/json")],
                "scheme": "http", "server": ("127.0.0.1", 8642), "client": ("127.0.0.1", 50000),
            }
            messages = [{"type": "http.request", "body": json.dumps(body).encode(), "more_body": False}]

            async def receive():
                return messages.pop(0) if messages else {"type": "http.disconnect"}

            async def send(message):
                pass

            asyncio.run(main.app(scope, receive, send))

        clock = Mock(return_value=100.0)
        gate = IndexAdmission(clock=clock, startup_grace=0)
        with patch.object(index_admission, "_runtime", gate):
            post("/api/import-search/query", {"q": ""}, {"X-CellXplorer-Refresh": "1"})
            self.assertTrue(gate.allowed())
            post("/api/import-search/query", {"q": ""})
            self.assertFalse(gate.allowed())

    def test_setup_gate_uses_only_destination_marker(self):
        with patch("backend.app.services.app_channel.is_packaged_application", return_value=True), patch("backend.app.services.app_channel.resolve_app_channel", return_value="alpha"), patch.object(beta_bootstrap, "_read_marker_for", return_value=None), patch.object(beta_bootstrap, "build_alpha_status", side_effect=AssertionError("must not inspect library")):
            self.assertFalse(beta_bootstrap.indexing_setup_ready())
        with patch("backend.app.services.app_channel.resolve_app_channel", return_value="stable"), patch.object(beta_bootstrap, "_read_marker_for", side_effect=AssertionError("no marker needed")):
            self.assertTrue(beta_bootstrap.indexing_setup_ready())

    def test_admission_wait_does_not_consume_a_header_deadline(self):
        with virtual_header_readers() as clock:
            facts = [dict(canonical="a"), dict(canonical="b")]
            result = list(read_headers(facts, readers=2, metadata_enabled=True,
                timeout=2, cancelled=lambda: False, admitted=lambda: clock.now >= 10))
            self.assertEqual([r["canonical"] for r in result], ["a", "b"])
            self.assertTrue(all(t >= 10 for t in clock.dispatches.values()))

    # Spec 127 D2 replaces Spec 100's "foreground closes idle lanes at once".
    def test_short_foreground_blip_pauses_idle_lanes_without_new_processes(self):
        with virtual_header_readers() as clock:
            facts = [dict(canonical=f"f{i}") for i in range(8)]
            results = list(read_headers(facts, readers=2, metadata_enabled=True, timeout=2,
                cancelled=lambda: False, admitted=lambda: not .06 <= clock.now < 1.5))
            self.assertEqual(sorted(r["canonical"] for r in results), sorted(f["canonical"] for f in facts))
            self.assertTrue(all(r["metadata_state"] == "ready" for r in results))
            self.assertEqual(len(clock.processes), 2)
            # Nothing was dispatched while admission was withheld.
            self.assertFalse(any(.06 <= t < 1.5 for t in clock.dispatches.values()))
            self.assertTrue(all(not p.alive for p in clock.processes))

    def test_foreground_longer_than_grace_closes_idle_lanes(self):
        with virtual_header_readers() as clock:
            facts = [dict(canonical=f"f{i}") for i in range(6)]
            alive_during = []
            def admitted():
                if 11 <= clock.now < 11.5:
                    alive_during.append(sum(p.alive for p in clock.processes))
                return not .06 <= clock.now < 12
            results = list(read_headers(facts, readers=2, metadata_enabled=True, timeout=2,
                cancelled=lambda: False, admitted=admitted, idle_grace=10))
            self.assertEqual(len(results), 6)
            self.assertTrue(alive_during and max(alive_during) == 0)
            # Readers closed after the grace period; new ones start on admission.
            self.assertEqual(len(clock.processes), 4)

    def test_timeout_during_blip_keeps_original_deadline(self):
        with virtual_header_readers() as clock:
            seen = {}
            for result in read_headers([dict(canonical="stall"), dict(canonical="fast"), dict(canonical="later")],
                    readers=2, metadata_enabled=True, timeout=2, cancelled=lambda: clock.now >= 30,
                    admitted=lambda: not .02 <= clock.now < 20):
                seen[result["canonical"]] = (result["metadata_state"], clock.now)
            self.assertEqual(seen["stall"][0], "unavailable")
            self.assertLess(seen["stall"][1], 2.1)
            self.assertGreaterEqual(clock.dispatches["later"], 20)
            self.assertEqual(seen["later"][0], "ready")

    def test_paused_lanes_hold_no_source_and_close_with_the_generator(self):
        with virtual_header_readers() as clock:
            blocked = [False]
            stream = read_headers([dict(canonical=f"f{i}") for i in range(5)], readers=2,
                metadata_enabled=True, timeout=2, cancelled=lambda: False, admitted=lambda: not blocked[0])
            first = next(stream)
            blocked[0] = True
            second = next(stream)
            self.assertEqual({first["canonical"], second["canonical"]}, {"f0", "f1"})
            self.assertEqual(set(clock.dispatches), {"f0", "f1"})
            self.assertTrue(all(p.alive for p in clock.processes))
            stream.close()
            self.assertTrue(all(not p.alive for p in clock.processes))

    def test_cancellation_kills_paused_and_active_lanes(self):
        with virtual_header_readers() as clock:
            results = list(read_headers([dict(canonical="stall"), dict(canonical="fast"), dict(canonical="later")],
                readers=2, metadata_enabled=True, timeout=5, cancelled=lambda: clock.now >= 1,
                admitted=lambda: clock.now < .02))
            self.assertEqual([r["canonical"] for r in results], ["fast"])
            self.assertEqual(len(clock.processes), 2)
            self.assertTrue(all(not p.alive for p in clock.processes))

    def test_three_queued_roots_start_no_workers_until_admitted(self):
        import threading
        from backend.app.services.import_search_index import SearchIndexer, DEFAULT_CONFIG
        roots = [dict(id=str(i), path=f"C:/location{i}", enabled=True) for i in range(3)]
        catalog = Mock()
        catalog.roots.return_value = [dict(id=str(i), status="queued") for i in range(3)]
        blocked_checked, scanned, released = threading.Event(), threading.Event(), threading.Event()
        def admitted():
            blocked_checked.set()
            return released.is_set()
        indexer = SearchIndexer(catalog, monitoring=False, admission=admitted)
        def scan(*args):
            scanned.set()
            indexer.stop_event.set()
        indexer._scan = Mock(side_effect=scan)
        try:
            indexer.start(dict(DEFAULT_CONFIG, roots=roots))
            self.assertTrue(blocked_checked.wait(2))
            self.assertFalse(scanned.is_set())
            self.assertEqual(indexer.pending, ["0", "1", "2"])
            released.set()
            self.assertTrue(scanned.wait(2))
            indexer._scan.assert_called_once()
        finally:
            indexer.stop()

    def test_configuration_never_starts_watchers_on_request_thread(self):
        from backend.app.services.import_search_index import SearchIndexer, DEFAULT_CONFIG
        catalog = Mock()
        indexer = SearchIndexer(catalog, admission=lambda: False)
        indexer.live = Mock()
        indexer.configure(dict(DEFAULT_CONFIG))
        indexer.live.reconcile.assert_called_once_with(False, start_watchers=False)

    def test_browser_development_needs_no_native_setup_marker(self):
        with patch("backend.app.services.app_channel.is_packaged_application", return_value=False), patch.object(beta_bootstrap, "_read_marker_for", side_effect=AssertionError("browser has no setup chooser")):
            self.assertTrue(beta_bootstrap.indexing_setup_ready())

    def test_monitor_keeps_polling_without_spawning_during_foreground(self):
        from backend.app.services.import_search_index import SearchIndexer
        indexer = SearchIndexer(Mock(), admission=lambda: False)
        indexer.live = Mock()
        indexer.live.tick.side_effect = lambda **kwargs: indexer.stop_event.set()
        indexer._monitor()
        indexer.live.tick.assert_called_once_with(start_watchers=False)
