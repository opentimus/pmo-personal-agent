#!/usr/bin/env python3
# Copyright 2027 Wuhan Haici Technology Co., Ltd. (武汉海辞科技有限公司)
# SPDX-License-Identifier: Apache-2.0
"""Platform read API over the local store.

Page builds read the local SQLite store: sync keeps it current (pull on entry, push on
write), so pages stay identical whether the row was created locally or pulled. The value
helpers shape rows shared with the platform protocol. Direct gateway paging lives in
config_page (fetch_remote_data); nothing here talks to the network.
"""
from __future__ import annotations

import urllib.request

try:  # modules this tree keeps out of git; see runtime/ext.py
    import overlay  # noqa: F401
except ImportError:
    pass

from pack_lib import value_text

# Same proxy-less opener as csp_relay: a corporate proxy must never intercept a platform call.
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def text(value) -> str:
    """Read Text / rich-text values: accepts [{text,type}] and plain strings."""
    return value_text(value, first=True)


def get_field(row: dict, name: str):
    for item in row.get("payloadFieldList", []):
        if item.get("name") == name:
            return item.get("value")
    return None


def fetch_all(app: str, table: str, query_fields: list[dict] | None = None,
              return_fields: list[str] | None = None) -> list[dict]:
    """Raw rows from the local store, with the same shape the paging implementation returns."""
    import data_backend
    config = data_backend.load_config_cached()
    return data_backend.sqlite_fetch_all(app, table, query_fields, return_fields, config=config)
