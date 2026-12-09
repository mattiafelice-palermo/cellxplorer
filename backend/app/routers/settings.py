from __future__ import annotations

import json
import math
import os
import uuid
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import AppSetting
from ..services import cloud_files, download_files, download_registry, source_monitor

router = APIRouter(prefix="/api", tags=["settings"])

DOWNLOAD_MODE_KEY = "download_mode"
DOWNLOAD_FOLDER_KEY = "download_folder"
VALID_DOWNLOAD_MODES = {"ask", "folder"}
AREA_PRESETS_KEY = "electrode_area_presets"
MATERIAL_PRESETS_KEY = "active_material_presets"
PLOT_STYLE_PRESETS_KEY = "plot_style_presets"
COLOR_PALETTES_KEY = "color_palettes"
EXPORT_FILENAME_TEMPLATE_KEY = "export_filename_template"

DEFAULT_ELECTRODE_DISPLAY_LABELS = {
    "voltage": ["Full cell", "Cell"],
    "working_potential": ["Working electrode", "Cathode", "Anode"],
    "counter_potential": ["Counter electrode", "Anode", "Cathode"],
}


class ElectrodeDisplayLabels(BaseModel):
    voltage: list[str]
    working_potential: list[str]
    counter_potential: list[str]


@router.get("/settings/electrode-display-labels", response_model=ElectrodeDisplayLabels)
def get_electrode_display_labels(db: Session = Depends(get_db)):
    setting = db.get(AppSetting, "electrode_display_labels")
    return ElectrodeDisplayLabels.model_validate(
        json.loads(setting.value) if setting else DEFAULT_ELECTRODE_DISPLAY_LABELS
    )


@router.put("/settings/electrode-display-labels", response_model=ElectrodeDisplayLabels)
def update_electrode_display_labels(payload: ElectrodeDisplayLabels, db: Session = Depends(get_db)):
    normalized = {}
    for channel, labels in payload.model_dump().items():
        if not 1 <= len(labels) <= 50 or any(not label.strip() or len(label.strip()) > 80 for label in labels):
            raise HTTPException(422, "Each channel needs 1–50 labels of 1–80 characters.")
        normalized[channel] = list(dict.fromkeys(label.strip() for label in labels))
    _set_setting(db, "electrode_display_labels", json.dumps(normalized))
    db.commit()
    return ElectrodeDisplayLabels.model_validate(normalized)


class DownloadSettings(BaseModel):
    download_mode: str = "ask"
    download_folder: str | None = None
    export_filename_template: str = "{analysis} - {plot_title}"


class SourceMonitoringSettings(BaseModel):
    enabled: bool = True
    schedule_mode: Literal["interval", "scheduled"] = "interval"
    interval_value: int = 6
    interval_unit: Literal["minutes", "hours", "days"] = "hours"
    scheduled_every_value: int = 1
    scheduled_every_unit: Literal["days", "weeks"] = "days"
    daily_time: str = "02:00"
    auto_update: bool = True
    scan_batch_size: int = 100
    stability_value: int = 5
    stability_unit: Literal["seconds", "minutes"] = "seconds"
    retry_count: int = 3
    retry_delay_value: int = 5
    retry_delay_unit: Literal["seconds", "minutes", "hours"] = "minutes"
    next_run_at: str | None = None
    last_started_at: str | None = None
    last_finished_at: str | None = None
    last_status: str | None = None


class ElectrodeAreaPreset(BaseModel):
    id: str
    name: str
    area_cm2: float
    description: str | None = None
    is_default: bool = False


class ElectrodeAreaPresetSettings(BaseModel):
    presets: list[ElectrodeAreaPreset]


class ActiveMaterialPreset(BaseModel):
    id: str
    name: str
    specific_capacity_mah_g: float
    description: str | None = None
    is_default: bool = False


class ActiveMaterialPresetSettings(BaseModel):
    presets: list[ActiveMaterialPreset]


class UpdateElectrodeAreaPresetSettings(ElectrodeAreaPresetSettings):
    expected_presets: list[ElectrodeAreaPreset]


class UpdateActiveMaterialPresetSettings(ActiveMaterialPresetSettings):
    expected_presets: list[ActiveMaterialPreset]


class NewAreaPreset(BaseModel):
    name: str
    area_cm2: float
    description: str | None = None


class NewMaterialPreset(BaseModel):
    name: str
    specific_capacity_mah_g: float
    description: str | None = None


class PlotStylePreset(BaseModel):
    id: str
    name: str
    plot_family: Literal[
        "all",
        "cycles",
        "time_capacity",
        "steps",
        "crate",
        "chargeability",
        "dcir",
    ] = "all"
    style: dict
    is_default: bool = False


class PlotStylePresetSettings(BaseModel):
    presets: list[PlotStylePreset]


class ColorPalette(BaseModel):
    id: str
    name: str
    kind: Literal["categorical", "sequential"] = "categorical"
    colors: list[str]


class ColorPaletteSettings(BaseModel):
    palettes: list[ColorPalette]


DEFAULT_AREA_PRESETS = [
    ElectrodeAreaPreset(
        id="coin-14mm",
        name="14 mm circular electrode",
        area_cm2=1.539,
        description="Common coin-cell electrode diameter.",
        is_default=True,
    ),
    ElectrodeAreaPreset(
        id="coin-15mm",
        name="15 mm circular electrode",
        area_cm2=1.767,
        description="Common coin-cell electrode diameter.",
    ),
]

DEFAULT_MATERIAL_PRESETS = [
    ActiveMaterialPreset(
        id="lfp-reference",
        name="LFP",
        specific_capacity_mah_g=170,
        description="Editable reference value; confirm the convention used by your laboratory.",
        is_default=True,
    ),
    ActiveMaterialPreset(
        id="nmc-reference",
        name="NMC",
        specific_capacity_mah_g=200,
        description="Editable reference value; confirm the convention used by your laboratory.",
    ),
]


def _setting(db: Session, key: str) -> str | None:
    row = db.get(AppSetting, key)
    return row.value if row else None


def _set_setting(db: Session, key: str, value: str | None) -> None:
    row = db.get(AppSetting, key)
    if row:
        row.value = value
    else:
        db.add(AppSetting(key=key, value=value))


def _area_presets(db: Session) -> ElectrodeAreaPresetSettings:
    raw = _setting(db, AREA_PRESETS_KEY)
    if not raw:
        return ElectrodeAreaPresetSettings(presets=DEFAULT_AREA_PRESETS)
    try:
        payload = json.loads(raw)
        return ElectrodeAreaPresetSettings.model_validate({"presets": payload})
    except (ValueError, TypeError):
        return ElectrodeAreaPresetSettings(presets=DEFAULT_AREA_PRESETS)


def _material_presets(db: Session) -> ActiveMaterialPresetSettings:
    raw = _setting(db, MATERIAL_PRESETS_KEY)
    if not raw:
        return ActiveMaterialPresetSettings(presets=DEFAULT_MATERIAL_PRESETS)
    try:
        payload = json.loads(raw)
        return ActiveMaterialPresetSettings.model_validate({"presets": payload})
    except (ValueError, TypeError):
        return ActiveMaterialPresetSettings(presets=DEFAULT_MATERIAL_PRESETS)


def _plot_style_presets(db: Session) -> PlotStylePresetSettings:
    raw = _setting(db, PLOT_STYLE_PRESETS_KEY)
    if not raw:
        return PlotStylePresetSettings(presets=[])
    try:
        return PlotStylePresetSettings.model_validate({"presets": json.loads(raw)})
    except (ValueError, TypeError):
        return PlotStylePresetSettings(presets=[])


def _color_palettes(db: Session) -> ColorPaletteSettings:
    raw = _setting(db, COLOR_PALETTES_KEY)
    if not raw:
        return ColorPaletteSettings(palettes=[])
    try:
        return ColorPaletteSettings.model_validate({"palettes": json.loads(raw)})
    except (ValueError, TypeError):
        return ColorPaletteSettings(palettes=[])


def _current_settings(db: Session) -> DownloadSettings:
    mode = _setting(db, DOWNLOAD_MODE_KEY) or "ask"
    if mode not in VALID_DOWNLOAD_MODES:
        mode = "ask"
    return DownloadSettings(
        download_mode=mode,
        download_folder=_setting(db, DOWNLOAD_FOLDER_KEY),
        export_filename_template=(
            _setting(db, EXPORT_FILENAME_TEMPLATE_KEY)
            or "{analysis} - {plot_title}"
        ),
    )


def _validated_folder(raw_path: str | None) -> Path:
    if not raw_path or not raw_path.strip():
        raise HTTPException(status_code=422, detail="Choose a default download folder.")
    try:
        folder = Path(raw_path).expanduser().resolve(strict=True)
    except (OSError, RuntimeError):
        raise HTTPException(status_code=422, detail="The selected folder does not exist.")
    if not folder.is_dir():
        raise HTTPException(status_code=422, detail="The selected path is not a folder.")
    if not os.access(folder, os.W_OK):
        raise HTTPException(status_code=422, detail="The selected folder is not writable.")
    return folder


def _safe_filename(filename: str | None) -> str:
    name = (filename or "download").replace("\\", "/").split("/")[-1].strip()
    if not name or name in {".", ".."}:
        raise HTTPException(status_code=422, detail="The download filename is invalid.")
    return name


_available_path = download_files.available_path


@router.get("/settings", response_model=DownloadSettings)
def get_settings(db: Session = Depends(get_db)):
    return _current_settings(db)


@router.put("/settings", response_model=DownloadSettings)
def update_settings(payload: DownloadSettings, db: Session = Depends(get_db)):
    if payload.download_mode not in VALID_DOWNLOAD_MODES:
        raise HTTPException(status_code=422, detail="Unknown download behavior.")

    folder_value = payload.download_folder
    if payload.download_mode == "folder":
        folder_value = str(_validated_folder(folder_value))
    elif folder_value and folder_value.strip():
        folder_value = str(_validated_folder(folder_value))
    else:
        folder_value = None

    _set_setting(db, DOWNLOAD_MODE_KEY, payload.download_mode)
    _set_setting(db, DOWNLOAD_FOLDER_KEY, folder_value)
    template = payload.export_filename_template.strip()
    _set_setting(
        db,
        EXPORT_FILENAME_TEMPLATE_KEY,
        template or "{analysis} - {plot_title}",
    )
    db.commit()
    return _current_settings(db)


class OnlineOnlyFileSettings(BaseModel):
    auto_download: bool


@router.get("/settings/online-only-files", response_model=OnlineOnlyFileSettings)
def get_online_only_file_settings(db: Session = Depends(get_db)):
    """Spec 131 E: Settings → File search → Download without asking."""
    return OnlineOnlyFileSettings(auto_download=cloud_files.auto_download_enabled(db))


@router.put("/settings/online-only-files", response_model=OnlineOnlyFileSettings)
def update_online_only_file_settings(payload: OnlineOnlyFileSettings, db: Session = Depends(get_db)):
    cloud_files.set_auto_download(db, payload.auto_download)
    db.commit()
    return OnlineOnlyFileSettings(auto_download=cloud_files.auto_download_enabled(db))


@router.get("/settings/electrode-area-presets", response_model=ElectrodeAreaPresetSettings)
def get_electrode_area_presets(db: Session = Depends(get_db)):
    return _area_presets(db)


@router.put("/settings/electrode-area-presets", response_model=ElectrodeAreaPresetSettings)
def update_electrode_area_presets(payload: UpdateElectrodeAreaPresetSettings, db: Session = Depends(get_db)):
    db.connection().exec_driver_sql("BEGIN IMMEDIATE")
    db.expire_all()
    expected = getattr(payload, "expected_presets", None)
    if expected is not None and expected != _area_presets(db).presets:
        raise HTTPException(409, "Presets changed in another editor. Reload Settings before saving.")
    return _save_electrode_area_presets(payload, db)


def _save_electrode_area_presets(payload: ElectrodeAreaPresetSettings, db: Session):
    names: set[str] = set()
    normalized: list[ElectrodeAreaPreset] = []
    default_seen = False
    for preset in payload.presets:
        name = preset.name.strip()
        if not name:
            raise HTTPException(422, "Every area preset needs a name.")
        if name.casefold() in names:
            raise HTTPException(409, f"Duplicate area preset name: {name}")
        if preset.area_cm2 <= 0:
            raise HTTPException(422, f"{name} must have a positive area.")
        names.add(name.casefold())
        is_default = bool(preset.is_default and not default_seen)
        default_seen = default_seen or is_default
        normalized.append(
            ElectrodeAreaPreset(
                id=preset.id.strip() or uuid.uuid4().hex,
                name=name,
                area_cm2=round(float(preset.area_cm2), 8),
                description=(preset.description or "").strip() or None,
                is_default=is_default,
            )
        )
    _set_setting(
        db,
        AREA_PRESETS_KEY,
        json.dumps([preset.model_dump() for preset in normalized]),
    )
    db.commit()
    return ElectrodeAreaPresetSettings(presets=normalized)


@router.post("/settings/electrode-area-presets", response_model=ElectrodeAreaPresetSettings)
def add_electrode_area_preset(payload: NewAreaPreset, db: Session = Depends(get_db)):
    if not math.isfinite(payload.area_cm2):
        raise HTTPException(422, "Area must be a finite positive value.")
    # Serialize read/append/write across local requests; a stale picker must not
    # replace presets created in another open editor.
    db.connection().exec_driver_sql("BEGIN IMMEDIATE")
    presets = _area_presets(db).presets
    return _save_electrode_area_presets(
        ElectrodeAreaPresetSettings(presets=[*presets, ElectrodeAreaPreset(
            id=uuid.uuid4().hex, name=payload.name, area_cm2=payload.area_cm2,
            description=payload.description,
        )]), db=db,
    )


@router.get("/settings/active-material-presets", response_model=ActiveMaterialPresetSettings)
def get_active_material_presets(db: Session = Depends(get_db)):
    return _material_presets(db)


@router.put("/settings/active-material-presets", response_model=ActiveMaterialPresetSettings)
def update_active_material_presets(payload: UpdateActiveMaterialPresetSettings, db: Session = Depends(get_db)):
    db.connection().exec_driver_sql("BEGIN IMMEDIATE")
    db.expire_all()
    expected = getattr(payload, "expected_presets", None)
    if expected is not None and expected != _material_presets(db).presets:
        raise HTTPException(409, "Presets changed in another editor. Reload Settings before saving.")
    return _save_active_material_presets(payload, db)


def _save_active_material_presets(payload: ActiveMaterialPresetSettings, db: Session):
    names: set[str] = set()
    normalized: list[ActiveMaterialPreset] = []
    default_seen = False
    for preset in payload.presets:
        name = preset.name.strip()
        if not name:
            raise HTTPException(422, "Every material preset needs a name.")
        if name.casefold() in names:
            raise HTTPException(409, f"Duplicate material preset name: {name}")
        if preset.specific_capacity_mah_g <= 0:
            raise HTTPException(422, f"{name} must have a positive specific capacity.")
        names.add(name.casefold())
        is_default = bool(preset.is_default and not default_seen)
        default_seen = default_seen or is_default
        normalized.append(
            ActiveMaterialPreset(
                id=preset.id.strip() or uuid.uuid4().hex,
                name=name,
                specific_capacity_mah_g=round(float(preset.specific_capacity_mah_g), 8),
                description=(preset.description or "").strip() or None,
                is_default=is_default,
            )
        )
    _set_setting(
        db,
        MATERIAL_PRESETS_KEY,
        json.dumps([preset.model_dump() for preset in normalized]),
    )
    db.commit()
    return ActiveMaterialPresetSettings(presets=normalized)


@router.post("/settings/active-material-presets", response_model=ActiveMaterialPresetSettings)
def add_active_material_preset(payload: NewMaterialPreset, db: Session = Depends(get_db)):
    if not math.isfinite(payload.specific_capacity_mah_g):
        raise HTTPException(422, "Specific capacity must be a finite positive value.")
    db.connection().exec_driver_sql("BEGIN IMMEDIATE")
    presets = _material_presets(db).presets
    return _save_active_material_presets(
        ActiveMaterialPresetSettings(presets=[*presets, ActiveMaterialPreset(
            id=uuid.uuid4().hex, name=payload.name,
            specific_capacity_mah_g=payload.specific_capacity_mah_g,
            description=payload.description,
        )]), db=db,
    )


@router.get("/settings/plot-style-presets", response_model=PlotStylePresetSettings)
def get_plot_style_presets(db: Session = Depends(get_db)):
    return _plot_style_presets(db)


@router.put("/settings/plot-style-presets", response_model=PlotStylePresetSettings)
def update_plot_style_presets(
    payload: PlotStylePresetSettings,
    db: Session = Depends(get_db),
):
    names: set[str] = set()
    normalized: list[PlotStylePreset] = []
    defaults: set[str] = set()
    for preset in payload.presets:
        name = preset.name.strip()
        if not name:
            raise HTTPException(422, "Every plot-style preset needs a name.")
        key = f"{preset.plot_family}:{name.casefold()}"
        if key in names:
            raise HTTPException(409, f"Duplicate plot-style preset name: {name}")
        names.add(key)
        is_default = bool(preset.is_default and preset.plot_family not in defaults)
        if is_default:
            defaults.add(preset.plot_family)
        normalized.append(
            PlotStylePreset(
                id=preset.id.strip() or uuid.uuid4().hex,
                name=name,
                plot_family=preset.plot_family,
                style=preset.style,
                is_default=is_default,
            )
        )
    _set_setting(
        db,
        PLOT_STYLE_PRESETS_KEY,
        json.dumps([preset.model_dump() for preset in normalized]),
    )
    db.commit()
    return PlotStylePresetSettings(presets=normalized)


@router.get("/settings/color-palettes", response_model=ColorPaletteSettings)
def get_color_palettes(db: Session = Depends(get_db)):
    return _color_palettes(db)


@router.put("/settings/color-palettes", response_model=ColorPaletteSettings)
def update_color_palettes(
    payload: ColorPaletteSettings,
    db: Session = Depends(get_db),
):
    names: set[str] = set()
    normalized: list[ColorPalette] = []
    for palette in payload.palettes:
        name = palette.name.strip()
        if not name:
            raise HTTPException(422, "Every color palette needs a name.")
        if name.casefold() in names:
            raise HTTPException(409, f"Duplicate color palette name: {name}")
        colors = [color.strip() for color in palette.colors if color.strip()]
        if not colors:
            raise HTTPException(422, f"{name} needs at least one color.")
        if any(
            len(color) != 7
            or not color.startswith("#")
            or any(char not in "0123456789abcdefABCDEF" for char in color[1:])
            for color in colors
        ):
            raise HTTPException(422, f"{name} contains an invalid hex color.")
        names.add(name.casefold())
        normalized.append(
            ColorPalette(
                id=palette.id.strip() or uuid.uuid4().hex,
                name=name,
                kind=palette.kind,
                colors=colors,
            )
        )
    _set_setting(
        db,
        COLOR_PALETTES_KEY,
        json.dumps([palette.model_dump() for palette in normalized]),
    )
    db.commit()
    return ColorPaletteSettings(palettes=normalized)


@router.get("/source-monitor/settings", response_model=SourceMonitoringSettings)
def get_source_monitor_settings(db: Session = Depends(get_db)):
    return source_monitor.monitoring_state(db)


def _duration_label(seconds: float) -> str:
    """Human phrase for a span, used in validation messages."""
    seconds = int(round(seconds))
    if seconds < 60:
        return f"{seconds} s"
    if seconds < 3_600:
        return f"{seconds // 60} min" + (f" {seconds % 60} s" if seconds % 60 else "")
    if seconds < 86_400:
        return f"{seconds // 3_600} h" + (
            f" {(seconds % 3_600) // 60} min" if (seconds % 3_600) // 60 else ""
        )
    days = seconds / 86_400
    if not days.is_integer():
        return f"{days:.1f} days"
    return "1 day" if days == 1 else f"{days:.0f} days"


def _validated_monitor_config(payload: SourceMonitoringSettings) -> dict:
    """Check a proposed source-monitor configuration and return it as a config dict.

    Shared by the save endpoint and the schedule preview, so the preview surfaces
    exactly the errors a save would, before the user commits to it.
    """
    if not 1 <= payload.interval_value <= 10_000:
        raise HTTPException(status_code=422, detail="Interval must be between 1 and 10,000.")
    max_every = 52 if payload.scheduled_every_unit == "weeks" else 365
    if not 1 <= payload.scheduled_every_value <= max_every:
        raise HTTPException(
            status_code=422,
            detail=f"Schedule repeat must be between 1 and {max_every} {payload.scheduled_every_unit}.",
        )
    try:
        hour_text, minute_text = payload.daily_time.split(":", 1)
        hour, minute = int(hour_text), int(minute_text)
    except (ValueError, AttributeError):
        raise HTTPException(status_code=422, detail="Scheduled time must use HH:MM.")
    if not 0 <= hour <= 23 or not 0 <= minute <= 59:
        raise HTTPException(status_code=422, detail="Scheduled time must use HH:MM.")
    if not 10 <= payload.scan_batch_size <= 5_000:
        raise HTTPException(status_code=422, detail="Scan batch size must be between 10 and 5,000.")
    stability_seconds = payload.stability_value * (
        60 if payload.stability_unit == "minutes" else 1
    )
    if payload.stability_value < 1 or stability_seconds > 3_600:
        raise HTTPException(
            status_code=422,
            detail="Stability window must be between 1 second and 60 minutes.",
        )
    if not 2 <= payload.retry_count <= 10:
        raise HTTPException(status_code=422, detail="Retry attempts must be between 2 and 10.")

    config = payload.model_dump(
        exclude={"next_run_at", "last_started_at", "last_finished_at", "last_status"}
    )
    config["daily_time"] = f"{hour:02d}:{minute:02d}"

    delay_seconds = source_monitor.retry_delay_seconds(config)
    if delay_seconds < source_monitor.MIN_RETRY_DELAY_SECONDS:
        raise HTTPException(
            status_code=422,
            detail=(
                "Retry delay must be at least "
                f"{source_monitor.MIN_RETRY_DELAY_SECONDS} seconds — retrying faster hammers "
                "the source location without giving a file time to finish being written."
            ),
        )
    if delay_seconds > 86_400:
        raise HTTPException(status_code=422, detail="Retry delay must be at most 24 hours.")

    # The user's "not exceeding the main frequency" rule. A runtime deadline already
    # cuts retries off at the next scheduled check, but silently truncating a schedule
    # the user deliberately configured is worse than refusing to accept it.
    span = source_monitor.retry_span_seconds(config)
    period = source_monitor.schedule_period_seconds(config)
    if span >= period:
        raise HTTPException(
            status_code=422,
            detail=(
                f"{payload.retry_count} retries every {_duration_label(delay_seconds)} need "
                f"{_duration_label(span)}, which does not fit inside a "
                f"{_duration_label(period)} check schedule. Reduce the retries or the delay, "
                "or check less often."
            ),
        )
    return config


@router.put("/source-monitor/settings", response_model=SourceMonitoringSettings)
def update_source_monitor_settings(
    payload: SourceMonitoringSettings,
    db: Session = Depends(get_db),
):
    return source_monitor.save_config(db, _validated_monitor_config(payload))


class SchedulePreview(BaseModel):
    runs: list[str]


@router.post("/source-monitor/schedule-preview", response_model=SchedulePreview)
def preview_source_monitor_schedule(payload: SourceMonitoringSettings):
    """Return the next three run times for an unsaved configuration.

    Read-only despite being a POST: previewing a form the user has not saved yet
    needs a request body, and this writes nothing. It runs the same validation as
    the save endpoint so an impossible retry span is reported while the user is
    still editing.
    """
    config = _validated_monitor_config(payload)
    first = source_monitor.calculate_next_run(config)
    second = source_monitor.following_scheduled_run(config, first)
    third = source_monitor.following_scheduled_run(config, second)
    return SchedulePreview(runs=[run.isoformat() for run in (first, second, third)])


@router.post("/downloads")
def save_download(file: UploadFile = File(...), db: Session = Depends(get_db)):
    settings = _current_settings(db)
    if settings.download_mode != "folder":
        raise HTTPException(status_code=409, detail="No default download folder is enabled.")
    folder = _validated_folder(settings.download_folder)
    filename = _safe_filename(file.filename)
    try:
        destination, entry = download_files.write_file(folder, filename, file.file)
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"Could not save the download: {exc}")
    finally:
        file.file.close()
    return {
        "saved": True,
        "filename": destination.name,
        "path": str(destination),
        "entry": entry,
    }


class DownloadRegistration(BaseModel):
    filename: str
    path: str
    bytes: int | None = None


@router.post("/downloads/history")
def register_download(payload: DownloadRegistration):
    """Record a download the client wrote itself (native save dialog)."""
    size = payload.bytes
    if size is None:
        try:
            candidate = Path(payload.path)
            size = candidate.stat().st_size if candidate.is_file() else None
        except OSError:
            size = None
    return download_registry.record(
        filename=_safe_filename(payload.filename),
        path=payload.path,
        bytes_=size,
    )


@router.get("/downloads/history")
def list_downloads():
    return download_registry.list_entries()


@router.get("/downloads/history/{entry_id}/file")
def read_download(entry_id: str):
    """Serve a recorded download so the UI can place it on the clipboard.

    Only paths this app itself recorded are reachable: the id is resolved
    through the registry, never taken from the request.
    """
    entry = next(
        (item for item in download_registry.list_entries() if item["id"] == entry_id),
        None,
    )
    if entry is None:
        raise HTTPException(status_code=404, detail="No such download entry")
    path = Path(entry.get("path") or "")
    if not entry.get("exists") or not path.is_file():
        raise HTTPException(status_code=404, detail="The file is no longer at this location.")
    return FileResponse(path, filename=path.name)


@router.post("/downloads/history/{entry_id}/seen")
def acknowledge_download(entry_id: str):
    if not download_registry.mark_seen(entry_id):
        raise HTTPException(status_code=404, detail="No such download entry")
    return {"ok": True}


@router.delete("/downloads/history/{entry_id}")
def delete_download(entry_id: str, delete_file: bool = False):
    result = download_registry.delete_entry(entry_id, delete_file=delete_file)
    if not result["removed"]:
        raise HTTPException(status_code=404, detail="No such download entry")
    return result


@router.delete("/downloads/history")
def clear_downloads():
    download_registry.clear()
    return {"cleared": True}
