"""Let the analysis editor's Cell list read source facets without header_meta (Spec 128.1 P3).

The sample picker shows each source's technique, taken from one of five
paths in the source's ``header_meta`` JSON. Extracting it on every request
read every header in full. This index stores the extracted technique next to
the other columns the picker needs, so SQLite serves the join from the index
alone. SQLite keeps an index expression current on every write of
``header_meta``, so the stored value cannot go stale.

The query must spell the expression exactly as the index does; the
application builds it with ``database_maintenance.picker_technique_sql``, and
a test keeps the two equal. ``json_valid(header_meta, 2)`` makes a malformed
header give no technique instead of an error on reads and on writes of that
row. Flag 2 accepts JSON5, as ``json_extract`` does, so a header holding the
``NaN`` or ``Infinity`` tokens Python's JSON writer emits keeps its technique.

As for migration 0008, SQLite chooses the index only with a ``sqlite_stat1``
row, and that row is fixed rather than measured so no other plan changes.
"""
from alembic.operations import Operations
from sqlalchemy.engine import Connection

revision = "0009"
down_revision = "0008"
description = "Covering expression index for the sample picker's source facets"

INDEX_NAME = "ix_source_files_picker"
KEY_COLUMNS = ("id", "ext", "parser_version", "path", "observed_mtime_ns")
TECHNIQUE_PATHS = (
    "$.settings.technique",
    "$.technique",
    "$.technique_family",
    "$.protocol.technique",
    "$.protocol.name",
)
TECHNIQUE_EXPRESSION = (
    "CASE WHEN json_valid(header_meta, 2) THEN coalesce("
    + ", ".join(f"json_extract(header_meta, '{path}')" for path in TECHNIQUE_PATHS)
    + ") END"
)
FIXED_TABLE_ROWS = 1048576
FIXED_STATISTIC = " ".join([str(FIXED_TABLE_ROWS)] + ["1"] * (len(KEY_COLUMNS) + 1))


def upgrade(operations: Operations, connection: Connection) -> None:
    connection.exec_driver_sql(
        f"CREATE INDEX IF NOT EXISTS {INDEX_NAME} ON source_files "
        f"({', '.join(KEY_COLUMNS)}, {TECHNIQUE_EXPRESSION})"
    )
    connection.exec_driver_sql(f"ANALYZE {INDEX_NAME}")
    connection.exec_driver_sql("DELETE FROM sqlite_stat1 WHERE idx = ?", (INDEX_NAME,))
    connection.exec_driver_sql(
        "INSERT INTO sqlite_stat1 (tbl, idx, stat) VALUES ('source_files', ?, ?)",
        (INDEX_NAME, FIXED_STATISTIC),
    )
