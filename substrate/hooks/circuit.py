#!/usr/bin/env python3
"""circuit.py - the decision circuit: every decision-bearing action passes the primitives as a checklist.

Class: choices that become actions without being run through the primitives. Will 2026-12-20: "a circuit
of gates of primitives that decisions must go through"; "not about remembering the right primitive, it's
about them being used as a criteria checklist for choices". Channels covered here (PreToolUse on Write,
Edit and Bash): the decision gate, claim receipts on prose and commit messages, and line endings. Chat
replies are checked by the same receipts code inside self-review-gate.py (Stop).

1. DECISION GATE. A decision-bearing action (a new mechanism file, a harness or consensus edit, a git
   commit; see criteria.json "decision_actions") is denied unless a decision record written in the last
   `fresh_minutes` answers every criterion in ~/.claude/circuit/criteria.json, as "- <id>: <answer>".
2. CLAIM RECEIPTS. New sentences written to a prose file (.md, .txt), and commit messages, must have
   their facts in evidence the session saw, or a receipt (~/.claude/bin/receipts.py).
3. LINE ENDINGS. A Python text-mode write in a Bash command without newline= is denied (the advisory
   line-ending-guard was missed three times; this replaces it).

Findings fail closed: the action is denied with the reasons. An internal error fails open and loud:
the action goes ahead, the error goes to stderr and to ~/.claude/state/circuit.jsonl. Kill switch:
~/.claude/state/circuit.off. Every verdict is logged to circuit.jsonl, which is the record of how often
each primitive actually changed a decision.
"""
import glob
import json
import os
import re
import sys
import time

HOME = os.path.expanduser("~")
CRITERIA = os.path.join(HOME, ".claude", "circuit", "criteria.json")
LOG = os.path.join(HOME, ".claude", "state", "circuit.jsonl")
OFF = os.path.join(HOME, ".claude", "state", "circuit.off")
sys.path.insert(0, os.path.join(HOME, ".claude", "bin"))

PROSE_EXT = (".md", ".txt")
# memory files (under ~/.claude/projects/.../memory) are prose with claims and ARE checked; transcripts
# there are .jsonl, never prose, so the projects tree needs no exemption beyond tool-results
PROSE_EXEMPT = ["~/appdata/", "/tmp/", "/node_modules/", "/target/", "/.git/",
                "~/.claude/state/", "~/.claude/hooks/.ctx-handoff/", "/tool-results/"]
TEXT_WRITE = re.compile(r"\.write_text\(|open\([^)]*['\"]w\+?['\"]")


def _p(path):
    return os.path.expanduser(path or "").replace("\\", "/").lower()


def _under(path, prefixes):
    p = _p(path)
    return any(p.startswith(_p(x)) or (_p(x).startswith("/") and _p(x) in p) for x in prefixes)


def _log(rec):
    rec["ts"] = time.time()
    try:
        os.makedirs(os.path.dirname(LOG), exist_ok=True)
        with open(LOG, "a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except OSError:
        pass


# ------------------------------------------------------------------ 1. decision gate
def _scopes(tool, inp, cfg):
    """The kinds of decision this action carries (criteria.json "scopes"). Empty = not decision-bearing.
    Core criteria apply on top of whatever is returned."""
    scopes, out = cfg.get("scopes", {}), set()
    if tool in ("Write", "Edit"):
        fp = inp.get("file_path", "")
        if _under(fp, cfg.get("exempt_under", [])):
            return out
        out |= {name for name, s in scopes.items() if s.get("write_under") and _under(fp, s["write_under"])}
        if out and _p(fp).endswith(tuple(scopes.get("code", {}).get("extensions", []))):
            out.add("code")
    elif tool == "Bash":
        cmd = inp.get("command", "")
        out |= {name for name, s in scopes.items() if any(re.search(p, cmd) for p in s.get("bash", []))}
    out |= {name for name, s in scopes.items() if tool in s.get("tools", [])}
    return {s for s in out if scopes.get(s, {}).get("record_gated", True)}


def _required(cfg, scopes):
    return [c for c in cfg["criteria"] if c["scope"] == "core" or c["scope"] in scopes]


def _record_problems(cfg, required):
    """Any decision record written in the freshness window that answers every required criterion passes."""
    d = os.path.expanduser(cfg.get("record_dir", "~/.claude/circuit/decisions"))
    fresh = cfg.get("fresh_minutes", 180) * 60
    files = [f for f in glob.glob(os.path.join(d, "*.md")) if time.time() - os.path.getmtime(f) <= fresh]
    if not files:
        return [c["id"] for c in required], f"no decision record in the last {cfg.get('fresh_minutes', 180)} minutes"
    need, best = cfg.get("min_answer_chars", 12), None
    for f in files:
        answers = dict(re.findall(r"^\s*-\s*([\w-]+):\s*(.+)$", open(f, encoding="utf-8").read(), re.M))
        missing = [c["id"] for c in required if len(answers.get(c["id"], "").strip()) < need]
        if not missing:
            return [], ""
        if best is None or len(missing) < len(best[1]):
            best = (f, missing)
    return best[1], f"closest record {os.path.basename(best[0])} does not answer {len(best[1])}"


def _decision_deny_text(cfg, scopes, missing, why):
    qs = "\n".join(f"  - {c['id']}: {c['q']}" for c in cfg["criteria"] if c["id"] in missing)
    return (f"[CIRCUIT] This action carries a decision (core + {', '.join(sorted(scopes))}), so it goes through "
            f"the criteria first; {why}. Write a record in {cfg.get('record_dir')} (one file per decision) "
            f"with a line '- <id>: <answer>' for each of these:\n{qs}")


# ------------------------------------------------------------------ 2. claim receipts
def _new_sentences(tool, inp):
    import receipts
    if tool == "Write":
        fp = inp.get("file_path", "")
        old = set()
        if os.path.exists(fp):
            try:
                old = set(receipts.sentences(open(fp, encoding="utf-8", errors="replace").read()))
            except OSError:
                pass
        return [s for s in receipts.sentences(inp.get("content", "")) if s not in old]
    if tool == "Edit":
        old = set(receipts.sentences(inp.get("old_string", "")))
        return [s for s in receipts.sentences(inp.get("new_string", "")) if s not in old]
    return []


def _commit_message(cmd):
    # only a heredoc or -m that feeds git commit on the same line; a script that merely mentions
    # "git commit" in a string is not a commit message
    m = re.search(r"(?:^|[;&|]\s*|\n\s*)git\s+(?:-C\s+\S+\s+)?commit\b[^\n]*<<\s*'?(\w+)'?\s*\n(.*?)\n\1\b", cmd, re.S)
    if m:
        return m.group(2)
    m = re.search(r"(?:^|[;&|]\s*|\n\s*)git\s+(?:-C\s+\S+\s+)?commit\b[^\n]*?-m\s+([\"'])(.*?)\1", cmd, re.S)
    return m.group(2) if m else ""


def _receipt_problems(tool, inp, transcript):
    import receipts
    if tool in ("Write", "Edit"):
        fp = inp.get("file_path", "")
        if not fp.lower().endswith(PROSE_EXT) or _under(fp, PROSE_EXEMPT):
            return []
        sents, mode = _new_sentences(tool, inp), "file"
        # a decision record is reasoning, not a published claim: its facts (numbers, quotes, absences,
        # "I checked") are still checked, but absolutes and relative time words are not, so the record
        # does not fill up with reflexive judgment receipts
        try:
            if _under(fp, [json.load(open(CRITERIA, encoding="utf-8")).get("record_dir", "")]):
                mode = "chat"
        except (OSError, ValueError):
            pass
        side = fp + ".receipts.json"
        extra = json.load(open(side, encoding="utf-8")) if os.path.exists(side) else []
    elif tool == "Bash":
        cmd = inp.get("command", "")
        msg = _commit_message(cmd)
        # a post or reply sent from the shell is outward text too (2026-12-20: Moltbook replies went out
        # through engage.py with no claim check); check the text after the script name
        try:
            out_pats = json.load(open(CRITERIA, encoding="utf-8"))["scopes"]["outward"].get("bash", [])
        except (OSError, ValueError, KeyError):
            out_pats = []
        for pat in out_pats:
            m = re.search(pat, cmd)
            if m and not msg:
                # the text sits inside a shell double-quoted argument, so its own quotes arrive as \"
                msg = cmd[m.end():].replace('\\"', '"')
        if not msg:
            return []
        sents, mode, extra = receipts.sentences(msg), "chat", []
    else:
        return []
    if not sents:
        return []
    ev = " ".join(receipts.evidence(t) for t in transcript)
    return receipts.check_sentences(sents, mode, ev, receipts.registry() + extra)


def _transcripts(payload):
    """Evidence sources. Inside a subagent, transcript_path is the MAIN session's transcript, so what the
    subagent fetched would not count (found 2026-12-20: a research agent needed ~190 manual receipts).
    Add the subagent's own transcript: agent_transcript_path if given, else <session>/subagents/agent-<id>.jsonl."""
    main = payload.get("transcript_path", "")
    out = [main]
    if payload.get("agent_transcript_path"):
        out.append(payload["agent_transcript_path"])
    elif payload.get("agent_id") and main:
        out.append(os.path.join(main[:-len(".jsonl")] if main.endswith(".jsonl") else main,
                                "subagents", f"agent-{payload['agent_id']}.jsonl"))
    return out


# ------------------------------------------------------------------ 2b. a new rule joins the circuit at birth
def _unplaced_new_rule(tool, inp):
    """A NEW rule-type memory file (feedback, primitive, protocol, principle) must already be placed:
    listed in a criterion's "from" in criteria.json, or excluded with a reason in rules-map.json."""
    fp = inp.get("file_path", "")
    if tool != "Write" or os.path.exists(fp) or "/memory/" not in _p(fp) or not fp.endswith(".md"):
        return None
    sys.path.insert(0, os.path.join(HOME, ".claude", "circuit"))
    import coverage
    if coverage.rule_type(inp.get("content", "")) not in coverage.RULE_TYPES:
        return None
    stem = os.path.basename(fp)[:-3]
    if stem in coverage.placements():
        return None
    return (f"[CIRCUIT] New rule '{stem}' has no place in the decision circuit. A primitive is a criterion, "
            "not just a note: add the stem to the 'from' list of the criterion it belongs to in "
            "~/.claude/circuit/criteria.json (or a new criterion), or exclude it with a reason in "
            "rules-map.json, then write it.")


# ------------------------------------------------------------------ 2c. a commit after a refused edit
EDIT_TOOLS = ("Write", "Edit", "MultiEdit", "NotebookEdit")


def _commit_after_failed_edit(tool, inp, transcript, tool_use_id=None):
    """Tool calls in one batch run on after a refusal, so a commit can ship without the edit it was meant to
    carry (2026-12-20, twice: JARVIS ed2484ac went out without its registry note), and a later edit can record
    an earlier one that never landed (the same day, a state-log row for a refused SKB edit). Deny a git commit
    or a file edit when a file edit earlier in the same assistant message came back as an error."""
    is_commit = tool == "Bash" and re.search(r"(?:^|[;&|]\s*|\n\s*)git\s+(?:-C\s+\S+\s+)?commit\b",
                                             inp.get("command", ""))
    if not is_commit and tool not in EDIT_TOOLS:
        return None
    if not transcript or not os.path.exists(transcript):
        return None
    with open(transcript, "rb") as f:
        f.seek(0, 2)
        f.seek(max(0, f.tell() - 2_000_000))
        lines = f.read().decode("utf-8", "replace").splitlines()
    rows = []
    for line in lines:
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue
    # The batch is the assistant message holding THIS call. Its entry can be missing when the hook runs; the
    # newest message is then the previous one, and guessing refused a retry of a refused edit (2026-12-20).
    # No entry for this call's id: stay silent rather than block the retry the deny text asks for.
    mid = next(((r.get("message") or {}).get("id") for r in reversed(rows) if r.get("type") == "assistant"
                and any(isinstance(b, dict) and b.get("id") == tool_use_id
                        for b in (r.get("message") or {}).get("content") or [])), None) if tool_use_id else None
    if not mid:
        return None
    edits = {b.get("id"): (b.get("input") or {}).get("file_path", "?") for r in rows
             if r.get("type") == "assistant" and (r.get("message") or {}).get("id") == mid
             for b in (r.get("message") or {}).get("content") or [] if isinstance(b, dict)
             and b.get("type") == "tool_use" and b.get("name") in EDIT_TOOLS}
    failed = [edits[b.get("tool_use_id")] for r in rows if r.get("type") == "user"
              for b in ((r.get("message") or {}).get("content") or []) if isinstance(b, dict)
              and b.get("type") == "tool_result" and b.get("tool_use_id") in edits and str(b.get("is_error")).lower() == "true"]
    if not failed:
        return None
    what = "this commit would ship without it" if is_commit else "this edit may depend on it"
    return (f"[CIRCUIT] An edit in this same batch was refused, so {what}: "
            + ", ".join(os.path.basename(p) for p in failed) + ". Fix that edit first, then retry in a separate step.")


# ------------------------------------------------------------------ 3. line endings
def _line_ending_problem(tool, inp):
    if tool != "Bash":
        return None
    cmd = inp.get("command", "")
    if TEXT_WRITE.search(cmd) and "newline=" not in cmd:
        return ("[CIRCUIT] Python text-mode write without newline=: on this machine it turns every LF "
                "into CRLF (missed 2026-10-20, 2026-11-17, 2026-12-20). Add newline='' (or '\\n'), "
                "write bytes, or use the Edit tool.")
    return None


# ------------------------------------------------------------------ main
def _deny(reason):
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse",
                                             "permissionDecision": "deny",
                                             "permissionDecisionReason": reason}}))


def main():
    try:
        payload = json.loads(sys.stdin.buffer.read().decode("utf-8", errors="replace") or "{}")
    except ValueError:
        return
    if os.path.exists(OFF) or payload.get("hook_event_name") != "PreToolUse":
        return
    tool, inp = payload.get("tool_name", ""), payload.get("tool_input") or {}
    transcript = payload.get("transcript_path", "")
    try:
        cfg = json.load(open(CRITERIA, encoding="utf-8"))
        reasons = []
        le = _line_ending_problem(tool, inp)
        if le:
            reasons.append(le)
        nr = _unplaced_new_rule(tool, inp)
        if nr:
            reasons.append(nr)
        ce = _commit_after_failed_edit(tool, inp, transcript, payload.get("tool_use_id"))
        if ce:
            reasons.append(ce)
        scopes = _scopes(tool, inp, cfg)
        if scopes:
            missing, why = _record_problems(cfg, _required(cfg, scopes))
            if missing:
                reasons.append(_decision_deny_text(cfg, scopes, missing, why))
        rp = _receipt_problems(tool, inp, _transcripts(payload))
        if rp:
            reasons.append("[CIRCUIT] Claims without receipts (add evidence with "
                           "`python ~/.claude/bin/receipts.py add|judge ...`, or reword):\n"
                           + "\n".join("  - " + p for p in rp[:10]))
        _log({"tool": tool, "target": inp.get("file_path") or inp.get("command", "")[:120],
              "verdict": "deny" if reasons else "pass", "reasons": [r[:200] for r in reasons]})
        if reasons:
            _deny("\n\n".join(reasons))
    except Exception as e:  # fail open, loud
        sys.stderr.write(f"circuit.py internal error (action allowed): {type(e).__name__}: {e}\n")
        _log({"tool": tool, "verdict": "error-open", "error": f"{type(e).__name__}: {e}"})


if __name__ == "__main__":
    main()
