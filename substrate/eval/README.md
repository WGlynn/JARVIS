# Harness eval

Replays the failures logged in [`FAILURE-MODES.md`](../../FAILURE-MODES.md) against the live hooks, to learn whether a gate changes outcomes rather than assuming it does because it fires.

- `cases.json`: one or more cases per entry, each with a control the harness must allow, so false blocks are counted alongside misses. Expectations come from the entries, not from running the hooks. A `known_gap` case is one the current harness is expected to miss; the report says when that changes.
- `harness_eval.py`: the runner. Hook cases send a synthetic PreToolUse payload to every PreToolUse hook settings.json registers for that tool, each run in a fresh sandbox home so decision records and logs stay out of the live files. Nothing in a payload is executed. Other case types call one function (only if its module does nothing on import, FM-015), scan scripts for actions on import, read what the newest boot actually delivered (FM-007), or check that every registered hook script sits where the decision circuit gates edits.
- Ablation is computed, not re-run: every PreToolUse hook sees the same payload and any deny blocks, so removing a hook reopens a case only when it was the sole hook that denied.
- `LAST-RUN.md`: the latest report.

Limits: Stop, SessionStart and prompt hooks are never run (several commit, push or rewrite state). The payloads are minimal, so advisory gates with size thresholds are not exercised; a quiet hook in the report is untested, not useless. Hooks that read memory through the home folder see an empty sandbox. Nine entries have no deterministic case yet; the report lists them with the reason.

Run: python harness_eval.py (or --only FM-016). Exit 0 when every case meets its expectation.
