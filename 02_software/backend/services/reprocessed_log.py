"""Read-only, validated view of ``storage/reprocessed/`` (repair/recovery audit).

This is NOT the complete system log and NOT a list of what is in the main
dataset. A normal valid reading never appears here. Use the unified event
log (``/api/logs``) and data lineage (``/api/logs/lineage``) for that.

The API never accepts a filesystem path: the directory is fixed by
configuration and only ``reprocessed_YYYY-MM-DD.jsonl`` files are read.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from config import reprocessed_dir

_FILE_PATTERN = re.compile(r"^reprocessed_(\d{4}-\d{2}-\d{2})\.jsonl$")
_DAY_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}$")
MAX_PAYLOAD_PREVIEW = 2000

NOTE = (
    "The reprocessed log records repair and recovery outcomes only. It is not the "
    "complete dataset and not the complete history of incoming readings. A reading is "
    "in the main dataset only when its lineage state is SAVED_TO_DATASET or "
    "REPAIR_SAVED_TO_DATASET (see /api/logs/lineage)."
)


def _files(day: str | None) -> list[Path]:
    directory = reprocessed_dir()
    if not directory.is_dir():
        return []
    found = sorted(
        (p for p in directory.iterdir() if _FILE_PATTERN.match(p.name)),
        key=lambda p: p.name,
        reverse=True,
    )
    if day is not None:
        found = [p for p in found if p.name == f"reprocessed_{day}.jsonl"]
    return found


def _normalise(record: dict[str, Any], file_name: str) -> dict[str, Any]:
    payload = record.get("raw_payload")
    preview = None
    if payload is not None:
        text = payload if isinstance(payload, str) else json.dumps(payload, default=str)
        preview = text[:MAX_PAYLOAD_PREVIEW]

    return {
        "processed_at": record.get("processed_at"),
        "status": record.get("status"),
        "origin": "invalid_processor" if "source_id" in record else "failed_recovery",
        "reason": record.get("reason"),
        "device_id": record.get("device_id"),
        "timestamp": record.get("timestamp"),
        "source_id": record.get("source_id"),
        "source_file": record.get("source_file"),
        "source_line": record.get("source_line"),
        "attempts": record.get("attempts"),
        "raw_payload_preview": preview,
        "audit_file": file_name,
    }


def read_reprocessed(
    *,
    status: str | None = None,
    origin: str | None = None,
    day: str | None = None,
    offset: int = 0,
    limit: int = 100,
) -> dict[str, Any]:
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 500:
        raise ValueError("limit must be an integer between 1 and 500.")
    if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
        raise ValueError("offset must be a non-negative integer.")
    if day is not None and not _DAY_PATTERN.match(day):
        raise ValueError("day must be formatted YYYY-MM-DD.")
    if origin not in (None, "invalid_processor", "failed_recovery"):
        raise ValueError("origin must be invalid_processor or failed_recovery.")

    wanted = offset + limit + 1
    collected: list[dict[str, Any]] = []
    unreadable = 0

    for path in _files(day):
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except OSError:
            unreadable += 1
            continue

        for line in reversed(lines):  # newest first within a day
            if not line.strip():
                continue
            try:
                record = json.loads(line)
            except ValueError:
                unreadable += 1
                continue
            if not isinstance(record, dict):
                unreadable += 1
                continue

            entry = _normalise(record, path.name)
            if status and entry["status"] != status:
                continue
            if origin and entry["origin"] != origin:
                continue
            collected.append(entry)
            if len(collected) >= wanted:
                break
        if len(collected) >= wanted:
            break

    page = collected[offset: offset + limit]
    has_more = len(collected) > offset + limit

    return {
        "items": page,
        "count": len(page),
        "offset": offset,
        "next_offset": offset + limit if has_more else None,
        "unreadable_lines": unreadable,
        "note": NOTE,
    }
