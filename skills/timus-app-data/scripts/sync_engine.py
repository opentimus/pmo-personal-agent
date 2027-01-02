#!/usr/bin/env python3
# Copyright 2027 Wuhan Haici Technology Co., Ltd. (武汉海辞科技有限公司)
# SPDX-License-Identifier: Apache-2.0
"""Bidirectional sync between the local SQLite store and the platform gateway.

Push: the local revision queue drains through the same five record endpoints the
timus-runtime connector uses (add/edit/delete/page/info). Rows whose linked targets have
no platform number yet are deferred until the target row is pushed. Pull: the current
remote rows merge into the store without touching locally queued changes. Re-initialize:
a full wipe-and-reload with a rollback backup.
"""
from __future__ import annotations

import json
import re
import shutil
import sqlite3
import threading
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

try:  # modules this tree keeps out of git; see runtime/ext.py
    import overlay  # noqa: F401
except ImportError:
    pass

import data_backend
import remote_config

BUSY = {"ok": True, "busy": True, "summary": {}}
DISABLED = {"ok": True, "enabled": False, "summary": {}}
NO_REMOTE = {"ok": True, "enabled": True, "remote": False, "summary": {}}
KEEP_BACKUPS = 3

_pull_lock = threading.Lock()
_push_lock = threading.Lock()
_pulling = threading.Event()


def settings(config: Any) -> dict[str, Any]:
    """Configured sync values (init.sync); enabled reflects the pack, not the connection."""
    return data_backend.sync_settings(config)


def enabled(config: Any) -> bool:
    """Sync runs only when the pack enables it and a gateway is configured."""
    values = settings(config)
    return bool(values["enabled"]) and remote_config.available()


def remote_ready() -> bool:
    """A gateway base URL and token resolve from settings or a connector install."""
    return remote_config.available()


def target_app(config: Any) -> tuple[str, dict[str, Any]]:
    apps = (config.get("metadata") or {}).get("apps") or {}
    if not apps:
        raise ValueError("configuration has no app")
    key = next(iter(apps))
    return key, apps[key]


def _team_of(app: dict[str, Any], key: str) -> str:
    return str(app.get("team_code") or key)


def _backend(config: Any) -> "data_backend.SqliteBackend":
    return data_backend.sqlite_backend(config)


def queue(config: Any, limit: int = 20) -> dict[str, Any]:
    """The local revision queue, newest first."""
    return _backend(config).queue_rows(limit)


def _status_value(backend: "data_backend.SqliteBackend", name: str) -> tuple[str, dict[str, Any]]:
    raw = str(backend.sync_status().get(name, {}).get("value") or "")
    try:
        parsed = json.loads(raw)
    except ValueError:
        parsed = {}
    return raw, parsed if isinstance(parsed, dict) else {}


def status(config: Any) -> dict[str, Any]:
    """Everything the revision widget and the diagnostics show; never raises."""
    rows = queue(config)
    backend = _backend(config)
    _, pull = _status_value(backend, "pull")
    _, push = _status_value(backend, "push")
    return {
        "settings": settings(config),
        "remote": remote_ready(),
        "pulling": _pulling.is_set(),
        "counts": rows.get("counts", {}),
        "revisions": rows.get("rows", []),
        "last_pull": str(pull.get("at") or ""),
        "last_push": str(push.get("at") or ""),
        "pull": pull,
    }


def pull_stamp(config: Any) -> str:
    """Last successful pull time, embedded in every page for the revision widget."""
    _, pull = _status_value(_backend(config), "pull")
    return str(pull.get("at") or "")


def _record_pull(backend: "data_backend.SqliteBackend", summary: dict[str, Any]) -> str:
    stamp = data_backend._now()
    backend.set_sync_status("pull", json.dumps({"at": stamp, **summary}, ensure_ascii=False))
    return stamp


def pull(config: Any, tables: list[str] | None = None, force: bool = False) -> dict[str, Any]:
    """Merge the current remote rows into the local store; locally queued rows are kept."""
    values = settings(config)
    if not values["enabled"] and not force:
        return DISABLED
    if not remote_ready():
        return NO_REMOTE
    if not _pull_lock.acquire(blocking=False):
        return BUSY
    _pulling.set()
    try:
        import config_page
        key, app = target_app(config)
        data, count = config_page.fetch_remote_data(_team_of(app, key), app, tables)
        backend = _backend(config)
        merged = {table: backend.pull_merge(key, table, records) for table, records in data.items()}
        stamp = _record_pull(backend, {"rows": count, "tables": len(data),
                                       "detail": merged, "tables_named": list(data)})
        return {"ok": True, "enabled": True, "at": stamp,
                "summary": {"rows": count, "tables": len(data), "detail": merged}}
    except Exception as error:
        return {"ok": False, "enabled": True, "error": str(error)[:400], "summary": {}}
    finally:
        _pulling.clear()
        _pull_lock.release()


def _translate_links(backend: "data_backend.SqliteBackend", app: dict[str, Any],
                     table_key: str, payload: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    """Local ids in link fields become platform numbers; unresolved targets defer the push."""
    prefix = re.escape(str(backend.sync.get("local_prefix") or "L-"))
    local_id = re.compile(prefix + r"\d+$")
    out = dict(payload or {})
    unresolved = False
    for relation in (app.get("relations") or {}).values():
        if not isinstance(relation, dict):
            continue
        field = str(relation.get("local") or "")
        target = str(relation.get("table") or "")
        if not field or field not in out or not target:
            continue
        value = out[field]
        if not isinstance(value, list):
            continue
        items = []
        for item in value:
            text = item.get("text") if isinstance(item, dict) else None
            if not isinstance(text, str) or not local_id.match(text):
                items.append(item)
                continue
            number = backend.platform_no(target, text)
            if number:
                items.append({**item, "text": number})
            else:
                unresolved = True
                items.append(item)
        out[field] = items
    return out, unresolved


def flush(config: Any, limit: int | None = None) -> dict[str, Any]:
    """Drain the revision queue against the gateway; failures back off and retry later."""
    values = settings(config)
    if not values["enabled"] or not remote_ready():
        return DISABLED
    if not _push_lock.acquire(blocking=False):
        return BUSY
    try:
        return _flush_locked(config, values, limit)
    finally:
        _push_lock.release()


def _flush_locked(config: Any, values: dict[str, Any], limit: int | None) -> dict[str, Any]:
    import config_page
    backend = _backend(config)
    key, app = target_app(config)
    team = _team_of(app, key)
    try:
        base, token = config_page._connector_settings()
    except config_page.RemoteError as error:
        return {"ok": False, "enabled": True, "error": str(error), "summary": {}}
    revisions = backend.pending_revisions(limit if limit is not None else values["batch"])
    summary = {"created": 0, "updated": 0, "deleted": 0, "deferred": 0, "failed": 0}
    for revision in revisions:
        revision_id = revision["revision_id"]
        table_key = revision["table_key"]
        op = revision["op"]
        payload = revision["payload"]
        try:
            if op == "delete":
                remote_id = revision["remote_id"]
                if remote_id:
                    config_page._remote_delete_record(base, token, team, app, table_key, remote_id)
                backend.finish_revision(revision_id)
                summary["deleted"] += 1
                continue
            translated, unresolved = _translate_links(backend, app, table_key, payload)
            if unresolved:
                # The linked row has no platform number yet; the next push attempt resolves it.
                backend.fail_revision(revision_id, "waiting for the linked record to sync",
                                      revision["attempts"])
                summary["deferred"] += 1
                continue
            if op == "add":
                remote_id = config_page._remote_add_record(base, token, team, app, table_key, translated)
                backend.finish_revision(revision_id, remote_id)
                backend.mark_local_remote_id(key, table_key, revision["rid"], remote_id,
                                             data_backend.payload_hash(payload))
                summary["created"] += 1
            elif op == "edit":
                remote_id = revision["remote_id"] or _remote_id_of(backend, key, table_key, revision["rid"])
                if not remote_id:
                    raise config_page.RemoteError("local row {} has no remote record to edit".format(
                        revision["rid"]))
                config_page._remote_edit_record(base, token, team, app, table_key, remote_id,
                                                config_page._write_fields(app, table_key, translated))
                backend.finish_revision(revision_id, remote_id)
                backend.mark_local_remote_id(key, table_key, revision["rid"], remote_id,
                                             data_backend.payload_hash(payload))
                summary["updated"] += 1
            else:
                backend.finish_revision(revision_id)
                summary["deleted"] += 1
        except Exception as error:  # one bad revision never blocks the queue
            backend.fail_revision(revision_id, str(error)[:400], revision["attempts"])
            summary["failed"] += 1
    if revisions:
        stamp = data_backend._now()
        backend.set_sync_status("push", json.dumps({"at": stamp, **summary}, ensure_ascii=False))
    return {"ok": True, "enabled": True, "summary": summary}


def _remote_id_of(backend: "data_backend.SqliteBackend", key: str,
                  table_key: str, rid: str) -> str:
    for row in backend.sync_state(key, table_key)["local"]:
        if row["rid"] == rid:
            return str(row["remote_id"] or "")
    return ""


def reinitialize(config: Any, keep_backups: int = KEEP_BACKUPS) -> dict[str, Any]:
    """Drop every local business row and rebuild from the remote; metadata and settings stay."""
    values = settings(config)
    if not values["enabled"]:
        return {"ok": False, "stage": "local",
                "error": "remote sync is off; enable it on the global config page first"}
    if not remote_ready():
        return {"ok": False, "stage": "local", "error": "remote gateway is not configured"}
    if not _pull_lock.acquire(blocking=False):
        return {"ok": False, "stage": "local", "error": "another sync is running; retry in a moment"}
    _pulling.set()
    backend = _backend(config)
    try:
        return _reinitialize_locked(config, backend, keep_backups)
    finally:
        _pulling.clear()
        _pull_lock.release()


def _reinitialize_locked(config: Any, backend: "data_backend.SqliteBackend",
                         keep_backups: int) -> dict[str, Any]:
    import config_page
    key, app = target_app(config)
    path = Path(backend.path)
    before = data_backend.database_overview(config, path)["total"]
    try:
        data, count = config_page.fetch_remote_data(_team_of(app, key), app)
    except Exception as error:
        return {"ok": False, "stage": "remote", "error": str(error)[:400]}
    backup = path.with_name("{}.pre-init-{}".format(
        path.name, datetime.now().strftime("%Y%m%d-%H%M%S")))
    _checkpoint(path)
    shutil.copy2(path, backup)
    _wipe(backend, path)
    try:
        for table, records in data.items():
            backend.pull_merge(key, table, records)
    except Exception as error:
        _restore(path, backup)
        return {"ok": False, "stage": "merge", "restored": True,
                "error": "rebuild failed ({}); local data restored from the backup".format(str(error)[:200])}
    after = data_backend.database_overview(config, path)["total"]
    backend.set_sync_status("init", json.dumps(
        {"at": data_backend._now(), "rows": count, "tables": len(data)}, ensure_ascii=False))
    _prune_backups(path, keep_backups)
    return {"ok": True, "before": {"total": before}, "removed": before,
            "after": {"total": after}, "backup": str(backup),
            "summary": {"tables": len(data), "rows": count}}


def _wipe(backend: "data_backend.SqliteBackend", path: Path) -> None:
    """Business rows, identity, id counter and sync bookkeeping; metadata is not stored here."""
    conn = backend._connect()
    try:
        for table in data_backend.LOCAL_RESET_TABLES:
            conn.execute("DELETE FROM {}".format(table))
        conn.commit()
    finally:
        conn.close()
    data_backend.forget_identity(path)


def _checkpoint(path: Path) -> None:
    """Fold the WAL into the main file so a file copy is a complete database."""
    try:
        conn = backend_connect(path)
    except Exception:
        return
    try:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        conn.commit()
    except Exception:
        pass
    finally:
        conn.close()


def backend_connect(path: Path):
    conn = sqlite3.connect(str(path), timeout=5.0)
    conn.execute("PRAGMA busy_timeout=5000")
    return conn


def _restore(path: Path, backup: Path) -> None:
    """Put the pre-init database back; WAL side files of the failed attempt are dropped."""
    data_backend.forget_identity(path)
    for suffix in ("-wal", "-shm"):
        Path(str(path) + suffix).unlink(missing_ok=True)
    shutil.copy2(backup, path)
    data_backend.forget_identity(path)


def _prune_backups(path: Path, keep: int) -> None:
    backups = sorted(path.parent.glob(path.name + ".pre-init-*"))
    for old in backups[:-max(int(keep), 0)] if keep else backups:
        try:
            old.unlink()
        except OSError:
            pass


def drop(config: Any, revision_id: str) -> dict[str, Any]:
    """Drop one stuck revision without touching its row."""
    try:
        dropped = _backend(config).delete_revision(revision_id)
    except Exception as error:
        return {"ok": False, "error": str(error)[:200], "dropped": 0}
    return {"ok": True, "dropped": dropped}


def retry_at(seconds: int) -> str:
    """Backoff helper shared with the backend's retry schedule (kept for tests/tools)."""
    return (datetime.now() + timedelta(seconds=max(int(seconds), 0))).strftime("%Y-%m-%d %H:%M:%S")
