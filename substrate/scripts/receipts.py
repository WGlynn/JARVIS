#!/usr/bin/env python3
"""receipts.py - a sentence that carries a checkable claim must say where it came from.

Origin: FM-013 (2026-12-19) and FM-014 (2026-12-20). The claim gates before this one (oversell,
inner-dialogue, research-before-claim) are advisory: they ask questions the writer can acknowledge and
pass. Twice in two days, summaries of complete, accurate records were wrong in the sentence written
after reading them. This check is mechanical and runs at a publish gate (Moltbook `review.py stamp`):
every flagged sentence needs a receipt, and every receipt's quote must appear verbatim in its source.

Catches: a claim with no source; a quote that is not in its source (a misquote, a log line compressed
into something it never said, an invented number); a "checked / verified / matched" with no saved
output behind it.
Cannot catch: a receipt whose quote is real but does not support the claim (the join error). What it
does there is make the writer go and find the line that says it, which is where the join error shows.

Sidecar file: <draft>.receipts.json, a list of
  {"claim": "<words from the sentence>", "source": "<file path>", "quote": "<verbatim from source>"}
  {"claim": "<words from the sentence>", "judgment": "<why this is a judgment, not a fact>"}
A receipt covers a flagged sentence when its "claim" text appears in that sentence. A sentence flagged
for a number, a quote, a time word or a verification word needs a source receipt; a sentence flagged
only for an absolute word ("every", "never", "nothing") may be covered by a judgment receipt.
Command output is a source once saved to a file. Matching ignores case and runs of whitespace.

  receipts.py claims <draft>            list the flagged sentences and why
  receipts.py check  <draft> [sidecar]  exit 0 when every flagged sentence is covered and every quote
                                        is found in its source; exit 1 listing the gaps
"""
import json
import os
import re
import sys

FLAGS = [
    ("number", re.compile(r"\d|\b(two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|twice|"
                          r"dozen|hundred|thousand|million|half)\b", re.I)),
    ("quote", re.compile(r"[\"“][^\"”]*\s[^\"”]*[\"”]")),
    ("verified", re.compile(r"\b(checked|verified|confirmed|matched|matches|measured|tested|reproduced|"
                            r"reproduces|recounted|traced|counted|ran)\b", re.I)),
    ("time", re.compile(r"\b(since|ago|(?:for|after|over) (?:the )?(?:past |last )?\w+ "
                        r"(?:days|weeks|months|years))\b", re.I)),
    # absence or inability, about me or the system: the class most often wrong on 2026-12-19/20
    # ("a key I don't hold", "cells can only cite older cells", "nobody noticed", "no run failed")
    ("absence", re.compile(r"\b(?:don't|do not|doesn't|does not|didn't|can't|cannot|couldn't|never) "
                           r"(?:hold|have|own|access|read|see|reach|exist|check|use|touch)\b|"
                           r"\bno\s+(?:\w+\s+){0,2}(?:failed|leaked|changed|broke|noticed|exists?)\b", re.I)),
    ("absolute", re.compile(r"\b(every|never|always|nobody|no one|none|nothing|all|only|cannot|can't|"
                            r"impossible)\b", re.I)),
    # relative to the moment of writing; wrong by the time a queued post goes out
    ("relative-time", re.compile(r"\b(today|tonight|yesterday|last night|this morning|this evening|"
                                 r"this week|this weekend|right now)\b", re.I)),
]
NEEDS_SOURCE = {"number", "quote", "verified", "time", "absence"}


def _norm(s):
    return re.sub(r"\s+", " ", s.replace("’", "'")).strip().lower()


def _body(path):
    """Text after the header block (lines before the first blank line), if the file has one."""
    lines = open(path, encoding="utf-8").read().splitlines()
    if lines and ":" in lines[0]:
        b = next((k for k, l in enumerate(lines) if not l.strip()), len(lines))
        lines = lines[b:]
    return "\n".join(lines)


def sentences(text):
    out = []
    for block in re.split(r"\n\s*\n|\n(?=\s*[-*\d]+[.)]?\s)", text):
        for s in re.split(r"(?<=[.!?])\s+(?=[A-Z\"“(])", block.strip()):
            s = " ".join(s.split())
            if s:
                out.append(s)
    return out


def claims(text):
    """[(index, sentence, [flags])] for every sentence that carries a checkable claim."""
    found = []
    for i, s in enumerate(sentences(text)):
        flags = [name for name, rx in FLAGS if rx.search(s)]
        if flags:
            found.append((i, s, flags))
    return found


def _source_text(src, base):
    p = os.path.expanduser(src)
    if not os.path.isabs(p):
        p = os.path.join(base, p)
    with open(p, encoding="utf-8", errors="replace") as f:
        return f.read()


def check(draft, sidecar=None):
    """(ok, problems). Every flagged sentence covered; every quote found verbatim in its source."""
    sidecar = sidecar or draft + ".receipts.json"
    base = os.path.dirname(os.path.abspath(draft))
    flagged = claims(_body(draft))
    if not flagged:
        return True, []
    if not os.path.exists(sidecar):
        return False, [f"no receipts file ({os.path.basename(sidecar)}); {len(flagged)} flagged sentence(s)"]
    try:
        receipts = json.load(open(sidecar, encoding="utf-8"))
    except Exception as e:
        return False, [f"receipts file unreadable: {e}"]
    problems = []
    for k, r in enumerate(receipts):
        if not r.get("claim"):
            problems.append(f"receipt {k}: no claim text")
            continue
        if "judgment" in r:
            continue
        try:
            if _norm(r.get("quote", "")) not in _norm(_source_text(r.get("source", ""), base)) or not r.get("quote"):
                problems.append(f"receipt {k}: quote not found in {r.get('source')!r}: {r.get('quote', '')[:80]!r}")
        except OSError as e:
            problems.append(f"receipt {k}: source unreadable ({e})")
    for i, s, flags in flagged:
        cover = [r for r in receipts if r.get("claim") and _norm(r["claim"]) in _norm(s)]
        if not cover:
            problems.append(f"sentence {i} [{','.join(flags)}] has no receipt: {s[:110]!r}")
            continue
        if set(flags) & NEEDS_SOURCE and not any("source" in r and "judgment" not in r for r in cover):
            problems.append(f"sentence {i} [{','.join(flags)}] needs a source receipt, not only judgment: {s[:110]!r}")
    return (not problems), problems


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    a = sys.argv[1:]
    if len(a) < 2 or a[0] not in ("claims", "check"):
        print(__doc__)
        sys.exit(2)
    if a[0] == "claims":
        for i, s, flags in claims(_body(a[1])):
            print(f"[{i}] ({','.join(flags)}) {s}")
        sys.exit(0)
    ok, problems = check(a[1], a[2] if len(a) > 2 else None)
    for p in problems:
        print("  - " + p)
    print("RECEIPTS OK" if ok else f"RECEIPTS MISSING: {len(problems)} problem(s)")
    sys.exit(0 if ok else 1)
