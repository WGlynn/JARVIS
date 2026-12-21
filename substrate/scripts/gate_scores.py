#!/usr/bin/env python3
"""gate_scores.py - measure the claim checker's flags from their own history (gate-tuning loop, step 1).

Will 2026-06-11: rank gates by how often they catch things; the worst get the attention (improve or remove).
Will 2026-12-21: plan a self-improvement loop for the JARVIS architecture, then a trial run.

Reads state/circuit.jsonl (every gated tool call: verdict + reasons) and state/receipts.jsonl (how each
flagged sentence was settled: `add` = a source was cited, `judge` = a written judgment). For each flag kind
it counts the flagged sentences and how they were settled:
  source     a receipt with a quote: the claim needed backing and got it
  evidence   a judgment that cites what was seen (a real catch: the gate made the evidence explicit)
  reasoning  a judgment that says it is an argument, design or definition (gray: asked, answered)
  false-pos  a judgment that says it was not a claim at all (instruction, config value, placeholder, hedge)
  reworded   no receipt or judgment matched: the sentence was rewritten or dropped
Labels come from the judgment text the agent wrote, so false-pos is self-reported; read the examples.

Usage: python gate_scores.py [--kind absolute] [--examples N]
"""
import json, os, re, sys
from collections import Counter, defaultdict

STATE = os.path.join(os.path.expanduser("~"), ".claude", "state")
REASON = re.compile(
    r"-\s+(?:\[(?P<k1>[a-z\-]+)\] needs a receipt or judgment|(?P<k2>claims an absence) with no receipt|"
    r"(?P<k3>says it was checked) but cites nothing seen|(?P<k4>not in anything seen) this session: \[.*?\] in)"
    r": '(?P<s>.*?)(?:'(?=\s*(?:-\s|$))|$)", re.S)  # circuit.jsonl cuts reasons near 200 chars: no closing quote
FALSE_POS = re.compile(r"instruction|not a factual claim|not a fact\b|placeholder|value written into|config|"
                       r"hedge|epistemic limit|the check flags the word|guidance|style choice|pacing choice|"
                       r"deliverable|standing rule|a rule stated|will's own words", re.I)
REASONING = re.compile(r"\bargument\b|design|definition|premise|paraphrase|inference|expectation", re.I)
KIND = {"k2": "absence", "k3": "verified", "k4": "unseen-quote"}


def _norm(s):
    return re.sub(r"\W+", " ", s.lower()).strip()


def flagged():
    """(kind, sentence) for every flag in a deny verdict; the same sentence refused twice counts once."""
    seen, out = set(), []
    for line in open(os.path.join(STATE, "circuit.jsonl"), encoding="utf-8"):
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if row.get("verdict") != "deny":
            continue
        for reason in row.get("reasons", []):
            for m in REASON.finditer(reason):
                kind = m.group("k1") or next(KIND[k] for k in KIND if m.group(k))
                key = (kind, _norm(m.group("s"))[:80])
                if key not in seen:
                    seen.add(key)
                    out.append((kind, m.group("s")))
    return out


def settled():
    rows = []
    for line in open(os.path.join(STATE, "receipts.jsonl"), encoding="utf-8"):
        try:
            rows.append(json.loads(line))
        except ValueError:
            pass
    return rows


def label(sentence, receipts):
    s = _norm(sentence)
    for r in reversed(receipts):
        c = _norm(r.get("claim", ""))
        if len(c) >= 6 and (c in s or s in c or c[:40] == s[:40]):
            if "judgment" not in r:
                return "source", r
            j = r["judgment"]
            if FALSE_POS.search(j):
                return "false-pos", r
            if REASONING.search(j):
                return "reasoning", r
            return "evidence", r
    return "reworded", None


def main(argv):
    only = argv[argv.index("--kind") + 1] if "--kind" in argv else None
    n_ex = int(argv[argv.index("--examples") + 1]) if "--examples" in argv else 0
    receipts = settled()
    table, examples = defaultdict(Counter), defaultdict(list)
    for kind, sent in flagged():
        if only and kind != only:
            continue
        lab, r = label(sent, receipts)
        table[kind][lab] += 1
        examples[(kind, lab)].append((sent, (r or {}).get("judgment", "")))
    cols = ["source", "evidence", "reasoning", "false-pos", "reworded"]
    print(f"{'flag':14}{'total':>6}" + "".join(f"{c:>11}" for c in cols) + "   fp-share")
    for kind, c in sorted(table.items(), key=lambda kv: -kv[1]["false-pos"]):
        tot = sum(c.values())
        print(f"{kind:14}{tot:>6}" + "".join(f"{c[x]:>11}" for x in cols) + f"   {c['false-pos'] / tot:.0%}")
    for (kind, lab), ex in sorted(examples.items()):
        for sent, j in ex[:n_ex]:
            print(f"  [{kind}/{lab}] {sent[:90]!r}" + (f"  <- {j[:70]}" if j else ""))


if __name__ == "__main__":
    main(sys.argv[1:])
