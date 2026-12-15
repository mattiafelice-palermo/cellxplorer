# Database migrations

CellXplorer versions its SQLite schema independently from the application, Neware parser, and
scientific calculation versions.

The current identifiers are:

- Application version: `APP_VERSION` in `backend/app/config.py`
- Database schema revision: `CURRENT_SCHEMA_REVISION` in
  `backend/app/migrations/registry.py`
- Parser identity: per-source, resolved by `backend/app/services/parsing.py`'s
  `parser_identity`/`current_parser_identity_for_extension` (Spec 040.3); `PARSER_VERSION` remains
  only as the legacy fallback bundle for a source registered before that change
- Derived-data version: `CALC_VERSION` in `backend/app/config.py`

## Startup behavior

Before sessions, source monitoring, or cache backfills start, CellXplorer:

1. Runs SQLite `PRAGMA integrity_check`.
2. Reads the single revision in the standard `alembic_version` table.
3. Recognizes an existing unversioned CellXplorer database by its core tables.
4. Creates a consistent backup with SQLite's backup API before changing an existing database.
5. Applies every packaged migration in order.
6. Validates that every SQLAlchemy model table and column exists.
7. Starts normal services only when the resulting schema is supported.

The latest five automatic migration backups are retained under:

```text
%USERPROFILE%\.cellxplorer\backups
```

When `CELLXPLORER_DATA` is set, `backups/` lives under that directory instead.

CellXplorer Beta uses a separate data root (`%USERPROFILE%\.cellxplorer-beta` by default). Stable
and Beta each maintain their own `cellxplorer.db`, `backups/`, caches, and migration history. The
Beta bootstrap copies a Stable database snapshot with SQLite's backup API; it never modifies the
Stable database or its backups. Each newly installed Beta version asks once whether to keep the
inherited Beta library or replace it with a new Stable snapshot. Replacement is explicit and uses
an atomic activation/rollback path.

If the database is corrupt, unrecognized, newer than the application, or fails migration,
CellXplorer starts in compatibility mode. The frontend explains the problem, normal API operations
return HTTP 503, and diagnostic/status endpoints remain available. A failed migration is never
silently stamped as successful.

## Adding a migration

1. Add a module under `backend/app/migrations/versions/`.
2. Give it a monotonically increasing revision such as `0002`.
3. Set `down_revision` to the previous revision.
4. Implement `upgrade(operations, connection)` using Alembic operations or carefully scoped SQL.
5. In `backend/app/migrations/registry.py`, append its revision, down revision and module name to
   `REVISIONS` and its import to `_bundled_modules()`. The registry does not import revision
   modules (they import Alembic, about half a second at every launch); a migration loads them.
   `tests/test_database_migrations.py` checks the identifiers against the module and that a
   current database never imports Alembic (Spec 138.3 B1).
6. Add migration tests that start from the previous schema and verify data preservation.

Do not edit an already released migration. Do not use `Base.metadata.create_all()` as a substitute
for a new production migration. The `0001` revision uses it only to establish the historical
CellXplorer 0.5 baseline and normalize the columns previously handled by `ensure_runtime_schema()`.

Migration 0009 indexes the expression `json_valid(header_meta, 2)`, so a migrated database needs
SQLite 3.45 or newer to be read at all: an older SQLite rejects the whole schema with "wrong number
of arguments to function json_valid()". The app's bundled Python has a newer SQLite; external tools
that open `cellxplorer.db` must be current too.

Downgrades are intentionally unsupported. Restoring the pre-migration backup is the recovery path.
