#!/usr/bin/env python3
"""receipts.py - every claim must point at something that was actually seen.

Class (generalized 2026-12-20, Will: "we're just checking all claims"): any statement the agent makes,
in a file it writes or in a chat reply, that carries a checkable fact. One checker, every channel:
  - files: hooks/claim-receipts-gate.py (PreToolUse Write|Edit) blocks the write. Prevention.
  - chat:  hooks/claim-receipts-stop.py (Stop) blocks the end of the turn once, so the reply is
           corrected in the same turn. No hook runs before text is shown, so this one is a fast
           post-mortem, not prevention.
  - Moltbook: review.py stamp refuses (it also reads a per-draft sidecar).
Origin: FM-013 (2026-12-19) and FM-014 (2026-12-20). The claim gates before this were advisory
questions that could be acknowledged and passed; the same error class recurred the next day.

EVIDENCE is what the session actually saw: tool results, the user's messages and hook output, read
from the transcript. The agent's own text and tool inputs are excluded, so it cannot cite itself.
(Leak: a tool result that reads back a file the agent wrote counts as evidence.)

A flagged sentence passes when:
  - every ATOM in it (a number above 12, a quoted phrase, a date) appears in the evidence or in a
    receipt that covers the sentence; and
  - a sentence claiming ABSENCE ("I don't hold", "no run failed", "cannot reach") has a receipt; and
  - a sentence claiming VERIFICATION ("checked", "matched") has an atom found in evidence, or a receipt;
  - in files only: absolutes ("every", "never", "nothing", "only"), number words ("twice", "five") and
    relative time ("tonight") also need a receipt, since files are read later and out of context.
RECEIPTS live in ~/.claude/state/receipts.jsonl (last 48 h count) and, for Moltbook drafts, in
<draft>.receipts.json. A receipt covers a sentence when its "claim" text appears in it.

  receipts.py add   "<claim words>" <source file> "<verbatim quote>"   quote is checked now
  receipts.py judge "<claim words>" "<why this is a judgment, not a fact>"
  receipts.py claims <file>                 list flagged sentences
  receipts.py check  <draft> [sidecar]      Moltbook draft check (sidecar + registry)
  receipts.py check-text <file> [--transcript T] [--mode chat|file]

Cannot catch: a real quote or number that does not support the claim it sits in (the join error),
small numbers (12 and under pass unchecked), and one receipt covering a sentence with two claims.
"""
import json
import os
import re
import sys
import time

HOME = os.path.expanduser("~")
REGISTRY = os.path.join(HOME, ".claude", "state", "receipts.jsonl")
OFF = os.path.join(HOME, ".claude", "state", "claim-receipts.off")
WINDOW_S = 48 * 3600

ABSENCE = re.compile(
    r"\b(?:don't|do not|doesn't|does not|didn't|can't|cannot|couldn't|never|isn't|aren't|wasn't) "
    r"(?:hold|have|own|access|read|see|reach|exist|check|use|touch|run|fire|change|apply|block|cover)\b|"
    r"\bno\s+(?:\w+\s+){0,2}(?:failed|leaked|changed|broke|noticed|exists?|went out|posted)\b|"
    r"\bnothing\s+(?:\w+\s+){0,1}(?:changed|leaked|broke|went out|happened|checks?|stops?)\b", re.I)
# first-person claims of having verified something ("I checked", "we recounted"); passive uses
# ("is checked by a gate") are not claims about a check that happened
VERIFIED = re.compile(r"\b(?:I|we|I've|we've)\s+(?:\w+\s+)?(?:checked|verified|confirmed|measured|tested|"
                      r"reproduced|recounted|traced|counted|reran|ran)\b", re.I)
ABSOLUTE = re.compile(r"\b(every|never|always|nobody|no one|none|nothing|only|impossible)\b", re.I)
# An instruction is not a claim (gate-tuning loop trial, 2026-12-21): a sentence that opens with a base-form verb,
# Do not / Don't, or Never/Always + a base-form word gives an order, so its absolute words are not checked.
# Never/Always + a third-person verb ("Always exits 0") is a claim with the subject left off and stays flagged.
IMPERATIVE = re.compile(
    r"^[\s\-*>#\d.)]*(?:(?:never|always)\s+(?!(?:once|has|have|had|is|was|were|are|been|did|does|do|will|would|"
    r"could|can|should|seen|found|happened)\b)(?!\w*[^s\W]s\b)\w+|(?:do not|don't|don’t)\s+\w+|"
    r"(?:use|show|make|build|keep|run|read|write|add|put|leave|respect|record|check|cross-check|follow|skip|avoid|"
    r"ask|give|include|treat|note|find|pick|apply|report|state|name|cite|quote|mark|draw|hold|let|set|send|open|"
    r"start|stop|try|prefer|limit|match|say|tell|list|count|compare|verify|scope|label|answer|refuse|upload|fill|"
    r"log|save|sort)\b)", re.I)
NUMWORD = re.compile(r"\b(twice|three times|four times|dozen|hundred|thousand|million)\b", re.I)
RELTIME = re.compile(r"\b(today|tonight|yesterday|last night|this morning|this evening|right now)\b", re.I)
DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
NUM = re.compile(r"(?<![\w.\-/])\d[\d,]*(?:\.\d+)?(?![\w])")
# Quantities checked at any size: multipliers, percentages and durations. The cutoff at 12 below skipped
# exactly the small quantities that carried real errors ("about 1.8x" in FM-013, "five months" in
# FM-014); found by the harness eval, 2026-12-20.
# A decimal takes a plural unit ("1.5 hours"), so "section 1.3 second half" is not a duration.
_UNITS = r"(?:second|minute|hour|day|week|month|year)"
# _INT reads thousands separators as part of the number (gate-tuning loop iteration 3, 2026-12-21): without it
# "1,231 hours" was checked as "231 hours" and "2,500%" as "500%".
_INT = r"(?:\d{1,3}(?:,\d{3})+|\d+)"
QTY = re.compile(r"(?<![\w.,\-/])" + _INT + r"(?:\.\d+)?\s?(?:x|×|%)(?!\w)"
                 r"|(?<![\w.,])" + _INT + r"\.\d+\s+" + _UNITS + r"s\b"
                 r"|(?<![\w.,])(?:" + _INT + r"|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)\s+"
                 + _UNITS + r"s?\b", re.I)
QUOTE = re.compile(r"[\"“]([^\"”\n]{3,200})[\"”]")
# A config value is data, not a quotation (gate-tuning loop iteration 2, 2026-12-21): a quoted item inside a list
# literal, or a whole line shaped key: "value", is not checked as something someone said. The list must be bracketed
# and open and close on a quoted item: in prose, a quote between commas is still a quotation (the replay caught that).
LIST_LITERAL = re.compile(r"\[\s*[\"“][^\[\]\n]*[\"”]\s*\]")
KEY_VALUE_QUOTE = re.compile(r"^\s*[\w.\-]+:\s*[\"“][^\"”\n]*[\"”]\s*(?:#.*)?$")


# ---------------------------------------------------------------- text
def _norm(s):
    return re.sub(r"\s+", " ", (s or "").replace("’", "'").replace("“", '"').replace("”", '"')).strip().lower()


def _strip_code_blocks(text):
    return re.sub(r"```.*?```", " ", text, flags=re.S)


def sentences(text):
    text = _strip_code_blocks(text).replace("`", "")
    out = []
    for block in re.split(r"\n\s*\n|\n(?=\s*(?:[-*>|]|\d+[.)]|#+)\s)", text):
        block = re.sub(r"^\s*(?:[-*>|]|\d+[.)]|#+)\s+", "", block.strip())
        for s in re.split(r"(?<=[.!?])\s+(?=[A-Z\"“(*])", block):
            s = " ".join(s.split())
            if len(s) > 2:
                out.append(s)
    return out


def atoms(s):
    """Checkable tokens: dates, quantities (multipliers, percentages, durations) at any size, other numbers
    above 12, quoted phrases of two or more words."""
    found = [("date", d) for d in DATE.findall(s)]
    rest = DATE.sub(" ", s)
    found += [("quantity", q) for q in QTY.findall(rest)]
    rest = QTY.sub(" ", rest)
    for n in NUM.findall(rest):
        digits = n.replace(",", "")
        try:
            if float(digits) <= 12:
                continue
        except ValueError:
            continue
        found.append(("number", n))
    for q in ([] if KEY_VALUE_QUOTE.match(s) else QUOTE.findall(LIST_LITERAL.sub(" ", s))):
        if len(q.split()) >= 2:
            found.append(("quote", q))
    return found


def _flags(s, mode):
    f = []
    if atoms(s):
        f.append("atoms")
    # quoted words are cited, not asserted (their atoms are still checked); [[links]] are names
    bare = re.sub(r"\[\[[^\]]*\]\]", " ", QUOTE.sub(" ", s))
    if ABSENCE.search(bare):
        f.append("absence")
    if VERIFIED.search(bare):
        f.append("verified")
    if mode == "file":
        if ABSOLUTE.search(bare) and not IMPERATIVE.search(bare):
            f.append("absolute")
        if NUMWORD.search(bare):
            f.append("number-word")
        if RELTIME.search(bare):
            f.append("relative-time")
    return f


# ---------------------------------------------------------------- evidence
def evidence(transcript_path):
    """Everything the session SAW: tool results, user messages, hook output. Not the agent's own text."""
    parts = []
    if not transcript_path or not os.path.exists(transcript_path):
        return ""
    with open(transcript_path, encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                d = json.loads(line)
            except ValueError:
                continue
            t = d.get("type")
            if t == "user":
                c = (d.get("message") or {}).get("content")
                if isinstance(c, str):
                    parts.append(c)
                elif isinstance(c, list):
                    for b in c:
                        if b.get("type") == "tool_result":
                            rc = b.get("content")
                            if isinstance(rc, str):
                                parts.append(rc)
                            elif isinstance(rc, list):
                                parts.extend(x.get("text", "") for x in rc if isinstance(x, dict))
                        elif b.get("type") == "text":
                            parts.append(b.get("text", ""))
            elif t == "attachment":
                a = d.get("attachment") or {}
                at = a.get("type")
                if at in ("hook_success", "hook_additional_context"):
                    parts.append(str(a.get("content") or "") + "\n" + str(a.get("stdout") or ""))
                elif at == "queued_command":
                    parts.append(str(a.get("prompt") or ""))
                elif at == "date":
                    parts.append(str(a.get("date") or ""))
    return _norm("\n".join(parts))


def _in_evidence(atom, ev):
    a = _norm(atom)
    return bool(a) and (a in ev or a.replace(",", "") in ev)


# ---------------------------------------------------------------- receipts
def _source_text(src, base):
    p = os.path.expanduser(src)
    if not os.path.isabs(p):
        p = os.path.join(base or os.getcwd(), p)
    with open(p, encoding="utf-8", errors="replace") as f:
        return f.read()


def registry(window_s=WINDOW_S):
    out = []
    if not os.path.exists(REGISTRY):
        return out
    now = time.time()
    with open(REGISTRY, encoding="utf-8") as f:
        for line in f:
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if now - r.get("ts", 0) <= window_s:
                out.append(r)
    return out


def add(claim, source, quote):
    if _norm(quote) not in _norm(_source_text(source, os.getcwd())):
        raise SystemExit(f"REFUSED: quote not found in {source!r}: {quote[:80]!r}")
    _append({"claim": claim, "source": os.path.abspath(os.path.expanduser(source)), "quote": quote})
    print("receipt added")


def judge(claim, reason):
    _append({"claim": claim, "judgment": reason})
    print("judgment recorded")


def _append(r):
    r["ts"] = time.time()
    os.makedirs(os.path.dirname(REGISTRY), exist_ok=True)
    with open(REGISTRY, "a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(r, ensure_ascii=False) + "\n")


def _verified_sidecar(receipts, base):
    """Drop sidecar receipts whose quote is not in its source; report them."""
    good, problems = [], []
    for k, r in enumerate(receipts):
        if not r.get("claim"):
            problems.append(f"receipt {k}: no claim text")
            continue
        if "judgment" in r:
            good.append(r)
            continue
        try:
            if r.get("quote") and _norm(r["quote"]) in _norm(_source_text(r.get("source", ""), base)):
                good.append(r)
            else:
                problems.append(f"receipt {k}: quote not found in {r.get('source')!r}: {r.get('quote', '')[:80]!r}")
        except OSError as e:
            problems.append(f"receipt {k}: source unreadable ({e})")
    return good, problems


# ---------------------------------------------------------------- the check
def check_sentences(sents, mode="file", ev="", receipts=()):
    problems = []
    for s in sents:
        flags = _flags(s, mode)
        if not flags:
            continue
        cover = [r for r in receipts if r.get("claim") and _norm(r["claim"]) in _norm(s)]
        sourced = [r for r in cover if "judgment" not in r]
        covered_text = _norm(" ".join(r.get("quote", "") for r in sourced))
        missing = [v for k, v in atoms(s) if not _in_evidence(v, ev) and _norm(v) not in covered_text
                   and not (sourced and k in ("number", "quantity"))]  # a source may word it differently (a date for "one day")
        if missing:
            problems.append(f"not in anything seen this session: {missing[:4]} in: {s[:120]!r}")
            continue
        if "absence" in flags and not cover:
            problems.append(f"claims an absence with no receipt: {s[:120]!r}")
            continue
        if "verified" in flags and not cover and not any(_in_evidence(v, ev) for _, v in atoms(s)):
            problems.append(f"says it was checked but cites nothing seen: {s[:120]!r}")
            continue
        if mode == "file" and set(flags) & {"absolute", "number-word", "relative-time"} and not cover \
                and not atoms(s):
            problems.append(f"[{','.join(f for f in flags if f != 'atoms')}] needs a receipt or judgment: {s[:120]!r}")
    return problems


def check(draft, sidecar=None, transcript=None):
    """Moltbook draft: header-stripped body against sidecar + registry receipts (+ evidence if given)."""
    sidecar = sidecar or draft + ".receipts.json"
    base = os.path.dirname(os.path.abspath(draft))
    receipts, problems = [], []
    if os.path.exists(sidecar):
        try:
            receipts, problems = _verified_sidecar(json.load(open(sidecar, encoding="utf-8")), base)
        except ValueError as e:
            return False, [f"receipts file unreadable: {e}"]
    receipts += registry()
    problems += check_sentences(sentences(_body(draft)), "file", evidence(transcript), receipts)
    return (not problems), problems


def _body(path):
    lines = open(path, encoding="utf-8").read().splitlines()
    if lines and re.match(r"^\w+:", lines[0]):
        b = next((k for k, l in enumerate(lines) if not l.strip()), len(lines))
        lines = lines[b:]
    return "\n".join(lines)


def disabled():
    return os.path.exists(OFF)


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    a = sys.argv[1:]
    if not a:
        print(__doc__)
        sys.exit(2)
    cmd = a[0]
    if cmd == "add" and len(a) == 4:
        add(a[1], a[2], a[3])
    elif cmd == "judge" and len(a) == 3:
        judge(a[1], a[2])
    elif cmd == "claims" and len(a) == 2:
        for s in sentences(_body(a[1])):
            f = _flags(s, "file")
            if f:
                print(f"({','.join(f)}) {s}")
    elif cmd == "check" and len(a) >= 2:
        ok, probs = check(a[1], a[2] if len(a) > 2 else None)
        for p in probs:
            print("  - " + p)
        print("RECEIPTS OK" if ok else f"RECEIPTS MISSING: {len(probs)} problem(s)")
        sys.exit(0 if ok else 1)
    elif cmd == "check-text" and len(a) >= 2:
        t = a[a.index("--transcript") + 1] if "--transcript" in a else None
        mode = a[a.index("--mode") + 1] if "--mode" in a else "file"
        probs = check_sentences(sentences(open(a[1], encoding="utf-8").read()), mode, evidence(t), registry())
        for p in probs:
            print("  - " + p)
        print("RECEIPTS OK" if not probs else f"RECEIPTS MISSING: {len(probs)} problem(s)")
        sys.exit(0 if not probs else 1)
    else:
        print(__doc__)
        sys.exit(2)
