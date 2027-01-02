#!/usr/bin/env python3
# Copyright 2027 Wuhan Haici Technology Co., Ltd. (武汉海辞科技有限公司)
# SPDX-License-Identifier: Apache-2.0
"""Connector credentials for page export and the loopback service.

`read_connector()` returns the effective {base, token, source} (saved settings first, a
timus-runtime connector install as fallback). `write_cred()` materialises the export-side
`timus-cred.js`; the relay port lets a static page reach the gateway through the local
relay when the browser cannot call it directly.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

try:  # modules this tree keeps out of git; see runtime/ext.py
    import overlay  # noqa: F401
except ImportError:
    pass

import remote_config

# Re-exported for the service's settings stamp: a connector env change must retire open pages.
ENV_FILE = remote_config.ENV_FILE
MCP_FILE = remote_config.MCP_FILE

CRED_NAME = "timus-cred.js"
NOT_CONFIGURED = "connector credentials are not configured; set base URL and token on the global config page"


def read_connector() -> dict[str, str]:
    """Effective credentials for the gateway; {} when nothing is configured."""
    resolved = remote_config.resolve()
    if not resolved["base"] or not resolved["token"]:
        return {}
    return {"base": resolved["base"], "token": resolved["token"], "source": resolved["source"]}


def cred_source(base: str, token: str, relay_port: int) -> str:
    """The export-side credential file. The relay port stays out when there is no relay."""
    cred: dict[str, object] = {"apiBase": base, "token": token}
    if relay_port and relay_port > 0:
        cred["relay"] = "http://127.0.0.1:{}".format(int(relay_port))
    return "window.__TIMUS_CRED__ = " + json.dumps(cred, ensure_ascii=False) + ";\n"


def write_cred(out_dir: Path, relay_port: int, force: bool = False) -> dict[str, object]:
    """Write timus-cred.js next to an exported page; refuses to overwrite a changed file."""
    connector = read_connector()
    if not connector:
        raise ValueError(NOT_CONFIGURED)
    target = Path(out_dir).expanduser() / CRED_NAME
    content = cred_source(connector["base"], connector["token"], relay_port)
    if target.is_file() and not force and target.read_text(encoding="utf-8") == content:
        return {"file": str(target), "written": False, "relay": int(relay_port or 0)}
    target.write_text(content, encoding="utf-8")
    return {"file": str(target), "written": True, "relay": int(relay_port or 0)}


def main() -> int:
    parser = argparse.ArgumentParser(description="write timus-cred.js for exported pages")
    parser.add_argument("--out", default=".", help="output directory (default: current)")
    parser.add_argument("--relay-port", type=int, default=0, help="local relay port; 0 disables the relay")
    parser.add_argument("--force", action="store_true", help="overwrite an existing credential file")
    args = parser.parse_args()
    try:
        result = write_cred(Path(args.out), args.relay_port, args.force)
    except (ValueError, OSError) as error:
        print(str(error), file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
