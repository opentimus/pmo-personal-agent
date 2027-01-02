# Copyright 2027 Wuhan Haici Technology Co., Ltd. (武汉海辞科技有限公司)
# SPDX-License-Identifier: Apache-2.0
"""Shared test helpers.

A public checkout has no private overlay, so the pipeline modules resolve to the offline
stand-ins in `runtime/fallback` and anything that exercises the gateway cannot run. Those
tests are skipped rather than failed, which keeps CI meaningful for both builds.
"""
from __future__ import annotations

import functools
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "skills" / "timus-app-data" / "scripts"
FALLBACK = ROOT / "runtime" / "fallback"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import overlay  # noqa: E402,F401  -- puts the overlay directories on sys.path
from ext import search_path  # noqa: E402
from pack_lib import DEMO_PACK, default_pack_path  # noqa: E402


def is_fallback(name: str) -> bool:
    """True when `name` resolves to the offline stand-in instead of a shipped module."""
    for folder in search_path():
        if (folder / (name + ".py")).is_file():
            return folder == FALLBACK
    return False


def has_real_pack() -> bool:
    """False in a public checkout, which only ships the anonymised demo pack."""
    try:
        return default_pack_path() != DEMO_PACK
    except Exception:
        return False


def requires(name: str):
    """Skip the test when `name` is the offline stand-in."""
    def wrap(func):
        @functools.wraps(func)
        def run(self, *args, **kwargs):
            if is_fallback(name):
                self.skipTest(f"{name} is the offline stand-in; add the private overlay to run this")
            return func(self, *args, **kwargs)
        return run
    return wrap


def has_capability(name: str) -> bool:
    """Every build ships every view (metadata editor, database browser); kept for older tests."""
    return name in ("settings", "members", "metadata", "database")


def requires_capability(name: str):
    """Skip the test when the build has no such view."""
    def wrap(func):
        @functools.wraps(func)
        def run(self, *args, **kwargs):
            if not has_capability(name):
                self.skipTest(f"{name} is not part of this build")
            return func(self, *args, **kwargs)
        return run
    return wrap


def requires_real_pack(target):
    """Skip a test method or a whole TestCase when the checkout only has the demo pack."""
    if isinstance(target, type):
        inherited = getattr(target, "setUp", None)

        def setUp(self, *args, **kwargs):
            if not has_real_pack():
                self.skipTest("this checkout only has the demo pack; install the real one in data/")
            if inherited:
                inherited(self, *args, **kwargs)

        target.setUp = setUp
        return target

    @functools.wraps(target)
    def run(self, *args, **kwargs):
        if not has_real_pack():
            self.skipTest("this checkout only has the demo pack; install the real one in data/")
        return target(self, *args, **kwargs)
    return run
