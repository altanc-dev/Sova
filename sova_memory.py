"""Sova memory: remembers facts about you and earlier conversations, stored in B:\\sova\\memory\\ (plain text).

- facts.txt  : one fact per line ("The user plays drums in a band called Yugoslavia"). Learned automatically from
               what you say about yourself, or when you say "remember that ...". You can open and edit it.
- log.jsonl  : the conversation log (last 400 turns).
Voice commands: "remember that ...", "what do you know about me", "forget about ...", "forget everything",
                "what did we talk about".
The memory is added to the LLM's instructions automatically (only the facts that look relevant to the question).
"""
import difflib
import json
import os
import re
import threading
import time

BASE = os.path.dirname(os.path.abspath(__file__))
MEM_DIR = os.path.join(BASE, "memory")
FACTS = os.path.join(MEM_DIR, "facts.txt")
LOG = os.path.join(MEM_DIR, "log.jsonl")
MAX_FACTS = 200
MAX_LOG = 400
CONTEXT_FACTS = 8
CONTEXT_CHARS = 650

_lock = threading.Lock()
_orig_chat = None
_model = "qwen2.5:1.5b"
_session_start = time.time()

SELF_RE = re.compile(r"\b(i am|i'm|im|i play|i have|i've|i like|i love|i live|i study|i work|i prefer|i hate|i don't like|"
                     r"i do not like|my|we are|we're|we have|we play|our)\b")
SECRET_RE = re.compile(r"password|passcode|token|secret|api key|\b\d{6,}\b", re.I)
TRANSIENT_RE = re.compile(r"\b(?:going to|gonna|about to|right now|tonight|today|tomorrow|this (?:morning|evening|afternoon)|"
                          r"tired|sleepy|i'?m (?:well|good|fine|okay|ok|great|happy|sad|busy|bored|angry|excited)|i am (?:well|good|fine|okay|ok|great|happy|sad|busy|bored|angry|excited)|the user is (?:well|good|fine|okay|ok|great|happy|sad|busy|bored|angry|excited)\b|sleep|hungry|bored|eating|watching|listening to|at the moment|currently going|going out|going home)\b", re.I)
STOP = set("the a an and or of to in on at is are was were be it that this for with you your i my me we our do does did have has".split())


# ---------------------------------------------------------------- storage
def _read_facts():
    try:
        with open(FACTS, "r", encoding="utf-8") as f:
            return [ln.strip().lstrip("- ").strip() for ln in f if ln.strip() and not ln.startswith("#")]
    except OSError:
        return []


def _write_facts(facts):
    os.makedirs(MEM_DIR, exist_ok=True)
    with open(FACTS, "w", encoding="utf-8") as f:
        f.write("# What Sova remembers. One fact per line, edit freely.\n")
        for x in facts[-MAX_FACTS:]:
            f.write(f"- {x}\n")


def _tokens(t):
    return {w for w in re.findall(r"[a-z0-9']+", t.lower()) if w not in STOP and len(w) > 2}


def add_fact(fact):
    fact = " ".join(fact.split()).strip(" .")
    if len(fact) < 8 or len(fact) > 200 or SECRET_RE.search(fact):
        return False
    with _lock:
        facts = _read_facts()
        for x in facts:
            if difflib.SequenceMatcher(None, x.lower(), fact.lower()).ratio() > 0.8:
                return False
        facts.append(fact)
        _write_facts(facts)
    print(f"[MEMORY] saved: {fact}")
    return True


def forget(query):
    qt = _tokens(query)
    if not qt:
        return 0
    with _lock:
        facts = _read_facts()
        keep = [x for x in facts if not (len(qt & _tokens(x)) >= max(1, min(2, len(qt))))]
        removed = len(facts) - len(keep)
        if removed:
            _write_facts(keep)
    return removed


def forget_all():
    with _lock:
        facts = _read_facts()
        if facts:
            os.makedirs(MEM_DIR, exist_ok=True)
            with open(os.path.join(MEM_DIR, "facts_backup.txt"), "w", encoding="utf-8") as f:
                f.write("\n".join(f"- {x}" for x in facts) + "\n")
        _write_facts([])
    return len(facts)


def _read_log():
    try:
        with open(LOG, "r", encoding="utf-8") as f:
            return [json.loads(ln) for ln in f if ln.strip()]
    except (OSError, ValueError):
        return []


def _append_log(user, reply):
    os.makedirs(MEM_DIR, exist_ok=True)
    rows = _read_log()
    rows.append({"t": int(time.time()), "user": user, "sova": reply})
    rows = rows[-MAX_LOG:]
    with open(LOG, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


# ---------------------------------------------------------------- context for the LLM
def context(question=""):
    facts = _read_facts()
    if not facts:
        return "\nYou know nothing personal about the user yet. Never pretend to remember anything about them."
    qt = _tokens(question)
    scored = sorted(range(len(facts)), key=lambda i: (len(qt & _tokens(facts[i])), i), reverse=True)
    chosen = sorted(scored[:CONTEXT_FACTS])
    lines, total = [], 0
    for i in chosen:
        if total + len(facts[i]) > CONTEXT_CHARS:
            break
        lines.append("- " + facts[i])
        total += len(facts[i])
    return ("\nThings you know about the user from earlier talks (use them only when relevant, never invent more, "
            "never repeat them unprompted). If asked about something not listed, say you don't remember it, never pretend:\n" + "\n".join(lines))


GENRES = "post-punk, punk, rock, jazz, funk, metal, indie, hip hop, drum and bass."


def hint():
    """Words from your facts (names, genres, hyphenated terms) + common genres, appended to the Whisper hint."""
    seen, words = set(), []
    for fact in _read_facts()[-40:]:
        for w in re.findall(r"[A-Z][\w'-]{2,}|\b\w+-\w+\b", fact):
            if w.lower() not in seen and w.lower() not in ("the", "the user", "user's"):
                seen.add(w.lower())
                words.append(w)
    return (" ".join(w + "." for w in words[-20:]) + " " + GENRES).strip()


def install(ollama_module, model):
    """Adds the memory to every Sova chat/router call by wrapping ollama.chat."""
    global _orig_chat, _model
    _model = model
    if getattr(ollama_module.chat, "_sova_mem", False):
        return
    _orig_chat = ollama_module.chat

    def chat(*a, **kw):
        msgs = kw.get("messages")
        try:
            if msgs and msgs[0].get("role") == "system" and "You are Sova" in msgs[0].get("content", ""):
                last_user = next((m["content"] for m in reversed(msgs) if m.get("role") == "user"), "")
                ctx = context(last_user)
                if ctx:
                    kw["messages"] = [dict(msgs[0], content=msgs[0]["content"] + ctx), *msgs[1:]]
        except Exception as e:
            print(f"[memory context error]: {e}")
        return _orig_chat(*a, **kw)

    chat._sova_mem = True
    ollama_module.chat = chat


# ---------------------------------------------------------------- learning
def _extract(user_text):
    r = _orig_chat(
        model=_model,
        messages=[{"role": "system", "content":
                   "From the user's message, list lasting facts about the USER (who they are, what they play or study, "
                   "their band, likes, plans). Only LASTING facts the user clearly said about themselves (identity, band, instrument, studies, work, long-term likes or plans). Ignore anything temporary: mood, tiredness, what they are doing or about to do right now, greetings, small talk. "
                   "Write each as a short sentence starting with 'The user'. The earlier message (if any) only tells who 'she' or 'he' is. Also include lasting facts about people close to the user (girlfriend, family, bandmates), for example: The user's girlfriend is from Ecuador. "
                   'Reply with JSON only: {"facts": ["..."]}. Use an empty list if there is nothing.'},
                  {"role": "user", "content": user_text}],
        format="json", options={"temperature": 0, "num_predict": 120}, keep_alive=-1)
    data = json.loads(r["message"]["content"])
    facts = data.get("facts", []) if isinstance(data, dict) else []
    return [f for f in facts if isinstance(f, str) and f.lower().startswith("the user")][:2]


def _learn_worker(user_text):
    try:
        for fact in _extract(user_text):
            if not TRANSIENT_RE.search(fact):
                add_fact(fact)
    except Exception as e:
        print(f"[memory learn error]: {e}")


_recent = []        # (time, text) of the last user messages, to understand "she / he"
PERSON_RE = re.compile(r"\b(?:girlfriend|boyfriend|friend|brother|sister|mother|mom|dad|father|teacher|bandmate|wife|husband|cousin|roommate)\b")
PRONOUN_RE = re.compile(r"\b(?:she|he|her|his|they|their)\b")


def _pronoun_followup(low):
    """True when this sentence talks about 'she/he' right after the user mentioned a person."""
    now = time.time()
    return bool(PRONOUN_RE.search(low) and any(now - t < 120 and PERSON_RE.search(x) for t, x in _recent[-2:]))


def _remember(low):
    _recent.append((time.time(), low))
    del _recent[:-3]


def observe(user_text, reply):
    """Call after every turn: logs it and learns facts about the user in the background."""
    if not user_text or not reply:
        return
    try:
        _append_log(user_text, reply)
    except OSError:
        pass
    low = user_text.lower()
    follow = _pronoun_followup(low)
    prev = _recent[-1][1] if _recent else ""
    _remember(low)
    if ((SELF_RE.search(low) or follow) and "?" not in user_text and len(user_text.split()) >= 4
            and not SECRET_RE.search(low) and not TRANSIENT_RE.search(low) and _orig_chat):
        threading.Thread(target=_learn_worker, args=(("Earlier message: " + prev + "\nMessage: " + user_text) if follow else user_text,), daemon=True).start()


# ---------------------------------------------------------------- voice commands
def handle(low, ws=None):
    t = low.strip(" .,!?")
    m = re.match(r"^(?:please\s+)?(?:remember|note|keep in mind)\s+(?:that\s+)?(.+)$", t)
    if m:
        fact = m.group(1)
        fact = re.sub(r"^(?:i am|i'm)\b", "the user is", fact, flags=re.I)
        fact = re.sub(r"^i\s+(like|love|hate|play|study|work|live|prefer|have)\b", lambda mm: "the user " + mm.group(1) + ("es" if mm.group(1) in ("watch","go") else "s"), fact, flags=re.I)
        fact = re.sub(r"\bmy\b", "the user's", fact, flags=re.I)
        if not fact.lower().startswith("the user"):
            fact = "The user said: " + fact
        fact = fact[0].upper() + fact[1:]
        return "Okay, I'll remember that." if add_fact(fact) else "I already know that, or it was too short to keep."
    if re.search(r"\bwhat (?:do you|did you) (?:know|remember) about me\b|\bwhat do you know about me\b", t):
        facts = _read_facts()
        if not facts:
            return "I don't know much about you yet. Tell me about yourself."
        return "Here is what I know. " + " ".join(x.rstrip(".") + "." for x in facts[-4:])
    if re.search(r"\bforget (?:everything|all)\b|\bclear (?:your|my) memory\b|\bwipe your memory\b", t):
        n = forget_all()
        return f"Okay, I forgot {n} things. A backup is in the memory folder." if n else "My memory is already empty."
    m = re.match(r"^forget (?:about\s+|that\s+)?(.+)$", t)
    if m and not re.match(r"^(?:it|this|that)$", m.group(1)):
        n = forget(m.group(1))
        return f"Okay, I forgot {n} thing{'s' if n != 1 else ''} about that." if n else "I don't have anything about that."
    if re.search(r"\bwhat did we (?:talk|speak) about\b|\bwhat have we been talking about\b", t):
        rows = [r for r in _read_log() if r.get("user")][-3:]
        if not rows:
            return "We haven't talked much yet."
        return "Recently you said: " + " Then: ".join(r["user"].strip(" .") + "." for r in rows)
    return None
