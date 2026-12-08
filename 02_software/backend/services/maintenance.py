"""Backup, export and controlled retention for the application database.

The event log is append-only (SQLite triggers reject UPDATE/DELETE), so
retention is an explicit, audited administrator action that is NOT exposed
through the API: events are exported to JSONL and verified first, then
removed in one transaction, and the prune itself is logged.
"""

from __future__ import annotations

import json
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from database.app_database import get_app_connection, get_db_path, init_app_database
from services import event_log
from services import event_types as ET

_NO_DELETE_TRIGGER = """
CREATE TRIGGER IF NOT EXISTS trg_events_no_delete
BEFORE DELETE ON system_events
BEGIN SELECT RAISE(ABORT, 'system_events is append-only'); END;
"""


def _stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def backup_app_database(target_dir: Path) -> Path:
    """Consistent online backup (SQLite backup API); safe while the app is running."""
    init_app_database()
    target_dir = Path(target_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    destination = target_dir / f"aerosoil_app_{_stamp()}.db"

    source = sqlite3.connect(str(get_db_path()), timeout=30)
    try:
        copy = sqlite3.connect(str(destination))
        try:
            source.backup(copy)
        finally:
            copy.close()
    finally:
        source.close()
    return destination


def export_events(directory: Path, *, before_ts: float | None = None, since_seq: int = 0) -> dict[str, Any]:
    """Write events (oldest first) to a JSONL file. Returns file, count and last seq."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"system_events_{_stamp()}_{int(time.time() * 1000) % 100000}.jsonl"

    conditions, params = ["seq > ?"], [since_seq]
    if before_ts is not None:
        conditions.append("occurred_ts < ?")
        params.append(before_ts)

    count, last = 0, since_seq
    conn = get_app_connection()
    try:
        cursor = conn.execute(
            f"SELECT * FROM system_events WHERE {' AND '.join(conditions)} ORDER BY seq", params
        )
        with path.open("w", encoding="utf-8") as handle:
            for row in cursor:
                handle.write(json.dumps(dict(row), ensure_ascii=False, default=str) + "\n")
                count += 1
                last = row["seq"]
            handle.flush()
    finally:
        conn.close()

    return {"file": str(path), "count": count, "last_seq": last}


def prune_events(
    older_than_days: float,
    export_dir: Path,
    *,
    dry_run: bool = False,
    now: float | None = None,
) -> dict[str, Any]:
    """Export then delete events older than ``older_than_days``.

    Nothing is deleted unless the export wrote exactly as many lines as there
    are rows to delete.
    """
    if older_than_days <= 0:
        raise ValueError("older_than_days must be positive.")

    cutoff = (now if now is not None else time.time()) - older_than_days * 86_400

    conn = get_app_connection()
    try:
        expected = conn.execute(
            "SELECT COUNT(*) FROM system_events WHERE occurred_ts < ?", (cutoff,)
        ).fetchone()[0]
    finally:
        conn.close()

    if dry_run or expected == 0:
        return {"deleted": 0, "would_delete": expected, "exported": None, "dry_run": dry_run}

    exported = export_events(export_dir, before_ts=cutoff)
    written = sum(1 for _ in Path(exported["file"]).open("r", encoding="utf-8"))
    if exported["count"] != expected or written != expected:
        raise RuntimeError("Export does not match the rows to delete; nothing was deleted.")

    conn = get_app_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        try:
            conn.execute("DROP TRIGGER IF EXISTS trg_events_no_delete")
            deleted = conn.execute("DELETE FROM system_events WHERE occurred_ts < ?", (cutoff,)).rowcount
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.executescript(_NO_DELETE_TRIGGER)  # always restore append-only protection
    finally:
        conn.close()

    event_log.record_event(
        ET.AUDIT_PRUNED, severity="warning", source_component="maintenance",
        details={"deleted": deleted, "older_than_days": older_than_days, "export_file": exported["file"]},
    )
    return {"deleted": deleted, "exported": exported["file"], "dry_run": False}
