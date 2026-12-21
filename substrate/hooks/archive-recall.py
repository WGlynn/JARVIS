#!/usr/bin/env python3
"""
Archive Recall Hook
===================

UserPromptSubmit hook. The half that makes the JARVIS mind archive USEFUL
instead of ceremony: an index nobody consults is dead weight. This fires on
every substantive prompt and surfaces the highest-signal WORK-PRODUCT artifacts
(specs, handoffs, audits, design docs, drafts) that match what's being asked —
so prior work gets REUSED instead of re-derived or contradicted.

Division of labour (no overlap):
  - deep-recall.py   -> memory PRIMITIVES (principles / how-we-work)
  - entity-index     -> exact-name lookup on Write/Edit
  - archive-recall   -> the prose RECORD of what we already built (this hook)
  - git              -> the code itself

Lexical scoring over archive/INDEX.json (tags 5 > title 3 > summary 1 > path .5,
summed across query tokens), recency as tiebreak. Query tokens must match WHOLE
words in each field.

Tuning:
  - MIN_SCORE 12.0  : several whole-word hits across fields (e.g. two tags + a title).
  - TOP_K 4         : work-product artifacts are heavier to read than primitives.
  - MIN_TOKEN_LEN 4 : shorter tokens are too noisy.

2026-11-17 (audit B #39, audit F F10): the old docstring promised a "deliberately
HIGH threshold", but substring matching at 6.0 matched 97% of prompts (median top
score 22), and 1,224 fires surfaced the same four files for the bot-triage cron.
Now: machine prompts are skipped (_inbox.is_machine_prompt), tokens match whole
words, MIN_SCORE is 12, and the header prints the newest indexed date, because
INDEX.json only changes when bin/archive-index.py runs (nothing schedules it as of
this date). This hook does not rebuild the index.
"""
import json
import re
import sys
from pathlib import Path

INDEX_PATH = Path.home() / ".claude" / "projects" / "C--Users-Will" / "archive" / "INDEX.json"

_HOOKS_DIR = Path(__file__).parent
sys.path.insert(0, str(_HOOKS_DIR))
try:
    from _telemetry import log_event
except Exception:
    def log_event(*a, **kw):
        pass

MIN_SCORE = 12.0
TOP_K = 4
MIN_QUERY_TOKENS = 4
MIN_TOKEN_LEN = 4
W_TAG, W_TITLE, W_SUMMARY, W_PATH = 5.0, 3.0, 1.0, 0.5

TOKEN_PATTERN = re.compile(r"[A-Za-z][A-Za-z0-9_\-]{3,29}")
STOPWORDS = {
    "this", "that", "from", "have", "with", "your", "what", "when", "which",
    "where", "would", "could", "should", "about", "there", "these", "those",
    "some", "such", "also", "only", "just", "still", "even", "ever", "never",
    "make", "made", "want", "need", "consider", "continue", "think", "into",
    "over", "under", "than", "then", "them", "their", "they", "been", "being",
    "does", "done", "doing", "genuinely", "really", "etc", "stuff", "thing",
    "things", "right", "next", "work", "working", "good", "best", "more",
    "most", "like", "look", "looks", "something", "mentioned", "improve",
    "improving", "useful", "full", "auto", "manage", "yourself",
}


def tokenize(text):
    out = set()
    for m in TOKEN_PATTERN.findall(text):
        t = m.lower()
        if len(t) >= MIN_TOKEN_LEN and t not in STOPWORDS:
            out.add(t)
    return out


_WORD_SPLIT = re.compile(r"[^a-z0-9_\-]+")


def _words(text):
    return set(w for w in _WORD_SPLIT.split((text or "").lower()) if w)


def score(entry, terms):
    """Whole-word hits only (2026-11-17). Substring matching let "chain" hit "blockchain"
    and every 4-letter token hit inside long tag strings."""
    tags = _words(" ".join(entry.get("tags", [])))
    title = _words(entry.get("title", ""))
    summary = _words(entry.get("summary", ""))
    path = _words(entry.get("path", "").replace("/", " ").replace(".", " "))
    s = 0.0
    for t in terms:
        if t in tags:
            s += W_TAG
        if t in title:
            s += W_TITLE
        if t in summary:
            s += W_SUMMARY
        if t in path:
            s += W_PATH
    return s


def main():
    try:
        from _inbox import read_payload, machine_prompt_kind
        data = read_payload()  # UTF-8 (plain sys.stdin decodes cp1252 on this machine)
    except Exception:
        return 0

    prompt = data.get("user_prompt") or data.get("prompt") or ""
    if not isinstance(prompt, str):
        return 0

    why = machine_prompt_kind(prompt, data)
    if why:
        log_event("archive-recall", "noop", meta={"reason": "machine_prompt", "kind": why})
        return 0

    terms = tokenize(prompt)
    if len(terms) < MIN_QUERY_TOKENS:
        return 0

    if not INDEX_PATH.exists():
        return 0
    try:
        corpus = json.load(INDEX_PATH.open(encoding="utf-8"))
    except Exception:
        return 0

    ranked = []
    for e in corpus:
        sc = score(e, terms)
        if sc >= MIN_SCORE:
            ranked.append((sc, e))

    if not ranked:
        log_event("archive-recall", "noop",
                  meta={"reason": "below_threshold", "query_tokens": len(terms)})
        return 0

    ranked.sort(key=lambda se: (se[0], se[1].get("date", "")), reverse=True)
    # Efficiency (gate-tuning loop, 2026-12-21): an archive entry already shown this session stays in context, so
    # it is not shown again (no backfill with weaker matches); the long header prints once per session.
    session = str(data.get("session_id") or "")
    seen_path = Path.home() / ".claude" / "state" / "archive-recall-seen.json"
    try:
        import time as _t
        seen_all = {k: v for k, v in json.loads(seen_path.read_text(encoding="utf-8")).items()
                    if isinstance(v, dict) and v.get("ts", 0) >= _t.time() - 2 * 86400}
    except Exception:
        seen_all = {}
    seen = set(seen_all.get(session, {}).get("paths", []))
    first_fire = session not in seen_all
    top = [(sc, e) for sc, e in ranked[:TOP_K] if e["path"] not in seen]
    if not top:
        return 0
    if session:
        try:
            import time as _t
            seen_all[session] = {"paths": sorted(seen | {e["path"] for _, e in top}), "ts": _t.time()}
            seen_path.parent.mkdir(parents=True, exist_ok=True)
            seen_path.write_text(json.dumps(seen_all), encoding="utf-8", newline="\n")
        except Exception:
            pass
    log_event("archive-recall", "match",
              matches=[e["path"] for _, e in top],
              meta={"top_score": round(top[0][0], 1),
                    "total_above_threshold": len(ranked),
                    "query_tokens": len(terms)})

    newest = max((str(e.get("date", "")) for e in corpus), default="")
    if first_fire:
        lines = [
            "[ARCHIVE RECALL: prior work-product sharing words with this prompt]",
            "",
            "We may have ALREADY built / decided / drafted something here. These are the",
            "best whole-word matches from the mind archive (specs, handoffs, audits, drafts).",
            "Read the relevant path BEFORE re-deriving or you risk redoing/contradicting it.",
            f"Archive index covers work up to {newest or 'an unknown date'}; anything newer is not in it.",
            "Later prompts in this session show only entries not shown before, under a one-line header.",
            "",
        ]
    else:
        lines = [f"[ARCHIVE RECALL: new prior work matching this prompt (index to {newest or '?'}); read before re-deriving]"]
    for sc, e in top:
        tg = ", ".join(e.get("tags", [])) or "-"
        lines.append(f"- **{e['title']}** ({e['date']}, [{tg}])")
        if e.get("summary"):
            lines.append(f"  - {e['summary']}")
        lines.append(f"  - `{e['path']}`")
    if first_fire:
        lines.extend([
            "",
            "If none change the right answer, ignore. Don't acknowledge unless it changed something.",
        ])

    out = {
        "hookSpecificOutput": {
            "hookEventName": "UserPromptSubmit",
            "additionalContext": "\n".join(lines),
        }
    }
    print(json.dumps(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
