"""New-analysis links: what one asks for, and where its files are (Spec 139)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..db import get_db
from ..services import analysis_links, deep_links, plugins
from ..services.import_search_index import load_config

router = APIRouter(prefix="/api/analysis-links", tags=["New-analysis links"])


class LinkRequest(BaseModel):
    link: str = Field(max_length=deep_links.MAX_LINK_CHARS)


class NameCheck(BaseModel):
    title: str = Field(max_length=1000)


def _decoded(db: Session, link: str) -> tuple[analysis_links.LinkedAnalysis, plugins.Plugin]:
    """A link is used only when the plugin for its source is installed; until then nothing is looked up."""
    try:
        request = analysis_links.decode_link(link)
    except deep_links.DeepLinkError as error:
        raise HTTPException(400, str(error)) from None
    plugin = plugins.find_plugin(db, request.source)
    if plugin is None:
        raise HTTPException(409, f"This link needs the plugin “{request.source}”, which is not installed.")
    return request, plugin


def _answer(request: analysis_links.LinkedAnalysis, plugin: plugins.Plugin, results) -> dict:
    return {
        "plugin": plugin.name,
        "name": request.name,
        "cells": [result.as_dict(index) for index, result in enumerate(results)],
    }


@router.post("/read")
def read_link(req: LinkRequest, db: Session = Depends(get_db)):
    """The request and which of its cells the library has. Never touches the disk."""
    request, plugin = _decoded(db, req.link)
    return _answer(request, plugin, analysis_links.match_library(db, request.cells))


@router.post("/locate")
def locate_link_files(req: LinkRequest, db: Session = Depends(get_db)):
    """The same list after looking for the other files. Bounded in time; imports and downloads nothing."""
    request, plugin = _decoded(db, req.link)
    results = analysis_links.match_library(db, request.cells)
    analysis_links.locate_files(db, results, load_config(db), plugin.folders)
    analysis_links.name_new_cells(db, results)
    return _answer(request, plugin, results)


@router.post("/name-check")
def check_name(req: NameCheck, db: Session = Depends(get_db)):
    from .analyses import analysis_name_exists

    return {"available": not analysis_name_exists(db, req.title.strip(), None)}
