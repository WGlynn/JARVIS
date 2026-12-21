# JARVIS improvement loop: five axes, one loop shape

Will 2026-12-21, in two messages: "jarvis needs to thrive in multiple dimensions: harness, memory substrate,
protocol, and decentralized network", then "it's like those scoring shape pentagons we gotta max out every angle
to max our aura". The fifth axis, values and identity, is the one LAYERS.md calls uniquely Will's; it closes the
pentagon. The same day Will asked to keep track of efficiency cuts and validity.

## The loop, the same shape on each axis
1. Measure: a script reads the axis's own records and prints the metric. No number from memory.
2. Pick: the worst spot on the axis (Will 2026-06-11: the worst get the attention, improve or remove).
3. Fix: one small change per iteration.
4. Verify both ways: a replay over history (the fix removes the bad cases and loses no good ones), an eval case
   for each direction, and the full harness eval.
5. Record: decision record, registry, JARVIS mirror and commit, memory, a line in the log, and an entry in
   eval/loop/ledger.jsonl with both columns below.

Each iteration reports two numbers, and both have to hold:
- Efficiency: what got cheaper (refusals, tool round trips, tokens, minutes), measured before and after.
- Validity: what stayed correct (real catches kept in the replay, eval result, cases added both ways).
A change that is cheaper but less valid is rejected; a change that is more valid and costlier is fine if stated.

Across axes:
- Never raise one angle by cutting another; less gate friction bought with weaker honesty is a loss.
- Ship each fix with a case proving the real catch still fires.
- State the honest floor with each result.
North star: Will's correction rate on Jarvis decisions (WWWD corpus, 18.7% at the 2026-12-21 boot, trend
improving). Each axis should push it down.

## The five axes (baselines 2026-12-21)

| Axis | Metric | Baseline | Next move |
|---|---|---|---|
| Harness (hooks, gates) | false-positive share and catches per check (bin/gate_scores.py); eval pass rate; hooks no eval case exercises | 97 refusals in about 24 h; eval 39 of 39; 23 hooks quiet in the eval | next false-positive classes: verbless rule phrases, config values flagged as quotes, hedges; cases for quiet hooks |
| Memory substrate | stale facts (memory disagrees with its source of truth); recall (the right rule loads when a choice needs it) | 1,158 local memory files; 1 stale fact found today (a memory note disagreed with the file it names); hindsight: 4 keyword-level contradiction candidates; the pre-registered loader test recovered 0 of 40 | a source-of-truth check: facts in memory notes compared against the file they name (profile.md, facts.json) |
| Protocol (constitution, decision circuit) | rule coverage; answer quality of decision records; amendments ratified | 670 of 670 rules placed; 44 criteria; constitution v0.2 draft, not ratified; gates check that an answer exists, not that it is good | an answer-quality probe: an independent reviewer grades a sample of records as specific or boilerplate |
| Decentralized network | replicas and freshness of public commitments; minds and nodes actually running | handoff chain: local plus one private remote, current; public session-chain commitment 175 days old (height 29,832, 2026-06-29); multi-shard mesh configured, not running | refresh the public commitment; a second backup node. Grows slower on purpose (pre-decentralization sequencing: decentralize after traction) |
| Values and identity | identity test score per model against chance; correction rate | identity test v0 (113 items) scored only on the chat voice's small local model: 47% against 22 to 27% chance; Claude unscored | score Claude on the identity test |

## Log
- 2026-12-21, harness, trial 1. Check: the claim checker's [absolute] flag (36 of 97 refusals). Labels from the
  receipts log showed instructions in prompt files flagged as claims. Fix: receipts.py skips the absolute flag for
  imperative sentences; Never/Always followed by a third-person verb stays flagged (the replay caught that miss
  before it shipped: a sentence about a script that exits 0, with its subject left off, is a claim).
  Efficiency: of 101 past judgments, 9 would not have been needed (about 9% of the judgment work), all 9 real
  instructions, hand-read. Validity: 0 of 32 past [absolute] refusals lost; eval 39 of 39 with three new cases
  (one instruction passes, two claims still flagged). Honest floor: a small win; labels are self-reported; 19 of
  32 refusals were settled by rewording, which the scorer cannot label. Files: bin/receipts.py,
  bin/gate_scores.py, eval/loop/replay_absolute.py, eval/cases.json,
  circuit/decisions/2026-12-21-1225-gate-tuning-loop-trial.md.
- 2026-12-21, harness, iteration 2. Check: the claim checker's quote atoms. Measure: the absence flag looked healthy
  (its 11 fires were real absence claims, later backed by searches), so it was left alone; the next false-positive
  cluster was 10 judgments spent on job-title config values in a profile file. Fix: quoted items in a bracketed list
  literal, or a whole line shaped key: "value", are data, not quotations. Efficiency: over 9 real files, quote
  atoms that demand evidence went 128 to 82 (profile 57 to 21, baselines 20 to 10; prompts, plan and prose
  unchanged). Validity: the corpus replay caught a miss before it shipped (the first rule treated a prose quote set
  off by commas as a list item); after the fix the constitution keeps 13 of 13 quotes; eval 41 of 41 with two new
  cases. Honest floor: JSON objects with quoted keys are still checked; the refusal log cannot show this change
  because those judgments were made before any refusal. Files: bin/receipts.py, eval/cases.json,
  eval/loop/replay_quotes.py, eval/loop/replay_quotes_corpus.py.
- 2026-12-21, harness, iteration 3. Check: the claim checker's quantity atoms. Found live today: the chat check
  read "1,231 hours" as "231 hours" (and "2,500%" as "500%"), so it checked the wrong number. Fix: thousands
  separators are part of the number. Efficiency: none, a validity fix at the same cost (95 quantity atoms over the
  corpus before and after). Validity: the one sentence that changed is the bug case, now read correctly; a probe
  keeps "in 2026, 5 days later" as 5 days; eval 43 of 43 with two new cases. Honest floor: rare in the corpus (1
  sentence); the cost was checking a wrong number, not volume. Files: bin/receipts.py, eval/cases.json,
  eval/loop/replay_qty.py.
- 2026-12-21, harness, iteration 4 (efficiency). Measure: hooks delivered 83,367 chars to the model this session;
  per-prompt injections were 41,522, the largest being deep recall (16,305 chars over 13 fires; each repeated its
  explanation header and could resurface files already shown). The oversell tripwire repeats too but is a deliberate
  safety nudge, so it was left alone. Fix: deep-recall.py shows a file once per session (no backfill with weaker
  matches) and prints its long header once per session. Efficiency: replay of this session's typed prompts 5,675 to
  4,768 chars (-16%, header only); a repeated topic 1,737 to 0. Validity: 19 of 19 distinct files still surfaced;
  eval 43 of 43; the first version backfilled freed slots with weaker matches and was changed before shipping.
  Honest floor: the replay saw 4 of 13 live fires; larger live savings are inferred, not measured.
- 2026-12-21, harness, iteration 5 (efficiency). Anticipation already skipped an identical set, but a changed
  counter (surfaced x6 to x7) re-sent every unchanged item; it now dedupes item by item with digits ignored.
  Archive recall had no session memory; it now shows each entry once per session, without backfill, and prints its
  long header once. Deep context mode needed nothing: it already shortens after its first fire. Efficiency: repeat
  fires 898 to 0 (anticipation) and 1,748 to 0 (archive recall); a new topic in archive recall 1,209 under a
  one-line header. Validity: every item still shown once per session; eval 43 of 43. Honest floor: measured by
  direct repeat tests, not a full-session replay.
