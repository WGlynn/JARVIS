"""Universal contract tests across ALL Python hooks.
Per #2 audit suggestion: each hook has well-defined JSON-in/JSON-out contract.
This file parametrizes the contract over every *.py hook discovered automatically.

What's tested universally:
- empty payload → fail-quiet (no crash, valid JSON or empty)
- malformed payload → fail-quiet
- valid no-match payload → silent {} output
- non-zero exit codes are forbidden

Per-hook behavioral tests live in test_hook_contract.py (representative samples).

DUPLICATION NOTE (2026-06 refactor finding): the stdin-parse boilerplate
(`try: json.load(sys.stdin) except: ...`) is duplicated across 34 hooks in ~5
deliberate variants (silent '{}' gate-exit / continue-with-empty-payload for
SessionStart loaders / sys.exit(0) / stderr diagnostics). The variants encode
per-event semantics, and hooks must stay standalone (no cross-file imports),
so the duplication is load-bearing. The invariants that actually matter are
enforced HERE instead: fail-quiet on empty/malformed/invalid/hostile-shape
input, JSON-or-empty stdout, bounded output. Drift in any copy fails these
parametrized tests, not a sync script.
"""
import json
import subprocess
import sys
from pathlib import Path

import pytest

HOOKS_DIR = Path(__file__).parent.parent

# Network-touching hooks excluded by name
SKIP = {
    "phone-ping.py",  # makes external API calls
}

# CLI utilities that live in the hooks dir but are NOT stdin-JSON hooks.
# They are argv-driven (and some have side effects or make API calls), so the
# universal JSON-in/JSON-out contract does not apply to them.
CLI_TOOLS = {
    "chain.py",  # session-chain CLI: `chain.py append|checkpoint|finalize|...`
    "replay-proposal.py",  # argparse CLI, requires session_id, replays via LLM API
    "memory-exporter.py",  # manual/scheduled exporter; running it writes MEMORY_EXPORT.json
    # Checked 2026-12-28 against the live settings.json: none of these is registered as a hook.
    "chain-drive-manifest.py",  # writes the Drive attestation manifest
    "crash-recovery-backtest.py",  # scheduled backtest of the recovery path
    "handoff-chain.py",  # handoff chain CLI
    "jarvis-bot-errors.py",  # reader for the bot's error feed
    "jarvis-bot-inbox.py",  # reader for the bot's inbox
    "jarvis-bot-keeper.py",  # long-running watchdog that restarts the bot
    "obsidian-vault-view.py",  # renders the notes as an Obsidian vault
    "rebuild-index.py",  # recovery tool for the session chain index
    "session-receipt.py",  # writes one receipt, takes arguments
    "story-mode-reweight.py",  # reweights the story-mode corpus
    "wait-session-request.py",  # blocks until a chat request arrives
}

# SessionStart and PreCompact hooks may print plain text: Claude Code adds it to the context as is.
# These still have to exit 0 on bad input; only the JSON-output rule does not apply to them.
PLAIN_TEXT_HOOKS = {
    "autosave-daemon-witness-check.py",
    "chain-liveness-check.py",
    "crash-backtest-witness-check.py",
    "index-budget-witness.py",
    "integrity-attest.py",
    "jarvis-tg-feed.py",
    "os-task-freshness-witness.py",
    "precompact-instructions.py",
    "wwwd-correction-capture-witness.py",
}

# Hooks that import a module kept out of this repo because it carries private keywords.
# Skipped, with the reason shown, on a machine that does not have it.
NEEDS_PRIVATE_MODULE = {"api-death-shield.py": Path.home() / ".claude" / "bin" / "leak_patterns.py"}


def discover_hooks() -> list[Path]:
    """Discover hooks by convention.
    - Files starting with `_` are utility/helper modules (e.g., `_telemetry.py`, `_telemetry_rotate.py`), not hooks.
    - Files ending `.test.py` are self-test scripts (e.g., `proposal-scraper.test.py`), not hooks.
    - Explicit SKIP set for network-touching hooks; CLI_TOOLS for argv-driven utilities.
    Class-eliminates 'new utility file accidentally tested as a hook' regression."""
    out = []
    for p in HOOKS_DIR.glob("*.py"):
        if p.name.startswith("_"):
            continue
        if p.name.endswith(".test.py"):
            continue
        if p.name in SKIP or p.name in CLI_TOOLS:
            continue
        out.append(p)
    return sorted(out)


def run_hook(hook_path: Path, payload_str: str, timeout: int = 10) -> tuple[int, str, str]:
    """Returns (returncode, stdout, stderr)."""
    needed = NEEDS_PRIVATE_MODULE.get(hook_path.name)
    if needed is not None and not needed.exists():
        pytest.skip(f"{hook_path.name} needs {needed.name}, which is private and not in this repo")
    result = subprocess.run(
        [sys.executable, str(hook_path)],
        input=payload_str,
        capture_output=True,
        text=True,
        encoding="utf-8",  # hooks emit UTF-8; Windows default cp1252 kills the reader thread
        errors="replace",
        timeout=timeout,
    )
    return result.returncode, result.stdout, result.stderr


@pytest.fixture(scope="module")
def all_hooks():
    hooks = discover_hooks()
    assert len(hooks) >= 20, f"Expected ≥20 hooks discovered, got {len(hooks)}"
    return hooks


@pytest.mark.parametrize("hook_name", [h.name for h in discover_hooks()])
def test_hook_empty_payload_fails_quiet(hook_name):
    """Every hook must return 0 + valid JSON (or empty) on empty input."""
    hook_path = HOOKS_DIR / hook_name
    rc, stdout, stderr = run_hook(hook_path, "")
    assert rc == 0, f"{hook_name} returned {rc} on empty: stderr={stderr[:200]}"
    out = stdout.strip()
    if out and hook_name not in PLAIN_TEXT_HOOKS:
        try:
            json.loads(out)
        except json.JSONDecodeError as e:
            pytest.fail(f"{hook_name} emitted invalid JSON: {e}; output={out[:200]}")


@pytest.mark.parametrize("hook_name", [h.name for h in discover_hooks()])
def test_hook_malformed_payload_fails_quiet(hook_name):
    """Garbage payload must not crash."""
    hook_path = HOOKS_DIR / hook_name
    rc, stdout, stderr = run_hook(hook_path, '{"garbage":true,"tool_input":"not-a-dict"}')
    assert rc == 0, f"{hook_name} crashed on garbage: rc={rc} stderr={stderr[:200]}"


@pytest.mark.parametrize("hook_name", [h.name for h in discover_hooks()])
def test_hook_invalid_json_fails_quiet(hook_name):
    """Non-JSON stdin must not crash."""
    hook_path = HOOKS_DIR / hook_name
    rc, stdout, stderr = run_hook(hook_path, "this is not json {{{")
    assert rc == 0, f"{hook_name} crashed on non-JSON: rc={rc} stderr={stderr[:200]}"


# Payload-shape matrix: valid JSON objects whose sub-objects have hostile types.
# tool_name IS set so hooks route past their early-return into the extraction
# path — the 2026-06 baseline bug class (tool_input as str crashed three gates
# with AttributeError) only fires on that path. Tests-enforced contract: this
# is the standalone-safe substitute for a shared parse helper (cross-file
# imports would break the hooks' standalone-execution constraint).
HOSTILE_SHAPE_PAYLOADS = [
    '{"tool_name": "Write", "tool_input": "not-a-dict"}',
    '{"tool_name": "Edit", "tool_input": [1, 2, 3], "tool_response": "nope"}',
]


@pytest.mark.parametrize("hook_name", [h.name for h in discover_hooks()])
def test_hook_hostile_subobject_shapes_fail_quiet(hook_name):
    """tool_input/tool_response of the wrong TYPE (valid JSON, hostile shape)
    must not crash any hook, even when tool_name routes into the extraction path."""
    hook_path = HOOKS_DIR / hook_name
    for payload_str in HOSTILE_SHAPE_PAYLOADS:
        rc, stdout, stderr = run_hook(hook_path, payload_str)
        assert rc == 0, (
            f"{hook_name} crashed on hostile shape {payload_str}: rc={rc} stderr={stderr[:200]}"
        )
        out = stdout.strip()
        if out and hook_name not in PLAIN_TEXT_HOOKS:
            try:
                json.loads(out)
            except json.JSONDecodeError as e:
                pytest.fail(f"{hook_name} emitted invalid JSON on hostile shape: {e}; output={out[:200]}")


@pytest.mark.parametrize("hook_name", [h.name for h in discover_hooks()])
def test_hook_no_unbounded_output(hook_name):
    """Hook output must be reasonable size (<100KB)."""
    hook_path = HOOKS_DIR / hook_name
    rc, stdout, _ = run_hook(hook_path, "{}")
    assert len(stdout) < 100_000, f"{hook_name} emitted {len(stdout)} bytes on empty input"


# ============ Schema-shape validation (class-eliminates emit-mismatch) ============

PRETOOL_SHAPE_HOOKS = {
    "coordination-mechanism-gate.py", "wwwd-gate.py", "hiero-gate.py",
    "research-before-capability-claim-gate.py", "em-dash-augmentation-gate.py",
    "time-logic-gate.py", "directive-verb-action-class-gate.py",
    "jarvis-design-goal-gate.py", "entity-context-cross-reference.py",
    "conflict-detector.py", "partner-draft-formalize-gate.py",
    "partner-architecture-load-gate.py", "post-generation-recall.py",
    "thread-resume-detector.py", "atomic-reflection-gate.py",
}

STOP_SHAPE_HOOKS = {
    "autonomous-continue.py", "wwwd-correction-detector.py",
    "post-generation-reflect.py", "decision-capture.py",
    "self-review-gate.py",
}


def _emits_pretool_shape(payload_str: str, hook_name: str) -> bool:
    """When a hook surfaces, must use {hookSpecificOutput:{hookEventName,additionalContext}}
    NOT {decision:'block',reason:...}. PRETOOL_SHAPE_HOOKS must satisfy this."""
    hook_path = HOOKS_DIR / hook_name
    rc, stdout, _ = run_hook(hook_path, payload_str)
    if not stdout.strip() or stdout.strip() == "{}":
        return True  # silent is always valid
    try:
        out = json.loads(stdout)
    except Exception:
        return False
    if "decision" in out and out.get("decision") == "block":
        return False  # Stop-shape emitted from a PreTool hook
    return True


def _emits_stop_shape(payload_str: str, hook_name: str) -> bool:
    """Stop-event hooks may emit `{}` (silent) or `{decision:'block',reason:...}`.
    Must NOT use `hookSpecificOutput.additionalContext` (schema rejects per [P·stop-event-schema-restriction])."""
    hook_path = HOOKS_DIR / hook_name
    rc, stdout, _ = run_hook(hook_path, payload_str)
    if not stdout.strip() or stdout.strip() == "{}":
        return True
    try:
        out = json.loads(stdout)
    except Exception:
        return False
    if "hookSpecificOutput" in out:
        return False  # PreTool-shape emitted from a Stop hook
    return True


@pytest.mark.parametrize("hook_name", sorted(PRETOOL_SHAPE_HOOKS))
def test_pretool_hooks_emit_pretool_shape(hook_name):
    if not (HOOKS_DIR / hook_name).exists():
        pytest.skip(f"{hook_name} not present in this checkout")
    assert _emits_pretool_shape("{}", hook_name), \
        f"{hook_name} emitted Stop-shape from a PreToolUse hook"


@pytest.mark.parametrize("hook_name", sorted(STOP_SHAPE_HOOKS))
def test_stop_hooks_emit_stop_shape(hook_name):
    if not (HOOKS_DIR / hook_name).exists():
        pytest.skip(f"{hook_name} not present in this checkout")
    assert _emits_stop_shape("{}", hook_name), \
        f"{hook_name} emitted PreTool-shape from a Stop hook (forbidden per [P·stop-event-schema-restriction])"
