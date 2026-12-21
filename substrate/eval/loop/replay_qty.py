"""Iteration 3 replay: quantity atoms before vs after reading thousands separators, over real text."""
import importlib.machinery, importlib.util, os, json
H = os.path.expanduser("~")
def load(n, p):
    sp = importlib.util.spec_from_loader(n, importlib.machinery.SourceFileLoader(n, p)); m = importlib.util.module_from_spec(sp); sp.loader.exec_module(m); return m
old = load("o", f"{H}/.claude/bin/receipts.py.bak-2026-12-21-iter2"); new = load("n", f"{H}/.claude/bin/receipts.py")
texts = [open(f, encoding="utf-8", errors="ignore").read() for f in (
    f"{H}/Desktop/Job-Search/ai-resume/AI-WORK-LEDGER.md", f"{H}/.claude/eval/IMPROVEMENT-LOOP.md", f"{H}/JARVIS/README.md",
    f"{H}/JARVIS/FAILURE-MODES.md", f"{H}/JARVIS/CONSTITUTION.md", f"{H}/Desktop/claude-jarvis-promo-video-prompt-2026-12-21.md")]
texts += [json.loads(l).get("claim", "") for l in open(f"{H}/.claude/state/receipts.jsonl", encoding="utf-8")]
n_old = n_new = 0; diffs = []
for t in texts:
    for s in new.sentences(t):
        a = [v for k, v in old.atoms(s) if k == "quantity"]; b = [v for k, v in new.atoms(s) if k == "quantity"]
        n_old += len(a); n_new += len(b)
        if a != b: diffs.append((a, b, s[:90]))
print(f"quantity atoms {n_old} -> {n_new}; sentences that changed: {len(diffs)}")
for a, b, s in diffs[:12]: print(f"  {a} -> {b} | {s}")
