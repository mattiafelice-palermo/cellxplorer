"""Installing, listing and removing plugins (Spec 139)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..db import get_db
from ..services import deep_links, plugins
from ..services.activity_log import record_activity

router = APIRouter(prefix="/api/plugins", tags=["Plugins"])


class PluginSource(BaseModel):
    """The text of a plugin file, read by the window so no path reaches the server, or an install link."""

    text: str | None = Field(default=None, max_length=plugins.MAX_FILE_CHARS)
    link: str | None = Field(default=None, max_length=deep_links.MAX_LINK_CHARS)


def _read(source: PluginSource) -> plugins.Plugin:
    try:
        if source.link is not None:
            return plugins.read_plugin_link(source.link)
        return plugins.read_plugin_file(source.text or "")
    except (plugins.PluginError, deep_links.DeepLinkError) as error:
        raise HTTPException(400, str(error)) from None


@router.get("")
def list_plugins(db: Session = Depends(get_db)):
    return [plugin.as_dict() for plugin in plugins.installed_plugins(db)]


@router.post("/check")
def check_plugin(source: PluginSource, db: Session = Depends(get_db)):
    """What it would install and what it would replace, for the user to confirm. Changes nothing."""
    plugin = _read(source)
    installed = plugins.find_plugin(db, plugin.id)
    return {"plugin": plugin.as_dict(), "installed": installed.as_dict() if installed else None}


@router.post("")
def install_plugin(source: PluginSource, db: Session = Depends(get_db)):
    plugin = _read(source)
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
