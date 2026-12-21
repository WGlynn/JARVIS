"""Iteration 2 replay: quote atoms before vs after the config-value exemption, over real files."""
import importlib.machinery, importlib.util, os, sys
H = os.path.expanduser("~")
def load(name, path):
    spec = importlib.util.spec_from_loader(name, importlib.machinery.SourceFileLoader(name, path)); m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); return m
old = load("rc_old", f"{H}/.claude/bin/receipts.py.bak-2026-12-21-iter2")
new = load("rc_new", f"{H}/.claude/bin/receipts.py")
files = [f"{H}/Desktop/Job-Search/openapply/profile.md", f"{H}/.claude/cron-prompts/job-daily.md",
         f"{H}/.claude/cron-prompts/moltbook-liveness.md", f"{H}/Desktop/claude-jarvis-promo-video-prompt-2026-12-21.md",
         f"{H}/.claude/eval/IMPROVEMENT-LOOP.md", f"{H}/.claude/circuit/criteria.json", f"{H}/.claude/eval/loop/baselines.json",
         f"{H}/JARVIS/CONSTITUTION.md", f"{H}/JARVIS/LAYERS.md"]
tot_o = tot_n = 0
for f in files:
    text = open(f, encoding="utf-8", errors="ignore").read()
    q = lambda m: [v for s in m.sentences(text) for k, v in m.atoms(s) if k == "quote"]
    o, n = q(old), q(new); tot_o += len(o); tot_n += len(n)
    dropped = [x for x in o if x not in n]
    print(f"{os.path.basename(f):45} quotes {len(o):4} -> {len(n):4}" + (f"   dropped e.g. {dropped[:3]}" if dropped else ""))
print(f"TOTAL quote atoms {tot_o} -> {tot_n}")
