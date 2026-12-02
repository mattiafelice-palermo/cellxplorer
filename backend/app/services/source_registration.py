"""Source ownership queries shared by import discovery surfaces."""
from sqlalchemy.orm import Session

from ..models import Cell, SourceFile, Test, TestFile


def cell_owned_sources(db: Session, *columns):
    """Only sources in an existing Cell chain block file selection."""
    return (db.query(*columns).select_from(SourceFile)
            .join(TestFile, TestFile.file_id == SourceFile.id)
            .join(Test, Test.id == TestFile.test_id)
            .join(Cell, Cell.id == Test.cell_id))
