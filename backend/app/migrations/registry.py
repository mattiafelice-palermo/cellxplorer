from __future__ import annotations

from dataclasses import dataclass
from types import ModuleType

from .versions import (
    v0001_initial,
    v0002_max_discharge_summary,
    v0003_import_submissions,
    v0004_cell_folder_watch,
    v0005_folder_watch_multi_format,
    v0006_cell_data_update,
    v0007_maccor_scap_mass,
    v0008_source_list_index,
    v0009_source_picker_index,
)


@dataclass(frozen=True)
class MigrationRevision:
    revision: str
    down_revision: str | None
    module: ModuleType


REVISIONS = (
    MigrationRevision(
        revision=v0001_initial.revision,
        down_revision=v0001_initial.down_revision,
        module=v0001_initial,
    ),
    MigrationRevision(
        revision=v0002_max_discharge_summary.revision,
        down_revision=v0002_max_discharge_summary.down_revision,
        module=v0002_max_discharge_summary,
    ),
    MigrationRevision(
        revision=v0003_import_submissions.revision,
        down_revision=v0003_import_submissions.down_revision,
        module=v0003_import_submissions,
    ),
    MigrationRevision(
        revision=v0004_cell_folder_watch.revision,
        down_revision=v0004_cell_folder_watch.down_revision,
        module=v0004_cell_folder_watch,
    ),
    MigrationRevision(
        revision=v0005_folder_watch_multi_format.revision,
        down_revision=v0005_folder_watch_multi_format.down_revision,
        module=v0005_folder_watch_multi_format,
    ),
    MigrationRevision(revision=v0006_cell_data_update.revision, down_revision=v0006_cell_data_update.down_revision, module=v0006_cell_data_update),
    MigrationRevision(
        revision=v0007_maccor_scap_mass.revision,
        down_revision=v0007_maccor_scap_mass.down_revision,
        module=v0007_maccor_scap_mass,
    ),
    MigrationRevision(
        revision=v0008_source_list_index.revision,
        down_revision=v0008_source_list_index.down_revision,
        module=v0008_source_list_index,
    ),
    MigrationRevision(
        revision=v0009_source_picker_index.revision,
        down_revision=v0009_source_picker_index.down_revision,
        module=v0009_source_picker_index,
    ),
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
