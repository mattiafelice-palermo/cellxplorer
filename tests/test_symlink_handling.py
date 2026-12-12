"""Recheck both real link operations even when a previous run lacked the privilege."""
import os

from tests import test_mcp_review2_approvals as approvals
from tests import test_network_import as network


def tearDownModule():
    network.tearDownModule()


class ParentFolderResolverTests(network._ParentFolderResolverCase):
    def test_a_leaf_link_falls_back_to_full_resolution(self):
        link = self.folder / "link.ndax"
        try:
            os.symlink(self.paths[0], link)
        except (OSError, NotImplementedError):
            self.skipTest("symbolic links need a privilege here")
        self.assert_same_as_full_resolution(str(link), stat_expected=False)


class ClientConfigTests(approvals._ClientConfigCase):
    def test_a_symlinked_config_stays_a_link(self):
        target = self.dir / "real.toml"
        target.write_text("model = 'x'\n", encoding="utf-8")
        try:
            self.codex.symlink_to(target)
        except (OSError, NotImplementedError):
            self.skipTest("symbolic links are not available here")
        approvals.mcp_client_config.apply("codex", self.bridge())
        self.assertTrue(self.codex.is_symlink())
        self.assertIn("mcp_servers.cellxplorer", target.read_text(encoding="utf-8"))
