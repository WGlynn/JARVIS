#!/usr/bin/env python3
"""compact-constraints.py - SessionStart hook that acts only when the source is "compact".

Class: how-to-work rules lost when the window compacts. The compaction summary is written by the model;
the research behind this hook (Desktop/Research/agentic-architecture-2026-12-20.md, items 1.3 to 1.5)
cites measurements that the first summary drops about a third of a task's anti-cheating rules, drops
instructions about how to work far more than specs, and that faithful compaction truncates rather than
rephrases. So after a compaction this injects three verbatim sources, kept short:
  1. ~/.claude/circuit/constraints.md, capped at 30 lines (the cap is enforced here, and said out loud)
  2. Will's last typed prompts in this session, read from the transcript, truncated, never rephrased
  3. the newest decision record's title and purpose line
PostCompact output never reaches the model (measured 2026-11-16), so this rides SessionStart.
A missing input is reported inside the block; nothing here blocks the boot.
"""
import glob
import json
import os
import sys
import time

HOME = os.path.expanduser("~")
CONSTRAINTS = os.path.join(HOME, ".claude", "circuit", "constraints.md")
DECISIONS = os.path.join(HOME, ".claude", "circuit", "decisions")
CAP_LINES = 30
TURNS = 8
TURN_CHARS = 300
MAX_CHARS = 7000  # one hook's output over about 10,000 characters becomes an unread preview

try:
    sys.path.insert(0, os.path.join(HOME, ".claude", "hooks"))
    from _inbox import is_machine_prompt, read_payload
    SPEAKER = ""
except Exception as e:  # keep working without the shared check, and say so
    SPEAKER = f"(shared speaker check unavailable: {e}; prompts starting with < or type: skipped)\n"

    def is_machine_prompt(p, payload=None):
        return p.lstrip().startswith(("<", "type:", "Stop hook feedback"))

    def read_payload():
        raw = sys.stdin.buffer.read().decode("utf-8", "replace")
        return json.loads(raw) if raw.strip() else {}


def constraints():
    if not os.path.exists(CONSTRAINTS):
        return f"!! {CONSTRAINTS} is missing: no standing constraints were re-injected.\n"
    lines = open(CONSTRAINTS, encoding="utf-8").read().rstrip("\n").split("\n")
    out = "\n".join(lines[:CAP_LINES]) + "\n"
    if len(lines) > CAP_LINES:
        out += f"!! constraints.md has {len(lines)} lines, over the {CAP_LINES}-line cap; only the first {CAP_LINES} shown. Trim it.\n"
    return out


def will_turns(transcript):
    if not transcript or not os.path.exists(transcript):
        return f"!! transcript not found ({transcript or 'no path in payload'}): Will's prompts not re-injected.\n"
    with open(transcript, "rb") as f:
        f.seek(0, 2)
        f.seek(max(0, f.tell() - 4_000_000))
        chunk = f.read().decode("utf-8", "replace")
    found = []
    for line in reversed(chunk.splitlines()):
        if '"user"' not in line:
            continue
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if d.get("type") != "user" or d.get("isMeta") or d.get("toolUseResult") is not None:
            continue
        c = (d.get("message") or {}).get("content")
        text = c if isinstance(c, str) else "".join(
            b.get("text", "") for b in (c or []) if isinstance(b, dict) and b.get("type") == "text")
        text = text.strip()
        if not text or is_machine_prompt(text):
            continue
        found.append(text if len(text) <= TURN_CHARS else text[:TURN_CHARS] + " [...]")
        if len(found) >= TURNS:
            break
    if not found:
        return "(no typed prompts from Will found in the last 4 MB of the transcript)\n"
    found.reverse()
    return "".join(f"  {i}. {t}\n" for i, t in enumerate(found, 1))


def decision():
    files = sorted(glob.glob(os.path.join(DECISIONS, "*.md")), key=os.path.getmtime, reverse=True)
    if not files:
        return "(no decision records)\n"
    f = files[0]
    text = open(f, encoding="utf-8", errors="replace").read().splitlines()
    title = next((l.lstrip("# ").strip() for l in text if l.strip()), os.path.basename(f))
    purpose = next((l.strip()[2:] for l in text if l.strip().startswith("- purpose:")), "")
    age_h = (time.time() - os.path.getmtime(f)) / 3600
    note = f" (written {age_h:.1f} h ago; may not be the current decision)" if age_h > 3 else ""
    return f"  {os.path.basename(f)}{note}\n  {title}\n" + (f"  {purpose}\n" if purpose else "")


def main():
    try:
        payload = read_payload()
        if payload.get("source") != "compact":
            return
        body = ("[COMPACT CONSTRAINTS] The window was just compacted. The summary above is model-written and "
                "may have dropped these; they are verbatim from their sources.\n\n"
                + constraints()
                + "\nWill's last typed prompts this session (verbatim, oldest first; the last is the newest):\n"
                + SPEAKER + will_turns(payload.get("transcript_path", ""))
                + "\nNewest decision record (~/.claude/circuit/decisions/):\n" + decision())
        if len(body) > MAX_CHARS:
            body = body[:MAX_CHARS] + "\n!! cut at the output cap; read ~/.claude/circuit/constraints.md\n"
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": body}}))
    except Exception as e:
        print(f"[COMPACT CONSTRAINTS] failed: {type(e).__name__}: {e}. Read ~/.claude/circuit/constraints.md.")


if __name__ == "__main__":
    main()
