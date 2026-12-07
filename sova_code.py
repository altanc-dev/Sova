"""Sova code reader (READ ONLY): answers spoken questions about code in a few folders.

How it works (everything is done by plain code, the model only reads the small snippets it is given):
  1. find the files that match the question (file name words + words found inside the files)
  2. cut out only the relevant parts (a function around each hit, or an outline of the file)
  3. ask the local coder model about those snippets (CPU only, so Whisper keeps the GPU)
  4. the answer is kept; ask Sova "what did you find?" to hear it
It never writes anything and never opens files outside CODE_ROOTS.
"""
import os
import re
import time
import difflib
import threading
import datetime

try:
    import ollama
except ImportError:          # only for testing without ollama
    ollama = None

# --------------------------- SETTINGS ---------------------------
CODER_MODEL = "qwen2.5-coder:7b"
CODE_ROOTS = [r"B:\sova"]            # folders Sova may READ. Add more, e.g. r"B:\projects\AlarMap"
CODE_EXTS = {".py", ".md", ".txt", ".json", ".js", ".ts", ".tsx", ".html", ".css", ".c", ".cpp", ".h",
             ".ino", ".java", ".kt", ".cs", ".yml", ".yaml", ".toml", ".gradle", ".xml"}
MAX_FILE_BYTES = 400_000
MAX_CONTEXT_CHARS = 5000             # about 1300 tokens; the model reads ~35 tokens/s, so keep it small
SPOKEN_MAX_CHARS = 380
CODER_KEEP_ALIVE = "2m"              # unload the big model quickly to free RAM
CODER_NUM_GPU = 0                    # 0 = CPU only (keeps the GPU free for Whisper)
LOG_FILE = "sova_actions.log"

# Never read these, even inside CODE_ROOTS.
BLOCKED_NAME = re.compile(r"secret|token|credential|password|passwd|\.env|id_rsa|\.pem$|\.key$|private|\.ssh", re.I)
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", "env", "dist", "build", ".idea", ".vscode"}

CODE_WORDS = {"code", "function", "class", "script", "file", "project", "module", "method", "variable",
              "program", "source", "repo", "repository", "codebase"}
QUESTION_WORDS = {"where", "what", "how", "explain", "find", "why", "which", "summarize", "summarise",
                  "describe", "look", "show", "tell", "read", "check", "does", "do"}
GENERAL_WORDS = {"explain", "describe", "summarize", "summarise", "overview"}
RESULT_PHRASES = ("what did you find", "what you found", "what i found", "what i find", "what's the answer",
                  "what is the answer", "read it again", "are you done", "any result", "what was the result",
                  "what did you find out", "did you find", "ask me what")
STOP = {"what", "where", "does", "this", "that", "with", "from", "have", "about", "there", "which", "would",
        "could", "should", "please", "show", "tell", "explain", "describe", "find", "look", "into", "your",
        "code", "function", "file", "class", "script", "project", "module", "method", "variable", "program",
        "source", "the", "and", "for", "how", "why", "when", "inside", "work", "works", "mean", "means",
        "summarize", "overview", "check", "read", "hey", "okay"}

SYSTEM = ("You are a careful code reviewer. Answer ONLY from the code snippets shown. "
          "Reply in plain English, at most 3 short sentences, no code blocks, no markdown. "
          "If the answer is not in the snippets, say you could not find it.")

# --------------------------- STATE ---------------------------
job = {"running": False, "question": None, "answer": None, "files": [], "started": 0.0}
job_lock = threading.Lock()
notify = None                        # optional callback(text) when a job finishes (e.g. speak on the laptop)
_cache = {"t": 0.0, "files": []}


def _log(kind, detail):
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(f"{datetime.datetime.now().isoformat(timespec='seconds')} | {kind} | {detail}\n")
    except Exception:
        pass


# --------------------------- FILES ---------------------------
def _roots():
    return [os.path.realpath(r) for r in CODE_ROOTS if os.path.isdir(r)]


def allowed(path):
    p = os.path.realpath(path)
    return any(p == r or p.startswith(r + os.sep) for r in _roots()) and not BLOCKED_NAME.search(os.path.basename(p))


def list_files():
    if time.time() - _cache["t"] < 60:
        return _cache["files"]
    files = []
    for root in _roots():
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d.lower() not in SKIP_DIRS and not BLOCKED_NAME.search(d)]
            for fn in filenames:
                p = os.path.join(dirpath, fn)
                if os.path.splitext(fn)[1].lower() not in CODE_EXTS or BLOCKED_NAME.search(fn):
                    continue
                try:
                    if os.path.getsize(p) > MAX_FILE_BYTES:
                        continue
                except OSError:
                    continue
                files.append(p)
        if len(files) > 3000:
            break
    _cache.update(t=time.time(), files=files)
    return files


def read_lines(path):
    if not allowed(path):
        return []
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        return f.read().splitlines()


# --------------------------- FINDING THE RIGHT PLACE ---------------------------
def norm(w):
    return w.lower().replace("sova", "sowa")           # files are named sowa_*, speech says "sova"


def query_tokens(low):
    toks = []
    for t in re.findall(r"[a-z0-9_]+", low.lower()):
        toks.extend([x for x in t.split("_") if x] if "_" in t else [t])
    return [norm(t) for t in toks]


def file_score(path, qtoks):
    stem = os.path.splitext(os.path.basename(path))[0]
    stem_toks = [norm(t) for t in re.split(r"[_\-. ]+", stem) if len(t) >= 2 and t.lower() not in {"py", "js", "ts"}]
    qset = set(qtoks)
    score = sum(5 for t in stem_toks if t in qset)
    if not score:
        for t in stem_toks:
            if len(t) >= 4 and difflib.get_close_matches(t, [q for q in qset if len(q) >= 4], n=1, cutoff=0.8):
                score += 3
    return score


DEF_RE = re.compile(r"^\s*(async\s+def|def|class|function|fun|public|private|protected|static|void)\b")
TOP_DEF_RE = re.compile(r"^(async\s+def|def|class)\s+\w+")


def block_around(lines, idx, length=40):
    start = max(0, idx - 3)
    for j in range(idx, max(-1, idx - 80), -1):
        if DEF_RE.match(lines[j]):
            start = j
            break
    return start, min(len(lines), start + length)


def outline(lines):
    out = [f"{i + 1}: {ln.strip()[:100]}" for i, ln in enumerate(lines) if TOP_DEF_RE.match(ln)]
    return out[:70]


def rank_hits(lines, hits):
    """Definitions first (def timer_command beats a comment that mentions 'timer'), then file order."""
    def weight(i):
        w = 1
        if DEF_RE.match(lines[i]):
            w += 5
        if lines[i].lstrip().startswith(("#", "//", "*")):
            w -= 1
        return w
    return sorted(hits, key=lambda i: (-weight(i), i))


def merge_ranges(ranges):
    ranges = sorted(ranges)
    merged = []
    for a, b in ranges:
        if merged and a <= merged[-1][1] + 2:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    return merged


def pick_snippets(low, ws):
    """Returns (snippet text, [files used]) or (None, [])."""
    qtoks = query_tokens(low)
    terms = [t for t in dict.fromkeys(qtoks) if len(t) >= 4 and t not in STOP]
    scored = []
    for p in list_files():
        fscore = file_score(p, qtoks)
        try:
            lines = read_lines(p)
        except Exception:
            continue
        name_terms = set(norm(t) for t in re.split(r"[_\-. ]+", os.path.splitext(os.path.basename(p))[0]))
        use_terms = [t for t in terms if t not in name_terms]
        hits = [i for i, ln in enumerate(lines) if any(t in norm(ln) for t in use_terms)] if use_terms else []
        total = fscore + min(len(hits), 10)
        if total >= 3:
            scored.append((total, fscore, p, lines, rank_hits(lines, hits)))
    if not scored:
        return None, []
    scored.sort(key=lambda x: -x[0])
    chosen = [s for s in scored[:2] if s[0] >= 0.6 * scored[0][0]]
    general = bool(ws & GENERAL_WORDS)
    budget = MAX_CONTEXT_CHARS // len(chosen)
    parts, used = [], []
    for total, fscore, p, lines, hits in chosen:
        rel = os.path.basename(p)
        if (general and fscore >= 5) or not hits:
            text = "OUTLINE (line: definition):\n" + "\n".join(outline(lines)) + "\n\nSTART OF FILE:\n" + "\n".join(lines[:25])
            used.append(f"{rel} (outline)")
        else:
            ranges = merge_ranges([block_around(lines, h) for h in hits[:4]])
            text = "\n...\n".join("\n".join(f"{i + 1}: {lines[i]}" for i in range(a, b)) for a, b in ranges)
            used.append(f"{rel} (lines {ranges[0][0] + 1}-{ranges[-1][1]})")
        text = re.sub(r"[A-Za-z0-9_\-]{32,}", "<hidden>", text[:budget])      # never show key-like strings to the model
        parts.append(f"### FILE {rel}\n{text}")
    return "\n\n".join(parts), used


# --------------------------- ASKING THE MODEL (background) ---------------------------
def _worker(question, low, ws):
    t0 = time.time()
    answer, used = None, []
    try:
        snippets, used = pick_snippets(low, ws)
        if not snippets:
            answer = "I couldn't find anything about that in the code folders."
        else:
            r = ollama.chat(
                model=CODER_MODEL,
                messages=[{"role": "system", "content": SYSTEM},
                          {"role": "user", "content": f"Question: {question}\n\n{snippets}"}],
                options={"num_gpu": CODER_NUM_GPU, "num_ctx": 4096, "num_predict": 160, "temperature": 0.2},
                keep_alive=CODER_KEEP_ALIVE,
            )
            answer = r["message"]["content"].strip()
    except Exception as e:
        print(f"[Code question failed]: {e}")
        answer = "I couldn't ask the coder model. Is it downloaded in Ollama?"
    with job_lock:
        job.update(running=False, answer=answer, files=used)
    print(f"\n[CODE ANSWER ({time.time() - t0:.0f}s) | files: {', '.join(used) or '-'}]\n{answer}\n")
    _log("code_answer", f"{question} => {answer[:200]}")
    if notify:
        try:
            notify("I'm done. " + spoken(answer))
        except Exception:
            pass


def spoken(text):
    text = " ".join(text.split())
    if len(text) <= SPOKEN_MAX_CHARS:
        return text
    cut = text[:SPOKEN_MAX_CHARS]
    end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
    return (cut[:end + 1] if end > 80 else cut.rstrip()) + " The full answer is on the screen."


def start(question, low, ws):
    with job_lock:
        if job["running"]:
            return "I'm still looking at the last code question."
        job.update(running=True, question=question, answer=None, files=[], started=time.time())
    _log("code_question", question)
    threading.Thread(target=_worker, args=(question, low, ws), daemon=True).start()
    return "Okay, looking through the code. Ask me what I found in a minute."


def result():
    with job_lock:
        if job["running"]:
            return f"Still working on it, {int(time.time() - job['started'])} seconds so far."
        if job["answer"]:
            return spoken(job["answer"])
    return "I don't have a code answer yet. Ask me a question about the code first."


# --------------------------- ENTRY POINT (called from handle_text) ---------------------------
def handle(low, ws, words):
    """Returns a spoken reply, or None if this sentence is not about code."""
    if not _roots():
        return None
    if any(p in low for p in RESULT_PHRASES):
        return result()
    if not (ws & QUESTION_WORDS):
        return None
    about_code = bool(ws & CODE_WORDS) or ".py" in low
    if not about_code and ws & GENERAL_WORDS:
        qtoks = query_tokens(low)
        about_code = any(file_score(p, qtoks) >= 5 for p in list_files())
    if not about_code:
        return None
    return start(low, low, ws)
