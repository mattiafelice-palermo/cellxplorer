"""Process-wide state a long-lived test worker resets between modules (Spec 134 Part B).

A worker imports the app once and runs many test modules in turn. Each module
must still see what a fresh process would give it:

* the environment, working directory, ``sys.path``, logging and warning filters
  as they were when the worker started, plus the module's own ``CELLXPLORER_DATA``;
* the app pointed at that module's data folder: every module-level path under the
  previous data folder is rebased, the database engine is rebuilt on the new file,
  and the database is initialised the way ``app.main`` does at import;
* empty registries: every app ``reset_for_tests()`` and ``functools`` cache is
  cleared and every ``mock.patch`` still running is stopped;
* fresh test helpers: ``tests.*`` modules, and helpers imported by bare name from
  ``tests/`` or ``scripts/``, are imported again by the next module.

Anything a module leaves behind that this list does not cover is a leak in that
test, and the fix belongs in the test (decision 13). A module that truly needs a
fresh interpreter declares ``ISOLATED_PROCESS = True``.
"""

from __future__ import annotations

import gc
import logging
import os
import shutil
import sys
import threading
import warnings
from pathlib import Path, PurePath
from unittest import mock


APP_PACKAGES = ("app", "backend.app")
CONFIG_DIR_NAMES = ("CACHE_DIR", "IMPORT_DIR", "LOG_DIR", "BACKUP_DIR")


def _is_app_module(name: str) -> bool:
    for package in APP_PACKAGES:
        if name == package or name.startswith(package + "."):
            return True
    return False


def _is_test_module(name: str) -> bool:
    return name == "tests" or name.startswith("tests.")


# The worker's own modules, which stay loaded for its whole life.
WORKER_MODULES = frozenset({"test_worker", "test_worker_state"})


def _is_test_helper(name: str, module, roots: tuple[str, ...]) -> bool:
    """A helper a test imported by bare name from ``tests/`` or ``scripts/``.

    Tests put those folders on ``sys.path`` and import ``golden_analysis_support``
    or a profiler script by its bare name; such a module must be imported afresh
    by the next module too, or its module-level state carries over.
    """
    if name in WORKER_MODULES or name == "__main__":
        return False
    location = getattr(module, "__file__", None)
    if not location:
        return False
    folder = os.path.normcase(os.path.dirname(os.path.abspath(location)))
    return folder in roots


def _rebase(value, old_root: str, new_root: str):
    """``value`` moved from under ``old_root`` to ``new_root``, or None if not under it."""
    if isinstance(value, PurePath):
        text = str(value)
        if text == old_root or text.startswith(old_root + os.sep):
            return type(value)(new_root + text[len(old_root):])
        return None
    if isinstance(value, str):
        for old, new in (
            (old_root, new_root),
            (old_root.replace(os.sep, "/"), new_root.replace(os.sep, "/")),
        ):
            for prefix in ("", "sqlite:///"):
                start = prefix + old
                if value == start or value.startswith(start + "/") or value.startswith(
                    start + os.sep
                ):
                    return prefix + new + value[len(start):]
    return None


def _is_pool_worker(thread: threading.Thread) -> bool:
    """An idle worker of a ``ThreadPoolExecutor``: app code keeps such pools for the process's life."""
    target = getattr(thread, "_target", None)
    return getattr(target, "__module__", None) == "concurrent.futures.thread"


# Collections that only memoize what is the same in every module (pure lookups,
# compiled patterns) or hold long-lived pools; a module filling them cannot change
# what the next one sees.
APP_COLLECTIONS_THAT_GROW: frozenset[str] = frozenset(
    {
        "services.mcp_access._REGEX_CACHE",
        "services.source_location._stat_pools",
    }
)

# Process-wide registries and memos a fresh process starts empty. They are keyed
# by path and file identity, so an earlier module's entries change what the next
# one reads: a remembered rejection made every parse stat the source once more,
# which failed file-access counts on GitHub only (Spec 134 merge follow-up).
FRESH_PROCESS_STATE: tuple[tuple[str, str], ...] = (
    ("services.background_jobs", "_jobs"),
    ("services.background_jobs", "_item_index"),
    ("services.cache", "_background_build_failures"),
    ("services.cache", "_raw_layout_index_cache"),
    ("services.cache", "_staging_counts"),
    ("services.cycle_energy", "_MEMO"),
    ("services.import_file_hints", "_remembered_hints"),
    ("services.import_inspection", "_header_cache"),
    ("services.import_search_filters", "_snapshot_cache"),
    ("services.incremental_build", "_statistics"),
    ("services.mcp_access", "_mapping_cache"),
    ("services.mcp_time_capacity", "_shaped_cache"),
    ("services.time_capacity_path", "_source_plan_memo"),
    ("routers.files", "_remembered_folder_probes"),
)


def _clear_fresh_process_state() -> None:
    for package in APP_PACKAGES:
        for module_name, attribute in FRESH_PROCESS_STATE:
            module = sys.modules.get(f"{package}.{module_name}")
            value = getattr(module, attribute, None) if module is not None else None
            clear = getattr(value, "clear", None)
            if callable(clear):
                clear()


def _app_collection_sizes() -> dict[str, int]:
    """Size of every module-level dict, list, set and deque in loaded app modules."""
    import collections  # noqa: PLC0415

    sizes: dict[str, int] = {}
    kinds = (dict, list, set, collections.deque)
    for name, module in list(sys.modules.items()):
        if module is None or not _is_app_module(name):
            continue
        for attribute, value in list(getattr(module, "__dict__", {}).items()):
            if attribute.startswith("__") or not isinstance(value, kinds):
                continue
            try:
                sizes[f"{name}.{attribute}"] = len(value)
            except Exception:  # noqa: BLE001
                pass
    return sizes


class WorkerState:
    """Snapshot taken when the worker starts; restored around every module."""

    def __init__(self, *, root: Path):
        self.root = root
        self.environ = dict(os.environ)
        self.cwd = os.getcwd()
        self.sys_path = list(sys.path)
        self.warning_filters = list(warnings.filters)
        root_logger = logging.getLogger()
        self.log_handlers = list(root_logger.handlers)
        self.log_level = root_logger.level
        self.logger_levels = {
            name: logger.level
            for name, logger in logging.Logger.manager.loggerDict.items()
            if isinstance(logger, logging.Logger)
        }
        self.disable_level = logging.root.manager.disable
        self.excepthook = sys.excepthook
        self.threading_excepthook = threading.excepthook
        self.unraisablehook = sys.unraisablehook
        self.modules = set(sys.modules)
        self.current_data: Path | None = None
        self.template_db: Path | None = None
        self.threads_before: set[int] = set()
        self.app_collections: dict[str, int] = {}

    def preload(self, template_dir: Path) -> None:
        """Import the app once and keep its freshly migrated database as a template.

        Every module then starts from a copy of that file, the state ``app.main``
        leaves a new data folder in, without running the migration chain again.
        """
        import sqlite3  # noqa: PLC0415

        import pyarrow as pa

        # Test modules already run in parallel. Do not start a machine-sized
        # Arrow pool in every worker for small fixture reads.
        pa.set_cpu_count(1)
        pa.set_io_thread_count(2)

        import app.main  # noqa: F401, PLC0415
        from app import config  # noqa: PLC0415

        template_dir.mkdir(parents=True, exist_ok=True)
        template = template_dir / "template.db"
        source = sqlite3.connect(str(config.DB_PATH))
        target = sqlite3.connect(str(template))
        try:
            source.backup(target)
        finally:
            target.close()
            source.close()
        self.template_db = template
        # The preload ran with the worker's own CELLXPLORER_DATA; keep that out
        # of the snapshot every module starts from.
        self.modules = set(sys.modules)
        self.app_collections = _app_collection_sizes()
        root_logger = logging.getLogger()
        self.log_handlers = list(root_logger.handlers)
        self.log_level = root_logger.level
        self.logger_levels = {
            name: logger.level
            for name, logger in logging.Logger.manager.loggerDict.items()
            if isinstance(logger, logging.Logger)
        }

    # -- before ---------------------------------------------------------------

    def before_module(self, data_dir: Path, env: dict[str, str]) -> None:
        self.threads_before = {thread.ident for thread in threading.enumerate()}
        data_dir.mkdir(parents=True, exist_ok=True)
        os.environ.clear()
        os.environ.update(self.environ)
        os.environ.update(env)
        os.environ["CELLXPLORER_DATA"] = str(data_dir)
        os.chdir(self.cwd)
        # A golden fixture can reload config and cache against a nested
        # temporary root. Other services still hold imports from the previous
        # module's original root. Move those too, before rebinding the engine.
        previous = self.current_data
        if previous is not None and any(
            config is not None and Path(config.APP_DATA_DIR) != previous
            for config in (sys.modules.get(f"{pkg}.config") for pkg in APP_PACKAGES)
        ):
            self._rebase_modules(str(previous), str(data_dir))
        self.current_data = data_dir
        for package in APP_PACKAGES:
            config = sys.modules.get(f"{package}.config")
            if config is not None:
                self._retarget(package, config, data_dir)

    def _retarget(self, package: str, config, data_dir: Path) -> None:
        old_root = Path(config.APP_DATA_DIR)
        new_root = Path(data_dir)
        if str(old_root) != str(new_root):
            self._rebase_modules(str(old_root), str(new_root))
        for name in ("APP_DATA_DIR", *CONFIG_DIR_NAMES):
            Path(getattr(config, name)).mkdir(parents=True, exist_ok=True)
        db = sys.modules.get(f"{package}.db")
        if db is not None:
            self._rebuild_engine(db, config)
        main = sys.modules.get(f"{package}.main")
        if main is not None and db is not None:
            database = Path(config.DB_PATH)
            if self.template_db is not None and not database.exists():
                shutil.copyfile(self.template_db, database)
            main.DATABASE_STATUS = db.initialize_database()

    def _rebase_modules(self, old_root: str, new_root: str) -> None:
        for name, module in list(sys.modules.items()):
            if module is None or not _is_app_module(name):
                continue
            namespace = getattr(module, "__dict__", None)
            if not namespace:
                continue
            for attribute, value in list(namespace.items()):
                if attribute.startswith("__"):
                    continue
                moved = _rebase(value, old_root, new_root)
                if moved is not None:
                    setattr(module, attribute, moved)

    def _rebuild_engine(self, db, config) -> None:
        """A new engine on the new database file, rebound wherever the old one was imported."""
        from sqlalchemy import create_engine, event  # noqa: PLC0415

        old = db.engine
        new = create_engine(config.DB_URL, connect_args={"check_same_thread": False, "timeout": 5.0})
        event.listen(new, "connect", db._set_sqlite_pragma)
        db.SessionLocal.configure(bind=new)
        for name, module in list(sys.modules.items()):
            if module is None or not _is_app_module(name):
                continue
            namespace = getattr(module, "__dict__", None) or {}
            for attribute, value in list(namespace.items()):
                if value is old:
                    setattr(module, attribute, new)
        old.dispose()
        db._database_status = None

    # -- after ----------------------------------------------------------------

    def after_module(self) -> list[str]:
        """Restore the snapshot; return what the module left behind."""
        leaks: list[str] = []
        try:
            mock.patch.stopall()
        except RuntimeError:
            pass
        for name, module in list(sys.modules.items()):
            if module is None or not _is_app_module(name):
                continue
            reset = getattr(module, "reset_for_tests", None)
            if callable(reset) and getattr(reset, "__module__", None) == name:
                try:
                    reset()
                except Exception as exc:  # noqa: BLE001
                    leaks.append(f"{name}.reset_for_tests failed: {exc!r}")
            for value in list(getattr(module, "__dict__", {}).values()):
                # Looked up on the type: an instance lookup would import a lazy module.
                if not callable(getattr(type(value), "cache_clear", None)):
                    continue
                if getattr(value, "__module__", None) == name:
                    try:
                        value.cache_clear()
                    except Exception:  # noqa: BLE001
                        pass
        helper_roots = tuple(
            os.path.normcase(str(self.root / folder)) for folder in ("tests", "scripts")
        )
        for name, module in list(sys.modules.items()):
            if _is_test_module(name) or _is_test_helper(name, module, helper_roots):
                del sys.modules[name]

        os.environ.clear()
        os.environ.update(self.environ)
        try:
            os.chdir(self.cwd)
        except OSError:
            leaks.append("working directory")
        sys.path[:] = self.sys_path
        warnings.filters[:] = self.warning_filters
        warnings._filters_mutated()  # type: ignore[attr-defined]
        root_logger = logging.getLogger()
        for handler in list(root_logger.handlers):
            if handler not in self.log_handlers:
                root_logger.removeHandler(handler)
                try:
                    handler.close()
                except Exception:  # noqa: BLE001
                    pass
        for handler in self.log_handlers:
            if handler not in root_logger.handlers:
                root_logger.addHandler(handler)
        root_logger.setLevel(self.log_level)
        for name, logger in logging.Logger.manager.loggerDict.items():
            if isinstance(logger, logging.Logger):
                logger.setLevel(self.logger_levels.get(name, logging.NOTSET))
                logger.disabled = False
        logging.disable(self.disable_level)
        sys.excepthook = self.excepthook
        threading.excepthook = self.threading_excepthook
        sys.unraisablehook = self.unraisablehook
        _clear_fresh_process_state()
        gc.collect()
        leaks.extend(self._running_leftovers())
        leaks.extend(self._changed_app_collections())
        return leaks

    def _changed_app_collections(self) -> list[str]:
        """Module-level app collections left a different size than after the preload.

        A fresh process would start each module with them as the preload left them;
        give the owning module a ``reset_for_tests`` (or list it in
        ``APP_COLLECTIONS_THAT_GROW``) when one shows here.
        """
        if not self.app_collections:
            return []
        now = _app_collection_sizes()
        changed = []
        for name, size in sorted(now.items()):
            if name not in self.app_collections:
                # First seen after a module imported it: its tables start here.
                self.app_collections[name] = size
                continue
            local = name.split(".app.", 1)[-1] if name.startswith("backend.") else name.split(".", 1)[-1]
            if size != self.app_collections[name] and local not in APP_COLLECTIONS_THAT_GROW:
                changed.append(f"app state left changed: {name} ({self.app_collections[name]} -> {size} entries)")
        return changed

    def _running_leftovers(self) -> list[str]:
        """Threads and child processes the module started and left running."""
        found = [
            f"thread left running: {thread.name}"
            for thread in threading.enumerate()
            if thread.ident not in self.threads_before
            and thread.is_alive()
            and not thread.daemon
            and not _is_pool_worker(thread)
        ]
        processing = sys.modules.get("multiprocessing")
        if processing is not None:
            try:
                found += [f"child process left running: {child.name}" for child in processing.active_children()]
            except Exception:  # noqa: BLE001 - a report, never a failure of the reset
                pass
        return found

    def remove_data(self, data_dir: Path) -> None:
        shutil.rmtree(data_dir, ignore_errors=True)
