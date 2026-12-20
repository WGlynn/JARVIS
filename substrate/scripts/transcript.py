#!/usr/bin/env python3
"""transcript.py - verbatim slices of a Claude Code session transcript (research item 1.7, 2026-12-20).

Recall from the record, not from a summary: compaction and handoffs paraphrase, the jsonl does not.

  transcript.py turns [N]              Will's last N typed prompts (default 10), oldest first; machine
                                       prompts (crons, hook feedback, notifications) skipped by the shared check
  transcript.py around PHRASE [N]      every user, assistant or tool entry containing PHRASE, N chars of it
                                       (default 400), with its index and type
  transcript.py sizes                  characters hooks delivered per event, hook stdout recorded per script,
                                       and script output, largest first

  --session PREFIX   a transcript by id prefix instead of the newest one in this project
"""
import collections
import glob
import json
import os
import re
import sys

HOME = os.path.expanduser("~")
PROJECT = os.path.join(HOME, ".claude", "projects", re.sub(r"[:\\/]", "-", HOME))
sys.path.insert(0, os.path.join(HOME, ".claude", "hooks"))
try:
    from _inbox import is_machine_prompt
except Exception:  # the prefix fallback, stated so nobody trusts it as the shared check
    sys.stderr.write("transcript.py: shared speaker check unavailable; using prefixes\n")

    def is_machine_prompt(p, payload=None):
        return p.lstrip().startswith(("<", "type:", "Stop hook feedback"))


def pick(argv):
    if "--session" in argv:
        pre = argv[argv.index("--session") + 1]
        hits = glob.glob(os.path.join(PROJECT, pre + "*.jsonl"))
        if not hits:
            sys.exit(f"no transcript starts with {pre}; have: "
                     + ", ".join(os.path.basename(f)[:8] for f in glob.glob(os.path.join(PROJECT, "*.jsonl"))))
        return hits[0]
    return max(glob.glob(os.path.join(PROJECT, "*.jsonl")), key=os.path.getmtime)


def rows(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        for i, line in enumerate(f):
            try:
                yield i, json.loads(line)
            except ValueError:
                continue


def text_of(content):
    if isinstance(content, str):
        return content
    out = []
    for b in content or []:
        if not isinstance(b, dict):
            continue
        if b.get("type") == "text":
            out.append(b.get("text", ""))
        elif b.get("type") == "tool_result":
            rc = b.get("content")
            out.append(rc if isinstance(rc, str) else "".join(x.get("text", "") for x in rc or [] if isinstance(x, dict)))
        elif b.get("type") == "tool_use":
            out.append(json.dumps(b.get("input"), ensure_ascii=False))
    return "\n".join(out)


def turns(path, n):
    found = []
    for i, d in rows(path):
        if d.get("type") != "user" or d.get("isMeta") or d.get("toolUseResult") is not None:
            continue
        c = (d.get("message") or {}).get("content")
        t = (c if isinstance(c, str) else "".join(b.get("text", "") for b in c or []
                                                  if isinstance(b, dict) and b.get("type") == "text")).strip()
        if t and not is_machine_prompt(t):
            found.append((i, d.get("timestamp", "")[:16], t))
    for i, ts, t in found[-n:]:
        print(f"[{i}] {ts}  {t}")


def around(path, phrase, n):
    low = phrase.lower()
    for i, d in rows(path):
        a = d.get("attachment") or {}
        body = text_of((d.get("message") or {}).get("content")) if d.get("message") else \
            str(a.get("content") or "") + str(a.get("stdout") or "")
        k = body.lower().find(low)
        if k < 0:
            continue
        lo = max(0, k - n // 2)
        print(f"--- [{i}] {d.get('type')} {a.get('hookName') or a.get('type') or ''}\n{body[lo:lo + n]}")


def sizes(path):
    # Execution is not delivery (FM-007): hook_additional_context is what reached the model; hook_success
    # stdout is only recorded, and for tool and Stop events plain stdout never reaches the model.
    delivered, recorded, scripts, uses = collections.Counter(), collections.Counter(), collections.Counter(), {}
    tags, edits = collections.Counter(), 0
    for i, d in rows(path):
        a = d.get("attachment") or {}
        if a.get("type") == "hook_additional_context":
            c = a.get("content")
            body = "\n".join(c) if isinstance(c, list) else str(c or "")
            delivered[a.get("hookEvent") or "?"] += len(body)
            if a.get("hookEvent") in ("PreToolUse", "PostToolUse"):
                # gate warnings open with a bracketed tag; counting them is how often each gate spoke, live
                for t in re.findall(r"^\[([A-Z][A-Z0-9 \-]+?)(?:\]| -| —|:)", body, re.M):
                    tags[a["hookEvent"] + " " + t.strip()] += 1
        elif a.get("type") == "hook_success":
            m = re.search(r"([\w.-]+\.py)", a.get("command", "") or "")
            recorded[(a.get("hookEvent") or "?") + " " + (m.group(1) if m else "(command not recorded)")] += \
                len(str(a.get("stdout") or ""))
        for b in (d.get("message") or {}).get("content") or [] if isinstance((d.get("message") or {}).get("content"), list) else []:
            if not isinstance(b, dict):
                continue
            if b.get("type") == "tool_use" and b.get("name") in ("Write", "Edit", "MultiEdit", "NotebookEdit"):
                edits += 1
            if b.get("type") == "tool_use" and b.get("name") == "Bash":
                m = re.search(r"([\w.-]+\.py)", (b.get("input") or {}).get("command", ""))
                if m:
                    uses[b.get("id")] = m.group(1)
            elif b.get("type") == "tool_result" and b.get("tool_use_id") in uses:
                scripts[uses[b["tool_use_id"]]] += len(text_of([b]))
    for title, ctr in (("delivered to the model by hooks, per event", delivered),
                       ("hook stdout recorded, per event and script (SessionStart and UserPromptSubmit stdout reach "
                        "the model; tool and Stop stdout do not)", recorded),
                       ("output of scripts run through Bash", scripts),
                       (f"gate warnings delivered, per tag ({edits} file edits in this transcript)", tags)):
        print(f"{title}: {sum(ctr.values())} {'warnings' if ctr is tags else 'chars'}")
        for k, v in ctr.most_common(12):
            print(f"  {v:>8}  {k}")


def main():
    a = [x for x in sys.argv[1:]]
    if "--session" in a:
        j = a.index("--session")
        path, a = pick(sys.argv[1:]), a[:j] + a[j + 2:]
    else:
        path = pick([])
    if not a or a[0] not in ("turns", "around", "sizes"):
        sys.exit(__doc__)
    sys.stdout.reconfigure(encoding="utf-8")
    print(f"# {os.path.basename(path)}")
    if a[0] == "turns":
        turns(path, int(a[1]) if len(a) > 1 else 10)
    elif a[0] == "around":
        around(path, a[1], int(a[2]) if len(a) > 2 else 400)
    else:
        sizes(path)


if __name__ == "__main__":
    main()
