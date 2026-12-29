#!/usr/bin/python3
#INFO:#@SYS@=2026-12= "sysdoctor state: scan and notify, waybar output, ignore/unignore findings"
# pyright: reportMissingImports=false, reportAttributeAccessIssue=false
"""Used by the systemd timer and Waybar; `ignore`/`unignore` are also handy by hand."""

import argparse
import json
import os
import subprocess
import sys
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "lib"))
import sysdoctor_core as core

SCAN_CRASHED = 3


def cmd_scan(notify: bool) -> int:
    try:
        results, new = core.scan()
        for f in core.active_findings(results, core.load_ignored()):
            print(f"{'NEW ' if f in new else ''}{f['summary']}")
        if notify:
            core.notify(new)
    except Exception:  # noqa: BLE001 - reported through the exit code
        traceback.print_exc()
        return SCAN_CRASHED
    if any(r["status"] == "error" for r in results):
        return 2
    return int(bool(core.active_findings(results, core.load_ignored())))


def cmd_chat(check: str, fid: str, outcome: str | None) -> int:
    try:
        opened = core.chat(check, fid, outcome)
    except (LookupError, OSError, RuntimeError) as e:
        print(e, file=sys.stderr)
        return 2
    if not opened:
        print("A discussion about this problem is already open", file=sys.stderr)
        return 1
    return 0


def cmd_notify(head: str, body: str, fid: str) -> None:
    base = ["notify-send", "-a", "sysdoctor", "-u", "critical", "-A", "default=Open"]
    clicked = subprocess.run([*base, head, body], check=False, capture_output=True, text=True).stdout.strip()
    if clicked == "default":
        os.execv(core.GUI, [str(core.GUI), "--finding", fid])


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("scan", help="run every check and store the results")
    p.add_argument("--notify", action="store_true", help="notify about new problems")
    sub.add_parser("waybar", help="print the Waybar module JSON")
    p = sub.add_parser("ignore", help="stop alerting about a finding")
    p.add_argument("id")
    p.add_argument("--days", type=float, help="only for this many days")
    p = sub.add_parser("unignore", help="alert about a finding again")
    p.add_argument("id")
    p = sub.add_parser("chat", help="discuss a finding with Claude Code, then check again")
    p.add_argument("check")
    p.add_argument("id")
    p.add_argument("--outcome", help="output of a fix that did not work")
    p = sub.add_parser("_notify")
    for name in ("head", "body", "id"):
        p.add_argument(name)
    a = parser.parse_args()

    match a.cmd:
        case "scan":
            return cmd_scan(a.notify)
        case "waybar":
            print(json.dumps(core.waybar(), ensure_ascii=False))
        case "ignore":
            core.ignore(a.id, None if a.days is None else time.time() + a.days * 86400)
        case "unignore":
            core.unignore(a.id)
        case "chat":
            return cmd_chat(a.check, a.id, a.outcome)
        case "_notify":
            cmd_notify(a.head, a.body, a.id)
    return 0


if __name__ == "__main__":
    sys.exit(main())
