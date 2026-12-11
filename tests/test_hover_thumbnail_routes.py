"""Spec 132.6: hover thumbnails made on first hover, stale thumbnails for the waiting look."""
from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path

from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("CELLXPLORER_DATA", str(ROOT / ".test-cellxplorer"))
sys.path.insert(0, str(ROOT / "backend"))

from app.db import Base  # noqa: E402
from app.models import Analysis  # noqa: E402
from app.routers import analyses as analyses_router  # noqa: E402
from app.services import analysis_cache  # noqa: E402
from tests.db_template import copy_schema  # noqa: E402

ROW = "data:image/png;base64,iVBORw0KGgo="
HOVER = "data:image/png;base64,AAAA"


def _body(response) -> dict:
    return json.loads(response.body) if hasattr(response, "body") else response


class HoverThumbnailRouteTests(unittest.TestCase):
    def setUp(self):
        engine = create_engine(
            "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
        )
        copy_schema(engine, Base.metadata)
        self.db = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)()
        self.analysis = Analysis(
            title="Hover",
            spec={"selection": {"entries": []}, "saved_plots": [{"id": "plot", "name": "Plot"}]},
        )
        self.db.add(self.analysis)
        self.db.commit()
        self.addCleanup(analysis_cache.delete_analysis_artifacts, self.analysis.id)
        self.addCleanup(analysis_cache.clear_prepared_markers, self.analysis.id)
        self.data_signature = analysis_cache.saved_plot_data_signature(
            self.db, self.analysis, self.analysis.spec["saved_plots"][0]
        )

    def _store(self, data_signature: str, client: str = "client") -> None:
        analysis_cache.store_artifact(
            self.analysis.id,
            "plot",
            f"{client}:{data_signature}",
            {
                "svg": "<svg xmlns='http://www.w3.org/2000/svg'></svg>",
                "thumbnail": ROW,
                "preview_thumbnail": None,
                "figure": {"data": [{"x": [1], "y": [2]}], "layout": {}, "config": {}},
                "summary": [],
            },
            client_signature=client,
            data_signature=data_signature,
        )

    def test_the_hover_thumbnail_is_made_from_the_stored_figure_and_kept(self):
        self._store(self.data_signature)
        with self.assertRaises(HTTPException) as missing:
            analyses_router.latest_plot_thumbnail(
                self.analysis.id, "plot", variant="preview", stale=False, db=self.db
            )
        self.assertEqual(missing.exception.status_code, 404)

        found = _body(analyses_router.latest_plot_figure(self.analysis.id, "plot", db=self.db))
        self.assertEqual(found["data_signature"], self.data_signature)
        self.assertEqual(found["figure"]["data"], [{"x": [1], "y": [2]}])

        stored = analyses_router.store_preview_thumbnail(
            self.analysis.id,
            "plot",
            analyses_router.PreviewThumbnailRequest(
                record=found["record"], data_signature=found["data_signature"], preview_thumbnail=HOVER
            ),
            db=self.db,
        )
        self.assertEqual(stored, {"stored": True})
        served = analyses_router.latest_plot_thumbnail(
            self.analysis.id, "plot", variant="preview", stale=False, db=self.db
        )
        self.assertEqual(served["thumbnail"], HOVER)
        self.assertFalse(served["stale"])
        looked_up = analyses_router.lookup_plot_thumbnail(
            self.analysis.id, "plot", analyses_router.PlotArtifactLookup(signature="client"), db=self.db
        )
        self.assertEqual(looked_up["thumbnail"], ROW)
        self.assertEqual(looked_up["preview_thumbnail"], HOVER)

    def test_a_hover_thumbnail_for_older_data_is_refused(self):
        self._store(self.data_signature)
        found = _body(analyses_router.latest_plot_figure(self.analysis.id, "plot", db=self.db))
        with self.assertRaises(HTTPException) as refused:
            analyses_router.store_preview_thumbnail(
                self.analysis.id,
                "plot",
                analyses_router.PreviewThumbnailRequest(
                    record=found["record"], data_signature="older-data", preview_thumbnail=HOVER
                ),
                db=self.db,
            )
        self.assertEqual(refused.exception.status_code, 409)
        with self.assertRaises(HTTPException) as other_record:
            analyses_router.store_preview_thumbnail(
                self.analysis.id,
                "plot",
                analyses_router.PreviewThumbnailRequest(
                    record="f" * 64, data_signature=self.data_signature, preview_thumbnail=HOVER
                ),
                db=self.db,
            )
        self.assertEqual(other_record.exception.status_code, 409)
        with self.assertRaises(HTTPException) as not_an_image:
            analyses_router.store_preview_thumbnail(
                self.analysis.id,
                "plot",
                analyses_router.PreviewThumbnailRequest(
                    record=found["record"], data_signature=self.data_signature,
                    preview_thumbnail="data:image/svg+xml;base64,AA",
                ),
                db=self.db,
            )
        self.assertEqual(not_an_image.exception.status_code, 422)

    def test_no_figure_for_the_current_data_is_a_404(self):
        self._store("older-data")
        with self.assertRaises(HTTPException) as missing:
            analyses_router.latest_plot_figure(self.analysis.id, "plot", db=self.db)
        self.assertEqual(missing.exception.status_code, 404)

    def test_a_stale_thumbnail_is_only_given_when_asked_and_marked(self):
        self._store("older-data")
        with self.assertRaises(HTTPException) as strict:
            analyses_router.latest_plot_thumbnail(
                self.analysis.id, "plot", variant="saved", stale=False, db=self.db
            )
        self.assertEqual(strict.exception.status_code, 404)
        stale = analyses_router.latest_plot_thumbnail(
            self.analysis.id, "plot", variant="saved", stale=True, db=self.db
        )
        self.assertEqual(stale["thumbnail"], ROW)
        self.assertTrue(stale["stale"])
        # The editor's lookup never passes the older image off as current.
        with self.assertRaises(HTTPException):
            analyses_router.lookup_plot_thumbnail(
                self.analysis.id, "plot", analyses_router.PlotArtifactLookup(signature="client"),
                db=self.db,
            )

        self._store(self.data_signature, client="current")
        current = analyses_router.latest_plot_thumbnail(
            self.analysis.id, "plot", variant="saved", stale=False, db=self.db
        )
        self.assertFalse(current["stale"])
        self.assertEqual(current["data_signature"], self.data_signature)

    def test_returning_to_an_earlier_style_brings_its_record_back(self):
        # Review M1: style A, then B, then back to A (an indexed hit).
        self._store(self.data_signature, client="style-a")
        a_path = analysis_cache._thumbnail_path(
            self.analysis.id, "plot", f"style-a:{self.data_signature}"
        )
        os.utime(a_path, (1_000_000, 1_000_000))
        self._store(self.data_signature, client="style-b")
        analyses_router.lookup_plot_thumbnail(
            self.analysis.id, "plot", analyses_router.PlotArtifactLookup(signature="style-a"),
            db=self.db,
        )
        found = _body(analyses_router.latest_plot_figure(self.analysis.id, "plot", db=self.db))
        self.assertEqual(
            found["record"], analysis_cache.artifact_signature(f"style-a:{self.data_signature}")
        )

    def test_a_row_thumbnail_alone_marks_the_plot_prepared(self):
        stored = analyses_router.store_plot_artifact(
            self.analysis.id,
            "plot",
            analyses_router.PlotArtifactRequest(
                signature="client",
                svg="<svg xmlns='http://www.w3.org/2000/svg'></svg>",
                thumbnail=ROW,
                figure={"data": [], "layout": {}},
                expected_data_signature=self.data_signature,
            ),
            db=self.db,
        )
        self.assertEqual(stored["data_signature"], self.data_signature)
        marker = analysis_cache.load_prepared_marker(self.analysis.id, "plot")
        self.assertEqual(marker["data_signature"], self.data_signature)


if __name__ == "__main__":
    unittest.main()
