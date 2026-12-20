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
def _is_decision(tool, inp, cfg):
    acts = cfg.get("decision_actions", {})
    if tool in ("Write", "Edit"):
        fp = inp.get("file_path", "")
        if _under(fp, acts.get("exempt_under", [])):
            return False
        if _under(fp, acts.get("any_write_to", [])):
            return True
        if tool == "Write" and not os.path.exists(fp) and _under(fp, acts.get("new_file_under", [])):
            return True
    if tool == "Bash":
        cmd = inp.get("command", "")
        return any(re.search(p, cmd) for p in acts.get("bash_patterns", []))
    return False


def _record_problems(cfg):
    d = os.path.expanduser(cfg.get("record_dir", "~/.claude/circuit/decisions"))
    fresh = cfg.get("fresh_minutes", 180) * 60
    files = [f for f in glob.glob(os.path.join(d, "*.md")) if time.time() - os.path.getmtime(f) <= fresh]
    if not files:
        return None, [f"no decision record in the last {cfg.get('fresh_minutes', 180)} minutes"]
    newest = max(files, key=os.path.getmtime)
    text = open(newest, encoding="utf-8").read()
    answers = dict(re.findall(r"^\s*-\s*([\w-]+):\s*(.+)$", text, re.M))
    need = cfg.get("min_answer_chars", 12)
    missing = [c["id"] for c in cfg["criteria"] if len(answers.get(c["id"], "").strip()) < need]
    return newest, ([f"record {os.path.basename(newest)} does not answer: {', '.join(missing)}"] if missing else [])


def _decision_deny_text(cfg, problems):
    qs = "\n".join(f"  - {c['id']}: {c['q']}" for c in cfg["criteria"])
    return ("[CIRCUIT] This action carries a decision, so it goes through the criteria first. "
            + "; ".join(problems)
            + f".\nWrite a record in {cfg.get('record_dir')} (one file per decision) with a line "
              f"'- <id>: <answer>' for every criterion:\n{qs}")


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
    m = re.search(r"<<\s*'?(\w+)'?\s*\n(.*?)\n\1\b", cmd, re.S)
    if m and re.search(r"git\s+commit", cmd):
        return m.group(2)
    m = re.search(r"git\s+commit[^\n]*?-m\s+([\"'])(.*?)\1", cmd, re.S)
    return m.group(2) if m else ""


def _receipt_problems(tool, inp, transcript):
    import receipts
    if tool in ("Write", "Edit"):
        fp = inp.get("file_path", "")
        if not fp.lower().endswith(PROSE_EXT) or _under(fp, PROSE_EXEMPT):
            return []
        sents, mode = _new_sentences(tool, inp), "file"
        side = fp + ".receipts.json"
        extra = json.load(open(side, encoding="utf-8")) if os.path.exists(side) else []
    elif tool == "Bash":
        msg = _commit_message(inp.get("command", ""))
        if not msg:
            return []
        sents, mode, extra = receipts.sentences(msg), "chat", []
    else:
        return []
    if not sents:
        return []
    return receipts.check_sentences(sents, mode, receipts.evidence(transcript), receipts.registry() + extra)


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
        if _is_decision(tool, inp, cfg):
            rec, probs = _record_problems(cfg)
            if probs:
                reasons.append(_decision_deny_text(cfg, probs))
        rp = _receipt_problems(tool, inp, transcript)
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
