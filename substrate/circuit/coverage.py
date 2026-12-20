#!/usr/bin/env python3
"""coverage.py - every rule in memory has a place in the decision circuit.

Class: the circuit's coverage of the rule corpus decaying as memory grows. A rule-type memory file
(type feedback, primitive, protocol or principle) is PLACED when a criterion in criteria.json lists it in
"from", or rules-map.json records it as excluded with a reason. circuit.py refuses to create a new rule
file that is not placed, so a new primitive joins the checklist when it is written; this script audits
the whole corpus and regenerates rules-map.json (criteria from criteria.json, exclusions kept).

  coverage.py           report unplaced rules (exit 1 if any)
  coverage.py --write   regenerate rules-map.json, then report
"""
import json
import os
import re
import sys

HOME = os.path.expanduser("~")
CIRCUIT = os.path.join(HOME, ".claude", "circuit")
MEMORY = os.path.join(HOME, ".claude", "projects", "C--Users-Will", "memory")
RULE_TYPES = ("feedback", "primitive", "protocol", "principle")


def rule_type(text):
    m = re.search(r"^\s*type:\s*(\w+)", text[:3000], re.M)
    return m.group(1) if m else None


def rules():
    out = []
    for f in sorted(os.listdir(MEMORY)):
        if f.endswith(".md") and not f.startswith(("MEMORY", "_")):
            if rule_type(open(os.path.join(MEMORY, f), encoding="utf-8", errors="replace").read()) in RULE_TYPES:
                out.append(f[:-3])
    return out


def placements():
    """stem -> criterion id or 'excluded: reason'."""
    crit = json.load(open(os.path.join(CIRCUIT, "criteria.json"), encoding="utf-8"))
    placed = {s: c["id"] for c in crit["criteria"] for s in c["from"]}
    try:
        old = json.load(open(os.path.join(CIRCUIT, "rules-map.json"), encoding="utf-8"))["rules"]
    except (OSError, ValueError, KeyError):
        old = {}
    for s, v in old.items():
        if "excluded" in v and s not in placed:
            placed[s] = "excluded: " + v["excluded"]
    return placed


def main():
    placed, corpus = placements(), rules()
    unplaced = [s for s in corpus if s not in placed]
    if "--write" in sys.argv:
        out = {s: ({"excluded": placed[s][len("excluded: "):]} if placed[s].startswith("excluded: ")
                   else {"criterion": placed[s]}) for s in corpus if s in placed}
        doc = {"_what": "Every rule-type memory file and its place in the decision circuit: a criterion id in "
                        "criteria.json, or an excluded reason. Regenerate with coverage.py --write.",
               "rules": out}
        with open(os.path.join(CIRCUIT, "rules-map.json"), "w", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(doc, indent=1, ensure_ascii=False) + "\n")
    print(f"rules {len(corpus)} | placed {len(corpus) - len(unplaced)} | unplaced {len(unplaced)}")
    for s in unplaced:
        print("  unplaced: " + s)
    sys.exit(1 if unplaced else 0)


if __name__ == "__main__":
    main()
