#!/usr/bin/env python3
"""publish.py - write the public copies of the circuit's data into the JARVIS repo, private names removed.

Class: private context leaking through the circuit's public mirror. criteria.json and rules-map.json name
memory files; a name can carry private context (a person, a job search, a private covenant) even when the
rule itself is general. Only rule names already published in JARVIS substrate/memory are kept; each
criterion and the map record how many private rules they also carry, so the public copy stays honest
about size without naming them.

  publish.py   write substrate/circuit/criteria.json and rules-map.json in ~/JARVIS
"""
import json
import os

HOME = os.path.expanduser("~")
CIRCUIT = os.path.join(HOME, ".claude", "circuit")
JARVIS = os.path.join(HOME, "JARVIS")
PUBLIC_MEMORY = os.path.join(JARVIS, "substrate", "memory")
OUT = os.path.join(JARVIS, "substrate", "circuit")


def main():
    public = {f[:-3] for f in os.listdir(PUBLIC_MEMORY) if f.endswith(".md")}
    crit = json.load(open(os.path.join(CIRCUIT, "criteria.json"), encoding="utf-8"))
    for c in crit["criteria"]:
        kept = [s for s in c["from"] if s in public]
        c["private_rules"] = len(c["from"]) - len(kept)
        c["from"] = kept
    rmap = json.load(open(os.path.join(CIRCUIT, "rules-map.json"), encoding="utf-8"))
    rules = rmap["rules"]
    rmap["rules"] = {s: v for s, v in rules.items() if s in public}
    rmap["private_rules"] = len(rules) - len(rmap["rules"])
    rmap["_public_copy"] = ("Names of rules not published in substrate/memory are omitted; private_rules counts "
                            "them. Every rule, public or private, is placed (coverage.py).")
    os.makedirs(OUT, exist_ok=True)
    for name, doc in (("criteria.json", crit), ("rules-map.json", rmap)):
        with open(os.path.join(OUT, name), "w", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(doc, indent=1, ensure_ascii=False) + "\n")
    print(f"public: {len(rmap['rules'])} named rules, {rmap['private_rules']} private (counted, not named)")


if __name__ == "__main__":
    main()
