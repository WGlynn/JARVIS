"""Replay for the gate-tuning loop trial (2026-12-21): which past [absolute] flags would an imperative-mood
exemption drop? Prints every dropped sentence for a hand read; nothing is changed."""
import json, os, re, sys
sys.path.insert(0, os.path.expanduser("~/.claude/bin"))
import gate_scores as gs
import receipts as rc

flagged = [s for k, s in gs.flagged() if k == "absolute"]
judged = [r["claim"] for r in gs.settled() if "judgment" in r]
for name, sents in (("past [absolute] denials", flagged), ("judged claims", judged)):
    hit = [s for s in sents if rc.ABSOLUTE.search(s) and 'absolute' not in rc._flags(s, 'file')]  # live rule
    print(f"== {name}: {len(sents)} total, {sum(bool(rc.ABSOLUTE.search(s)) for s in sents)} with an absolute word, "
          f"{len(hit)} would no longer flag")
    for s in hit:
        print("   -", s[:110].replace("\n", " "))
