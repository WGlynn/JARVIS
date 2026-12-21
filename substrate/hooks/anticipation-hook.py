#!/usr/bin/env python3
"""
Anticipation Hook — Surface Before Tony Asks
=============================================

UserPromptSubmit hook. Anticipates what's waiting for attention BEFORE the
user has to remember to ask. Adjacent to (not duplicating) thread-resume-
detector.py: that hook reacts to prompt-token overlap; this one surfaces
items that are *waiting* regardless of what the prompt is about.

Frame: JARVIS surfaces before Tony asks.

Signals (any of them — top items merged, deduped, capped at 8 bullets):
  1. Date-anchored items coming due within +/- 3 days of today.
     Scans open_threads.md and decisions_log.md for YYYY-MM-DD strings.
     A FUTURE date counts; a past date counts only when a due word sits
     right before it ("due", "deadline", "by", "until", "expires",
     "meeting", "interview", "call", "before"). "Generated:" report
     stamps never count.
  2. Stale PENDING items > 7 days old.
     Pulls from open_threads.md HIGH-urgency section where the (Nd)
     age marker exceeds 7.
  3. Repeatedly surfaced memory files.
     Counts deep-recall matches in protocol_telemetry.jsonl over the
     last 24 hours (deep-recall now skips machine prompts, so these are
     Will's prompts). >= 3 surfacings = "repeatedly surfaced".

Output: hookSpecificOutput.additionalContext, <=8 bullets, <=120 chars
each, headered "[ANTICIPATION — items waiting for attention]". If nothing
qualifies, no output (do not spam). The same bullet set is shown once per
session: a repeat prompt with an unchanged set emits nothing.

2026-11-17 (audit B #46, audit F F12): before this, signal 1 mostly
reported memory provenance stamps and report "Generated:" lines as PAST
items, MEMORY.md was a date source, signal 3 counted cron echoes in a
sliding 200-line window of every hook and called them "unactioned" (it
never measured action), and the same 8 bullets repeated on every prompt
(1,807 injections in 14 days). Machine prompts are skipped.

Constraints:
  - stdlib only
  - fail-quiet on missing inputs (augmentation, not load-bearing)
  - 3s budget
  - writes one small marker per session under ~/.claude/state/anticipation/
    (hash of the last bullet set shown); telemetry is read-only here

Registration: NOT auto-registered. Will adds to settings.json manually:
  "UserPromptSubmit": [{
    "hooks": [{
      "type": "command",
      "command": "python C:/Users/Will/.claude/hooks/anticipation-hook.py"
    }]
  }]
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

# ============ Paths ============

HOME = Path.home()
MEMORY_DIR = HOME / ".claude" / "projects" / "C--Users-Will" / "memory"
SYSTEM_DIR = MEMORY_DIR / "_system"

OPEN_THREADS = SYSTEM_DIR / "open_threads.md"
DECISIONS_LOG = SYSTEM_DIR / "decisions_log.md"
MEMORY_MD = MEMORY_DIR / "MEMORY.md"
TELEMETRY_LOG = SYSTEM_DIR / "protocol_telemetry.jsonl"
SESSION_STATE = HOME / "vibeswap" / ".claude" / "SESSION_STATE.md"

# ============ Tunables ============

DATE_WINDOW_DAYS = 3       # +/- days from today for date-anchored items
STALE_THRESHOLD_DAYS = 7   # PENDING age threshold for "stale"
SURFACED_WINDOW_S = 24 * 3600  # signal 3 counts deep-recall matches over this window
TELEMETRY_TAIL_BYTES = 1_000_000  # ~8 days of telemetry at the Nov rate; enough for 24 h
SURFACED_REPEAT_THRESHOLD = 3  # >=N surfacings = "we keep mentioning this"
MAX_BULLETS = 8
MAX_BULLET_LEN = 120
SEEN_DIR = HOME / ".claude" / "state" / "anticipation"

DATE_RE = re.compile(r"(20\d{2})-(\d{2})-(\d{2})")
# A due word right before the date (within ~25 chars) makes a past date a deadline, not a stamp.
DUE_BEFORE_RE = re.compile(
    r"\b(due|deadline|by|until|till|expires?|expiry|meeting|interview|call|before|on or before)\b"
    r"[^\n]{0,25}$", re.I)
AGE_RE = re.compile(r"\((\d+)d\)")  # matches (Nd) in open_threads
PENDING_LINE_RE = re.compile(
    r"^-\s+\*\*\[(pending|next-session|fixme|queued|section-pending|aa-candidate-pending)\]\*\*"
    r"\s*\((\d+)d?\)\s*(?:L(\d+))?\s*[-—]\s*(.+)$"
)
SOURCE_HEADER_RE = re.compile(r"^###\s+`(.+?)`\s*$")

# ============ Helpers ============

def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except Exception:
        return ""


def _clip(s: str, n: int = MAX_BULLET_LEN) -> str:
    s = " ".join(s.split())
    if len(s) <= n:
        return s
    return s[: n - 1] + "…"


def _today() -> date:
    return date.today()


# ============ Signal 1: date-anchored items in +/- 3 day window ============

def find_date_anchored_items(today: date) -> list[str]:
    """Scan open_threads and decisions_log for YYYY-MM-DD strings within
    +/- DATE_WINDOW_DAYS of today. Future dates count; past dates count only
    with a due word right before them. Return clipped context lines."""
    lo = today - timedelta(days=DATE_WINDOW_DAYS)
    hi = today + timedelta(days=DATE_WINDOW_DAYS)

    # MEMORY.md dropped 2026-11-17: its dates are when an entry was written, not deadlines.
    sources = [
        ("open_threads", OPEN_THREADS),
        ("decisions", DECISIONS_LOG),
    ]
    out: list[tuple[date, str]] = []
    seen: set[str] = set()

    for label, path in sources:
        if not path.exists():
            continue
        content = _read(path)
        if not content:
            continue
        for raw in content.splitlines():
            line = raw.strip()
            if not line or line.lstrip("-*> ").lower().startswith("generated:"):
                continue
            for m in DATE_RE.finditer(line):
                try:
                    d = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
                except ValueError:
                    continue
                if d < today and not DUE_BEFORE_RE.search(line[:m.start()]):
                    continue  # a past date with no due word is a provenance stamp
                if lo <= d <= hi and d != today:
                    key = f"{d.isoformat()}::{line[:80]}"
                    if key in seen:
                        continue
                    seen.add(key)
                    delta = (d - today).days
                    tag = (
                        f"DUE {d.isoformat()} (today)" if delta == 0
                        else f"DUE {d.isoformat()} (+{delta}d)" if delta > 0
                        else f"PAST {d.isoformat()} ({delta}d)"
                    )
                    bullet = f"[date/{label}] {tag} :: {line.lstrip('-* ').strip()}"
                    out.append((d, _clip(bullet)))
                    break  # one date hit per line
    # sort: today first, then nearest future, then most recent past
    def sort_key(item):
        d, _ = item
        delta = (d - today).days
        return (abs(delta), -delta)  # nearest, future-before-past
    out.sort(key=sort_key)
    return [b for _, b in out]


# ============ Signal 2: stale PENDING items > 7d ============

def find_stale_pending() -> list[str]:
    """From open_threads.md HIGH section, pull entries whose (Nd) age
    exceeds STALE_THRESHOLD_DAYS. Sort oldest first (most stale)."""
    if not OPEN_THREADS.exists():
        return []
    content = _read(OPEN_THREADS)
    if not content:
        return []

    in_high = False
    current_source = "?"
    rows: list[tuple[int, str]] = []
    for raw in content.splitlines():
        line = raw.rstrip()
        if line.startswith("## HIGH urgency"):
            in_high = True
            continue
        if in_high and line.startswith("## ") and "HIGH urgency" not in line:
            break
        if not in_high:
            continue
        m_src = SOURCE_HEADER_RE.match(line)
        if m_src:
            current_source = m_src.group(1)
            continue
        m = PENDING_LINE_RE.match(line)
        if not m:
            continue
        kind, age_s, _ln, text = m.groups()
        try:
            age = int(age_s)
        except ValueError:
            continue
        if age <= STALE_THRESHOLD_DAYS:
            continue
        # collapse source path to last 2 segments for readability
        src_short = "/".join(current_source.split("/")[-2:])
        bullet = f"[stale {age}d/{kind}] {src_short} :: {text}"
        rows.append((age, _clip(bullet)))

    rows.sort(key=lambda r: -r[0])  # oldest first
    return [b for _, b in rows]


# ============ Signal 3: deep-recall surfaced but not actioned ============

def find_unactioned_surfacings() -> list[str]:
    """Memory files deep-recall surfaced >= SURFACED_REPEAT_THRESHOLD times in
    the last 24 hours. Fixed time window, deep-recall rows only, read from the
    file tail (the old version read the whole 15 MB log, kept the last 200
    lines of ANY hook, and labelled cron echoes "unactioned").

    Name kept for compatibility; nothing here measures whether an item was acted on."""
    if not TELEMETRY_LOG.exists():
        return []
    try:
        with TELEMETRY_LOG.open("rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - TELEMETRY_TAIL_BYTES))
            lines = f.read().decode("utf-8", "replace").splitlines()
    except Exception:
        return []

    cutoff = (datetime.now() - timedelta(seconds=SURFACED_WINDOW_S)).strftime("%Y-%m-%dT%H:%M:%S")
    # deep-recall started skipping machine prompts at about 05:50 local on 2026-11-17; rows
    # before that are mostly cron echoes (the same six files every 10 minutes), so skip them.
    cutoff = max(cutoff, "2026-11-17T05:50:00")
    surfaced: dict[str, int] = {}
    for raw in lines:
        if '"deep-recall"' not in raw or '"match"' not in raw:
            continue
        try:
            rec = json.loads(raw)
        except Exception:
            continue
        if rec.get("hook") != "deep-recall" or rec.get("event") != "match":
            continue
        if str(rec.get("ts", "")) < cutoff:
            continue
        for item in rec.get("matches") or []:
            if isinstance(item, str):
                surfaced[item] = surfaced.get(item, 0) + 1

    candidates = [(cnt, name) for name, cnt in surfaced.items() if cnt >= SURFACED_REPEAT_THRESHOLD]
    candidates.sort(key=lambda r: -r[0])
    return [_clip(f"[surfaced x{cnt} in 24h by deep-recall] {name}") for cnt, name in candidates]


# ============ Assembly ============

def assemble_bullets() -> list[str]:
    today = _today()
    bullets: list[str] = []

    # Order: most time-sensitive first
    date_items = find_date_anchored_items(today)
    stale_items = find_stale_pending()
    unactioned = find_unactioned_surfacings()

    # Round-robin-ish interleave to mix signal types, prioritized by signal 1
    quotas = {
        "date": min(4, len(date_items)),
        "stale": min(3, len(stale_items)),
        "unactioned": min(2, len(unactioned)),
    }
    # If we're under budget, fill with whatever's left
    total = sum(quotas.values())
    leftover_budget = MAX_BULLETS - total
    if leftover_budget > 0:
        for key, pool in (("date", date_items), ("stale", stale_items), ("unactioned", unactioned)):
            available = len(pool) - quotas[key]
            take = min(available, leftover_budget)
            quotas[key] += take
            leftover_budget -= take
            if leftover_budget <= 0:
                break

    bullets.extend(date_items[: quotas["date"]])
    bullets.extend(stale_items[: quotas["stale"]])
    bullets.extend(unactioned[: quotas["unactioned"]])

    # Dedupe by content prefix (defensive)
    seen: set[str] = set()
    uniq: list[str] = []
    for b in bullets:
        key = b[:80].lower()
        if key in seen:
            continue
        seen.add(key)
        uniq.append(b)
    return uniq[:MAX_BULLETS]


# ============ Main ============

def new_this_session(session_id: str, bullets: list[str]) -> list[str]:
    """Bullets not yet shown in this session; records the ones returned. Efficiency (gate-tuning loop,
    2026-12-21): the whole-set check let a changed counter ("surfaced x6" to "x7") re-send every unchanged item,
    so items are now keyed one by one with digits ignored. An item already shown stays in context."""
    if not session_id:
        return bullets
    safe = re.sub(r"[^A-Za-z0-9_-]", "", session_id)[:64] or "nosession"
    marker = SEEN_DIR / f"{safe}.items"
    try:
        seen = set(marker.read_text(encoding="utf-8").split())
    except OSError:
        seen = set()
    key = lambda b: hashlib.sha1(re.sub(r"\d+", "#", b).encode("utf-8", "replace")).hexdigest()[:16]
    fresh = [b for b in bullets if key(b) not in seen]
    if fresh:
        try:
            SEEN_DIR.mkdir(parents=True, exist_ok=True)
            marker.write_text(" ".join(sorted(seen | {key(b) for b in fresh})), encoding="utf-8")
        except OSError:
            pass
    return fresh


def shown_before(session_id: str, bullets: list[str]) -> bool:
    """True if this exact bullet set was already shown in this session. Records it if not."""
    if not session_id:
        return False
    key = hashlib.sha1("\n".join(bullets).encode("utf-8", "replace")).hexdigest()[:16]
    safe = re.sub(r"[^A-Za-z0-9_-]", "", session_id)[:64] or "nosession"
    marker = SEEN_DIR / f"{safe}.last"
    try:
        if marker.read_text(encoding="utf-8").strip() == key:
            return True
    except OSError:
        pass
    try:
        SEEN_DIR.mkdir(parents=True, exist_ok=True)
        marker.write_text(key, encoding="utf-8")
    except OSError:
        pass
    return False


def main() -> int:
    try:
        payload = sys.stdin.buffer.read().decode("utf-8", "replace")
        data = json.loads(payload) if payload.strip() else {}
        if not isinstance(data, dict):
            data = {}
    except Exception:
        return 0

    # Cron pointers and task notifications: stay quiet; the bullets wait for Will's next prompt.
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import _inbox
        if _inbox.is_machine_prompt(data.get("prompt") or "", data):
            return 0
    except ImportError:
        pass

    try:
        bullets = assemble_bullets()
    except Exception:
        return 0

    if not bullets:
        # Empty — emit nothing (per spec: do NOT spam)
        return 0
    bullets = new_this_session(str(data.get("session_id") or ""), bullets)
    if not bullets:
        return 0  # every item already shown this session

    lines = ["[ANTICIPATION — items waiting for attention]"]
    lines.extend(f"- {b}" for b in bullets)

    out = {
        "hookSpecificOutput": {
            "hookEventName": "UserPromptSubmit",
            "additionalContext": "\n".join(lines),
        }
    }
    sys.stdout.write(json.dumps(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
