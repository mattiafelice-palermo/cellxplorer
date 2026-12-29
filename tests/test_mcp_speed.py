"""AI connection (MCP) latency: same results with fewer reads and writes (Spec 138.4)."""

import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("CELLXPLORER_DATA", str(ROOT / ".test-cellxplorer"))
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.db import Base
from app.migrations.versions import v0009_source_picker_index
from app.models import Analysis, Cell, CellMetadata, ReplicateGroup, ReplicateGroupCell, SourceFile, Test, TestFile
import base64
import json

from app.services import mcp_access, mcp_cycles, mcp_discovery, mcp_sent_record, mcp_tools
from app.routers import library  # noqa: F401 - the tools import it on first call; not timed per test

HEADERS = [
    {"settings": {"technique": "GCPL"}, "technique": "ignored"},
    {"technique": "Cycle"},
    {"technique_family": "CP"},
    {"protocol": {"technique": "OCV"}},
    {"protocol": {"name": "Formation"}},
    {"technique": {"technique": "Nested", "name": "x"}},
    {"technique": {"name": "Named"}},
    {"technique": ["list"]},
    {"technique": 12.5},
    {"technique": "   "},
    {"technique": "y" * 90},
    {"settings": {"technique": None}, "technique": "Fallback"},
    {"pad": "z" * 5000},
    None,
    [1, 2],
    "plain text",
]


class CellFactsIndexTests(unittest.TestCase):
    """M1: the technique comes from the covering picker index, with the former labels."""

    @classmethod
    def setUpClass(cls):
        cls.engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        Base.metadata.create_all(cls.engine)
        with cls.engine.begin() as connection:
            v0009_source_picker_index.upgrade(None, connection)
            # Load the fixed statistic the migration wrote, as a reopened library does.
            connection.exec_driver_sql("ANALYZE sqlite_schema")
        with Session(cls.engine) as db:
            for index, header in enumerate(HEADERS):
                cell = Cell(name=f"cell {index}")
                test = Test(cell=cell, name="internal")
                db.add_all([cell, test])
                for position in range(1 + index % 2):
                    source = SourceFile(
                        hash=f"{index:032d}{position:032d}", path=f"C:/d/{index}-{position}.mpr",
                        filename=f"{index}-{position}.mpr", size=1, ext="mpr", header_meta=header,
                    )
                    db.add(TestFile(test=test, file=source, position=position))
            db.commit()
            cls.cell_ids = [cell_id for (cell_id,) in db.execute(select(Cell.id).order_by(Cell.id))]

    @classmethod
    def tearDownClass(cls):
        cls.engine.dispose()

    def test_labels_equal_the_former_json_extract_query(self):
        former = func.coalesce(*(func.json_extract(SourceFile.header_meta, path)
                                 for path in v0009_source_picker_index.TECHNIQUE_PATHS))
        with Session(self.engine) as db:
            expected = {
                source_id: mcp_discovery._technique_label(raw)
                for source_id, raw in db.execute(select(SourceFile.id, former))
            }
            facts = mcp_discovery.cell_facts(db, self.cell_ids)
        actual = {source["source_id"]: source["technique"]
                  for info in facts.values() for source in info["sources"]}
        self.assertEqual(actual, expected)
        self.assertIn("Nested", actual.values())
        self.assertEqual(facts[self.cell_ids[0]]["facts"]["techniques"], ["GCPL"])

    def test_technique_query_reads_only_the_covering_index(self):
        statements = []

        def capture(_connection, _cursor, statement, parameters, _context, _many):
            statements.append((statement, parameters))

        event.listen(self.engine, "before_cursor_execute", capture)
        try:
            with Session(self.engine) as db:
                mcp_discovery.cell_facts(db, self.cell_ids)
        finally:
            event.remove(self.engine, "before_cursor_execute", capture)
        reading = [item for item in statements if "header_meta" in item[0]]
        self.assertEqual(len(reading), 1)
        statement, parameters = reading[0]
        with self.engine.connect() as connection:
            plan = [row[-1] for row in connection.exec_driver_sql("EXPLAIN QUERY PLAN " + statement, parameters)]
        self.assertEqual(plan, [f"SEARCH source_files USING COVERING INDEX {v0009_source_picker_index.INDEX_NAME} (id=?)"])



def _count_statements(engine, action) -> int:
    statements = []

    def capture(_connection, _cursor, statement, _parameters, _context, _many):
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", capture)
    try:
        with Session(engine, autoflush=False) as db:
            action(db)
    finally:
        event.remove(engine, "before_cursor_execute", capture)
    return len(statements)


class BulkLoadingTests(unittest.TestCase):
    """M2: listing more cells or members issues no more statements."""

    @classmethod
    def setUpClass(cls):
        cls.engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        Base.metadata.create_all(cls.engine)
        with Session(cls.engine) as db:
            cells = []
            for index in range(30):
                cell = Cell(name=f"cell {index:02d}")
                test = Test(cell=cell, name="internal")
                db.add_all([cell, test, CellMetadata(cell=cell, key="override.active_mass_mg", value="1.5")])
                for position in range(2):
                    db.add(TestFile(test=test, position=position, file=SourceFile(
                        hash=f"{index:032d}{position:032d}", path=f"C:/d/{index}-{position}.ndax",
                        filename=f"{index}-{position}.ndax", size=1, ext="ndax", parse_status="parsed",
                        cycle_count=4, location_status="online", capacity_summary_status="ready")))
                cells.append(cell)
            small, large = ReplicateGroup(name="small"), ReplicateGroup(name="large")
            db.add_all([small, large])
            db.flush()
            db.add_all([ReplicateGroupCell(group_id=small.id, cell_id=cell.id, position=i) for i, cell in enumerate(cells[:3])])
            db.add_all([ReplicateGroupCell(group_id=large.id, cell_id=cell.id, position=i) for i, cell in enumerate(cells[:12])])
            db.commit()
            cls.small, cls.large = small.id, large.id
            cls.cell_ids = [cell.id for cell in cells]
        # The first tool call imports the tool modules lazily (about 2 s on a cold worker). Pay it once here so
        # each test times only the statements it counts.
        with Session(cls.engine) as db:
            mcp_tools.call_tool(db, "find_samples", {"kind": "cell", "limit": 1})
            mcp_tools.call_tool(db, "inspect_sample", {"kind": "group", "id": cls.small})

    @classmethod
    def tearDownClass(cls):
        cls.engine.dispose()

    def _tool(self, name, **arguments):
        def action(db):
            result = mcp_tools.call_tool(db, name, arguments)
            self.assertFalse(result["isError"], result)
        return _count_statements(self.engine, action)

    def test_find_samples_statements_do_not_grow_with_the_page(self):
        self.assertEqual(self._tool("find_samples", kind="cell", limit=3),
                         self._tool("find_samples", kind="cell", limit=25))

    def test_inspect_group_statements_do_not_grow_with_its_members(self):
        self.assertEqual(self._tool("inspect_sample", kind="group", id=self.small),
                         self._tool("inspect_sample", kind="group", id=self.large))

    def test_resolving_samples_does_not_grow_with_their_number(self):
        def resolve(samples):
            return lambda db: mcp_cycles._resolve_samples(db, samples)

        few = [mcp_cycles.SampleRef(kind="cell", id=cell_id) for cell_id in self.cell_ids[:2]]
        many = [mcp_cycles.SampleRef(kind="cell", id=cell_id) for cell_id in self.cell_ids[:20]]
        many.append(mcp_cycles.SampleRef(kind="group", id=self.large))
        few.append(mcp_cycles.SampleRef(kind="group", id=self.small))
        self.assertEqual(_count_statements(self.engine, resolve(few)), _count_statements(self.engine, resolve(many)))



class OneSerialisationTests(unittest.TestCase):
    """M3: the scrubbed text and the sent-record size are those of the former passes."""

    def test_sent_size_equals_the_full_serialisation(self):
        figure = base64.b64encode(bytes(range(256)) * 300).decode()
        samples = [
            {"a": 1},
            {"text": "Größe µAh — 電池 \u2028 \"quoted\" \\ /", "n": [1.5, None, True, -0.0, 1e300]},
            {"content": [{"type": "text", "text": "x"}, {"type": "image", "data": figure, "mimeType": "image/png"}]},
            {"long_text": "é" * 5000, "long_quote": '"' * 5000, "long_plain": "a" * 5000, "url": "a/b" * 2000},
            {"tuple": ("t", figure), 3: "int key", "nested": [[{"d": figure}]], "dt": __import__("datetime").date(2026, 1, 2)},
            ["top", figure, figure[:4096], figure[:4097]],
            figure,
            "",
        ]
        for sample in samples:
            with self.subTest(kind=type(sample).__name__):
                expected = len(json.dumps(sample, ensure_ascii=True, separators=(",", ":"), default=str))
                self.assertEqual(mcp_sent_record.json_size(sample), expected)

    def test_hidden_names_never_reach_the_client_text(self):
        access = mcp_access.Access(hide_names=True, mapping={"Secret Cell": "Cell 7", "Secret Group": "Group 2"})
        structured = {
            "name": "Secret Cell",
            "list": ["Secret Group", {"deep": "about Secret Cell here"}],
            "summary": "Secret Cell and Secret Group",
            "number": 3,
        }
        result = mcp_tools._text_result(structured)
        result["content"].append({"type": "text", "text": "free text naming Secret Cell"})
        result["content"].append({"type": "resource", "resource": {"text": "Secret Group", "mimeType": "text/csv"}})
        scrubbed = mcp_tools._scrub_result(access, result, "inspect_sample")
        sent = json.dumps(scrubbed, ensure_ascii=False)
        self.assertNotIn("Secret", sent)
        self.assertEqual(json.loads(scrubbed["content"][0]["text"]), scrubbed["structuredContent"])
        # A text that only looks like the values is recognised as before.
        plain = {"content": [{"type": "text", "text": json.dumps(structured, ensure_ascii=False)}],
                 "structuredContent": structured, "isError": False}
        self.assertEqual(mcp_tools._scrub_result(access, plain, "inspect_sample")["content"], scrubbed["content"][:1])



class AccessPolicyTests(unittest.TestCase):
    """M6: settings in one query; hidden names cached on the library generation, never stale."""

    @classmethod
    def setUpClass(cls):
        import tempfile

        # The schema is built once; each test works on its own copy of that file.
        (ROOT / ".test-cellxplorer").mkdir(exist_ok=True)  # Absent in a fresh clone.
        cls._template_dir = tempfile.TemporaryDirectory(dir=ROOT / ".test-cellxplorer")
        cls._template = Path(cls._template_dir.name) / "template.db"
        engine = create_engine(f"sqlite:///{cls._template.as_posix()}")
        Base.metadata.create_all(engine)
        engine.dispose()

    @classmethod
    def tearDownClass(cls):
        cls._template_dir.cleanup()

    def setUp(self):
        import shutil
        import sqlite3
        import tempfile

        from app.services import library_generation

        self._sqlite3 = sqlite3
        directory = tempfile.TemporaryDirectory(dir=ROOT / ".test-cellxplorer")
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "library.db"
        shutil.copyfile(self._template, self.path)
        self.engine = create_engine(f"sqlite:///{self.path.as_posix()}", connect_args={"check_same_thread": False})
        self.addCleanup(self.engine.dispose)
        library_generation.install(self.engine)
        with Session(self.engine) as db:
            mcp_access.update_settings(db, hide_names=True)
            db.add(Cell(name="Alpha"))
            db.commit()

    def mapping(self):
        with Session(self.engine) as db:
            return mcp_access.build(db).mapping

    def test_settings_are_read_in_one_query(self):
        statements = []

        def capture(_connection, _cursor, statement, _parameters, _context, _many):
            statements.append(statement)

        event.listen(self.engine, "before_cursor_execute", capture)
        try:
            with Session(self.engine) as db:
                mcp_access.build(db)
        finally:
            event.remove(self.engine, "before_cursor_execute", capture)
        self.assertEqual(sum("app_settings" in statement for statement in statements), 1)

    def test_shared_builds_once_and_copies(self):
        with Session(self.engine) as db, mcp_access.shared():
            first = mcp_access.build(db)
            mcp_access.with_keep(first, {"title": "kept text"})
            second = mcp_access.build(db)
        self.assertIsNot(first, second)
        self.assertEqual(second.keep, ())
        self.assertIs(first.mapping, second.mapping)

    def test_every_change_is_scrubbed_on_the_very_next_call(self):
        first = self.mapping()
        self.assertIn("Alpha", first)
        self.assertIs(self.mapping(), first)  # unchanged library: kept
        with Session(self.engine) as db:
            db.query(Cell).filter_by(name="Alpha").one().name = "Bravo"
            db.commit()
        self.assertIn("Bravo", self.mapping())
        with Session(self.engine) as db:
            db.add_all([ReplicateGroup(name="Gamma"), Analysis(title="Delta", spec={})])
            db.commit()
        self.assertTrue({"Gamma", "Delta"} <= set(self.mapping()))
        # A raw sqlite3 writer this process does not count.
        with self._sqlite3.connect(self.path) as raw:
            raw.execute("UPDATE cells SET name = 'Echo' WHERE name = 'Bravo'")
        raw.close()
        self.assertIn("Echo", self.mapping())
        # Raw SQL on the caller's own session, not yet committed.
        from sqlalchemy import text

        with Session(self.engine) as db:
            db.execute(text("UPDATE cells SET name = 'Foxtrot' WHERE name = 'Echo'"))
            self.assertIn("Foxtrot", mcp_access.build(db).mapping)
            db.rollback()


class KeptConnectionTests(unittest.TestCase):
    def test_a_connection_the_backend_closed_is_replaced_before_anything_is_sent(self):
        import select
        import socket
        import threading

        from app import mcp_bridge

        listener = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(listener.close)
        listener.settimeout(5)
        port, requests = listener.getsockname()[1], []

        def backend():
            # Each "backend" answers one request as if it kept the connection, then goes away.
            for _ in range(2):
                peer, _address = listener.accept()
                with peer:
                    data = b""
                    while not data.endswith(b"\r\n\r\n{}"):  # Headers and body can arrive apart.
                        data += peer.recv(65536)
                    requests.append(data.split(b"\r\n")[0])
                    peer.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\n{}")

        thread = threading.Thread(target=backend, daemon=True)
        thread.start()
        self.addCleanup(lambda: setattr(mcp_bridge._connections, "held", None))
        url = f"http://127.0.0.1:{port}/api/mcp/call"
        self.assertEqual(mcp_bridge.default_transport("POST", url, {}, b"{}", 5), (200, {}))
        kept = mcp_bridge._connections.held[1]
        select.select([kept.sock], [], [], 5)  # The close has reached this side.
        self.assertEqual(mcp_bridge.default_transport("POST", url, {}, b"{}", 5), (200, {}))
        self.assertIsNot(mcp_bridge._connections.held[1], kept)
        mcp_bridge._connections.held[1].close()
        thread.join(5)
        self.assertEqual(requests, [b"POST /api/mcp/call HTTP/1.1"] * 2)  # Each request went out once.


if __name__ == "__main__":
    unittest.main()
