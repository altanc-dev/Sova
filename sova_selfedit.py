"""Sova self-edit: Sova proposes code changes, you approve them.

"propose a change: make the reminder check run every 10 seconds"   -> the coder model drafts a patch in the background
"what did you propose" / "read the proposal"                       -> short summary of the find/replace
"apply the proposal"                                               -> validated copy was already tested; now applied for real (+restart, rollback)
"discard the proposal"
Safety chain: model output must be valid JSON -> every `find` must exist exactly once -> compiles -> all module self-tests pass
(all checked on a COPY) -> only then does it wait for your approval -> applied with backup and automatic rollback.
Never touches token/credential files. A 7B model on the CPU will often fail on bigger changes: small, precise requests work best.
"""
import json
import os
import re
import threading
import time

hub = None
CODER_MODEL = "qwen2.5-coder:7b"
FORBIDDEN = ("sova_patch.py", "sova_selftest.py", "sova_selfedit.py", "sova_pi_watchdog.py")   # the safety net can't edit itself
state = {"running": False, "proposal": None, "desc": ""}
lock = threading.Lock()
PROPOSE_RE = re.compile(r"^(?:please\s+)?(?:propose|suggest|draft|prepare)\s+(?:a\s+)?(?:change|patch|fix|edit|code change)\s*(?:to|for|so that|:|that)?\s*(.+)$|"
                        r"^(?:please\s+)?change\s+(?:the\s+)?code\s+(?:so\s+(?:that\s+)?|to\s+)(.+)$")

SYSTEM = ("You edit Python source code. Reply with ONLY a JSON object: "
          '{"edits":[{"file":"<name.py>","find":"<exact existing text, copied character for character>","replace":"<new text>"}]}. '
          "Rules: `find` must be copied EXACTLY from the code shown, keep it short but unique (one to five lines), keep indentation, "
          "change as little as possible, no explanations, no markdown.")


def setup(h):
    global hub
    hub = h


def _dir():
    d = os.path.join(os.path.dirname(os.path.abspath(__file__)), "patches", "proposed")
    os.makedirs(d, exist_ok=True)
    return d


def _context(request):
    import sova_code
    qtoks = sova_code.query_tokens(request.lower())
    best = None
    for p in sova_code.list_files():
        if not p.endswith(".py") or os.path.basename(p) in FORBIDDEN:
            continue
        score = sova_code.file_score(p, qtoks)
        lines = sova_code.read_lines(p)
        terms = [t for t in dict.fromkeys(qtoks) if len(t) >= 4]
        hits = [i for i, ln in enumerate(lines) if any(t in sova_code.norm(ln) for t in terms)]
        total = score + min(len(hits), 12)
        if best is None or total > best[0]:
            best = (total, p, lines, hits)
    if not best or best[0] < 2:
        return None, None
    _, p, lines, hits = best
    ranges = sova_code.merge_ranges([sova_code.block_around(lines, h, 30) for h in sova_code.rank_hits(lines, hits)[:3]]) if hits else [(0, min(len(lines), 60))]
    text = "\n...\n".join("\n".join(lines[a:b]) for a, b in ranges)[:5500]
    return os.path.basename(p), text


def extract_json(text):
    text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip()
    a, b = text.find("{"), text.rfind("}")
    if a < 0 or b < 0:
        raise ValueError("no JSON")
    return json.loads(text[a:b + 1])


def check_patch(patch):
    """Returns (ok, message). Rejects forbidden files, then dry-runs on a copy through sova_patch.validate()."""
    import sova_patch
    edits = patch.get("edits") if isinstance(patch, dict) else None
    if not edits or not isinstance(edits, list):
        return False, "the model gave no edits"
    for e in edits:
        if not isinstance(e, dict) or not e.get("file") or ("find" not in e and "create" not in e):
            return False, "malformed edit"
        if os.path.basename(e["file"]) in FORBIDDEN:
            return False, f"{e['file']} is protected"
        if "find" in e and e["find"] == e.get("replace"):
            return False, "the edit changes nothing"
    return sova_patch.validate(patch)


def _worker(request):
    t0 = time.time()
    msg = ""
    try:
        name, code = _context(request)
        if not name:
            msg = "I couldn't tell which file that change belongs to."
        else:
            import ollama
            r = ollama.chat(model=CODER_MODEL, messages=[
                {"role": "system", "content": SYSTEM},
                {"role": "user", "content": f"Request: {request}\n\nFILE {name}:\n{code}"}],
                options={"num_gpu": 0, "num_ctx": 4096, "num_predict": 500, "temperature": 0.1}, keep_alive="2m")
            patch = extract_json(r["message"]["content"])
            ok, why = check_patch(patch)
            if not ok:
                msg = f"I drafted a change but it didn't pass the checks: {why[:140]}"
            else:
                path = os.path.join(_dir(), time.strftime("%Y%m%d_%H%M%S") + "_proposal.json")
                with open(path, "w", encoding="utf-8") as f:
                    json.dump(patch, f, indent=1, ensure_ascii=False)
                with lock:
                    state.update(proposal=path, desc=describe(patch))
                msg = f"I have a tested proposal: {state['desc']} Say apply the proposal, or discard it."
    except Exception as e:
        print(f"[selfedit failed]: {e}")
        msg = "I couldn't draft that change."
    finally:
        with lock:
            state["running"] = False
    print(f"[SELFEDIT ({time.time() - t0:.0f}s)] {msg}")
    hub.say(msg, "Sova proposal")


def describe(patch):
    files = sorted({os.path.basename(e["file"]) for e in patch["edits"]})
    first = patch["edits"][0]
    new = (first.get("replace") or first.get("create") or "").strip().splitlines()
    peek = (new[0].strip()[:70] if new else "")
    return f"{len(patch['edits'])} edit{'s' if len(patch['edits']) != 1 else ''} in {', '.join(files)}, first change: {peek}."


def _apply(_data=None):
    import shutil
    import sova_patch
    with lock:
        path = state["proposal"]
        state.update(proposal=None, desc="")
    if not path or not os.path.isfile(path):
        return "There is no proposal to apply."
    os.makedirs(sova_patch.PATCH_DIR, exist_ok=True)
    target = os.path.join(sova_patch.PATCH_DIR, "proposal_" + os.path.basename(path))
    shutil.move(path, target)
    return sova_patch.handle("apply the patch") or "Nothing happened."


def handle(low, ws=None):
    t = low.strip(" .,!?")
    m = PROPOSE_RE.match(t)
    if m:
        request = next(g for g in m.groups() if g).strip()
        with lock:
            if state["running"]:
                return "I'm still drafting the last proposal."
            state["running"] = True
        hub.run_in_background(_worker, request)
        return "Okay, drafting it. I'll tell you when it's tested, it can take a couple of minutes."
    if re.match(r"^(?:what did you propose|read (?:me )?the proposal|what(?:'s| is) the proposal)$", t):
        with lock:
            return state["desc"] or "I have no proposal waiting."
    if re.match(r"^(?:apply|accept|approve|install)\s+(?:the\s+)?proposal$", t):
        with lock:
            if not state["proposal"]:
                return "I have no proposal waiting."
        return _apply()
    if re.match(r"^(?:discard|delete|drop|reject|cancel)\s+(?:the\s+)?proposal$", t):
        with lock:
            p, state["proposal"], state["desc"] = state["proposal"], None, ""
        if p and os.path.isfile(p):
            os.remove(p)
            return "Discarded."
        return "I have no proposal waiting."
    return None


def selftest():
    fails = []
    p = extract_json('```json\n{"edits":[{"file":"a.py","find":"x","replace":"y"}]}\n```')
    if p["edits"][0]["replace"] != "y":
        fails.append("selfedit extract_json")
    try:
        extract_json("no json here")
        fails.append("selfedit should reject text")
    except ValueError:
        pass
    if check_patch({"edits": []})[0] or check_patch({"edits": [{"file": "sova_patch.py", "find": "a", "replace": "b"}]})[0]:
        fails.append("selfedit protection")
    if check_patch({"edits": [{"file": "a.py", "find": "a", "replace": "a"}]})[0]:
        fails.append("selfedit no-op")
    for q, ok in [("propose a change to make the reminder check every 10 seconds", True), ("change the code so the volume step is 5", True),
                  ("what's the weather", False), ("change the light to blue", False)]:
        if bool(PROPOSE_RE.match(q)) != ok:
            fails.append(f"selfedit regex {q!r}")
    return fails
