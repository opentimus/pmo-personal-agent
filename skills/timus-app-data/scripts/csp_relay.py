#!/usr/bin/env python3
# Copyright 2027 Wuhan Haici Technology Co., Ltd. (武汉海辞科技有限公司)
# SPDX-License-Identifier: Apache-2.0
"""Forward a page request to the platform gateway.

Only the transport lives here: the caller owns authentication headers, key translation and
error shaping. Every call goes through the proxy-less opener, so a corporate proxy can
never intercept a platform request. RelayUnavailable replaces connection failures so the
caller answers 502 with its own message.
"""
from __future__ import annotations

import urllib.error
import urllib.request

try:  # modules this tree keeps out of git; see runtime/ext.py
    import overlay  # noqa: F401
except ImportError:
    pass

import remote_config

RELAY_LIMIT = 8 * 1024 * 1024
# Same proxy-less opener as timus_api and config_page: never inherit shell proxy env vars.
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class RelayUnavailable(RuntimeError):
    """Raised instead of reaching the platform gateway."""


def upstream_post(path: str, body: bytes, headers: dict, retry: bool = True) -> tuple[int, bytes, dict]:
    """POST body to base+path; return (status, payload, response headers). Connection failures raise."""
    resolved = remote_config.resolve()
    base = str(resolved.get("base") or "")
    if not base:
        raise RelayUnavailable("remote gateway is not configured")
    target = base.rstrip("/") + (path if path.startswith("/") else "/" + path)
    request = urllib.request.Request(target, data=body, headers=headers or {}, method="POST")
    attempts = 2 if retry else 1
    last: Exception | None = None
    for _ in range(attempts):
        try:
            with OPENER.open(request, timeout=60) as response:
                return int(response.status), response.read(RELAY_LIMIT + 1), dict(response.headers.items())
        except urllib.error.HTTPError as error:
            # A gateway answer is a result, not a relay failure: hand it back with its status.
            return int(error.code), error.read(RELAY_LIMIT + 1), dict(error.headers.items())
        except (urllib.error.URLError, OSError, TimeoutError) as error:
            last = error
    raise RelayUnavailable("gateway connection failed: {}".format(last))
