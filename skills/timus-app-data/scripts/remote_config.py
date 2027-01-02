#!/usr/bin/env python3
# Copyright 2027 Wuhan Haici Technology Co., Ltd. (武汉海辞科技有限公司)
# SPDX-License-Identifier: Apache-2.0
"""Remote gateway settings: the saved connection first, a connector install as fallback.

The page writes <checkout>/data/connection.json (mode 600, never packed or exported).
When no file exists the credentials of a timus-runtime connector install are used, so an
offline checkout with the connector configured syncs without touching this file. Same
resolution shape everywhere: {base, token, source}.
"""
from __future__ import annotations

import json
import os
import re
import stat
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
ENV_FILE = Path.home() / ".workbuddy/mcp-servers/timus-runtime-connector/.env.local"
MCP_FILE = Path.home() / ".workbuddy/mcp.json"
CONNECTOR_NAME = "timus-runtime-connector"
PLACEHOLDER = re.compile(r"\$\{[^}]+\}")
BEARER = re.compile(r"^bearer\s+", re.IGNORECASE)


def settings_path() -> Path:
    """Where the saved connection lives; TIMUS_CONNECTION_FILE moves it (tests, portable installs)."""
    override = os.environ.get("TIMUS_CONNECTION_FILE", "").strip()
    if override:
        return Path(override).expanduser()
    return ROOT / "data" / "connection.json"


def validate_base(value: str) -> str:
    """Accept only a https origin: the token would leak over plain http or a path-bearing URL."""
    text = str(value or "").strip()
    if not text:
        raise ValueError("base URL is required")
    if PLACEHOLDER.search(text):
        raise ValueError("base URL still contains an unsubstituted ${...} placeholder")
    match = re.match(r"^(https)://([^/?#\s]+)$", text, re.IGNORECASE)
    if not match:
        raise ValueError("base URL must be a https origin without a path, e.g. https://example.com")
    return text.rstrip("/")


def _clean_token(value: str) -> str:
    return BEARER.sub("", str(value or "").strip())


def load() -> dict[str, str]:
    """Saved settings as {base_url, token}; {} when the file is missing or unreadable."""
    try:
        data = json.loads(settings_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {"base_url": str(data.get("base_url") or "").strip(),
            "token": str(data.get("token") or "").strip()}


def save(base: str, token: str) -> dict[str, str]:
    """Persist the connection; a blank token keeps the saved one. Returns the saved values."""
    target = settings_path()
    current = load()
    clean = validate_base(base)
    kept = _clean_token(token) or current.get("token", "")
    if not kept:
        raise ValueError("access token is required")
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    tmp.write_text(json.dumps({"base_url": clean, "token": kept}, ensure_ascii=False, indent=2) + "\n",
                   encoding="utf-8")
    tmp.chmod(stat.S_IRUSR | stat.S_IWUSR)
    tmp.replace(target)
    return {"base_url": clean, "token": kept}


def _connector_env() -> dict[str, str]:
    """Credentials a timus-runtime connector already holds: process env, then its .env.local, then mcp.json."""
    values = {key: os.environ.get(key, "").strip() for key in ("API_BASE_URL", "CLIENT_TOKEN")}
    if not all(values.values()):
        try:
            for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
                match = re.match(r"^\s*([\w]+)\s*=\s*['\"]?([^'\"\r\n]*)['\"]?\s*$", line)
                if match and match.group(1) in values and not values[match.group(1)]:
                    values[match.group(1)] = match.group(2).strip()
        except OSError:
            pass
    if not all(values.values()):
        try:
            doc = json.loads(MCP_FILE.read_text(encoding="utf-8"))
            servers = doc.get("mcpServers") if isinstance(doc, dict) else None
            for server in (servers or {}).values():
                if CONNECTOR_NAME not in json.dumps(server.get("args") or server.get("command") or "") \
                        and CONNECTOR_NAME not in str(server.get("command") or ""):
                    continue
                env = server.get("env") if isinstance(server.get("env"), dict) else {}
                for key in ("API_BASE_URL", "CLIENT_TOKEN"):
                    if not values[key] and str(env.get(key, "")).strip():
                        values[key] = str(env[key]).strip()
        except (OSError, ValueError):
            pass
    return values


def resolve() -> dict[str, str]:
    """Effective credentials: saved settings win, a connector install is the fallback."""
    saved = load()
    if saved.get("base_url") and saved.get("token") and not PLACEHOLDER.search(saved["base_url"]):
        return {"base": saved["base_url"], "token": saved["token"], "source": "settings"}
    env = _connector_env()
    base, token = env.get("API_BASE_URL", ""), _clean_token(env.get("CLIENT_TOKEN", ""))
    if base and token and not PLACEHOLDER.search(base):
        try:
            base = validate_base(base)
        except ValueError:
            return {"base": "", "token": "", "source": ""}
        return {"base": base, "token": token, "source": "connector"}
    return {"base": "", "token": "", "source": ""}


def available() -> bool:
    """True when sync can actually reach the gateway."""
    resolved = resolve()
    return bool(resolved["base"] and resolved["token"])


def mask(token: str) -> str:
    text = str(token or "")
    if not text:
        return ""
    if len(text) <= 8:
        return "****"
    return text[:3] + "****" + text[-4:]


def reveal() -> str:
    """Raw token on demand for the config page eye toggle; never embedded in page HTML."""
    return str(resolve()["token"] or "")


def state() -> dict[str, Any]:
    """Everything the config page may see; the token is always masked."""
    resolved = resolve()
    return {
        "base_url": resolved["base"],
        "token": mask(resolved["token"]),
        "configured": bool(resolved["base"] and resolved["token"]),
        "source": resolved["source"],
        "file": str(settings_path()),
    }
