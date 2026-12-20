#!/usr/bin/env python3
"""
self-review-gate.py

Stop-event hook. Fires at the end of every assistant turn. Audits the
turn's work against a checklist of known failure-class signals and
BLOCKS the Stop (forces continuation with a self-correction context)
if any fire.

Eliminates the class of failures where the agent finishes a turn that
the user has to step in and correct. The audit list grows as new
failure classes get caught.

Source primitive: memory/feedback_self-review-before-handing-back.md

2026-11-17 fix (meta-stack audit D#51). Before this, 2 of the 3 checks could
not fire and the third fired only on false positives:
  - the "user text" was the last type:user entry, which after any tool call
    is a tool_result (empty) or an automation prompt (cron "type: ...",
    <task-notification>, a compaction summary);
  - the action list was reset at every type:user entry, so at Stop it held
    only tool calls after the last tool result (none);
  - the whole transcript (up to 88 MB) was parsed on every Stop.
Now: read the last TAIL_BYTES only; walk back to the last REAL Will prompt
(text, not a tool_result, not isMeta, not automation); collect every tool
call and text block after it; skip when stop_hook_active (so the gate blocks
at most once per turn). The lazy-deny check also now requires an actual
denial phrase (LAZY_DENY_PATTERNS) in the turn's text, as its name and
docstring always said; without that, every pasted URL in a turn with no
WebSearch would block.
"""
import json
import os
import re
import sys


# Checks to run against the just-completed turn. Each check returns
# (fired: bool, reason: str). Each check has access to the most recent
# user message and the agent's tool-use trail from the transcript.

IMPL_DIRECTIVE_VERBS = re.compile(
    r"\b(work on|implement|wire|ship|build|fix|patch|deploy|hook|gate|"
    r"deepen|depth|improve|enhance|harden|tighten|add (a |the )?(hook|gate|primitive|mechanism|rule)|"
    r"sync|merge|consolidate|unify|migrate|eliminate|substrate work)\b",
    re.IGNORECASE,
)

LAZY_DENY_PATTERNS = re.compile(
    r"\b(I don't (have|know)|I haven't (heard|seen)|I'm not (familiar|sure)|"
    r"I don't have (a |any )?(record|information|data) (of|about|on))\b",
    re.IGNORECASE,
)

IMPLEMENTATION_PATH_RE = re.compile(
    r"\.(py|sol|ts|tsx|js|jsx|rs|toml)$"
    r"|/hooks/[^/]+"
    r"|/scripts/[^/]+"
    r"|/memory/(primitive|feedback|project|reference)_[^/]+\.md$"
    r"|/cron-prompts/[^/]+"
    r"|settings\.json$",
    re.IGNORECASE,
)

ESSAY_PATH_RE = re.compile(
    r"/jarvis-monorepo/[0-9]{2}-[^/]+/[^/]+\.md$"
    r"|/jarvis-monorepo/papers/[^/]+\.md$"
    r"|/desktop/[^/]*medium[-_]"
    r"|/desktop/[^/]*paper[-_.]"
    r"|/desktop/[^/]*essay[-_.]",
    re.IGNORECASE,
)


TAIL_BYTES = 2_000_000

# User-turn text written by automation, not by Will.
_AUTOMATION_PREFIXES = (
    "type: ",
    "<task-notification",
    "Stop hook feedback",
    "This session is being continued",
    "Job-hunt inbox check",
    "Autonomous continue",
    "<command-",
    "<local-command-",
    "Caveat: The messages below were generated",
)
_CRON_POINTER_RE = re.compile(r"(?m)^\s*type:\s*[a-z0-9][a-z0-9-]+\s*$")


def read_transcript(path, max_bytes=TAIL_BYTES):
    """Parsed entries from the last max_bytes of the JSONL transcript."""
    if not path or not os.path.exists(path):
        return []
    try:
        with open(path, "rb") as fh:
            fh.seek(0, 2)
            size = fh.tell()
            start = max(0, size - max_bytes)
            fh.seek(start)
            data = fh.read()
    except OSError:
        return []
    lines = data.decode("utf-8", errors="replace").splitlines()
    if start > 0 and lines:
        lines = lines[1:]  # first line may be a cut record
    out = []
    for l in lines:
        if not l.strip():
            continue
        try:
            out.append(json.loads(l))
        except ValueError:
            continue
    return out


def _user_text(obj):
    content = obj.get("message", {}).get("content", "")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return " ".join(b.get("text", "") for b in content
                        if isinstance(b, dict) and b.get("type") == "text")
    return ""


def is_real_user_prompt(obj):
    """A type:user entry that Will typed: has text, is not a tool_result,
    not a harness meta entry, not a cron / notification / summary / hook prompt."""
    if obj.get("type") != "user" or obj.get("isMeta") or obj.get("isCompactSummary"):
        return False
    text = _user_text(obj)
    if not text.strip():
        return False  # tool_result entries carry no text blocks
    if text.lstrip().startswith(_AUTOMATION_PREFIXES):
        return False
    if "<task-notification>" in text:
        return False
    return not _CRON_POINTER_RE.search(text[:300])


def find_turn_start(transcript):
    """Index of the last real Will prompt in the transcript tail, or -1."""
    for i in range(len(transcript) - 1, -1, -1):
        if is_real_user_prompt(transcript[i]):
            return i
    return -1


def find_last_user_text(transcript):
    i = find_turn_start(transcript)
    return _user_text(transcript[i]) if i >= 0 else ""


def collect_turn(transcript, start):
    """(actions, texts) for every assistant entry after index start. actions is
    a list of (tool_name, file_path_or_query); texts is the assistant text blocks."""
    actions, texts = [], []
    if start < 0:
        return actions, texts
    for obj in transcript[start + 1:]:
        if obj.get("type") != "assistant":
            continue
        content = obj.get("message", {}).get("content", [])
        if not isinstance(content, list):
            continue
        for block in content:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "tool_use":
                inp = block.get("input", {}) or {}
                path = inp.get("file_path", "") or inp.get("path", "") or inp.get("query", "")
                actions.append((block.get("name", ""), path))
            elif block.get("type") == "text":
                texts.append(block.get("text", ""))
    return actions, texts


def check_claim_receipts(texts, transcript_path):
    """Chat channel of the decision circuit (2026-12-20, hooks/circuit.py covers files and commits).
    Facts in this turn's replies (numbers, quotes, dates, claims of absence or of having checked) must be
    in what the session saw (tool results, Will's messages, hook output) or carry a receipt. Same checker
    as every other channel (~/.claude/bin/receipts.py). Fails open on any internal error."""
    if not texts or os.path.exists(os.path.join(os.path.expanduser("~"), ".claude", "state", "circuit.off")):
        return False, ""
    try:
        sys.path.insert(0, os.path.join(os.path.expanduser("~"), ".claude", "bin"))
        import receipts
        probs = receipts.check_sentences(receipts.sentences("\n\n".join(texts)), "chat",
                                         receipts.evidence(transcript_path), receipts.registry())
    except Exception as e:
        sys.stderr.write(f"self-review-gate: claim receipts skipped ({type(e).__name__}: {e})\n")
        return False, ""
    if not probs:
        return False, ""
    return True, ("CLAIMS WITHOUT RECEIPTS in this turn's replies. For each: find where you saw it and "
                  "add a receipt (`python ~/.claude/bin/receipts.py add \"<claim words>\" <file> "
                  "\"<verbatim quote>\"`, or `judge` for a judgment), or send a short correction to Will "
                  "that fixes or withdraws it:\n" + "\n".join("    " + p for p in probs[:10]))


def collect_recent_turn_actions(transcript):
    """Back-compat wrapper: tool calls since the last real Will prompt."""
    return collect_turn(transcript, find_turn_start(transcript))[0]


def check_implementation_directive_essay_response(user_text, actions):
    """Will-corrected pattern: user asked for implementation, agent shipped essays."""
    if not user_text:
        return False, ""
    if not IMPL_DIRECTIVE_VERBS.search(user_text):
        return False, ""
    # Count essay-class writes vs implementation-class writes
    essay_writes = 0
    impl_writes = 0
    for tool, path in actions:
        if tool not in ("Write", "Edit", "NotebookEdit"):
            continue
        norm = path.replace("\\", "/").lower()
        if IMPLEMENTATION_PATH_RE.search(norm):
            impl_writes += 1
        elif ESSAY_PATH_RE.search(norm):
            essay_writes += 1
    if essay_writes >= 2 and impl_writes == 0:
        return True, (
            f"You shipped {essay_writes} essay-class artifact(s) and 0 implementation-class "
            f"artifacts this turn. The user directive parses as implementation: "
            f"'{user_text[:120]}...'. Per [F·work-on-layer-means-implementation-not-essay], "
            f"essays describe the work; they are not the work. Ship at least one .py / .sol "
            f"/ memory/primitive_*.md / cron-prompts/* / settings.json edit before handing "
            f"back, or explicitly justify why essays alone are the right response."
        )
    return False, ""


def check_lazy_deny_without_search(user_text, actions, assistant_texts=None):
    """Will-corrected pattern: 'I don't know' / 'no record' without WebSearch attempt
    when user surfaced an external claim."""
    # Heuristic: if user message contains a named handle, URL, product name, or
    # dated claim, AND the agent ships a denial without a WebSearch / WebFetch / gh api call.
    if not user_text:
        return False, ""
    # 2026-11-17: require an actual denial phrase in this turn's text when the
    # texts are known (see module docstring).
    if assistant_texts is not None and not LAZY_DENY_PATTERNS.search("\n".join(assistant_texts)):
        return False, ""
    has_external_claim = bool(re.search(
        r"https?://|@[A-Za-z0-9_-]{3,}|"
        r"\b(announced|released|launched|published|posted|tweeted)\b",
        user_text, re.IGNORECASE
    ))
    if not has_external_claim:
        return False, ""
    tools_used = {tool for tool, _ in actions}
    if "WebSearch" in tools_used or "WebFetch" in tools_used:
        return False, ""
    # Check assistant text outputs for lazy-deny phrases (not just tool calls).
    # The transcript-walk in collect_recent_turn_actions only grabs tool_use blocks;
    # we'd need text blocks too. Simpler: if no search tool was used at all on an
    # external-claim prompt, that itself is a fire condition.
    if "Bash" in tools_used:
        # Bash could have done a gh api call; check the recent commands
        pass
    return True, (
        f"User surfaced an external claim ('{user_text[:120]}...') and this turn ran "
        f"no WebSearch / WebFetch. Per [F·websearch-before-saying-i-dont-know], default "
        f"to verifying via tool call before declining to answer. If you HAVE verified via "
        f"Bash/gh api, ignore this; if not, run the search before handing back."
    )


def check_layer_directive_with_skipped_layers(user_text, actions):
    """Will-corrected pattern: directive mentions multiple layers, agent only touched some."""
    if not user_text:
        return False, ""
    # Detect "layers X, Y, Z" or "layer-X" enumerations
    layer_nums_in_directive = set(re.findall(r"\blayer[- ]?([1-8])\b", user_text, re.IGNORECASE))
    if not layer_nums_in_directive:
        # Catch the "1, 2, 6, 7, 8" pattern too
        if re.search(r"\blayers?\b.*\d+[,\s]+\d+", user_text, re.IGNORECASE):
            layer_nums_in_directive = set(re.findall(r"\b([1-8])\b", user_text))
    if len(layer_nums_in_directive) < 2:
        return False, ""
    # Check which layers got writes this turn
    layers_touched = set()
    for tool, path in actions:
        m = re.search(r"jarvis-monorepo/0([1-8])-", path.lower())
        if m:
            layers_touched.add(m.group(1))
    missing = layer_nums_in_directive - layers_touched
    if missing:
        return True, (
            f"Directive enumerated layers {sorted(layer_nums_in_directive)} but this turn "
            f"only touched layers {sorted(layers_touched)}. Missing: {sorted(missing)}. "
            f"Ship at least one mechanism / hook / primitive into each named layer before "
            f"handing back."
        )
    return False, ""


def main():
    try:
        payload = json.loads(sys.stdin.buffer.read().decode("utf-8", errors="replace") or "{}")
    except (json.JSONDecodeError, ValueError):
        print(json.dumps({}))
        return

    event = payload.get("hook_event_name", "")
    if event != "Stop":
        print(json.dumps({}))
        return
    # This gate blocks. After any Stop-hook block the next Stop arrives with
    # stop_hook_active set; let it end so the gate can never loop.
    if payload.get("stop_hook_active"):
        print(json.dumps({}))
        return

    transcript_path = payload.get("transcript_path", "")
    transcript = read_transcript(transcript_path)
    start = find_turn_start(transcript)
    user_text = _user_text(transcript[start]) if start >= 0 else ""
    actions, texts = collect_turn(transcript, start)

    checks = [
        check_implementation_directive_essay_response(user_text, actions),
        check_lazy_deny_without_search(user_text, actions, texts),
        check_layer_directive_with_skipped_layers(user_text, actions),
        check_claim_receipts(texts, transcript_path),
    ]
    fired = [reason for triggered, reason in checks if triggered]
    if not fired:
        print(json.dumps({}))
        return

    reason = (
        "[SELF-REVIEW GATE] Turn-end audit detected "
        f"{len(fired)} failure-class signal(s). Apply the corrections below, ship "
        "the missing artifacts, then attempt Stop again:\n\n"
        + "\n\n".join(f"- {r}" for r in fired)
    )
    # Block the Stop to force continuation
    print(json.dumps({"decision": "block", "reason": reason}))


if __name__ == "__main__":
    main()
