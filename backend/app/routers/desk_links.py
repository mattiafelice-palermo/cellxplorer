"""Electrolyte Desk links: what one asks for, and where its files are (Spec 139)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..db import get_db
from ..services import desk_links
from ..services.import_search_index import load_config

router = APIRouter(prefix="/api/desk-links", tags=["Electrolyte Desk links"])


class LinkRequest(BaseModel):
    link: str = Field(max_length=desk_links.MAX_LINK_CHARS)


class DeskFolder(BaseModel):
    folder: str | None = None


class NameCheck(BaseModel):
    title: str = Field(max_length=1000)


def _decoded(link: str) -> desk_links.DeskRequest:
    try:
        return desk_links.decode_link(link)
    except desk_links.DeskLinkError as error:
        raise HTTPException(400, str(error)) from None


def _answer(db: Session, request: desk_links.DeskRequest, results, silent=()) -> dict:
    return {
        "name": request.name,
        "cells": [result.as_dict(index) for index, result in enumerate(results)],
        "folder": desk_links.desk_folder(db),
        "silent_folders": [folder.path for folder in silent],
    }


@router.post("/read")
def read_link(req: LinkRequest, db: Session = Depends(get_db)):
    """The request and which of its cells the library has. Never touches the disk."""
    request = _decoded(req.link)
    return _answer(db, request, desk_links.match_library(db, request.cells))


@router.post("/locate")
def locate_link_files(req: LinkRequest, db: Session = Depends(get_db)):
    """The same list after looking for the other files. Bounded in time; imports and downloads nothing."""
    request = _decoded(req.link)
    results = desk_links.match_library(db, request.cells)
    silent = desk_links.locate_files(db, results, load_config(db))
    desk_links.name_new_cells(db, results)
    return _answer(db, request, results, silent)


@router.post("/name-check")
def check_name(req: NameCheck, db: Session = Depends(get_db)):
    from .analyses import analysis_name_exists

    return {"available": not analysis_name_exists(db, req.title.strip(), None)}


@router.get("/folder", response_model=DeskFolder)
def get_folder(db: Session = Depends(get_db)):
    return DeskFolder(folder=desk_links.desk_folder(db))


@router.put("/folder", response_model=DeskFolder)
def put_folder(req: DeskFolder, db: Session = Depends(get_db)):
    try:
        return DeskFolder(folder=desk_links.set_desk_folder(db, req.folder))
    except desk_links.DeskLinkError as error:
        raise HTTPException(400, str(error)) from None
