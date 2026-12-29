"""Installing, listing and removing plugins (Spec 139)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..db import get_db
from ..services import plugins
from ..services.activity_log import record_activity

router = APIRouter(prefix="/api/plugins", tags=["Plugins"])


class PluginFile(BaseModel):
    """The text of a plugin file. The window reads it, so no path reaches the server."""

    text: str = Field(max_length=plugins.MAX_FILE_CHARS)


def _read(file: PluginFile) -> plugins.Plugin:
    try:
        return plugins.read_plugin_file(file.text)
    except plugins.PluginError as error:
        raise HTTPException(400, str(error)) from None


@router.get("")
def list_plugins(db: Session = Depends(get_db)):
    return [plugin.as_dict() for plugin in plugins.installed_plugins(db)]


@router.post("/check")
def check_plugin(file: PluginFile, db: Session = Depends(get_db)):
    """What the file would install, for the user to confirm. Changes nothing."""
    plugin = _read(file)
    return {"plugin": plugin.as_dict(), "replaces": plugins.find_plugin(db, plugin.id) is not None}


@router.post("")
def install_plugin(file: PluginFile, db: Session = Depends(get_db)):
    plugin = _read(file)
    try:
        plugins.install_plugin(db, plugin)
    except plugins.PluginError as error:
        raise HTTPException(400, str(error)) from None
    record_activity(db, category="settings", action="plugin_installed", message=f"Installed the plugin “{plugin.name}”")
    db.commit()
    return plugin.as_dict()


@router.delete("/{plugin_id}")
def remove_plugin(plugin_id: str, db: Session = Depends(get_db)):
    removed = plugins.remove_plugin(db, plugin_id)
    if removed is None:
        raise HTTPException(404, "This plugin is not installed.")
    record_activity(db, category="settings", action="plugin_removed", message=f"Removed the plugin “{removed.name}”")
    db.commit()
    return {"ok": True}
