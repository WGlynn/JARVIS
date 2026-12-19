"""PostToolUse (Bash): after a commit in an R&D repo, ask whether it is contribution-worthy.

Will 2026-12-19: "from now on we keep track of contribution worthy pieces of our R&D". The ledger is
~/Desktop/Research/contribution-ledger/STATE.md. This hook never blocks and never writes the ledger; it only
puts the question in front of the model right after the commit lands, the same day, while context is fresh.

Repos covered: REPOS below (matched against the hook's cwd and the command text). Add a repo = add a name.
"""
import json
import sys

REPOS = ("noesis", "etm", "cadence-lab", "JARVIS")
LEDGER = "~/Desktop/Research/contribution-ledger/STATE.md"


def main():
    try:
        data = json.load(sys.stdin)
    except Exception:
        return
    if data.get("tool_name") != "Bash":
        return
    cmd = str((data.get("tool_input") or {}).get("command", ""))
    if "git commit" not in cmd:
        return
    where = (str(data.get("cwd", "")) + " " + cmd).replace("\\", "/")
    hits = [r for r in REPOS if f"/{r}" in where or f"~/{r}" in where or f" {r}" in where]
    if not hits:
        return
    msg = (
        f"[CONTRIBUTION LEDGER] A commit just landed in {', '.join(hits)}. Will 2026-12-19: keep track of "
        f"contribution-worthy pieces of our R&D. Is this one? Contribution-worthy = someone outside could use or "
        f"build on it: a result, a design, a tool, a reusable test, or a null worth knowing. Internal fixes are "
        f"not. If yes, add or update a row in {LEDGER} now, with source commit and honest status. Before it ships: "
        f"anti-hallucination check, a devil's-advocate subagent, its own public repo, then Will posts. If no, move on."
    )
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": msg}}))


if __name__ == "__main__":
    main()
