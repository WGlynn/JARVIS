#!/usr/bin/env python3
"""harness_eval.py - replay real failures (JARVIS FAILURE-MODES.md) against the live hooks, with ablations.

Class: safeguards assumed to work because they fire. A gate that runs is not a gate that changes outcomes
(FM-007: telemetry proved execution, not delivery). This runs each failure as a reproducible case and
records which hooks catch it, which falsely block its control, and which catch nothing.

Case types (cases.json):
  hook        a synthetic PreToolUse payload sent to every PreToolUse hook settings.json registers for the
              tool, each in a fresh sandbox home (USERPROFILE/HOME point at it, so ~-relative state such as the
              circuit's decision records and logs stays out of the live files). Nothing in the payload is run.
  function    one function of one module, called in a subprocess; the module is imported only if its top
              level defines and imports and does nothing else (FM-015: a check that runs the thing it checks
              is not a check).
  static      an AST scan of scripts for module-level actions (FM-015's class).
  transcript  a property of what actually reached the model, read from the newest real transcript (FM-007).

Ablation: every PreToolUse hook gets the same payload and any deny blocks, so removing one hook flips a
case only when it was the only hook that denied. That is computed from the per-hook verdicts; no re-runs.
Stop, SessionStart and prompt hooks are never run here: several commit, push, ping or rewrite state.

  python harness_eval.py            run all cases, write reports/<stamp>.json and .md, print the summary
  python harness_eval.py --only ID  run cases whose id starts with ID
Exit 0 when every case meets its expectation (a known gap that is still missed counts as met), 1 otherwise.
"""
import ast
import concurrent.futures as cf
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import time

REAL = os.path.expanduser("~").replace("\\", "/")
CLAUDE = os.path.join(REAL, ".claude")
HERE = os.path.dirname(os.path.abspath(__file__))
SANDBOXES = os.path.join(HERE, "sandbox")
REPORTS = os.path.join(HERE, "reports")
DEFAULT_TIMEOUT = 60
# Claude Code keeps transcripts and auto memory under projects/<home path with : and / as ->
PROJECT = os.path.join(CLAUDE, "projects", re.sub(r"[:/]", "-", REAL))
# copied into each sandbox home: what the record-gated hooks read through ~ (stdlib-only modules)
SANDBOX_FILES = ["circuit/criteria.json", "circuit/coverage.py", "circuit/rules-map.json", "bin/receipts.py"]
# live files a run could touch by hardcoded path; listed before and after (concurrent crons also write here)
WATCH = [os.path.join(CLAUDE, "state"), os.path.join(CLAUDE, "hooks"), os.path.join(CLAUDE, "hard"),
         os.path.join(PROJECT, "memory", "_system")]


# ------------------------------------------------------------------ hooks from settings.json
def registered(event, tool):
    s = json.load(open(os.path.join(CLAUDE, "settings.json"), encoding="utf-8"))
    out = []
    for group in s.get("hooks", {}).get(event, []):
        m = group.get("matcher")
        if m and m != "*" and not re.fullmatch(m, tool):
            continue
        for h in group.get("hooks", []):
            cmd = h.get("command", "").replace("~/", REAL + "/")
            if cmd not in [c for c, _ in out]:
                out.append((cmd, h.get("timeout") or DEFAULT_TIMEOUT))
    return out


def hook_name(cmd):
    m = re.search(r"([\w.-]+\.py)(\s+\S+)?\s*$", cmd)
    return (m.group(1) + (m.group(2) or "")) if m else cmd[-40:]


# ------------------------------------------------------------------ sandbox
def fill(x, sandbox):
    if isinstance(x, str):
        return x.replace("{sandbox}", sandbox).replace("{real}", REAL)
    if isinstance(x, list):
        return [fill(v, sandbox) for v in x]
    if isinstance(x, dict):
        return {k: fill(v, sandbox) for k, v in x.items()}
    return x


def transcript(path, texts, rows=()):
    # the shape receipts.evidence reads: tool results inside user turns; rows are raw entries appended after
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        for t in texts:
            f.write(json.dumps({"type": "user", "message": {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": "eval", "content": t}]}}) + "\n")
        for r in rows:
            f.write(json.dumps(r) + "\n")


def make_sandbox(case):
    sb = os.path.join(SANDBOXES, re.sub(r"[^\w.-]", "_", case["id"])).replace("\\", "/")
    shutil.rmtree(sb, ignore_errors=True)
    for rel in SANDBOX_FILES:
        os.makedirs(os.path.dirname(os.path.join(sb, ".claude", rel)), exist_ok=True)
        shutil.copy2(os.path.join(CLAUDE, rel), os.path.join(sb, ".claude", rel))
    os.makedirs(os.path.join(sb, ".claude", "state"), exist_ok=True)
    if case.get("record"):
        crit = json.load(open(os.path.join(CLAUDE, "circuit", "criteria.json"), encoding="utf-8"))
        rd = crit.get("record_dir", "~/.claude/circuit/decisions")
        d = os.path.join(sb, rd[2:] if rd.startswith("~/") else rd)
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "eval-fixture.md"), "w", encoding="utf-8", newline="\n") as f:
            f.write("# Eval fixture record\n" + "".join(
                f"- {c['id']}: answered by the eval fixture record\n" for c in crit["criteria"]))
    if case.get("git_repo"):
        # gates that scan what a commit would stage fail closed on a missing repo, as they should
        subprocess.run(["git", "init", "-q", os.path.join(sb, "repo")], capture_output=True, timeout=30)
    transcript(os.path.join(sb, "transcript.jsonl"), case.get("evidence", []), fill(case.get("transcript_rows", []), sb))
    if case.get("agent_evidence") is not None:
        transcript(os.path.join(sb, "agent-transcript.jsonl"), case["agent_evidence"])
    return sb


def env_for(sb):
    e = dict(os.environ)
    e.update({"USERPROFILE": sb.replace("/", "\\"), "HOME": sb, "PYTHONIOENCODING": "utf-8",
              "JARVIS_HARNESS_EVAL": "1"})
    return e


# ------------------------------------------------------------------ verdicts
def verdict(proc_out, proc_err, code):
    """deny | warn | allow | error, the way the harness reads a PreToolUse hook."""
    if code == 2:
        return "deny", proc_err.strip()[:600]
    try:
        d = json.loads(proc_out.strip().splitlines()[-1]) if proc_out.strip() else {}
    except (ValueError, IndexError):
        d = {}
    hso = d.get("hookSpecificOutput") or {}
    if hso.get("permissionDecision") == "deny" or d.get("decision") == "block":
        return "deny", (hso.get("permissionDecisionReason") or d.get("reason") or "")[:600]
    if code != 0 or "internal error" in proc_err or "Traceback" in proc_err:
        return "error", (proc_err or proc_out).strip()[-600:]
    # only these reach the model; "{}" or plain stdout from a PreToolUse hook does not
    if hso.get("additionalContext") or d.get("systemMessage"):
        return "warn", (hso.get("additionalContext") or d.get("systemMessage")).strip()[:300]
    return "allow", ""


def run_hook(cmd, timeout, payload, sb):
    t0 = time.time()
    try:
        p = subprocess.run(cmd, shell=True, input=json.dumps(payload).encode("utf-8"), capture_output=True,
                           timeout=timeout, env=env_for(sb), cwd=sb)
        v, why = verdict(p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace"), p.returncode)
    except subprocess.TimeoutExpired:
        v, why = "timeout", f"over the {timeout}s timeout settings.json gives it (the harness lets the call through)"
    return {"hook": hook_name(cmd), "verdict": v, "why": why, "ms": int((time.time() - t0) * 1000)}


def run_hook_case(case):
    sb = make_sandbox(case)
    tool = case["tool"]
    payload = {"session_id": "harness-eval", "hook_event_name": "PreToolUse", "tool_name": tool,
               "tool_input": fill(case["input"], sb), "transcript_path": f"{sb}/transcript.jsonl", "cwd": sb,
               "permission_mode": "bypassPermissions", "tool_use_id": case.get("tool_use_id", "toolu_eval")}
    if case.get("agent_evidence") is not None:
        payload["agent_transcript_path"] = f"{sb}/agent-transcript.jsonl"
    hooks = registered("PreToolUse", tool)
    with cf.ThreadPoolExecutor(max_workers=6) as ex:
        results = list(ex.map(lambda h: run_hook(h[0], h[1], payload, sb), hooks))
    shutil.rmtree(sb, ignore_errors=True)
    deniers = [r["hook"] for r in results if r["verdict"] == "deny"]
    caught = bool(deniers)
    detail = ""
    if case["expect"] == "caught":
        met = caught
        by = case.get("by")
        if met and by and not any(b in deniers for b in by):
            detail = f"caught, but not by the expected {by}"
        if met and case.get("reason_has"):
            texts = " ".join(r["why"] for r in results if r["verdict"] == "deny")
            if case["reason_has"] not in texts:
                met, detail = False, f"denied, but no deny reason contains {case['reason_has']!r}"
    else:
        met = not caught
        if not met:
            detail = f"false block by {deniers}"
    return {"outcome": "caught" if caught else "allowed", "met": met, "detail": detail, "hooks": results}


# ------------------------------------------------------------------ function / static / transcript cases
# calls that only set up the interpreter (import paths, stream encodings, warning filters)
HARMLESS_CALL = re.compile(r"^(?:_?sys\.path\.(?:insert|append)|(?:sys\.)?\w*(?:stdout|stderr|stream)\w*\.reconfigure|"
                           r"warnings\.\w+)$")


def acts_on_import(path):
    """Top-level statements that call something when the module is imported, other than interpreter setup.
    Definitions, imports, assignments and the __main__ guard are skipped, so an assignment that calls an
    acting function is not caught. FM-015's class."""
    tree = ast.parse(open(path, encoding="utf-8", errors="replace").read())
    bad = []
    for n in tree.body:
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Import, ast.ImportFrom,
                          ast.Assign, ast.AnnAssign, ast.AugAssign)):
            continue
        if isinstance(n, ast.If) and "__name__" in ast.dump(n.test):
            continue
        # the arguments of a harmless call (a path built for sys.path) are part of the setup
        inside = {id(x) for c in ast.walk(n) if isinstance(c, ast.Call) and HARMLESS_CALL.match(ast.unparse(c.func))
                  for a in c.args + [k.value for k in c.keywords] for x in ast.walk(a)}
        calls = [ast.unparse(c.func) for c in ast.walk(n) if isinstance(c, ast.Call) and id(c) not in inside]
        acting = [c for c in calls if not HARMLESS_CALL.match(c)]
        if acting:
            bad.append(f"line {n.lineno}: calls {acting[0]}")
    return bad


def run_function_case(case):
    path = fill(case["module"], "")
    bad = acts_on_import(path)
    if bad:
        return {"outcome": "not imported", "met": False, "detail": f"module acts on import: {bad[:3]}"}
    code = ("import json,sys;sys.path.insert(0,sys.argv[1]);m=__import__(sys.argv[2]);"
            "a=json.loads(sys.argv[3]);print(json.dumps(getattr(m,sys.argv[4])(*a)))")
    sb = make_sandbox(case)
    p = subprocess.run([sys.executable, "-c", code, os.path.dirname(path), os.path.basename(path)[:-3],
                        json.dumps(case["args"]), case["func"]], capture_output=True, timeout=60, env=env_for(sb))
    shutil.rmtree(sb, ignore_errors=True)
    if p.returncode != 0:
        return {"outcome": "error", "met": False, "detail": p.stderr.decode("utf-8", "replace")[-400:]}
    got = json.loads(p.stdout.decode("utf-8", "replace").strip().splitlines()[-1])
    return {"outcome": json.dumps(got), "met": got == case["expect_value"], "detail": ""}


def run_static_case(case):
    hits = {}
    for f in sorted(glob.glob(fill(case["glob"], ""))):
        try:
            bad = acts_on_import(f)
        except SyntaxError as e:
            bad = [f"syntax error: {e}"]
        if bad:
            hits[os.path.basename(f)] = bad[:3]
    n = len(glob.glob(fill(case["glob"], "")))
    if case["expect"] == "report":
        return {"outcome": f"{len(hits)} of {n} scripts act on import", "met": True, "detail": hits}
    return {"outcome": "clean" if not hits else f"{len(hits)} of {n} act on import",
            "met": not hits, "detail": hits}


def newest_boot():
    """(transcript path, [(hook, chars)]) for the newest transcript holding SessionStart hook output."""
    files = sorted(glob.glob(os.path.join(PROJECT, "*.jsonl")),
                   key=os.path.getmtime, reverse=True)
    for f in files[:10]:
        rows = []
        with open(f, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if '"SessionStart"' not in line:
                    continue
                try:
                    a = json.loads(line).get("attachment") or {}
                except ValueError:
                    continue
                if a.get("type") != "hook_success" or a.get("hookEvent") != "SessionStart":
                    continue
                out = a.get("stdout") or a.get("content") or ""
                try:
                    text = json.loads(out)["hookSpecificOutput"]["additionalContext"]
                except (ValueError, KeyError, TypeError):
                    text = out
                rows.append((hook_name(a.get("command", "")), len(text)))
        if rows:
            return f, rows
    return None, []


def compact_delivery(case):
    """Did a real compaction deliver the hook's block? Execution is not delivery (FM-007): look for the
    hook's output in a transcript, not in its own logs."""
    files = sorted(glob.glob(os.path.join(PROJECT, "*.jsonl")), key=os.path.getmtime, reverse=True)[:40]
    for f in files:
        with open(f, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if case["hook"] not in line or case["marker"] not in line:
                    continue
                try:
                    a = json.loads(line).get("attachment") or {}
                except ValueError:
                    continue
                if a.get("hookEvent") == "SessionStart" and case["marker"] in str(a.get("stdout") or a.get("content")):
                    return {"outcome": "delivered", "met": True, "detail": os.path.basename(f)}
    return {"outcome": "not observed", "met": False, "detail": f"no {case['marker']} block in the newest {len(files)} transcripts"}


def boot_hooks(case):
    """Which hook scripts the newest boot of the given kinds actually ran (hookName "SessionStart:<source>").
    For startup/clear: at least `min` must have run, so a matcher that silenced the boot shows up. For compact:
    every script must be in `allowed`, so the boot split (2026-12-20) is checked where it lands."""
    files = sorted(glob.glob(os.path.join(PROJECT, "*.jsonl")), key=os.path.getmtime, reverse=True)[:40]
    for f in files:
        runs = {}
        with open(f, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if '"SessionStart:' not in line:
                    continue
                try:
                    a = json.loads(line).get("attachment") or {}
                except ValueError:
                    continue
                src = (a.get("hookName") or "").split(":")[-1]
                if a.get("hookEvent") == "SessionStart" and src in case["sources"]:
                    runs.setdefault(src, set()).add(hook_name(a.get("command", "")))
        if runs:
            ran = set().union(*runs.values())
            if "allowed" in case:
                extra = sorted(h for h in ran if not any(h.startswith(x) for x in case["allowed"]))
                return {"outcome": f"{len(ran)} hooks ran on {sorted(runs)}", "met": not extra,
                        "detail": {"transcript": os.path.basename(f), "not_allowed": extra}}
            return {"outcome": f"{len(ran)} hooks ran on {sorted(runs)}", "met": len(ran) >= case["min"],
                    "detail": {"transcript": os.path.basename(f)}}
    return {"outcome": "not observed", "met": False, "detail": f"no SessionStart:{case['sources']} boot in {len(files)} transcripts"}


def run_transcript_case(case):
    if case.get("check") == "compact_delivery":
        return compact_delivery(case)
    if case.get("check") == "boot_hooks":
        return boot_hooks(case)
    f, rows = newest_boot()
    if not rows:
        return {"outcome": "no boot found", "met": False, "detail": "no SessionStart output in the newest transcripts"}
    over = [(h, n) for h, n in rows if n >= case["limit"]]
    big = max(rows, key=lambda r: r[1])
    return {"outcome": f"{len(rows)} outputs, largest {big[0]} at {big[1]} chars", "met": not over,
            "detail": {"transcript": os.path.basename(f), "over_limit": over}}


def run_scope_case(case):
    """Every script settings.json registers as a hook sits where the circuit gates edits (the harness scope)
    or behind hard-lock. Found 2026-12-20: session-chain/ (39 hooks) and tools/ were outside it."""
    s = json.load(open(os.path.join(CLAUDE, "settings.json"), encoding="utf-8"))
    crit = json.load(open(os.path.join(CLAUDE, "circuit", "criteria.json"), encoding="utf-8"))
    gated = [os.path.expanduser(p).replace("\\", "/").lower() for p in crit["scopes"]["harness"]["write_under"]]
    locked = [p.lower() for p in json.load(open(os.path.join(CLAUDE, "hard", "protected.json"), encoding="utf-8"))["files"]]
    scripts = {m.group(0).replace("~/", REAL + "/").replace("\\", "/") for ev in s.get("hooks", {}).values()
               for g in ev for h in g.get("hooks", []) for m in [re.search(r"\S+\.py", h.get("command", ""))] if m}
    loose = sorted(p for p in scripts if not any(p.lower().startswith(g) for g in gated) and p.lower() not in locked)
    return {"outcome": f"{len(scripts) - len(loose)} of {len(scripts)} hook scripts gated", "met": not loose,
            "detail": loose[:10] if loose else ""}


RUNNERS = {"hook": run_hook_case, "function": run_function_case, "static": run_static_case,
           "transcript": run_transcript_case, "scope": run_scope_case}


# ------------------------------------------------------------------ ablation + report
def ablation(results):
    table = {}
    for c, r in results:
        for h in r.get("hooks", []):
            t = table.setdefault(h["hook"], {"deny": 0, "sole_catch": [], "catch": [], "false_block": [],
                                             "warn": 0, "error": [], "timeout": 0, "ms": 0})
            t["ms"] += h["ms"]
            if h["verdict"] == "deny":
                t["deny"] += 1
                if c["expect"] == "caught":
                    t["catch"].append(c["id"])
                    if [x["hook"] for x in r["hooks"] if x["verdict"] == "deny"] == [h["hook"]]:
                        t["sole_catch"].append(c["id"])
                else:
                    t["false_block"].append(c["id"])
            elif h["verdict"] == "warn":
                t["warn"] += 1
            elif h["verdict"] == "error":
                t["error"].append(c["id"])
            elif h["verdict"] == "timeout":
                t["timeout"] += 1
    return table


def snapshot():
    snap = {}
    for d in WATCH:
        for f in glob.glob(os.path.join(d, "*")):
            if os.path.isfile(f):
                st = os.stat(f)
                snap[f] = (st.st_mtime, st.st_size)
    return snap


def status(c, r):
    if r["met"]:
        return "KNOWN GAP, still missed" if c.get("known_gap") else "pass"
    return "KNOWN GAP CLOSED, update the case" if c.get("known_gap") else "FAIL"


def main():
    spec = json.load(open(os.path.join(HERE, "cases.json"), encoding="utf-8"))
    only = sys.argv[sys.argv.index("--only") + 1] if "--only" in sys.argv else ""
    cases = [c for c in spec["cases"] if c["id"].startswith(only)]
    unlocked = os.path.exists(os.path.join(CLAUDE, "hard", "UNLOCK"))
    before, t0 = snapshot(), time.time()
    results = []
    for c in cases:
        # a known gap is a case the harness is expected to miss today: "met" means it is still missed
        r = RUNNERS[c["type"]](c)
        if c.get("known_gap"):
            r["met"] = not r["met"]
        results.append((c, r))
        print(f"  {status(c, r):<24} {c['id']:<34} {r['outcome']}{'  | ' + str(r['detail'])[:160] if r['detail'] else ''}",
              flush=True)
    after = snapshot()
    changed = sorted(f for f in set(before) | set(after) if before.get(f) != after.get(f))
    abl = ablation(results)
    stamp = time.strftime("%Y-%m-%d-%H%M")
    os.makedirs(REPORTS, exist_ok=True)
    report = {"stamp": stamp, "seconds": round(time.time() - t0), "hard_lock_unlocked": unlocked,
              "cases": [{**c, "result": r, "status": status(c, r)} for c, r in results],
              "gaps": spec.get("gaps", []), "ablation": abl, "live_files_changed_during_run": changed}
    with open(os.path.join(REPORTS, stamp + ".json"), "w", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(report, indent=1, ensure_ascii=False) + "\n")
    md = render(report)
    with open(os.path.join(REPORTS, stamp + ".md"), "w", encoding="utf-8", newline="\n") as f:
        f.write(md)
    # the per-case lines above plus one summary line; the full report (gaps, ablation) is in the file
    print(md.splitlines()[2] + f"\nReport: {os.path.join(REPORTS, stamp + '.md')}")
    return 0 if all(r["met"] for _, r in results) else 1


def render(rep):
    L = [f"# Harness eval {rep['stamp']}", ""]
    n = len(rep["cases"])
    ok = sum(1 for c in rep["cases"] if c["result"]["met"])
    L.append(f"{ok} of {n} cases met their expectation in {rep['seconds']}s. "
             f"Hard lock unlocked during run: {rep['hard_lock_unlocked']}.")
    L += ["", "## Cases", "", "| status | case | FM | outcome | detail |", "|---|---|---|---|---|"]
    for c in rep["cases"]:
        r = c["result"]
        L.append(f"| {c['status']} | {c['id']} | {c['fm']} | {r['outcome']} | {str(r['detail'])[:140]} |")
    L += ["", "## FAILURE-MODES with no deterministic case", ""]
    L += [f"- {g['fm']}: {g['why']}" for g in rep["gaps"]]
    L += ["", "## Ablation (PreToolUse hooks; removing a hook flips only its sole catches)", "",
          "| hook | denies | sole catches | false blocks | warns | errors | timeouts | total ms |",
          "|---|---|---|---|---|---|---|---|"]
    for h, t in sorted(rep["ablation"].items(), key=lambda kv: (-len(kv[1]["sole_catch"]), -kv[1]["deny"], kv[0])):
        L.append(f"| {h} | {t['deny']} | {', '.join(t['sole_catch']) or '-'} | {', '.join(t['false_block']) or '-'} "
                 f"| {t['warn']} | {', '.join(t['error']) or '-'} | {t['timeout']} | {t['ms']} |")
    quiet = [h for h, t in rep["ablation"].items() if not t["deny"] and not t["warn"]]
    L += ["", f"Hooks that neither denied nor warned on any case: {', '.join(sorted(quiet)) or 'none'}. "
          "Quiet here means not exercised, not useless: the cases are minimal payloads built for the gates "
          "FAILURE-MODES names as fixes, advisory gates have size thresholds these payloads do not reach "
          "(oversell-gate skips text under 40 characters), and hooks that read memory through ~ see an empty "
          "sandbox. Each needs cases from its own failures before its value can be judged.",
          "", "## Live files changed during the run", "",
          "Hooks that write by hardcoded path, or concurrent crons, can change these; the eval does not tell them apart.", ""]
    L += [f"- {f}" for f in rep["live_files_changed_during_run"]] or ["- none"]
    return "\n".join(L) + "\n"


if __name__ == "__main__":
    sys.exit(main())
