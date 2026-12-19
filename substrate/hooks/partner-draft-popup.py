"""PostToolUse: open a new or changed partner draft in a window, so Will never has to go find it.

Will 2026-12-19: "if you draft replies for boardy, let them auto pop up window the draft so i never need
to retrieve it", then "code it so it's easy to add people".

Who is covered lives in PEOPLE_FILE (~/.claude/state/draft-popup-people.txt): one folder name per line,
as it appears under Desktop/People. Blank lines and # comments are ignored; a line "*" covers everyone.
Adding someone = adding one line; this file never needs editing for that.

Watches the top level of each listed folder. STATE.md, THREAD.md and inbox/ are records, not drafts, and
never open. A draft opens when its mtime is newer than the last one this hook saw, whichever tool wrote
it (Write, Edit, or a script run through Bash). The first time a folder is seen, its existing drafts are
recorded and nothing opens, so adding a person never floods the screen with their old drafts.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

HOME = Path.home()
PEOPLE_DIR = HOME / "Desktop" / "People"
PEOPLE_FILE = HOME / ".claude" / "state" / "draft-popup-people.txt"
STATE_FILE = HOME / ".claude" / "state" / "partner-draft-popup.json"
SKIP = {"STATE.md", "THREAD.md"}


def folders():
    try:
        lines = PEOPLE_FILE.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        lines = ["Boardy"]
    names = [l.strip() for l in lines if l.strip() and not l.strip().startswith("#")]
    if "*" in names:
        return sorted(d for d in PEOPLE_DIR.iterdir() if d.is_dir())
    return [PEOPLE_DIR / n for n in names]


def load_state():
    try:
        state = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {"files": {}, "folders": []}
    if "files" not in state:  # first version stored a flat {path: mtime} map
        seen_folders = sorted({str(Path(p).parent) for p in state})
        state = {"files": state, "folders": seen_folders, "migrated": True}
    return state


def main():
    try:
        json.load(sys.stdin)
    except Exception:
        pass
    state = load_state()
    files, seen_folders = state["files"], set(state["folders"])
    changed = state.get("migrated", False)
    for folder in folders():
        if not folder.is_dir():
            continue
        first_sight = str(folder) not in seen_folders
        if first_sight:
            seen_folders.add(str(folder))
            changed = True
        for f in folder.glob("*.md"):
            if f.name in SKIP:
                continue
            key, mtime = str(f), f.stat().st_mtime
            if files.get(key, 0) >= mtime:
                continue
            files[key] = mtime
            changed = True
            if first_sight:
                continue
            try:
                # Notepad, not os.startfile: .md has no file association on this machine, so startfile
                # opened nothing and still reported success (2026-12-19).
                # Close this draft's earlier window first so a revision doesn't leave a stale copy on screen.
                # The filter matches only a window with no unsaved changes (Notepad prefixes "*" when there
                # are; the title shows the name without ".md"), and taskkill without /F asks the window to close, so Will's own edits are never lost.
                subprocess.run(["taskkill", "/FI", f"WINDOWTITLE eq {f.stem} - Notepad"],
                               capture_output=True, timeout=5)
                subprocess.Popen(["notepad.exe", str(f)])
                print(f"[DRAFT POPUP] opened {folder.name}/{f.name} for Will")
            except Exception as e:
                print(f"[DRAFT POPUP] could not open {f.name}: {e}")
    if changed:
        STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        STATE_FILE.write_text(json.dumps({"files": files, "folders": sorted(seen_folders)}), encoding="utf-8")


if __name__ == "__main__":
    main()
