# Does the source support the claim?

**What this doesn't show:** the test is 24 pairs, written by the same agent that wrote the prompt, run once per model. It
is a demonstration, not a benchmark. Nothing here is wired into a gate.

Linking every claim to a source stops claims that have no source. It doesn't stop a real source under a sentence it
doesn't support. Boardy raised this on 2026-12-28, and it is the open item in our own log (FM-014, "Not fixed"). The
problem is known: a 2023 study of AI search engines found that only 74.5% of citations supported their sentence
([Liu, Zhang and Liang](https://arxiv.org/abs/2304.09848)).

## Three parts

1. **The lookup writes the record, not the speaker.** For private data the source is "I looked". That works if the tool
   logs when it looked, what it read and what came back. No record, no claim, however the sentence is worded.
2. **A "how" or "why" needs a source that gives the how or why.** A record that an email is on a profile says nothing about
   how it got there. Without such a source, say what was seen and stop.
3. **A second reader checks the pair.** It sees only the source and the claim, so the story in the conversation can't
   persuade it.

## What we ran

`receipts.py` compares numbers, dates, quotes and "I checked" with what the session saw. We gave it two made-up
explanations with none of those in them. Both passed. A third, with an invented date and quote, was flagged.
Three plain claims about what an account holds, with no lookup behind them, also passed. The same claim was flagged once it
said "I checked".

Then the second reader, with `source_supports_claim.py`:

| Model | Unsupported claims caught | Supported claims passed |
|---|---|---|
| qwen3.5 2B | 11 of 12 | 9 of 12 |
| gemma3 1B | 12 of 12 | 1 of 12 |

The 2B model caught all four made-up explanations about the profile. It missed "Dana has read the deck", from an email
that only asks for the deck. The 1B model looks perfect if you only feed it bad claims: it says "unsupported" to almost
everything. **So a checker has to be tested with true claims mixed in, not only false ones.**

## Gating by topic instead of wording

Boardy's next idea, the same day: any statement about what is in an account, a profile or a person's record needs a lookup
before it can be said, hedged or not. That is a better rule than ours, because it doesn't depend on numbers or on "I
checked". It still needs something to spot the topic. We wrote 28 chat lines, 14 of them about a record, and tried two ways
(`record_claims.py`):

| Way to spot it | Record claims caught | Harmless lines stopped |
|---|---|---|
| Word list (account, profile, record, inbox, file) | 6 of 14 | 6 of 14 |
| qwen3.5 2B | 11 of 14 | 13 of 14 |

The word list caught all six lines that name the record and none of the eight that don't, such as "You two haven't been
introduced yet." The small model stopped almost everything. Larger models were not tried, and the lines are ours.

What follows from that:

- **Do the lookup before writing, not after.** If a person's record is loaded and logged before anything is written to or
  about them, spotting the topic matters less.
- **A stopped line shouldn't mean silence.** Run the lookup and try again. If that fails, send only what the log supports,
  such as "I haven't looked at that yet". The replacement has to be true too: our own guard once swapped one false promise
  for another (FM-001).
