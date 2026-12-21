"""Iteration 4 replay: this session's typed prompts through the old (emulated) and new deep-recall hook."""
import glob, json, os, re, subprocess, time
H = os.path.expanduser("~")
f = max(glob.glob(H + "/.claude/projects/C--Users-Will/*.jsonl"), key=os.path.getmtime)
prompts = []
for line in open(f, encoding="utf-8"):
    try: e = json.loads(line)
    except Exception: continue
    m = e.get("message") or {}
    if e.get("type") == "user" and isinstance(m.get("content"), str) and not m["content"].lstrip().startswith("<"):
        prompts.append(m["content"])
sid = f"replay-{int(time.time())}"
def run(script, p):
    r = subprocess.run(["python", H + "/.claude/hooks/" + script], input=json.dumps({"prompt": p, "session_id": sid}),
                       capture_output=True, text=True, encoding="utf-8")
    try: ctx = json.loads(r.stdout)["hookSpecificOutput"]["additionalContext"]
    except Exception: ctx = ""
    return ctx, set(re.findall(r"\*\*(.+?)\*\*", ctx))
tot = {"old": 0, "new": 0}; files = {"old": set(), "new": set()}; fires = {"old": 0, "new": 0}
for p in prompts:
    for name, script in (("old", "_deep_recall_oldsim.py"), ("new", "deep-recall.py")):
        ctx, fs = run(script, p); tot[name] += len(ctx); files[name] |= fs; fires[name] += bool(ctx)
print(f"prompts replayed: {len(prompts)}")
for k in ("old", "new"): print(f"  {k}: {tot[k]:,} chars over {fires[k]} fires, {len(files[k])} distinct files surfaced")
print("  old files never shown by new:", sorted(files["old"] - files["new"]))
