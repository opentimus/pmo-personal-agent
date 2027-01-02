# Copyright 2027 Wuhan Haici Technology Co., Ltd. (武汉海辞科技有限公司)
# SPDX-License-Identifier: Apache-2.0
"""Resolve where the pipeline modules are imported from.

Priority, highest first:

  $CARLY_EXT                      an explicit overlay directory
  private/ext                     an overlay kept in this checkout, if one exists
  ~/.carly/ext                    the conventional overlay location
  skills/timus-app-data/scripts   the pipeline shipped in this checkout
  runtime/fallback                offline stand-ins, reached only when a module is absent

Every build ships the whole pipeline: sync, the metadata schema editor and the database
browser are part of this tree, so a plain checkout and an overlay install behave the same.
An overlay directory still shadows the shipped modules (site fixes, experiments) without
this tree being touched; when a module is absent everywhere, the fallback keeps the
checkout runnable with the cloud features switched off.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOCAL = ROOT / "skills" / "timus-app-data" / "scripts"
FALLBACK = Path(__file__).resolve().parent / "fallback"
CHECKOUT = ROOT / "private" / "ext"
CONVENTIONAL = "~/.carly/ext"
ENV = "CARLY_EXT"


def overlays() -> list[Path]:
    """Directories that may replace a module, in priority order."""
    found: list[Path] = []
    for item in (os.environ.get(ENV, "").strip(), str(CHECKOUT), CONVENTIONAL):
        if not item:
            continue
        path = Path(item).expanduser()
        if path.is_dir() and path not in found:
            found.append(path)
    return found


def search_path() -> list[Path]:
    """Every module directory, highest priority first."""
    paths = overlays()
    for path in (LOCAL, FALLBACK):
        if path.is_dir() and path not in paths:
            paths.append(path)
    return paths


def activate() -> list[Path]:
    """Put the module directories on sys.path and return them in priority order."""
    paths = search_path()
    for path in reversed(paths):
        entry = str(path)
        if entry in sys.path:
            sys.path.remove(entry)
        sys.path.insert(0, entry)
    return paths
