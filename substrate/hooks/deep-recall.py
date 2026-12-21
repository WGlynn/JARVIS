#!/usr/bin/env python3
"""
Deep Recall Hook
================

UserPromptSubmit hook. On every user prompt, scores the prompt against the
full memory corpus using TF-IDF cosine similarity, surfaces the top-K most
relevant primitives via additionalContext.

Solves the deep-recall problem named by Will 2026-05-13: "relevant context
from 6 months ago needs to hit as cleanly as context from 1 minute ago."

The current recall stack is age-biased:
  - SESSION_STATE: recent block (recent-biased)
  - WARM_MAP: shard loads on topic-keyword (presence-biased)
  - Entity index: exact-name lookup on Write/Edit (precision-biased,
    only fires on writes)

This hook fires on every user prompt — age-agnostic, semantic-similarity-
ranked, surfaces context regardless of when it was written.

Pipeline:
  1. Load semantic_index.json (built by _semantic_index.py)
  2. Tokenize the user prompt
  3. Build query vector (same TF-IDF formula as docs)
  4. Cosine similarity vs every doc (dot product, both L2-normalized)
  5. Top-K above threshold surface with score + brief snippet

Designed for low overhead: <50ms for 440-doc corpus on Will's hardware.

The hook does not block prompts. It surfaces context that the assistant
can choose to load fully (by reading the surfaced file) or ignore.

Tuning:
  - MIN_SCORE: 0.07 (cosine in [0,1]; this is weak LEXICAL overlap, not "semantic"
    understanding: a median human prompt tops out near 0.14)
  - TOP_K: 6 (cap on suggestions; more than this becomes noise)
  - MIN_QUERY_TOKENS: 4 (skip on trivial prompts to avoid surfacing for "ok"
    type messages)

2026-11-17 (audit B #38, audit F F9):
  - Machine prompts (cron pointers, task notifications, compaction summaries; see
    _inbox.is_machine_prompt) are skipped. Before this, 75% of fires were the
    10-minute bot cron echoing the same six files at 0.145.
  - The header now says "lexical overlap" and prints the index build date, because
    the index is only as fresh as the last _semantic_index.py run and files written
    after it cannot surface. This hook does not rebuild the index.
"""
import json
import math
import os
import re
import sys
import time
from collections import Counter
from pathlib import Path

MEMORY_DIR = Path.home() / ".claude" / "projects" / "C--Users-Will" / "memory"
SEMANTIC_INDEX_PATH = MEMORY_DIR / "_system" / "semantic_index.json"

# Telemetry: log every hook fire to _system/protocol_telemetry.jsonl
_HOOKS_DIR = Path(__file__).parent
sys.path.insert(0, str(_HOOKS_DIR))
try:
    from _telemetry import log_event
except Exception:
    def log_event(*a, **kw): pass

MIN_SCORE = 0.07  # Calibrated against 440-doc, top-40-terms-per-doc index.
# Cosine ceiling is constrained by sqrt(query_terms/doc_terms); for typical
# 8-token queries against 40-term docs the realistic max is ~0.45. 0.07
# captures relevant matches without surfacing every distant overlap.
TOP_K = 6
MIN_QUERY_TOKENS = 4
SNIPPET_MAX_LEN = 160

# Same tokenizer as the index builder so query and doc vectors live in
# the same space.
TOKEN_PATTERN = re.compile(r"[A-Za-z][A-Za-z0-9_\-·]{2,29}")
STOPWORDS = {
    "the", "and", "for", "but", "with", "this", "that", "from", "have",
    "are", "was", "were", "been", "being", "has", "had", "not", "you",
    "your", "all", "any", "can", "will", "would", "could", "should",
    "what", "when", "where", "which", "who", "how", "why", "into", "out",
    "over", "under", "between", "than", "then", "they", "them", "their",
    "there", "these", "those", "some", "such", "also", "only", "just",
    "yes", "okay", "ok", "now", "still", "even", "ever", "never",
    "name", "description", "type", "originSessionId",
}

_index_cache: dict | None = None


SEEN_PATH = Path.home() / ".claude" / "state" / "deep-recall-seen.json"


def _load_seen() -> dict:
    """{session_id: {"paths": [...], "ts": epoch}}; sessions older than 2 days are dropped. Fails open to empty."""
    try:
        data = json.loads(SEEN_PATH.read_text(encoding="utf-8"))
        cutoff = time.time() - 2 * 86400
        return {k: v for k, v in data.items() if isinstance(v, dict) and v.get("ts", 0) >= cutoff}
    except Exception:
        return {}


def _save_seen(data: dict) -> None:
    try:
        SEEN_PATH.parent.mkdir(parents=True, exist_ok=True)
        SEEN_PATH.write_text(json.dumps(data), encoding="utf-8", newline="\n")
    except Exception:
        pass


def _load_index() -> dict | None:
    global _index_cache
    if _index_cache is not None:
        return _index_cache
    if not SEMANTIC_INDEX_PATH.exists():
        return None
    try:
        with SEMANTIC_INDEX_PATH.open(encoding="utf-8") as f:
            _index_cache = json.load(f)
    except Exception:
        return None
    return _index_cache


def tokenize(text: str) -> list[str]:
    tokens = []
    for m in TOKEN_PATTERN.findall(text):
        t = m.lower()
        if t not in STOPWORDS:
            tokens.append(t)
    return tokens


def build_query_vector(query_tokens: list[str], vocabulary: dict, idf: dict) -> list[tuple[int, float]]:
    """Build a TF-IDF query vector using the same formula as docs."""
    tf = Counter(t for t in query_tokens if t in vocabulary)
    if not tf:
        return []
    scores = []
    for term, freq in tf.items():
        tid = vocabulary[term]
        idf_w = idf.get(str(tid), 0.0)
        score = (1.0 + math.log(freq)) * idf_w
        scores.append((tid, score))
    # L2-normalize
    norm = math.sqrt(sum(s * s for _, s in scores)) or 1.0
    return [(tid, s / norm) for tid, s in scores]


def cosine_similarity(query: list[tuple[int, float]], doc: list) -> float:
    """Dot product of two L2-normalized sparse vectors."""
    q_map = {tid: s for tid, s in query}
    sim = 0.0
    for tid, s in doc:
        if tid in q_map:
            sim += q_map[tid] * s
    return sim


def get_snippet(rel_path: str) -> str:
    """Pull the description or first non-empty content line from a primitive."""
    filepath = MEMORY_DIR / rel_path
    if not filepath.exists():
        return ""
    try:
        content = filepath.read_text(encoding="utf-8", errors="replace")
    except Exception:
        return ""
    # Prefer description: field if present
    m = re.search(r"^description:\s*(.+)$", content, re.MULTILINE)
    if m:
        return m.group(1).strip()[:SNIPPET_MAX_LEN]
    # Fall back to first non-empty body line
    for line in content.splitlines():
        line = line.strip()
        if not line or line.startswith("---") or line.startswith("#"):
            continue
        if line.startswith(("name:", "type:", "originSessionId:")):
            continue
        return line[:SNIPPET_MAX_LEN]
    return ""


def index_age_note(index: dict) -> str:
    """One line naming the index build date, louder when it is stale."""
    built = str(index.get("built_at") or "")[:10]
    try:
        days = (time.time() - time.mktime(time.strptime(built, "%Y-%m-%d"))) / 86400
    except Exception:
        return "Index build date unknown; files written after the last build cannot surface."
    if days > 3:
        return (f"Index built {built} ({int(days)} days ago): memory files written since then "
                "cannot surface here. Rebuild: python memory/_semantic_index.py")
    return f"Index built {built}."


def main() -> int:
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
        log_event("deep-recall", "noop", meta={"reason": "machine_prompt", "kind": why})
        return 0

    query_tokens = tokenize(prompt)
    if len(query_tokens) < MIN_QUERY_TOKENS:
        return 0

    index = _load_index()
    if index is None:
        return 0

    vocabulary = index.get("vocabulary", {})
    idf = index.get("idf", {})
    documents = index.get("documents", {})

    query_vec = build_query_vector(query_tokens, vocabulary, idf)
    if not query_vec:
        return 0

    # Score every doc
    ranked: list[tuple[float, str]] = []
    for rel_path, doc_vec in documents.items():
        sim = cosine_similarity(query_vec, doc_vec)
        if sim >= MIN_SCORE:
            ranked.append((sim, rel_path))

    if not ranked:
        log_event("deep-recall", "noop",
                  meta={"reason": "below_threshold", "query_tokens": len(query_tokens)})
        return 0

    ranked.sort(key=lambda x: -x[0])
    # Efficiency (gate-tuning loop, 2026-12-21): a file already surfaced this session stays in context, so it is
    # not shown again. Its slot is not backfilled with a weaker match (the replay showed backfill adds noise);
    # the long header prints once per session.
    session = str(data.get("session_id") or "")
    seen_all = _load_seen()
    seen = set(seen_all.get(session, {}).get("paths", []))
    first_fire = session not in seen_all
    top = [(s, p) for s, p in ranked[:TOP_K] if p not in seen]
    if not top:
        log_event("deep-recall", "noop", meta={"reason": "all_seen_this_session"})
        return 0
    if session:
        seen_all[session] = {"paths": sorted(seen | {p for _, p in top}), "ts": time.time()}
        _save_seen(seen_all)
    log_event("deep-recall", "match",
              matches=[p for _, p in top],
              meta={"top_score": round(top[0][0], 3),
                    "total_above_threshold": len(ranked),
                    "query_tokens": len(query_tokens)})

    if first_fire:
        lines = [
            "[DEEP RECALL: lexical overlap with memory files (TF-IDF cosine)]",
            "",
            "These memory files share words with the current prompt. Word overlap, not meaning:",
            "scores of 0.07 to 0.2 are weak. Load any that look load-bearing before responding.",
            index_age_note(index),
            "Later prompts in this session show only files not shown before, under a one-line header.",
            "",
        ]
    else:
        lines = ["[DEEP RECALL: new word-overlap matches this session; weak below 0.2; ignore if irrelevant]"]
    for score, rel_path in top:
        snippet = get_snippet(rel_path)
        lines.append(f"- **{rel_path}** ({score:.2f})")
        if snippet:
            lines.append(f"  - {snippet}")
    if first_fire:
        lines.extend([
            "",
            "If a match changes the right answer, read the file and incorporate. If irrelevant,",
            "ignore. Don't acknowledge this surfacing unless it produced an actionable change.",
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
