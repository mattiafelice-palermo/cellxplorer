"""The packaged schema revisions, in order.

Spec 138.3 B1: the revision modules import Alembic, which costs about half a
second, and almost every launch finds the database current. So each revision's
identifiers are written here and its module is imported only when a migration
runs. ``tests/test_database_migrations.py`` checks that these identifiers equal
the modules' own ``revision`` and ``down_revision``.
"""
from __future__ import annotations

import importlib
from dataclasses import dataclass
from types import ModuleType


@dataclass(frozen=True)
class MigrationRevision:
    revision: str
    down_revision: str | None
    module_name: str

    @property
    def module(self) -> ModuleType:
        return importlib.import_module(f"{__package__}.versions.{self.module_name}")


def _bundled_modules() -> None:  # pragma: no cover - never called
    """Static imports, so the frozen sidecar's import graph still collects every revision."""
    from .versions import (  # noqa: F401
        v0001_initial,
        v0002_max_discharge_summary,
        v0003_import_submissions,
        v0004_cell_folder_watch,
        v0005_folder_watch_multi_format,
        v0006_cell_data_update,
        v0007_maccor_scap_mass,
        v0008_source_list_index,
        v0009_source_picker_index,
        v0010_activity_action_index,
    )


REVISIONS = (
    MigrationRevision("0001", None, "v0001_initial"),
    MigrationRevision("0002", "0001", "v0002_max_discharge_summary"),
    MigrationRevision("0003", "0002", "v0003_import_submissions"),
    MigrationRevision("0004", "0003", "v0004_cell_folder_watch"),
    MigrationRevision("0005", "0004", "v0005_folder_watch_multi_format"),
    MigrationRevision("0006", "0005", "v0006_cell_data_update"),
    MigrationRevision("0007", "0006", "v0007_maccor_scap_mass"),
    MigrationRevision("0008", "0007", "v0008_source_list_index"),
    MigrationRevision("0009", "0008", "v0009_source_picker_index"),
    MigrationRevision("0010", "0009", "v0010_activity_action_index"),
)

CURRENT_SCHEMA_REVISION = REVISIONS[-1].revision
REVISION_BY_ID = {migration.revision: migration for migration in REVISIONS}

for index, migration in enumerate(REVISIONS):
    expected_parent = REVISIONS[index - 1].revision if index else None
    if migration.down_revision != expected_parent:
        raise RuntimeError(
            f"Migration {migration.revision} points to {migration.down_revision!r}; "
            f"expected {expected_parent!r}."
        )


def revisions_after(current_revision: str | None) -> list[MigrationRevision]:
    if current_revision is None:
        return list(REVISIONS)
    for index, migration in enumerate(REVISIONS):
        if migration.revision == current_revision:
            return list(REVISIONS[index + 1 :])
    raise KeyError(current_revision)
