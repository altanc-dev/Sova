"""Sova web knowledge: answers factual questions from Wikipedia instead of letting the small LLM guess.

Flow: "who is Yusef Day" -> Wikipedia search (fuzzy, fixes misheard names) -> intro text ->
the local LLM answers using ONLY that text (falls back to the first two sentences).
No API key, no limits. If nothing is found it returns None and the normal chat takes over.
"""
import difflib
import os
import re
import time

import requests

MODEL = "qwen2.5:1.5b"       # set from sowa_listener: sova_web.MODEL = OLLAMA_MODEL
TIMEOUT = 6
UA = {"User-Agent": "SovaAssistant/1.0 (personal voice assistant project)"}
API = "https://en.wikipedia.org/w/api.php"
MAX_EXTRACT = 1400
SPOKEN_MAX = 320

FACT_RE = re.compile(
    r"^(?:(?:please|can you|could you|hey)\s+)*(?:tell me\s+)?"
    r"(?:who(?:'s|\s+(?:is|was|are|were))|what(?:'s|\s+(?:is|was|are|were))|tell me about|do you know(?:\s+about|\s+who|\s+what)?|"
    r"when\s+(?:was|did|is)|where\s+(?:is|was|are)|how\s+(?:old|tall|big|far|long)\s+(?:is|was|are))\s+(.+)$")
# subjects that are small talk, device questions or things other rules handle
SKIP_START = re.compile(r"^(?:you|your|yours|me|my|i|we|us|up|going on|wrong|the matter|the weather|the time|the date|"
                        r"today|tomorrow|tonight|happening|new|good|best|a good|a nice|the best|it|that|this|he|she|they)\b")
SKIP_ANY = {"you", "your", "weather", "time", "date", "temperature", "volume", "light", "lights", "timer", "wear", "mean"}


# ---- names Sova should know (artists, friends...). Add more lines to sova_vocab.txt, one name per line. ----
VOCAB_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sova_vocab.txt")        # optional, hand-written
LEARNED_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sova_learned.txt")    # filled by Sova itself
MAX_LEARNED = 300
HINT_NAMES = 25
DEFAULT_NAMES = ["Travis Barker", "Yussef Dayes"]
_last = {"low": None, "subject": None, "time": 0.0}
CORRECTION_RE = re.compile(r"^(?:no|nope|sorry|actually|wait|not that|i mean|i meant)\b[,.! ]*(?:i mean|i meant)?[,.! ]*(.+)$")
WAKE_JUNK_RE = re.compile(r"^(?:\w+\s+){0,2}sova\b[,.!?]*\s*")


def vocab():
    names = list(DEFAULT_NAMES)
    for path in (VOCAB_FILE, LEARNED_FILE):
        try:
            with open(path, "r", encoding="utf-8") as f:
                names += [ln.strip() for ln in f if ln.strip() and not ln.startswith("#")]
        except OSError:
            pass
    seen, out = set(), []
    for n in names:
        if n.lower() not in seen:
            seen.add(n.lower())
            out.append(n)
    return out


def learn(name):
    """Remember a person/band that Sova just found, so it is recognised (and heard) better next time."""
    if any(n.lower() == name.lower() for n in vocab()):
        return
    try:
        with open(LEARNED_FILE, "a", encoding="utf-8") as f:
            f.write(name + "\n")
        with open(LEARNED_FILE, "r", encoding="utf-8") as f:
            lines = [ln for ln in f.read().splitlines() if ln.strip()]
        if len(lines) > MAX_LEARNED:
            with open(LEARNED_FILE, "w", encoding="utf-8") as f:
                f.write("\n".join(lines[-MAX_LEARNED:]) + "\n")
        print(f"[WEB] learned name: {name}")
    except OSError:
        pass


def vocab_hint():
    """Text to append to the Whisper hint so these names are heard correctly."""
    return " ".join(n + "." for n in vocab()[-HINT_NAMES:])


def _skeleton(t):
    t = re.sub(r"[^a-z ]", "", t.lower()).replace("ph", "f").replace("z", "s").replace("c", "k")
    t = re.sub(r"[aeiouy ]", "", t)
    return re.sub(r"(.)\1+", r"\1", t)


def _similarity(a, b):
    a, b = re.sub(r"[^a-z ]", "", a.lower()), re.sub(r"[^a-z ]", "", b.lower())
    plain = difflib.SequenceMatcher(None, a, b).ratio()
    sk_a, sk_b = _skeleton(a), _skeleton(b)
    sound = difflib.SequenceMatcher(None, sk_a, sk_b).ratio() if sk_a and sk_b else 0.0
    return plain, sound


def fix_with_vocab(subject):
    """Mis-heard name -> closest name from the vocabulary (by spelling or sound)."""
    best, best_score = None, 0.0
    if len(_skeleton(subject)) < 4:
        return None
    for name in vocab():
        plain, sound = _similarity(subject, name)
        score = max(plain, sound - 0.05)
        if (plain >= 0.8 or sound >= 0.72) and score > best_score:
            best, best_score = name, score
    return best


def _subject(low):
    m = FACT_RE.match(low.strip(" .,!?"))
    if not m:
        return None
    s = m.group(1).strip(" .,!?")
    words = s.split()
    if not (1 <= len(words) <= 8):
        return None
    if SKIP_START.match(s) or set(words) & SKIP_ANY:
        return None
    return s


def _search(query):
    r = requests.get(API, params={"action": "query", "list": "search", "srsearch": query, "srlimit": 3,
                                  "srprop": "", "srinfo": "suggestion", "format": "json"}, headers=UA, timeout=TIMEOUT)
    q = r.json().get("query", {})
    titles = [h["title"] for h in q.get("search", [])]
    sug = q.get("searchinfo", {}).get("suggestion")
    if sug and sug.lower() != query.lower():
        titles.append(sug)          # "did you mean" spelling, tried after the normal hits
    return titles


def _extract(title):
    r = requests.get(API, params={"action": "query", "prop": "extracts", "exintro": 1, "explaintext": 1,
                                  "redirects": 1, "titles": title, "format": "json"}, headers=UA, timeout=TIMEOUT)
    pages = r.json().get("query", {}).get("pages", {})
    for p in pages.values():
        return (p.get("extract") or "").strip()
    return ""


def lookup(subject):
    """Returns (title, extract) of the best matching article, or None."""
    for title in _search(subject):
        text = _extract(title)
        if not text or re.search(r"\bmay refer to\b|\bcan refer to\b|\bmay also refer\b", text[:300]):
            continue
        return title, text[:MAX_EXTRACT]
    return None


def _first_sentences(text, n=2):
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z])", " ".join(text.split()))
    return " ".join(parts[:n])


def _ask_llm(question, title, text):
    import ollama
    r = ollama.chat(
        model=MODEL,
        messages=[{"role": "system", "content":
                   "You answer a spoken question. Use ONLY the text below. Answer in at most two short sentences. "
                   "If the text does not answer the question, say you could not find that. "
                   f"Topic: {title}\nText: {text}"},
                  {"role": "user", "content": question}],
        options={"temperature": 0.1, "num_predict": 90},
        keep_alive=-1,
    )
    return r["message"]["content"].strip()


def _shorten(t):
    t = " ".join(t.split())
    if len(t) <= SPOKEN_MAX:
        return t
    cut = t[:SPOKEN_MAX]
    end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
    return cut[:end + 1] if end > 60 else cut.rstrip()


def _answer_for(low, subject):
    """Looks the subject up and builds the spoken answer; returns None if nothing usable was found."""
    fixed = fix_with_vocab(subject)
    query = fixed or subject
    try:
        hit = lookup(query)
    except Exception as e:
        print(f"[web lookup error]: {e}")
        return None
    if not hit:
        return None
    title, text = hit
    title_clean = re.sub(r"\s*\(.*?\)", "", title).strip()
    plain, sound = _similarity(query, title_clean)
    q_tokens = set(re.sub(r"[^a-z ]", "", query.lower()).split())
    t_tokens = set(re.sub(r"[^a-z ]", "", title_clean.lower()).split())
    if max(plain, sound) < 0.55 and not (q_tokens & t_tokens):
        print(f"[WEB] weak match {query!r} -> {title!r}, not trusting it")
        return f"I couldn't find anything called {subject}. Can you say it again or spell it?"
    try:
        answer = _ask_llm(low.replace(subject, query), title, text) or _first_sentences(text)
    except Exception as e:
        print(f"[web llm error]: {e}")
        answer = _first_sentences(text)
    if re.search(r"could not find|couldn't find|not (?:mentioned|in the text|provided)|does not (?:say|mention)", answer, re.I):
        answer = _first_sentences(text)
    answer = _shorten(answer)
    if fixed and fixed.lower() != subject.lower():
        answer = f"You mean {fixed}. " + answer
    elif max(plain, sound) < 0.8 and not q_tokens <= t_tokens:
        answer = f"I think you mean {title_clean}. " + answer
    strong = bool(fixed) or max(plain, sound) >= 0.8 or q_tokens <= t_tokens
    if strong and re.match(r"^who\b", low) and 2 <= len(title_clean.split()) <= 4 and not re.search(r"\d", title_clean):
        learn(title_clean)
    print(f"[WEB] {subject!r} -> {query!r} -> {title!r}")
    return answer


def handle(low, ws=None):
    """Spoken answer or None (not a factual question / nothing found / no internet)."""
    low = WAKE_JUNK_RE.sub("", low.strip(), count=1) if re.match(r"^(?:\w+\s+){0,2}sova\b", low.strip()) else low
    subject = _subject(low)
    if not subject and _last["low"] and time.time() - _last["time"] < 90:
        m = CORRECTION_RE.match(low.strip(" .,!?"))
        if m and 1 <= len(m.group(1).split()) <= 5:
            new_subject = m.group(1).strip(" .,!?")
            new_low = _last["low"].replace(_last["subject"], new_subject)
            answer = _answer_for(new_low, new_subject)
            if answer:
                _last.update(low=new_low, subject=new_subject, time=time.time())
            return answer
    if not subject:
        return None
    answer = _answer_for(low, subject)
    if answer:
        _last.update(low=low, subject=subject, time=time.time())
    return answer
