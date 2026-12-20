#!/usr/bin/env python3
"""harness-eval-on-change.py - Stop hook: rerun the harness eval when a harness file changed.

Class: a safeguard checked only when someone remembers to (FM-018: the eval was run by hand). At each turn
end this compares the newest modification time across the harness folders with the last time checked;
only when it moved does it run ~/.claude/eval/harness_eval.py. A regression blocks the turn once with the
report path, so it is fixed in the turn that caused it. Checked time is recorded before the verdict, so a
case that cannot be fixed at once blocks once per change set, not every turn.
Kill switch: ~/.claude/state/harness-eval.off. Skipped when stop_hook_active is set (no Stop-gate lock, FM-012).
"""
import glob
import json
import os
import subprocess
import sys

HOME = os.path.expanduser("~")
C = os.path.join(HOME, ".claude")
STATE = os.path.join(C, "state", "harness-eval-last.json")
OFF = os.path.join(C, "state", "harness-eval.off")
EVAL = os.path.join(C, "eval", "harness_eval.py")
WATCH = ["settings.json", "hooks/*.py", "session-chain/*.py", "bin/*.py", "circuit/*.json", "circuit/*.md",
         "circuit/*.py", "eval/*.py", "eval/cases.json", "tools/token-audit/*.py", "hard/*.py", "hard/*.json",
         "persistence/bin/*.py"]


def newest():
    t, which = 0.0, ""
    for pat in WATCH:
        for f in glob.glob(os.path.join(C, pat)):
            m = os.path.getmtime(f)
            if m > t:
                t, which = m, f
    return t, which


def main():
    try:
        payload = json.loads(sys.stdin.buffer.read().decode("utf-8", "replace") or "{}")
    except ValueError:
        payload = {}
    if payload.get("stop_hook_active") or os.path.exists(OFF) or not os.path.exists(EVAL):
        return
    t, which = newest()
    last = {}
    if os.path.exists(STATE):
        try:
            last = json.load(open(STATE, encoding="utf-8"))
        except ValueError:
            last = {}
    if t <= last.get("checked_mtime", 0):
        return
    try:
        p = subprocess.run([sys.executable, "-X", "utf8", EVAL], capture_output=True, timeout=180)
        code, out = p.returncode, p.stdout.decode("utf-8", "replace")
    except subprocess.TimeoutExpired:
        code, out = -1, "the eval did not finish in 180 s"
    os.makedirs(os.path.dirname(STATE), exist_ok=True)
    with open(STATE, "w", encoding="utf-8", newline="\n") as f:
        json.dump({"checked_mtime": t, "changed": which, "exit": code}, f)
    if code == 0:
        return
    bad = [l.strip() for l in out.splitlines() if l.startswith("  FAIL") or l.startswith("  KNOWN GAP CLOSED")]
    reports = sorted(glob.glob(os.path.join(C, "eval", "reports", "*.md")))
    reason = (f"[HARNESS EVAL] A harness file changed ({os.path.relpath(which, C)}) and the eval no longer passes "
              f"(exit {code}). Fix the regression or update the case, in this turn:\n  "
              + ("\n  ".join(bad[:8]) or out[-600:])
              + (f"\nReport: {reports[-1]}" if reports else ""))
    print(json.dumps({"decision": "block", "reason": reason}))


if __name__ == "__main__":
    main()
