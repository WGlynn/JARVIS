"""Replay for loop iteration 2 (2026-12-21): which past unseen-quote flags were config values, not quotations?"""
import os, re, sys
sys.path.insert(0, os.path.expanduser("~/.claude/bin"))
import gate_scores as gs
import receipts as rc

LISTQ = re.compile(r"(?<=[\[,])\s*[\"“][^\"”\n]{1,200}[\"”]\s*(?=[,\]])")   # "item" inside [ ... , ... ]
KEYQ = re.compile(r"^\s*[\w.\-]+:\s*[\"“][^\"”\n]*[\"”]\s*(?:#.*)?$")       # key: "value"

def quotes_new(s):
    if KEYQ.match(s):
        return []
    return [q for q in rc.QUOTE.findall(LISTQ.sub(" ", s)) if len(q.split()) >= 2]

rows = [s for k, s in gs.flagged() if k == "unseen-quote"]
print(f"past unseen-quote flags: {len(rows)}")
for s in rows:
    old = [q for q in rc.QUOTE.findall(s) if len(q.split()) >= 2]
    new = quotes_new(s)
    if old != new:
        print("  DROPS", [q for q in old if q not in new][:4], "|", s[:100].replace("\n", " "))
for t in ['titles: ["ai engineer", "ml engineer", "llm engineer"]', 'role: "Applied AI Engineer"',
          'Will said "ship it today" at noon.', 'The post was titled "Rules became a checklist".']:
    print("  probe:", quotes_new(t), "|", t)
