#!/usr/bin/env python3
"""
inner-dialogue.py  (PostToolUse Write|Edit: generative self-pushback on drafts; a HARD trigger)

Will 2026-10-19: "we need a programatic way to generate reasonable questions yourself. inner dialogue." His pushback on
the Bernhard draft was one generic move ("why are we accepting the weakness instead of closing the gap?") and it turned a
resigned paragraph into a new design. This hook makes that move mechanically, without him:

  1. split the text just written into sentences (markdown, code and tables stripped);
  2. score each sentence against the trigger bank (inner-dialogue-bank.json: concede, unclear, absolute, attack, hedge);
  3. quote the top few back as pointed questions, plus one rotating stretch question, and record them as OPEN;
  4. inner-dialogue-stop.py will not let the turn end while questions are open. They close when the file is revised
     (any later write to it) or by an explicit, logged ack:  python inner-dialogue.py ack <path> <why no change>
  5. sentences already asked are remembered by hash, so the loop stops when revisions stop producing new questions
     (or after MAX_ROUNDS per file).

Fails LOUD (a silent hook is a dead hook): an exception is logged and surfaced. Canary: ~/.claude/hard/registry.json.
Grow the bank: each new Will pushback becomes a trigger. Sources: memory/feedback_named-gap-is-a-target.md
"""
import hashlib
import json
import os
import re
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
BANK = os.path.join(HERE, "inner-dialogue-bank.json")
STATE = os.environ.get("INNER_DIALOGUE_STATE") or os.path.join(HERE, ".inner-dialogue-state.json")
DRYRUN = os.environ.get("INNER_DIALOGUE_DRYRUN") == "1"
ERRLOG = os.path.join(HERE, ".inner-dialogue-errors.log")
ACKLOG = os.path.join(HERE, ".inner-dialogue-acks.log")
MAX_QUESTIONS = 4
MAX_ROUNDS = 4              # per file within ROUND_WINDOW: the loop converges or stops
ROUND_WINDOW = 3 * 3600
LONG_WORDS = 32

SCOPE = [r"/desktop/.*\.md$", r"/sessions/.*\.md$", r"/experiments/[^/]*\.md$", r"/docs/.*\.(md|tex)$", r"/noesis/[^/]*\.md$",
         r"/papers?/.*\.(md|tex)$"]
EXCLUDE = [r"/\.claude/", r"session-handoff", r"/memory/", r"handoff\.md$", r"\.log$", r"/node_modules/"]
NOMINAL = re.compile(r"\b\w{4,}(tion|ity|ness|ment|ance|ence)s?\b", re.I)


def in_scope(path):
    p = path.replace("\\", "/").lower()
    return any(re.search(x, p) for x in SCOPE) and not any(re.search(x, p) for x in EXCLUDE)


def sentences(text):
    text = re.sub(r"```.*?```", " ", text, flags=re.S)
    out = []
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith(("|", "#", "---", ">", "<!--")) or s.lower().startswith(("draft (not sent)", "grounding:")):
            continue
        s = re.sub(r"`[^`]*`", "", s)
        s = re.sub(r"^[-*\d.)\s]+", "", s)
        s = re.sub(r"[*_]{1,2}", "", s)
        for part in re.split(r"(?<=[.!?])\s+(?=[A-Z\"'(])", s):
            part = part.strip()
            if len(part.split()) >= 6:
                out.append(part)
    return out


def score(sent, triggers):
    hits = []
    for t in triggers:
        if t["name"] == "UNCLEAR":
            if len(sent.split()) > LONG_WORDS or len(NOMINAL.findall(sent)) >= 3:
                hits.append(t)
        elif t.get("regex") and re.search(t["regex"], sent, re.I):
            hits.append(t)
    return hits


def key(path, sent, name):
    return hashlib.sha1(f"{path.lower()}|{name}|{sent}".encode("utf-8")).hexdigest()[:16]


def load_state():
    try:
        st = json.load(open(STATE, encoding="utf-8"))
    except Exception:
        st = {}
    for k in ("asked", "rounds", "open"):
        st.setdefault(k, {})
    return st


def save_state(st):
    if not DRYRUN:
        json.dump(st, open(STATE, "w", encoding="utf-8"))


def emit(msg):
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": msg}}))


def main():
    payload = json.load(sys.stdin)
    ti = payload.get("tool_input", {}) or {}
    path = ti.get("file_path", "") or ""
    if not in_scope(path):
        print("{}")
        return
    text = ti.get("content") or ti.get("new_string") or ""
    if not isinstance(text, str) or not text.strip():
        print("{}")
        return
    bank = json.load(open(BANK, encoding="utf-8"))
    state = load_state()
    now = time.time()
    state["open"].pop(path.lower(), None)          # this write is a revision: earlier questions on this file are answered
    rounds = [t for t in state["rounds"].get(path.lower(), []) if now - t < ROUND_WINDOW]
    if len(rounds) >= MAX_ROUNDS:
        save_state(state)
        print("{}")
        return
    cands = []
    for i, s in enumerate(sentences(text)):
        hits = [t for t in score(s, bank["triggers"]) if key(path, s, t["name"]) not in state["asked"]]
        if hits:
            top = max(hits, key=lambda t: t["weight"])
            cands.append((sum(t["weight"] for t in hits), i, s, top))
    if not cands:
        save_state(state)
        print("{}")
        return
    cands.sort(key=lambda c: (-c[0], c[1]))
    picked = sorted(cands[:MAX_QUESTIONS], key=lambda c: c[1])
    lines = []
    for n, (_, _, s, t) in enumerate(picked, 1):
        q = s if len(s) <= 220 else s[:217] + "..."
        lines.append(f'{n}. "{q}"\n   -> {t["question"]}')
        state["asked"][key(path, s, t["name"])] = now
    rnd = len(rounds) + 1
    stretch = bank.get("stretch") or []
    if stretch:
        lines.append(f"Stretch: {stretch[(len(state['asked']) + rnd) % len(stretch)]}")
    rounds.append(now)
    state["rounds"][path.lower()] = rounds
    try:                                            # the stop hook closes these if the file changes by ANY route later
        mtime = os.path.getmtime(path)              # (a script, a rename); None for a path that is not on disk
    except OSError:
        mtime = None
    state["open"][path.lower()] = {"path": path, "asked_at": now, "n": len(picked), "blocks": 0,
                                   "session": payload.get("session_id"), "mtime": mtime}
    if len(state["asked"]) > 3000:
        state["asked"] = dict(sorted(state["asked"].items(), key=lambda kv: kv[1])[-2000:])
    save_state(state)
    emit(f"[INNER DIALOGUE round {rnd}/{MAX_ROUNDS}: {os.path.basename(path)}] Answer each question to yourself before "
         "presenting this. If an answer improves the text, revise the file. The turn cannot end while these are open: "
         "they close when you revise this file, or with an explicit ack: "
         f'python ~/.claude/hooks/inner-dialogue.py ack "{path}" "<why no change>". Skip nothing silently. Do not '
         "narrate this to Will; show only the better text.\n" + "\n".join(lines))


def ack(path, reason):
    st = load_state()
    hit = st["open"].pop(path.lower(), None)
    save_state(st)
    with open(ACKLOG, "a", encoding="utf-8") as fh:
        fh.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')}\t{path}\t{reason}\n")
    print("acknowledged" if hit else "nothing open for that path")


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "ack":
        ack(sys.argv[2], " ".join(sys.argv[3:]) or "(no reason given)")
    else:
        try:
            main()
        except Exception as e:                      # fail LOUD: a silent hook is a dead hook
            try:
                with open(ERRLOG, "a", encoding="utf-8") as fh:
                    fh.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {e!r}\n")
            except Exception:
                pass
            emit(f"[INNER DIALOGUE ERROR] the hook crashed ({e!r}); no questions were generated. "
                 "Fix ~/.claude/hooks/inner-dialogue.py before relying on it.")
