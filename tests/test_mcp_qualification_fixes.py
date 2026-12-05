"""Defects found while qualifying Spec 126 on the installed test build (2026-12-05)."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("CELLXPLORER_DATA", tempfile.mkdtemp(prefix="cellxplorer-qualification-"))
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT))

from app.models import AppSetting  # noqa: E402
from app.services import mcp_clients, mcp_connector  # noqa: E402
from tests.test_mcp_connector import ConnectorTestBase  # noqa: E402


class LegacySavingSwitchTests(ConnectorTestBase):
    """A library that used the 126.4 saving switch could not change any policy afterwards."""

    def setUp(self):
        super().setUp()
        mcp_connector.set_connector(self.db, enabled=True)
        self.db.add(AppSetting(key=mcp_connector.LEGACY_ALLOW_SAVE_KEY, value="1"))
        self.db.commit()

    def test_changing_every_policy_after_the_legacy_switch_is_one_clean_write(self):
        state = mcp_connector.set_connector(
            self.db, policies={"work": "allow", "create": "allow", "change": "allow"}
        )
        self.db.commit()
        self.assertEqual(state["policies"], {"work": "allow", "create": "allow", "change": "allow"})
        self.assertIsNone(self.db.get(AppSetting, mcp_connector.LEGACY_ALLOW_SAVE_KEY))
        rows = self.db.query(AppSetting).filter(AppSetting.key == mcp_connector.POLICY_KEYS["create"]).count()
        self.assertEqual(rows, 1)

    def test_the_legacy_switch_still_becomes_the_create_policy(self):
        mcp_connector.set_connector(self.db, policies={"change": "allow"})
        self.db.commit()
        self.assertEqual(mcp_connector.get_policies(self.db)["create"], "allow")


class ClientListWriteTests(ConnectorTestBase):
    def test_two_clients_created_in_one_session_are_one_row(self):
        mcp_clients.create_client(self.db, "First")
        mcp_clients.create_client(self.db, "Second")
        self.db.commit()
        names = [client["name"] for client in mcp_clients.list_clients(self.db)]
        self.assertEqual(names, ["First", "Second"])


if __name__ == "__main__":
    unittest.main()
