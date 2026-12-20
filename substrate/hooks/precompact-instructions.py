#!/usr/bin/env python3
"""precompact-instructions.py - PreCompact hook: tell the compaction summarizer what to keep verbatim.

Claude Code uses a PreCompact hook's stdout as instructions for the compaction summary (hooks docs, read
2026-12-20; cap 10,000 characters per hook). Our PreCompact hooks printed nothing, so the summary was written
with no guidance. Research items 1.3 and 1.4 (agentic-architecture-2026-12-20): the first summary drops about
a third of a task's anti-cheating rules, how-to-work instructions are dropped far more than specs, and
faithful compaction quotes rather than rephrases. The standing rules are re-injected after compaction by
compact-constraints.py, so this asks the summary to spend its space on what only the conversation holds.
Always exits 0: it must never block a compaction.
"""

TEXT = """When writing the summary, keep these verbatim (quote them; do not paraphrase):
1. Every instruction, correction or rule Will gave in this conversation about how to work, with his exact words.
2. The current task, what counts as done, and the path of its decision record in ~/.claude/circuit/decisions/.
3. What was tried and failed, and why, so it is not retried.
4. Exact file paths, commit hashes, test totals and numbers.
Do not restate the standing rules in ~/.claude/circuit/constraints.md; they are re-injected after compaction."""

if __name__ == "__main__":
    print(TEXT)
