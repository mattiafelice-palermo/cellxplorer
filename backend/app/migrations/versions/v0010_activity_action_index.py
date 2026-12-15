"""Order the Analysis-updates notices from an index (Spec 138.5 U5).

``analysis_updates.list_analysis_updates`` runs every five seconds while the
app is open, and in the background when Windows data-update notifications are
on. It asks for the newest ``activity_events`` rows of one action, ordered by
``created_at`` and ``id``. The single-column action index found the rows but
SQLite then sorted them in a temporary B-tree, which grows with the activity
log. An index on ``(action, created_at, id)`` returns them already ordered,
read backwards, so the query stops after ``limit`` rows.

The model declares the same index, so a database created from the models has
it too; ``IF NOT EXISTS`` keeps this revision a no-op there.
"""
from alembic.operations import Operations
from sqlalchemy.engine import Connection

revision = "0010"
down_revision = "0009"
description = "Index activity events by action, time and id for the Analysis-updates notices"

INDEX_NAME = "ix_activity_events_action_created_id"
COLUMNS = ("action", "created_at", "id")


def upgrade(operations: Operations, connection: Connection) -> None:
    connection.exec_driver_sql(
        f"CREATE INDEX IF NOT EXISTS {INDEX_NAME} ON activity_events ({', '.join(COLUMNS)})"
    )
