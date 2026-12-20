# The decision circuit

Primitives are not a library the agent searches when one seems relevant. They are a checklist every choice runs through. The operator's words on 2026-12-20, verbatim: "my intendned deisgn was always a circuit gates of primitives that decisions must go through", and "its not about rememmbering the right primitive, its about them being used as criteria checlist for choices".

The failure that made this concrete: a fix for a recurring error class (summaries of accurate logs that came out wrong) was first built for one channel. The rule to generalize already existed as a memory note. Nothing in the decision path ran it, because it had to be remembered to be applied.

## How it works

Decisions become actions through tools, so the gates sit on the tools.

| Channel | Gate | What it checks |
|---|---|---|
| Creating a mechanism, rewiring the harness, changing consensus code, committing | `hooks/circuit.py` (PreToolUse) | A fresh decision record answers every criterion in `criteria.json` |
| Any new sentence written to a prose file, any commit message | `hooks/circuit.py` | Its facts are in what the session saw, or carry a receipt |
| Python text-mode writes in shell commands | `hooks/circuit.py` | Line endings are preserved |
| Chat replies | `hooks/self-review-gate.py` (Stop) | The same claim check, run at the end of the turn |

The criteria live in one data file, `criteria.json`. Adding a primitive to the circuit is one entry, not a new hook. Each criterion names the primitives it carries.

Criteria are scoped to the kind of decision: core (every decision), mechanism, code, harness, outward, research, ship, delegate, loop and reply. An action answers the core criteria plus those of each scope it touches, so a partner draft gets the outward questions and a consensus edit gets the mechanism ones. The whole rule corpus in memory is placed: `rules-map.json` maps each rule to a criterion or to a reason it was left out, `coverage.py` audits that, and the gate refuses to create a new rule that has no place. Rules whose names are not public are counted in the public copy, not named (`publish.py`).

A decision record is a short markdown file with one line per criterion, `- <id>: <answer>`. The first one, for building this circuit, is in `decisions/`.

Claim evidence is read from the session transcript: tool results, the operator's messages and hook output. The agent's own text is excluded, so it cannot cite itself. Anything else needs a receipt from `scripts/receipts.py`: a source file and a quote that is found in it, or a written judgment.

The first file the circuit checked was this README. It refused it seven times over. One of those was a real error: the two quotes above had been tidied (typos fixed) inside quotation marks, which made them misquotes.

## What it does not do

- It checks that every criterion has an answer, not that the answer is good. A hollow record passes; the records are kept so they can be audited.
- A real quote or number that does not support the sentence it sits in still passes.
- Numbers of 12 and under are not checked.
- There is no hook before chat text is shown, so the chat check corrects in the same turn rather than preventing.
- A file copied with a shell command skips the write gate.
- An internal error lets the action through, loudly, so a bug cannot block every write.

Every verdict is appended to a log, so how often each primitive changes a decision can be measured rather than assumed.
