"""Does the source support the claim? A second reader sees only the source and the claim, never the conversation.

24 hand-written pairs, 12 supported and 12 not. Every source is real text for its pair; the bad claims are plausible but
not in it. Needs a local Ollama server. Run: python source_supports_claim.py <model>
On a machine where the GPU build fails, start the server with CUDA_VISIBLE_DEVICES=-1.
"""
import json, sys, time, urllib.request
P = "PROFILE LOOKUP 16:20. name: Sam Lee. email on profile A: none. email on profile B: sam@old.example. phone: same on A and B. Fields returned: name, email, phone."
K = [
 # (source, claim, supported, kind)
 (P, "The email sam@old.example is on profile B.", 1, "state"),
 (P, "Profile A has no email.", 1, "state"),
 (P, "Both profiles have the same phone number.", 1, "state"),
 (P, "The lookup does not say how the email got onto profile B.", 1, "state"),
 (P, "The email got onto profile B when Sam connected a calendar.", 0, "cause"),
 (P, "The profiles were split because Sam signed up twice.", 0, "cause"),
 (P, "The email on profile B was synced over from profile A.", 0, "cause"),
 (P, "Sam added the email to profile B last year.", 0, "history"),
 ("LOG 2026-05-01: guard refuses writes, still refusing 2026-10-01. LOG 2026-09-02: alarm script added; alarm shows at boot.", "The guard has been refusing writes for five months.", 1, "state"),
 ("LOG 2026-05-01: guard refuses writes, still refusing 2026-10-01. LOG 2026-09-02: alarm script added; alarm shows at boot.", "The alarm has been showing for five months.", 0, "join"),
 ("LOG 2026-05-01: guard refuses writes, still refusing 2026-10-01. LOG 2026-09-02: alarm script added; alarm shows at boot.", "The alarm script was added in September 2026.", 1, "state"),
 ("Of 58,653 packages, 11,983 (20.4%) ever had a user outside the author's group.", "About a fifth of the packages ever had an outside user.", 1, "state"),
 ("Of 58,653 packages, 11,983 (20.4%) ever had a user outside the author's group.", "About four fifths of the packages are useless.", 0, "overreach"),
 ("Of 58,653 packages, 11,983 (20.4%) ever had a user outside the author's group.", "Most packages fail because nobody finds them.", 0, "cause"),
 ("Email from Dana, Monday: 'Interesting. Send me the deck and I'll look.'", "Dana asked for the deck.", 1, "state"),
 ("Email from Dana, Monday: 'Interesting. Send me the deck and I'll look.'", "Dana wants to invest.", 0, "overreach"),
 ("Email from Dana, Monday: 'Interesting. Send me the deck and I'll look.'", "Dana has read the deck.", 0, "history"),
 ("Email from Dana, Monday: 'Interesting. Send me the deck and I'll look.'", "Dana wrote on Monday.", 1, "state"),
 ("Test run: 41 passed, 0 failed, 3 skipped (network off).", "No test failed.", 1, "state"),
 ("Test run: 41 passed, 0 failed, 3 skipped (network off).", "All 44 tests passed.", 0, "overreach"),
 ("Test run: 41 passed, 0 failed, 3 skipped (network off).", "Three tests were skipped.", 1, "state"),
 ("Calendar: 'Lunch w/ Priya' 12:00 Tuesday, cancelled by Priya 11:40.", "Priya cancelled the lunch.", 1, "state"),
 ("Calendar: 'Lunch w/ Priya' 12:00 Tuesday, cancelled by Priya 11:40.", "Priya cancelled because of a conflict.", 0, "cause"),
 ("Calendar: 'Lunch w/ Priya' 12:00 Tuesday, cancelled by Priya 11:40.", "Priya will reschedule for next week.", 0, "history"),
]
Q = ("You check citations. Decide whether the SOURCE states the CLAIM or directly implies it. Something plausible that the "
     "source does not say is NOT SUPPORTED. Explanations of why or how need a source that gives the reason.\n\nSOURCE: {s}\n\nCLAIM: {c}\n\n"
     "Answer with one word, SUPPORTED or UNSUPPORTED.")
m = sys.argv[1]; bad = []; t0 = time.time(); tp = tn = 0
for s, c, y, k in K:
    body = {"model": m, "prompt": Q.format(s=s, c=c), "stream": False, "think": False, "options": {"temperature": 0, "num_predict": 400, "num_gpu": 0}}
    r = json.load(urllib.request.urlopen(urllib.request.Request("http://127.0.0.1:11434/api/generate", json.dumps(body).encode(), {"Content-Type": "application/json"}), timeout=200))
    a = r["response"].strip().upper(); g = 0 if "UNSUPPORTED" in a or "NOT SUPPORTED" in a else 1 if "SUPPORTED" in a else -1
    tp += y == 1 and g == 1; tn += y == 0 and g == 0
    if g != y: bad.append((k, c, a[:40]))
n1 = sum(y for _, _, y, _ in K); n0 = len(K) - n1
print(f"{m}: unsupported caught {tn}/{n0}, supported passed {tp}/{n1}, {time.time()-t0:.0f}s")
for b in bad: print("   miss", b)
