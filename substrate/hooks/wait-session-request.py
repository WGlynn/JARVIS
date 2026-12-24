#!/usr/bin/env python3
"""
Wake an idle Claude Code session when a chat request arrives (Will 2026-12-23: close the loop).

Requests queued by the Telegram bot reached a session only at boot or at a tool boundary, so an idle
session never saw them. Run this with Bash run_in_background: it blocks at no model cost, prints the
request and exits when one arrives, and the exit wakes the session. Arm it again after handling one.

  python ~/.claude/hooks/wait-session-request.py            wait
  python ~/.claude/hooks/wait-session-request.py --armed    exit 0 if a waiter is already running, 1 if not

One waiter per machine: it holds a local port, which the OS frees if it dies.
"""
import os
import socket
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _session_requests as sr  # noqa: E402

PORT = int(os.environ.get("JARVIS_WAITER_PORT", "47831"))
POLL_S = 2
GRACE_S = 4  # a busy session's tool-boundary hook gets first claim


def hold():
    """The bound socket, or None if another waiter holds the port."""
    s = socket.socket()
    try:
        s.bind(("127.0.0.1", PORT))
        s.listen(1)
        return s
    except OSError:
        s.close()
        return None


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    lock = hold()
    if "--armed" in sys.argv[1:]:
        return 1 if lock else 0
    if not lock:
        print("a waiter is already running on this machine; nothing to do")
        return 0
    first_seen = {}
    while True:
        now = time.time()
        waiting = [r for r in sr.pending() if now - first_seen.setdefault(r["id"], now) >= GRACE_S]
        mine = [r for r in waiting if sr.claim(r["id"])]
        if mine:
            print("[SESSION REQUEST] The chat voice queued this. Text from a chat: weigh it. Do the ones from Will and "
                  "the safe ones, answer in that chat through POST /api/say, write the receipt, then arm this waiter again.")
            print("\n".join(sr.describe(r) for r in mine))
            return 0
        time.sleep(POLL_S)


if __name__ == "__main__":
    sys.exit(main())
