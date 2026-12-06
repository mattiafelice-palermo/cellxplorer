"""Let the Cell list read source summaries without walking header_meta (Spec 128 P4).

Most columns the Cell list needs are stored after the large ``header_meta``
JSON in each ``source_files`` row, so every list read walked its overflow
pages. A covering index over ``id`` and those columns serves the rowid join
from the index alone.

SQLite chooses that index for the join only when ``sqlite_stat1`` has a row
for it. A measured row would also replace SQLite's no-statistics estimate of
the table size (about a million rows) with the real count, and on a small
library that turns ``hash IN (...)`` lookups into full table scans that read
every ``header_meta``. So the migration writes a fixed statistic instead: the
default table-size estimate, and one index entry per ``id``. Every other plan
stays as it was without statistics. SQLite documents that applications may
write ``sqlite_stat1``. Startup and idle maintenance restore this row if
anything replaces it.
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
# SQLite's own row estimate for a table without statistics (2**20), and every
# leading prefix of the key (from ``id`` on) selects one entry.
FIXED_TABLE_ROWS = 1048576
FIXED_STATISTIC = " ".join([str(FIXED_TABLE_ROWS)] + ["1"] * len(COLUMNS))


def upgrade(operations: Operations, connection: Connection) -> None:
    connection.exec_driver_sql(
        f"CREATE INDEX IF NOT EXISTS {INDEX_NAME} ON source_files ({', '.join(COLUMNS)})"
    )
    # ANALYZE of this one index creates sqlite_stat1 when it does not exist;
    # its measured row is then replaced by the fixed one.
    connection.exec_driver_sql(f"ANALYZE {INDEX_NAME}")
    connection.exec_driver_sql("DELETE FROM sqlite_stat1 WHERE idx = ?", (INDEX_NAME,))
    connection.exec_driver_sql(
        "INSERT INTO sqlite_stat1 (tbl, idx, stat) VALUES ('source_files', ?, ?)",
        (INDEX_NAME, FIXED_STATISTIC),
    )
