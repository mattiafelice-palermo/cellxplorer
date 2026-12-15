"""Database models.

Identity layer:   SourceFile, Cell, Test (+ TestFile ordered join)
Organization:     Folder (+ FolderCell, FolderReplicateGroup), ReplicateGroup
                  (+ ReplicateGroupCell), Project (+ ProjectCell), Group (+ GroupCell)
Faceted layer:    Tag (+ CellTag, AnalysisTag), Collection (+ AnalysisCollection)
Analysis layer:   Analysis (spec + provenance as versioned JSON documents)

The one architectural rule: containment never does the work of reference.
Folders/projects/groups store *references* to cells; analyses store explicit
frozen references to cells/groups. Nothing here copies data or implies scope.
"""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    JSON,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    and_, case, func, or_,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship, column_property

from .db import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------- identity


class SourceFile(Base):
    """One cycler source file. Identity = content hash; path is mutable."""

    __tablename__ = "source_files"
    # Spec 128 P4: migration 0008 adds the covering index
    # ix_source_files_cell_list over id and the columns the Cell list reads,
    # so that list never walks the large header_meta stored before most of
    # them. It lives in the migration only; create_all is the frozen baseline.

    id: Mapped[int] = mapped_column(primary_key=True)
    hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    path: Mapped[str] = mapped_column(Text)  # current location (mutable attribute)
    filename: Mapped[str] = mapped_column(String(255))
    size: Mapped[int] = mapped_column(Integer)
    ext: Mapped[str] = mapped_column(String(10))  # nda | ndax | xlsx | mpr | txt
    observed_size: Mapped[int | None] = mapped_column(Integer, nullable=True)
    observed_mtime_ns: Mapped[int | None] = mapped_column(Integer, nullable=True)
    last_source_check_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    # header metadata (extracted without full parse)
    nda_version: Mapped[str | None] = mapped_column(String(50), nullable=True)
    device_info: Mapped[str | None] = mapped_column(String(255), nullable=True)
    channel: Mapped[str | None] = mapped_column(String(50), nullable=True)
    barcode: Mapped[str | None] = mapped_column(String(255), nullable=True)
    remarks: Mapped[str | None] = mapped_column(Text, nullable=True)
    start_time: Mapped[str | None] = mapped_column(String(50), nullable=True)
    active_mass_mg: Mapped[float | None] = mapped_column(Float, nullable=True)
    nominal_capacity_mah: Mapped[float | None] = mapped_column(Float, nullable=True)
    header_meta: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # Query-time evidence, not a stored schema column. Keep large JSON deferred
    # while resolving the source-specific CP parser identity for library rows.
    cp_electrodes_recorded: Mapped[bool] = column_property(case(
        (ext == "mpr", or_(
            and_(func.json_extract(header_meta, "$.settings.technique_id") == 25,
                 func.json_extract(header_meta, "$.data.field_offsets.raw_mean_counter_potential").is_not(None)),
            and_(func.json_extract(header_meta, "$.raw.settings.technique_id") == 25,
                 func.json_extract(header_meta, "$.raw.data.field_offsets.raw_mean_counter_potential").is_not(None)),
        )), else_=False,
    ))

    # lifecycle
    # location_status: online | offline | changed  (path-level, reactive badge)
    location_status: Mapped[str] = mapped_column(String(20), default="online")
    # parse_status: unparsed | parsing | parsed | metadata_only | error
    parse_status: Mapped[str] = mapped_column(String(20), default="unparsed")
    parse_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    parser_version: Mapped[str | None] = mapped_column(String(30), nullable=True)
    row_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    cycle_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    total_charge_capacity_mah: Mapped[float | None] = mapped_column(Float, nullable=True)
    total_discharge_capacity_mah: Mapped[float | None] = mapped_column(Float, nullable=True)
    max_discharge_capacity_mah: Mapped[float | None] = mapped_column(Float, nullable=True)
    # pending | ready | unavailable | error. Capacity totals are persisted so library reads
    # never need to open the per-cycle Parquet cache.
    capacity_summary_status: Mapped[str] = mapped_column(String(20), default="pending")

    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    test_link: Mapped[TestFile | None] = relationship(back_populates="file", uselist=False)


class Cell(Base):
    """The physical cell — the scientific object users think in."""

    __tablename__ = "cells"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    archived: Mapped[bool] = mapped_column(default=False)  # soft delete only
    cycling_status: Mapped[str] = mapped_column(String(20), default="active")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    last_data_update_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    tests: Mapped[list[Test]] = relationship(back_populates="cell", order_by="Test.id")
    metadata_entries: Mapped[list[CellMetadata]] = relationship(
        back_populates="cell", cascade="all, delete-orphan"
    )
    tag_links: Mapped[list[CellTag]] = relationship(cascade="all, delete-orphan")
    folder_watch: Mapped[CellFolderWatch | None] = relationship(
        back_populates="cell", uselist=False, cascade="all, delete-orphan"
    )


class CellMetadata(Base):
    """Structured metadata as key/value; keys are free but shared across cells."""

    __tablename__ = "cell_metadata"
    __table_args__ = (UniqueConstraint("cell_id", "key"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    cell_id: Mapped[int] = mapped_column(ForeignKey("cells.id", ondelete="CASCADE"), index=True)
    key: Mapped[str] = mapped_column(String(100), index=True)
    value: Mapped[str] = mapped_column(Text)

    cell: Mapped[Cell] = relationship(back_populates="metadata_entries")


class CellFolderWatch(Base):
    """Per-Cell folder discovery configuration for continued imports."""

    __tablename__ = "cell_folder_watches"
    __table_args__ = (UniqueConstraint("cell_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    cell_id: Mapped[int] = mapped_column(
        ForeignKey("cells.id", ondelete="CASCADE"), index=True
    )
    folder_path: Mapped[str] = mapped_column(Text)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    pattern_kind: Mapped[str] = mapped_column(String(20), default="glob")
    pattern: Mapped[str] = mapped_column(Text, default="*")
    extensions: Mapped[list[str]] = mapped_column(JSON, default=list)
    source_formats: Mapped[list[str]] = mapped_column(JSON, default=list)
    ordering_rule: Mapped[str] = mapped_column(
        String(40), default="timestamp_filename_hash"
    )
    last_scan_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_status: Mapped[str | None] = mapped_column(String(40), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    folder_last_seen_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    consecutive_failures: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    cell: Mapped[Cell] = relationship(back_populates="folder_watch")
    candidates: Mapped[list[CellFolderWatchCandidate]] = relationship(
        back_populates="watch", cascade="all, delete-orphan", order_by="CellFolderWatchCandidate.id"
    )


class CellFolderWatchCandidate(Base):
    """A matching file that needs another scan or user action."""

    __tablename__ = "cell_folder_watch_candidates"
    __table_args__ = (UniqueConstraint("watch_id", "path"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    watch_id: Mapped[int] = mapped_column(
        ForeignKey("cell_folder_watches.id", ondelete="CASCADE"), index=True
    )
    path: Mapped[str] = mapped_column(Text)
    filename: Mapped[str] = mapped_column(String(255))
    hash: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    stability_state: Mapped[str] = mapped_column(String(30), default="pending")
    observed_size: Mapped[int | None] = mapped_column(Integer, nullable=True)
    observed_mtime_ns: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(40), default="pending_stability", index=True)
    message: Mapped[str | None] = mapped_column(Text, nullable=True)
    attempt_count: Mapped[int] = mapped_column(Integer, default=0)

    watch: Mapped[CellFolderWatch] = relationship(back_populates="candidates")


class Test(Base):
    """One cycling procedure on one cell: an ordered list of SourceFiles
    stitched into one continuous cycle-numbered record."""

    __tablename__ = "tests"

    id: Mapped[int] = mapped_column(primary_key=True)
    cell_id: Mapped[int] = mapped_column(ForeignKey("cells.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(255))
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    cell: Mapped[Cell] = relationship(back_populates="tests")
    file_links: Mapped[list[TestFile]] = relationship(
        back_populates="test", order_by="TestFile.position", cascade="all, delete-orphan"
    )


class TestFile(Base):
    """Ordered membership of a file in a test. A file belongs to ONE test."""

    __tablename__ = "test_files"
    __table_args__ = (UniqueConstraint("file_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    test_id: Mapped[int] = mapped_column(ForeignKey("tests.id", ondelete="CASCADE"), index=True)
    file_id: Mapped[int] = mapped_column(ForeignKey("source_files.id", ondelete="CASCADE"))
    position: Mapped[int] = mapped_column(Integer, default=0)

    test: Mapped[Test] = relationship(back_populates="file_links")
    file: Mapped[SourceFile] = relationship(back_populates="test_link")


# ------------------------------------------------------------ organization


class Folder(Base):
    """Navigation node in the workspace tree.

    Folders organize references to cells and analyses. They never own or copy
    scientific data.
    """

    __tablename__ = "folders"

    id: Mapped[int] = mapped_column(primary_key=True)
    parent_id: Mapped[int | None] = mapped_column(
        ForeignKey("folders.id", ondelete="CASCADE"), nullable=True, index=True
    )
    name: Mapped[str] = mapped_column(String(255))
    position: Mapped[int] = mapped_column(Integer, default=0)


class FolderCell(Base):
    __tablename__ = "folder_cells"
    __table_args__ = (UniqueConstraint("folder_id", "cell_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    folder_id: Mapped[int] = mapped_column(ForeignKey("folders.id", ondelete="CASCADE"), index=True)
    cell_id: Mapped[int] = mapped_column(ForeignKey("cells.id", ondelete="CASCADE"), index=True)
    position: Mapped[int] = mapped_column(Integer, default=0)


class ReplicateGroup(Base):
    """Named set of replicate cells.

    Cells remain independent scientific objects; the group is a reference layer
    used for organization and aggregate previews.
    """

    __tablename__ = "replicate_groups"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    cell_links: Mapped[list[ReplicateGroupCell]] = relationship(
        back_populates="group", order_by="ReplicateGroupCell.position", cascade="all, delete-orphan"
    )
    folder_links: Mapped[list[FolderReplicateGroup]] = relationship(
        back_populates="group", cascade="all, delete-orphan"
    )


class ReplicateGroupCell(Base):
    __tablename__ = "replicate_group_cells"
    __table_args__ = (UniqueConstraint("group_id", "cell_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    group_id: Mapped[int] = mapped_column(
        ForeignKey("replicate_groups.id", ondelete="CASCADE"), index=True
    )
    cell_id: Mapped[int] = mapped_column(ForeignKey("cells.id", ondelete="CASCADE"), index=True)
    position: Mapped[int] = mapped_column(Integer, default=0)

    group: Mapped[ReplicateGroup] = relationship(back_populates="cell_links")
    cell: Mapped[Cell] = relationship()


class FolderReplicateGroup(Base):
    __tablename__ = "folder_replicate_groups"
    __table_args__ = (UniqueConstraint("folder_id", "group_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    folder_id: Mapped[int] = mapped_column(ForeignKey("folders.id", ondelete="CASCADE"), index=True)
    group_id: Mapped[int] = mapped_column(
        ForeignKey("replicate_groups.id", ondelete="CASCADE"), index=True
    )
    position: Mapped[int] = mapped_column(Integer, default=0)

    group: Mapped[ReplicateGroup] = relationship(back_populates="folder_links")


class Project(Base):
    """A working context: cell references, groups, filed analyses."""

    __tablename__ = "projects"

    id: Mapped[int] = mapped_column(primary_key=True)
    folder_id: Mapped[int | None] = mapped_column(
        ForeignKey("folders.id", ondelete="SET NULL"), nullable=True, index=True
    )
    name: Mapped[str] = mapped_column(String(255))
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    position: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    cell_links: Mapped[list[ProjectCell]] = relationship(cascade="all, delete-orphan")
    groups: Mapped[list[Group]] = relationship(
        back_populates="project", order_by="Group.position", cascade="all, delete-orphan"
    )


class ProjectCell(Base):
    __tablename__ = "project_cells"
    __table_args__ = (UniqueConstraint("project_id", "cell_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    cell_id: Mapped[int] = mapped_column(ForeignKey("cells.id", ondelete="CASCADE"), index=True)


class Group(Base):
    """A named, ordered set of cell references — the explicit replicate
    concept. Deliberately THIN: references + label + order, nothing else."""

    __tablename__ = "groups"

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(255))
    color: Mapped[str | None] = mapped_column(String(20), nullable=True)
    position: Mapped[int] = mapped_column(Integer, default=0)

    project: Mapped[Project] = relationship(back_populates="groups")
    cell_links: Mapped[list[GroupCell]] = relationship(
        order_by="GroupCell.position", cascade="all, delete-orphan"
    )


class GroupCell(Base):
    __tablename__ = "group_cells"
    __table_args__ = (UniqueConstraint("group_id", "cell_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    group_id: Mapped[int] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"), index=True)
    cell_id: Mapped[int] = mapped_column(ForeignKey("cells.id", ondelete="CASCADE"), index=True)
    position: Mapped[int] = mapped_column(Integer, default=0)


# ----------------------------------------------------------------- facets


class Tag(Base):
    """Centrally registered free label for cells and analyses."""

    __tablename__ = "tags"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class CellTag(Base):
    __tablename__ = "cell_tags"
    __table_args__ = (UniqueConstraint("cell_id", "tag_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    cell_id: Mapped[int] = mapped_column(ForeignKey("cells.id", ondelete="CASCADE"), index=True)
    tag_id: Mapped[int] = mapped_column(ForeignKey("tags.id", ondelete="CASCADE"), index=True)


class AnalysisTag(Base):
    __tablename__ = "analysis_tags"
    __table_args__ = (UniqueConstraint("analysis_id", "tag_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    analysis_id: Mapped[int] = mapped_column(ForeignKey("analyses.id", ondelete="CASCADE"), index=True)
    tag_id: Mapped[int] = mapped_column(ForeignKey("tags.id", ondelete="CASCADE"), index=True)


class Collection(Base):
    """Optional named set of analyses. FLAT, many-to-many, no nesting."""

    __tablename__ = "collections"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(255), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class AnalysisCollection(Base):
    __tablename__ = "analysis_collections"
    __table_args__ = (UniqueConstraint("analysis_id", "collection_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    analysis_id: Mapped[int] = mapped_column(ForeignKey("analyses.id", ondelete="CASCADE"), index=True)
    collection_id: Mapped[int] = mapped_column(ForeignKey("collections.id", ondelete="CASCADE"), index=True)


# --------------------------------------------------------------- analyses


class EntityIdSequence(Base):
    """Durable monotonic identifiers for entities whose URL identity must not recycle."""

    __tablename__ = "entity_id_sequences"

    entity: Mapped[str] = mapped_column(String(50), primary_key=True)
    next_id: Mapped[int] = mapped_column(Integer, nullable=False)


class Analysis(Base):
    """A persistent specification (recipe). The spec/provenance are versioned
    JSON documents (see SPEC.md 'Analysis spec format'). Filing is OPTIONAL:
    both folder_id and project_id nullable = homeless, found via the index.
    Filing has ZERO effect on what data the analysis can reach."""

    __tablename__ = "analyses"
    __table_args__ = {"sqlite_autoincrement": True}

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(255))
    folder_id: Mapped[int | None] = mapped_column(
        ForeignKey("folders.id", ondelete="SET NULL"), nullable=True, index=True
    )
    project_id: Mapped[int | None] = mapped_column(
        ForeignKey("projects.id", ondelete="SET NULL"), nullable=True, index=True
    )
    spec: Mapped[dict] = mapped_column(JSON)
    provenance: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    modified_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)

    tag_links: Mapped[list[AnalysisTag]] = relationship(cascade="all, delete-orphan")
    collection_links: Mapped[list[AnalysisCollection]] = relationship(cascade="all, delete-orphan")


# --------------------------------------------------------------- activity


class ActivityEvent(Base):
    """Durable user-facing activity log.

    This is intentionally small: it records important workspace/data events,
    not every compute or UI request.
    """

    __tablename__ = "activity_events"
    # Spec 138.5 U5 (migration 0010): the Analysis-updates notices read the newest
    # rows of one action without sorting them in a temporary B-tree.
    __table_args__ = (Index("ix_activity_events_action_created_id", "action", "created_at", "id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    category: Mapped[str] = mapped_column(String(50), index=True)
    action: Mapped[str] = mapped_column(String(80), index=True)
    message: Mapped[str] = mapped_column(Text)
    severity: Mapped[str] = mapped_column(String(20), default="info", index=True)
    entity_type: Mapped[str | None] = mapped_column(String(50), nullable=True, index=True)
    entity_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    details: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)


class ImportSubmission(Base):
    """Durable claim and terminal state for a submitted import token."""

    __tablename__ = "import_submissions"

    id: Mapped[int] = mapped_column(primary_key=True)
    token: Mapped[str] = mapped_column(String(100), unique=True, index=True)
    fingerprint: Mapped[str] = mapped_column(String(64))
    job_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    submitted_cells: Mapped[int] = mapped_column(Integer, default=0)
    submitted_sources: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(20), default="accepted", index=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class AppSession(Base):
    """One desktop/backend run, retained for uptime and startup diagnostics."""

    __tablename__ = "app_sessions"

    id: Mapped[int] = mapped_column(primary_key=True)
    startup_mode: Mapped[str] = mapped_column(String(30), default="development", index=True)
    status: Mapped[str] = mapped_column(String(30), default="running", index=True)
    app_version: Mapped[str | None] = mapped_column(String(30), nullable=True)
    backend_pid: Mapped[int | None] = mapped_column(Integer, nullable=True)
    exit_reason: Mapped[str | None] = mapped_column(String(50), nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)


# --------------------------------------------------------------- settings


class AppSetting(Base):
    """Small persistent application preferences stored by key."""

    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow
    )


# Source lifecycle writes own the data-refresh clock; location checks and Cell
# metadata edits deliberately do not advance it.
from sqlalchemy import event as _event, inspect as _inspect, select as _select, update as _update


def _stamp_source_cells(connection, file_id):
    cell_ids = _select(Test.cell_id).join(TestFile, TestFile.test_id == Test.id).where(TestFile.file_id == file_id)
    connection.execute(_update(Cell).where(Cell.id.in_(cell_ids)).values(last_data_update_at=utcnow()))


@_event.listens_for(SourceFile, "after_update")
def _source_data_refreshed(mapper, connection, source):
    state = _inspect(source)
    fields = ("hash", "parser_version", "row_count", "cycle_count", "parse_status")
    if source.parse_status in {"parsed", "metadata_only"} and any(state.attrs[key].history.has_changes() for key in fields):
        _stamp_source_cells(connection, source.id)


@_event.listens_for(TestFile, "after_insert")
@_event.listens_for(TestFile, "after_update")
@_event.listens_for(TestFile, "after_delete")
def _cell_sources_changed(mapper, connection, link):
    cell_id = _select(Test.cell_id).where(Test.id == link.test_id).scalar_subquery()
    connection.execute(_update(Cell).where(Cell.id == cell_id).values(last_data_update_at=utcnow()))
