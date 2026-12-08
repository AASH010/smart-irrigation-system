"""Operational helpers.

    python -m tools.maintenance replay-events     # re-insert audit events saved to the fallback file
    python -m tools.maintenance reconcile         # lineage report: every message has an explicit state?
    python -m tools.maintenance audit-health      # event-log health
    python -m tools.maintenance backup --dir backups/
    python -m tools.maintenance export-events --dir exports/
    python -m tools.maintenance prune-events --older-than-days 90 --dir exports/ [--dry-run]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dotenv import load_dotenv  # noqa: E402

from database.app_database import init_app_database  # noqa: E402
from services import event_log, lineage, maintenance  # noqa: E402


def main(argv=None) -> int:
    load_dotenv()
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["replay-events", "reconcile", "audit-health", "backup",
                                            "export-events", "prune-events"])
    parser.add_argument("--dir", default="backups", help="target directory for backup/export")
    parser.add_argument("--older-than-days", type=float, default=90.0)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    init_app_database()

    if args.command == "replay-events":
        result = event_log.replay_fallback()
    elif args.command == "reconcile":
        result = lineage.reconcile()
        result["pending_items"] = result["pending_items"][:50]
    elif args.command == "backup":
        result = {"backup": str(maintenance.backup_app_database(Path(args.dir)))}
    elif args.command == "export-events":
        result = maintenance.export_events(Path(args.dir))
    elif args.command == "prune-events":
        result = maintenance.prune_events(args.older_than_days, Path(args.dir), dry_run=args.dry_run)
    else:
        result = event_log.audit_health()

    print(json.dumps(result, indent=2, default=str))
    return 0 if args.command != "reconcile" or result["fully_reconciled"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
