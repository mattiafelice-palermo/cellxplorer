"""Let the Cell list read source summaries without walking header_meta (Spec 128 P4).

Most columns the Cell list needs are stored after the large ``header_meta``
JSON in each ``source_files`` row, so every list read walked its overflow
pages. A covering index over ``id`` and those columns serves the rowid join
from the index alone. SQLite chooses it for that join only when
``sqlite_stat1`` records that each ``id`` matches one index entry, so the
migration also analyses this one index. ANALYZE writes nothing for an empty
table (a new library), so a fixed statistic is seeded then; SQLite documents
that applications may write sqlite_stat1. Startup and idle maintenance
re-analyse once the real row count differs from it.
"""
from alembic.operations import Operations
from sqlalchemy.engine import Connection

revision = "0008"
down_revision = "0007"
description = "Covering index for the Cell list source summaries"

INDEX_NAME = "ix_source_files_cell_list"
COLUMNS = (
    "id", "parse_status", "cycle_count", "capacity_summary_status", "location_status",
    "total_charge_capacity_mah", "total_discharge_capacity_mah", "max_discharge_capacity_mah",
    "active_mass_mg", "nominal_capacity_mah", "ext",
)
# 1000 rows, and every leading prefix of the key (from ``id`` on) selects one.
SEED_STATISTIC = " ".join(["1000"] + ["1"] * len(COLUMNS))


def upgrade(operations: Operations, connection: Connection) -> None:
    connection.exec_driver_sql(
        f"CREATE INDEX IF NOT EXISTS {INDEX_NAME} ON source_files ({', '.join(COLUMNS)})"
    )
    connection.exec_driver_sql(f"ANALYZE {INDEX_NAME}")
    seeded = connection.exec_driver_sql(
        "SELECT 1 FROM sqlite_stat1 WHERE idx = ?", (INDEX_NAME,)
    ).first()
    if seeded is None:
        connection.exec_driver_sql(
            "INSERT INTO sqlite_stat1 (tbl, idx, stat) VALUES ('source_files', ?, ?)",
            (INDEX_NAME, SEED_STATISTIC),
        )
