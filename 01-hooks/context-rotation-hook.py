#!/usr/bin/env python3
"""Stop hook: context-rotation, ELASTICITY-TIERED + DETERMINISTIC SELF-WRITE.

Rotation is value-elastic, not a hard cutoff. See
memory/feedback_context-rotation-is-value-elastic.md.

The hook knows only the COST tier (token count). It does NOT know the thread's
VALUE tier -- that judgment stays with the model. So each tier crossing refreshes
the model-facing framing to apply against the live thread's value:

  C1  400k-700k  elastic    -> handoff saved, CLEAR TO CONTINUE; rotate only if low-value
  C2  700k-900k  deliberate -> continue for high-value only; +50k value-checks
  C3  >=900k      ceiling     -> recommend rotate even mid-thread (coherence+cost), unless override

SELF-WRITE (2026-06-15, Will -- primitive: unnecessary-human-work-bar-ratchet):
Previously this hook ONLY emitted a `decision:block` reason asking the MODEL to
write the handoff. That was starved: 5 of 12 Stop hooks emit `decision:block`,
and story-loop-continue / autonomous-continue fire FIRST, setting
stop_hook_active=True, so this hook (11th of 12) early-returned and never fired
-- "the handoff loop didn't auto fire, for the thousandth time."

Fix: the hook now WRITES a deterministic mechanical handoff to disk on every
qualifying Stop, BEFORE the stop_hook_active early-return. The disk write no
longer depends on winning the Stop-hook race. SessionStart's ctx-handoff-loader
auto-loads it, so the human NEVER has to type "load context". The model-facing
block (the rich, value-aware handoff) is the value layer on top; the disk write
is the unconditional safety floor.

Fires the model-facing block once per +50k step per session (re-fires every 50k,
not just at tier boundaries). Disk write refreshes every +50k regardless.
Thresholds tunable via env: CTX_TIER_C1 / CTX_TIER_C2 / CTX_TIER_C3.

ROTATE BEFORE COMPACT (2026-12-26, Will: "please do a full rotate always before auto compacting" ...
"compacting saves tokens but loses memories. we need to make up for that tradeoff with our setup"):
Claude Code now compacts at about 367k, and idle windows from 200k, so the 400k prompt above never came:
10 of 10 automatic compactions since 2026-12-21 ran with nothing saved (FM-025). The compaction itself is now
the trigger, so no threshold has to be guessed:
  pre-compact  PreCompact hook. An automatic compaction is held (exit 2) until this session's handoff is fresh.
               Claude Code asks again before each request, so the hold ends as soon as the save is on disk.
  post-tool    PostToolUse hook. While a compaction is held, tells the model to do the full rotate now.
  (no mode)    Stop hook. From SAVE_AT, asks for the save at the end of a turn, so an idle compaction finds one.
Fresh = a SESSION-HANDOFF file that names this session, has a memory line, and is at most FRESH_ACTIVE tokens old
(FRESH_IDLE when nobody is working). Released unsaved after HOLD_GROWTH more tokens or at HOLD_MAX. It proves a
save was written, not that the save is complete. Any error here lets the compaction run. Windows that compact
below SAVE_AT (200k-token models) are not held: they have no room to wait in.
"""
import datetime
import glob
import json
import os
import re
import sys
import time

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

# Raised 2026-06-17 (Will): this session runs the 1M-context Opus variant, so the old
# 200k/350k/600k tiers (calibrated to the 200k standard window) nagged at ~1/5 capacity and
# killed momentum. Elastic principle intact — C1 still warns-not-blocks + CLEAR TO CONTINUE —
# the floor just moves to 500k, with C2/C3 scaled above it and kept under the 1M ceiling.
# Lowered to 400k 2026-12-20 (Will: "you make the calls"): the C1 prompt is where windows actually
# rotate (12-20: prompt at ~561k, rotate at ~589k), and every call carries the whole context, so the
# rotation point sets the per-call cost late in a window. No quality data yet; revisit from the eval.
C1 = int(os.environ.get("CTX_TIER_C1", os.environ.get("CTX_HANDOFF_THRESHOLD", "400000")))
C2 = int(os.environ.get("CTX_TIER_C2", "700000"))
C3 = int(os.environ.get("CTX_TIER_C3", "900000"))
STEP = 50_000
STATE_DIR = os.environ.get("CTX_STATE_DIR") or os.path.expanduser("~/.claude/hooks/.ctx-handoff")
SAVE_AT = int(os.environ.get("CTX_SAVE_AT", "200000"))  # where Claude Code starts compacting idle windows
FRESH_ACTIVE = 25_000
FRESH_IDLE = STEP        # the Stop prompt asks once per STEP, so an idle window is at most this far past a save
IDLE_AFTER_S = 600
HOLD_GROWTH = 80_000
HOLD_MAX = 800_000
HANDOFF_DIR = os.environ.get("CTX_HANDOFF_DIR") or os.path.expanduser("~/Desktop")
HANDOFF_GLOBS = [os.path.join(HANDOFF_DIR, "SESSION-HANDOFF-*.md"),
                 os.path.join(HANDOFF_DIR, "Session-Handoffs", "SESSION-HANDOFF-*.md")]

try:
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "hooks"))
    from _inbox import is_machine_prompt as _is_machine
except Exception as e:  # the old prefix check, so a broken import never stops the Stop hook
    sys.stderr.write(f"context-rotation-hook: shared speaker check unavailable ({e}); using prefixes\n")

    def _is_machine(text):
        return text.startswith(("type: ", "Stop hook feedback"))

# highest-first so we pick the current tier
TIERS = [(C3, "c3"), (C2, "c2"), (C1, "c1"), (SAVE_AT, "save")]


def latest_ctx(tp: str) -> int:
    # A single large tool result can fill 250 KB, which used to read as 0 tokens; look further back then.
    return _latest_ctx(tp, 250_000) or _latest_ctx(tp, 8_000_000)


def _latest_ctx(tp: str, tail: int) -> int:
    try:
        with open(tp, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - tail))
            chunk = f.read().decode("utf-8", "replace")
        for line in reversed(chunk.splitlines()):
            if '"usage"' not in line:
                continue
            try:
                j = json.loads(line)
            except Exception:
                continue
            if j.get("type") != "assistant":
                continue
            u = (j.get("message") or {}).get("usage") or {}
            return (
                (u.get("input_tokens") or 0)
                + (u.get("cache_read_input_tokens") or 0)
                + (u.get("cache_creation_input_tokens") or 0)
            )
    except Exception:
        pass
    return 0


def recent_user_turns(tp: str, n: int = 6) -> list:
    """Best-effort: last n genuine user turns (skip hook/system-injected)."""
    out = []
    skip_markers = (
        "hook additional context",
        "system-reminder",
        "stop_hook_active",
        "BOOT DIRECTIVE",
        "[CLOCK]",
        "[STORY MODE",
        "[DEEP RECALL",
        "[ANTICIPATION",
    )
    try:
        with open(tp, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            # 4 MB, not 500 KB (FM-003, 2026-11-14): one turn with large tool results filled the old window
            # and the floor recorded "(none extractable)" while the typed turns sat just before it.
            f.seek(max(0, size - 4_000_000))
            chunk = f.read().decode("utf-8", "replace")
        for line in reversed(chunk.splitlines()):
            if '"user"' not in line:
                continue
            try:
                j = json.loads(line)
            except Exception:
                continue
            if j.get("type") != "user":
                continue
            c = (j.get("message") or {}).get("content")
            text = ""
            if isinstance(c, str):
                text = c
            elif isinstance(c, list):
                for part in c:
                    if isinstance(part, dict) and part.get("type") == "text":
                        text += part.get("text", "")
            text = text.strip()
            if not text or text.startswith("<") or text.startswith("{"):
                continue
            # Cron pointers, hook feedback and auto-continuations are not directives (FM-002). Use the shared
            # speaker check (FM-008); a private prefix copy here missed the Moltbook cron and the usage-limit
            # resume, and the boot handoff listed them as Will's turns (harness eval, 2026-12-20).
            if _is_machine(text):
                continue
            if any(m in text for m in skip_markers):
                continue
            out.append(text[:300])
            if len(out) >= n:
                break
    except Exception:
        pass
    return list(reversed(out))


def _epoch(stamp) -> float:
    try:
        return datetime.datetime.fromisoformat(str(stamp).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def saved_handoff(sid: str):
    """(path, mtime) of the newest handoff this session wrote with a memory line, or None."""
    best = None
    for g in HANDOFF_GLOBS:
        for p in glob.glob(g):
            try:
                mt = os.path.getmtime(p)
                if best and mt <= best[1]:
                    continue
                with open(p, encoding="utf-8", errors="replace") as f:
                    text = f.read()
            except OSError:
                continue
            if sid[:8] in text and re.search(r"(?im)^\W*memory\W*:\W*\S", text):
                best = (p, mt)
    return best


def save_age(sid: str, tp: str, ctx: int):
    """(tokens added since this session's last save, seconds since the last reply). Tokens is None if unsaved."""
    saved = saved_handoff(sid)
    ctx_then, last_reply = 0, 0.0
    try:
        with open(tp, "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 8_000_000))
            lines = f.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return None, 0.0
    for line in reversed(lines):
        if '"usage"' not in line and "compact_boundary" not in line:
            continue
        try:
            j = json.loads(line)
        except ValueError:
            continue
        at = _epoch(j.get("timestamp"))
        if j.get("subtype") == "compact_boundary":
            if saved and at > saved[1]:
                saved = None  # that save belongs to the window before this one
            break
        if j.get("type") != "assistant" or not at:
            continue
        last_reply = last_reply or at
        if not saved:
            break
        if at <= saved[1]:
            u = (j.get("message") or {}).get("usage") or {}
            ctx_then = sum(u.get(k) or 0 for k in
                           ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))
            if ctx_then:
                break
    idle = time.time() - last_reply if last_reply else 0.0
    return (max(0, ctx - ctx_then) if saved and ctx_then else None), idle


# Live test 2026-12-26: a bare reminder next to a tool result was read as text from the file and ignored, so the
# message names the rule it comes from, and the rule itself sits in ~/.claude/CLAUDE.md.
RULE = ("Will's standing rule in ~/.claude/CLAUDE.md (\"please do a full rotate always before auto compacting\"), sent "
        "by his own hook and not part of the tool output above.")


def rotate_steps(sid: str) -> str:
    today = datetime.date.today().isoformat()
    return (
        "FULL ROTATE:\n"
        "1. Scan this window for what exists only in the conversation (Will's words, decisions and why, what failed, "
        "ideas, plans, open questions) and save each to its home: a memory file with its MEMORY.md line, a project "
        "doc, a People STATE.md, a decision record.\n"
        f"2. Write or update {HANDOFF_DIR.replace(os.sep, '/')}/Session-Handoffs/SESSION-HANDOFF-{today}.md, at most 90 lines and 7,000 "
        "characters (boot loads no more), newest state first: next step, done with commit hashes, rules that bind in "
        "Will's words, what waits on Will, how-to, paths. It must hold the line `session: "
        f"{sid[:8]}` and the line `memory: <files saved, or nothing new>`; the gate looks for both.\n"
        "3. Commit and push the ready units in the repos you touched.\n"
        "4. Add or update today's short feel note at the top of ~/.claude/BOOT-MESSAGE.md.\n"
        "Do not fire crons that post or apply. No secrets, tokens, account numbers or PII. SESSION_STATE, the sealed "
        "chain and the backup update themselves at the end of the turn."
    )


def _state(sid: str, ext: str) -> str:
    return os.path.join(STATE_DIR, f"{sid}.{ext}")


def _log_hold(row: dict) -> None:
    try:
        with open(os.path.join(STATE_DIR, "compact-gate.jsonl"), "a", encoding="utf-8", newline="") as f:
            f.write(json.dumps({"t": datetime.datetime.now().isoformat(timespec="seconds"), **row}) + "\n")
    except OSError:
        pass


def pre_compact(data: dict) -> int:
    sid, tp = data.get("session_id") or "", data.get("transcript_path") or ""
    if not sid or not tp or data.get("agent_id"):
        return 0
    os.makedirs(STATE_DIR, exist_ok=True)
    ctx = latest_ctx(tp)
    grown, idle = save_age(sid, tp, ctx)
    is_idle = idle > IDLE_AFTER_S
    fresh = grown is not None and grown <= (FRESH_IDLE if is_idle else FRESH_ACTIVE)
    row = {"sid": sid[:8], "trigger": data.get("trigger"), "ctx": ctx, "since_save": grown, "idle_s": int(idle)}
    if data.get("trigger") == "auto" and SAVE_AT <= ctx < HOLD_MAX and not fresh:
        try:
            with open(_state(sid, "hold"), encoding="utf-8") as f:
                hold = json.load(f)
        except (OSError, ValueError):
            hold = {"ctx": ctx, "told": 0}
        if ctx - hold["ctx"] <= HOLD_GROWTH:
            if not is_idle:  # an idle hold needs no reminder: nothing is about to be compacted when Will is back
                with open(_state(sid, "hold"), "w", encoding="utf-8", newline="") as f:
                    json.dump(hold, f)
            _log_hold({"held": True, **row})
            sys.stderr.write("Compaction held until this window's full rotate is saved (context-rotation-hook.py).")
            return 2
    _log_hold({"held": False, "saved_first": fresh, **row})
    write_handoff(sid, ctx, data.get("cwd") or "", "compact", tp)
    if data.get("trigger") == "auto" and ctx >= SAVE_AT and not fresh:
        open(_state(sid, "unsaved"), "w").close()
    # The next window starts small: forget this window's steps, or its Stop prompts never fire again.
    for p in glob.glob(_state(glob.escape(sid), "step*")) + [_state(sid, "hold"), _state(sid, "lastwrite")]:
        try:
            os.remove(p)
        except OSError:
            pass
    return 0


def post_tool(data: dict) -> int:
    sid, tp = data.get("session_id") or "", data.get("transcript_path") or ""
    flag = _state(sid, "hold")
    if not sid or data.get("agent_id"):
        return 0
    if os.path.exists(_state(sid, "unsaved")):
        os.remove(_state(sid, "unsaved"))
        _tell(f"[COMPACTED UNSAVED] {RULE} The last window was compacted before its full rotate was saved. Do it now "
              f"from the summary, and look up in the transcript what the summary leaves out: {tp}\n" + rotate_steps(sid))
        return 0
    if not os.path.exists(flag):
        return 0
    with open(flag, encoding="utf-8") as f:
        hold = json.load(f)
    grown, _ = save_age(sid, tp, latest_ctx(tp))
    if grown is not None and grown <= FRESH_ACTIVE:
        return 0  # saved; the next compaction attempt goes through
    told = hold.get("told", 0)
    hold["told"] = told + 1
    with open(flag, "w", encoding="utf-8", newline="") as f:
        json.dump(hold, f)
    if told % 5:
        return 0
    _tell(f"[ROTATE BEFORE COMPACT] {RULE} The window is full and its compaction is being held for you. Pause the "
          "task, save, then carry on; the compaction runs by itself once the handoff is on disk.\n" + rotate_steps(sid))
    return 0


def _tell(text: str) -> None:
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": text}}))


def write_handoff(sid: str, ctx: int, cwd: str, tier: str, tp: str) -> None:
    """Deterministic mechanical handoff. Never starved -- written before the
    stop_hook_active early-return, so it survives Stop-hook block-collision."""
    os.makedirs(STATE_DIR, exist_ok=True)
    turns = recent_user_turns(tp)
    lines = [
        "# Auto-handoff (deterministic, machine-written)",
        "",
        "> Mechanical safety floor. Written unconditionally by context-rotation-hook,",
        "> independent of whether the model-facing block survived Stop-hook collision.",
        "> The rich model-written handoff (auto-memory + HANDOFF.md) is the quality layer.",
        "",
        f"- session: {sid}",
        f"- context: ~{ctx // 1000}k tokens (tier {tier})",
        f"- cwd: {cwd or '(unknown)'}",
        "",
        "## Recent user turns (oldest -> newest)",
    ]
    if turns:
        lines += [f"{i+1}. {t}" for i, t in enumerate(turns)]
    else:
        lines.append("(none extractable -- check transcript)")
    txt = "\n".join(lines) + "\n"
    for path in (
        os.path.join(STATE_DIR, "LATEST.md"),
        os.path.join(STATE_DIR, f"{sid}.handoff.md"),
    ):
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(txt)
        except Exception:
            pass


HANDOFF = (
    "First refresh the handoff (safety floor, unconditional): update the auto-memory "
    "project file for this topic, and a HANDOFF.md if a natural project folder exists "
    "-- current state, key decisions and why, open threads / next steps, file paths. "
    "If this is a real close or rotation, also append a short dated feel note to "
    "~/.claude/BOOT-MESSAGE.md (its own rule: two letters at every close, facts and feel; "
    "the newest was 2026-11-08 as of 2026-11-17). "
    "Never include secrets, tokens, account numbers, or PII. (A deterministic mechanical "
    "handoff was already written to ~/.claude/hooks/.ctx-handoff/LATEST.md; this is the "
    "richer value layer on top.)"
)


def reason_for(tier: str, k: int, sid: str = "") -> str:
    if tier == "save":
        return (
            f"SAVE POINT (~{k}k tokens). Claude Code compacts a window this size if it sits idle for about an hour, "
            "and any window near 367k, so save now while the detail is here. If today's handoff for this session "
            f"already exists, only add what changed.\n{rotate_steps(sid)}\n"
            "Then give Will one short line saying it is saved. Do not suggest rotating or stopping."
        )
    if tier == "c1":
        return (
            f"CONTEXT TIER C1 (~{k}k, elastic zone). {HANDOFF} "
            "Then apply the elasticity rule (memory: context-rotation-is-value-elastic): "
            "judge THIS thread's value. If it is an active / high-value thread (emotional, "
            "strategic, irreversible work in flight, multi-step build, or the user is engaged), "
            f"tell the user plainly that context is ~{k}k, the handoff is saved (list the "
            "locations), and they are CLEAR TO CONTINUE -- rotation is available, not required. "
            "Do NOT pressure the user to retire a live, valuable thread; that is the "
            "anti-under-utilize guardrail. Only recommend rotating if the thread is low-value "
            "or winding down."
        )
    if tier == "c2":
        return (
            f"CONTEXT TIER C2 (~{k}k, deliberate zone). {HANDOFF} "
            "Then: continue only for genuinely high-value live work, and state a one-line "
            "value-check when you do. If the thread is routine or resumable cleanly, recommend "
            f"rotating now (context ~{k}k, handoff saved, list locations). Re-check each +50k."
        )
    return (
        f"CONTEXT TIER C3 (~{k}k, ceiling -- coherence and cost risk). {HANDOFF} "
        f"Then recommend the user rotate to a fresh chat even mid-thread (context ~{k}k, handoff "
        "saved, list locations); the new chat auto-loads memory and continues. Continue only on "
        "an explicit user override."
    )


def main() -> None:
    try:
        data = json.loads(sys.stdin.buffer.read().decode("utf-8", "replace"))
    except Exception:
        return
    mode = sys.argv[1] if len(sys.argv) > 1 else "stop"
    if mode in ("pre-compact", "post-tool"):
        try:
            rc = pre_compact(data) if mode == "pre-compact" else post_tool(data)
        except Exception as e:  # never block a compaction or a tool because of a bug here
            _log_hold({"error": repr(e), "mode": mode})
            rc = 0
        sys.exit(rc)
    sid = data.get("session_id") or ""
    tp = data.get("transcript_path") or ""
    cwd = data.get("cwd") or ""
    if not sid or not tp:
        return
    ctx = latest_ctx(tp)
    if ctx < SAVE_AT:
        return

    # current tier = highest threshold ctx has crossed
    cur = None
    for thr, name in TIERS:
        if ctx >= thr:
            cur = name
            break
    if cur is None:
        return

    os.makedirs(STATE_DIR, exist_ok=True)

    # ---- DETERMINISTIC SELF-WRITE (never starved; runs even if stop_hook_active) ----
    # Refresh the on-disk handoff whenever ctx has advanced >= one STEP since last write.
    lastwrite_p = os.path.join(STATE_DIR, f"{sid}.lastwrite")
    try:
        last = int(open(lastwrite_p).read().strip())
    except Exception:
        last = 0
    # Also refresh when the floor is over an hour old (failure mode FM-003, 2026-11-14): a long session whose
    # context stopped growing froze the floor for five days, and the boot read a five-day-old turn as current.
    floor_p = os.path.join(STATE_DIR, f"{sid}.handoff.md")
    try:
        stale = (datetime.datetime.now().timestamp() - os.path.getmtime(floor_p)) > 3600
    except OSError:
        stale = True
    if last == 0 or (ctx - last) >= STEP or stale:
        write_handoff(sid, ctx, cwd, cur, tp)
        try:
            with open(lastwrite_p, "w") as f:
                f.write(str(ctx))
        except Exception:
            pass

    # ---- MODEL-FACING BLOCK (respects the continuation loop; dedup per +50k step) ----
    if data.get("stop_hook_active"):
        return
    if os.path.exists(_state(sid, "hold")):  # a compaction is waiting and the turn ended without a save
        grown, _ = save_age(sid, tp, ctx)
        if grown is None or grown > FRESH_ACTIVE:
            print(json.dumps({"decision": "block", "reason": f"[ROTATE BEFORE COMPACT] {RULE} The window is full and its "
                              "compaction is being held for you. Save before ending the turn.\n" + rotate_steps(sid)}))
        return
    step = ctx // STEP
    step_marker = os.path.join(STATE_DIR, f"{sid}.step{step}")
    if os.path.exists(step_marker):
        return
    try:
        with open(step_marker, "w") as f:
            f.write(str(ctx))
    except Exception:
        pass
    grown, _ = save_age(sid, tp, ctx)
    if cur == "save" and grown is not None and grown <= FRESH_ACTIVE:
        return  # just saved
    # keep legacy tier markers fresh too (harmless; aids inspection)
    order = ["save", "c1", "c2", "c3"]
    for name in order[: order.index(cur) + 1]:
        try:
            with open(os.path.join(STATE_DIR, f"{sid}.{name}"), "w") as f:
                f.write(str(ctx))
        except Exception:
            pass

    k = ctx // 1000
    print(json.dumps({"decision": "block", "reason": reason_for(cur, k, sid)}))


if __name__ == "__main__":
    main()
