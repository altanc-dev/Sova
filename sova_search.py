"""Sova web search: current things Wikipedia doesn't know (prices, scores, news, "latest ...").

- "what's the latest news about Tesla" / "latest news"  -> Google News headlines (RSS, no key)
- "how much does a Raspberry Pi 5 cost" / "who won the match yesterday" / "what's the price of bitcoin"
  -> DuckDuckGo results, the local LLM answers ONLY from the result snippets (or reads the top snippet).
Plain facts ("who is Yussef Dayes") are handled by the Wikipedia tool (sova_web).
"""
import html
import re
import urllib.parse
import xml.etree.ElementTree as ET

import requests

hub = None
TIMEOUT = 8
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) SovaAssistant/1.0"}
SPOKEN_MAX = 340

NEWS_RE = re.compile(r"^(?:what(?:'s| is| are)\s+)?(?:the\s+)?(?:latest|today's|recent|top)\s+(?:news|headlines)(?:\s+(?:about|on|for|from|in)\s+(.+))?$|"
                     r"^(?:any\s+)?news\s+(?:about|on|for)\s+(.+)$|^(?:tell me\s+)?the\s+news$|^what(?:'s| is) in the news$")
FRESH_RE = re.compile(r"^(?:what(?:'s| is| was| are)|how much(?: is| are| does| do| did)?|how many|who won|who is winning|when is|when does|when did|"
                      r"is there|are there|where can i (?:buy|find))\b.*\b(?:latest|current|currently|price|prices|cost|costs|score|scores|"
                      r"results?|release date|worth|exchange rate|open today|playing|trending|new|newest|happening|stock|yesterday|last night)\b")
SKIP_RE = re.compile(r"\b(?:weather|temperature|time|date|volume|timer|light|lights|my|your|you|me|i)\b")
WIKI_FIRST = re.compile(r"^(?:who|what)(?:'s| is| was| are| were)\s+(?:the\s+)?(?:a\s+|an\s+)?[\w' -]{1,40}$")


def setup(h):
    global hub
    hub = h


# ---------------------------------------------------------------- news
def news(topic=None):
    if topic:
        url = "https://news.google.com/rss/search?q=" + urllib.parse.quote_plus(topic) + "&hl=en-US&gl=US&ceid=US:en"
    else:
        url = "https://news.google.com/rss?hl=en-US&gl=US&ceid=US:en"
    r = requests.get(url, headers=UA, timeout=TIMEOUT)
    root = ET.fromstring(r.content)
    titles = []
    for item in root.iter("item"):
        t = html.unescape(item.findtext("title") or "").strip()
        t = re.sub(r"\s+-\s+[^-]{2,40}$", "", t)           # drop " - Source name"
        if t and t not in titles:
            titles.append(t)
        if len(titles) >= 3:
            break
    return titles


# ---------------------------------------------------------------- web results
def _clean(x):
    return " ".join(html.unescape(re.sub(r"<[^>]+>", "", x)).split())


def parse_ddg(page):
    out = []
    for block in re.split(r'<div[^>]+class="[^"]*result\b[^"]*"', page)[1:]:
        a = re.search(r'class="result__a"[^>]*>(.*?)</a>', block, re.S)
        s = re.search(r'class="result__snippet"[^>]*>(.*?)</a>', block, re.S) or re.search(r'class="result__snippet"[^>]*>(.*?)</', block, re.S)
        if a and s:
            out.append((_clean(a.group(1)), _clean(s.group(1))))
        if len(out) >= 4:
            break
    return out


def parse_ddg_lite(page):
    titles = re.findall(r"class=['\"]result-link['\"][^>]*>(.*?)</a>", page, re.S)
    snips = re.findall(r"class=['\"]result-snippet['\"][^>]*>(.*?)</td>", page, re.S)
    return [(_clean(t), _clean(s)) for t, s in zip(titles, snips)][:4]


def parse_mojeek(page):
    out = []
    for block in re.split(r"<li[\s>]", page)[1:]:
        a = re.search(r'class="title"[^>]*>(.*?)</a>', block, re.S)
        s = re.search(r'class="s"[^>]*>(.*?)</p>', block, re.S)
        if a and s:
            out.append((_clean(a.group(1)), _clean(s.group(1))))
        if len(out) >= 4:
            break
    return out


def parse_bing(page):
    out = []
    for block in re.split(r'<li class="b_algo"', page)[1:]:
        a = re.search(r"<h2[^>]*>.*?<a[^>]*>(.*?)</a>", block, re.S)
        s = re.search(r"<p[^>]*>(.*?)</p>", block, re.S)
        if a and s and _clean(s.group(1)):
            out.append((_clean(a.group(1)), _clean(s.group(1))))
        if len(out) >= 4:
            break
    return out


BACKENDS = [
    ("mojeek", lambda q: requests.get("https://www.mojeek.com/search", params={"q": q}, headers=UA, timeout=TIMEOUT), parse_mojeek),
    ("bing", lambda q: requests.get("https://www.bing.com/search", params={"q": q, "setlang": "en", "cc": "US", "mkt": "en-US"}, headers=UA, timeout=TIMEOUT), parse_bing),
    ("ddg-lite", lambda q: requests.post("https://lite.duckduckgo.com/lite/", data={"q": q}, headers=UA, timeout=TIMEOUT), parse_ddg_lite),
    ("ddg", lambda q: requests.post("https://html.duckduckgo.com/html/", data={"q": q}, headers=UA, timeout=TIMEOUT), parse_ddg),
]
_good = {"name": None}


def to_query(q):
    """Spoken question -> search keywords ("how much does a raspberry pi 5 cost" -> "raspberry pi 5 price")."""
    q = q.lower().strip(" ?.!")
    price = bool(re.search(r"\b(?:how much|price|prices|cost|costs|worth)\b", q))
    q = re.sub(r"^(?:hey\s+)?(?:what(?:'s| is| are| was)|how much(?: is| are| does| do| did)?|how many|who won|who is|when is|when does|where can i (?:buy|find)|is there|are there)\s+", "", q)
    q = re.sub(r"^(?:the|a|an)\s+", "", q)
    q = re.sub(r"\b(?:does|do|did|will|would|cost|costs|worth|currently|right now)\b", " ", q)
    q = " ".join(q.split())
    if price and "price" not in q:
        q += " price"
    return q or "news"


def ddg(query):
    """[(title, snippet)] from the first search site that answers (name kept for the old callers)."""
    order = sorted(BACKENDS, key=lambda b: b[0] != _good["name"])        # the one that worked last time goes first
    query = to_query(query)
    for name, fetch, parse in order:
        try:
            r = fetch(query)
            if r.status_code != 200:                                      # 202/403/429 = the site is blocking robots
                continue
            res = parse(r.text)
            if res:
                _good["name"] = name
                return res
        except Exception as e:
            print(f"[search {name} error]: {e}")
    return []


def _shorten(t):
    t = " ".join(t.split())
    if len(t) <= SPOKEN_MAX:
        return t
    cut = t[:SPOKEN_MAX]
    end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
    return cut[:end + 1] if end > 60 else cut.rstrip()


def _ask_llm(question, results):
    import ollama
    context = "\n".join(f"- {t}: {s}" for t, s in results)
    r = ollama.chat(model=hub.ctx["model"] if hub else "qwen2.5:1.5b", messages=[
        {"role": "system", "content": "Answer the spoken question in at most two short sentences using ONLY these search "
                                      "results. If they do not contain the answer, say you could not find it.\n" + context},
        {"role": "user", "content": question}],
        options={"temperature": 0.1, "num_predict": 90}, keep_alive=-1)
    return r["message"]["content"].strip()


def answer(question):
    results = ddg(question)
    if not results:
        return None
    try:
        ans = _ask_llm(question, results)
    except Exception as e:
        print(f"[search llm error]: {e}")
        ans = results[0][1]
    if re.search(r"could not find|couldn't find|do(?:es)? not (?:contain|say|mention)", ans, re.I):
        ans = results[0][1]
    return _shorten(ans)


COINS = {"bitcoin": "bitcoin", "btc": "bitcoin", "ethereum": "ethereum", "eth": "ethereum", "solana": "solana",
         "dogecoin": "dogecoin", "litecoin": "litecoin", "ripple": "ripple", "xrp": "ripple", "cardano": "cardano"}
COIN_RE = re.compile(r"\b(?:price|cost|worth|value|rate)\b.*?\b(" + "|".join(COINS) + r")\b|\b(" + "|".join(COINS) + r")\b.*?\b(?:price|worth|value|rate)\b")


def crypto_price(coin):
    r = requests.get("https://api.coingecko.com/api/v3/simple/price", params={"ids": coin, "vs_currencies": "eur,usd"},
                     headers=UA, timeout=TIMEOUT)
    d = r.json()[coin]
    return d["eur"], d["usd"]


def _money(x):
    return f"{x:,.0f}" if x >= 100 else f"{x:,.2f}"


def handle(low, ws=None):
    t = low.strip(" .,!?")
    m = COIN_RE.search(t)
    if m:
        coin = COINS[m.group(1) or m.group(2)]
        try:
            eur, usd = crypto_price(coin)
            return f"One {coin} is about {_money(eur)} euros, or {_money(usd)} dollars."
        except Exception as e:
            print(f"[crypto error]: {e}")
    m = NEWS_RE.match(t)
    if m:
        topic = next((g for g in (m.groups() if m.groups() else ()) if g), None)
        try:
            titles = news(topic.strip() if topic else None)
        except Exception as e:
            print(f"[news error]: {e}")
            return "I couldn't reach the news right now."
        if not titles:
            return "I found no news about that."
        return ("The news" + (f" about {topic}" if topic else "") + ": " + " Next: ".join(x.rstrip(".") + "." for x in titles))
    if FRESH_RE.match(t) and not re.search(r"\b(?:weather|temperature|volume|timer|light|lights|time|date|clock|alarm|battery)\b", t):
        try:
            ans = answer(t)
        except Exception as e:
            print(f"[search error]: {e}")
            return None                    # fall back to the normal chat
        print(f"[SEARCH] {t!r} -> {ans!r}")
        return ans
    return None


def selftest():
    fails = []
    sample = ('<div class="result results_links web-result"><a class="result__a" href="x">Pi <b>Zero</b> 2 W price</a>'
              '<a class="result__snippet" href="x">The Zero 2 W costs <b>15</b> euro &amp; more.</a></div>'
              '<div class="result results_links"><a class="result__a" href="y">Second</a>'
              '<a class="result__snippet" href="y">Other text</a></div>')
    got = parse_ddg(sample)
    if got != [("Pi Zero 2 W price", "The Zero 2 W costs 15 euro & more."), ("Second", "Other text")]:
        fails.append(f"search parse_ddg: {got}")
    mj = '<ul><li><a class="ob" href="x">u</a><h2><a class="title" href="x">Pi <b>5</b></a></h2><p class="s">Costs 60 &amp; up</p></li></ul>'
    if parse_mojeek(mj) != [("Pi 5", "Costs 60 & up")]:
        fails.append(f"search parse_mojeek: {parse_mojeek(mj)}")
    bg = '<ol><li class="b_algo"><h2><a href="x">Pi <strong>5</strong></a></h2><div class="b_caption"><p class="b_lineclamp2">Price is 60 euro</p></div></li></ol>'
    if parse_bing(bg) != [("Pi 5", "Price is 60 euro")]:
        fails.append(f"search parse_bing: {parse_bing(bg)}")
    lt = "<a rel='nofollow' href='x' class='result-link'>Pi 5</a></td></tr><tr><td class='result-snippet'>Price 60</td>"
    if parse_ddg_lite(lt) != [("Pi 5", "Price 60")]:
        fails.append(f"search parse_ddg_lite: {parse_ddg_lite(lt)}")
    for a, b in [("how much does a raspberry pi 5 cost", "raspberry pi 5 price"), ("what's the price of a pizza", "price of a pizza"),
                 ("who won the match yesterday", "match yesterday"), ("what's the latest iphone", "latest iphone")]:
        if to_query(a) != b:
            fails.append(f"search to_query {a!r}: {to_query(a)!r}")
    rss = (b'<rss><channel><item><title>Big thing happens - BBC News</title></item>'
           b'<item><title>Another &amp; story - Reuters</title></item></channel></rss>')
    old_get = requests.get

    class R:
        content = rss
    requests.get = lambda *a, **k: R()
    try:
        titles = news("x")
    finally:
        requests.get = old_get
    if titles != ["Big thing happens", "Another & story"]:
        fails.append(f"search news parse: {titles}")
    for q in ["what's the price of bitcoin", "how much does a raspberry pi 5 cost", "what's the latest iphone",
              "who won the match yesterday"]:
        if not FRESH_RE.match(q):
            fails.append(f"search should trigger: {q}")
    for q in ["what's the weather", "who is yussef dayes", "what's up", "how are you"]:
        if FRESH_RE.match(q) or NEWS_RE.match(q):
            fails.append(f"search should NOT trigger: {q}")
    if not COIN_RE.search("what's the price of bitcoin") or not COIN_RE.search("how much is ethereum worth") or COIN_RE.search("what's the weather"):
        fails.append("search coin regex")
    old2 = requests.get

    class R2:
        @staticmethod
        def json():
            return {"bitcoin": {"eur": 84123.4, "usd": 91000.1}}
    requests.get = lambda *a, **k: R2()
    try:
        if handle("what's the price of bitcoin") != "One bitcoin is about 84,123 euros, or 91,000 dollars.":
            fails.append(f"search crypto reply: {handle(chr(119)+'hat is the price of bitcoin')}")
    finally:
        requests.get = old2
    if not NEWS_RE.match("what's the latest news about tesla") or not NEWS_RE.match("latest news"):
        fails.append("search news regex")
    return fails


if __name__ == "__main__":      # py sova_search.py "how much does a raspberry pi 5 cost"  -> shows what each search site returns
    import sys
    q = to_query(" ".join(sys.argv[1:]) or "raspberry pi 5 price")
    print("query:", q)
    for name, fetch, parse in BACKENDS:
        try:
            r = fetch(q)
            res = parse(r.text) if r.status_code == 200 else []
            print(f"{name}: HTTP {r.status_code}, length {len(r.text)}, results parsed: {len(res)}")
            with open(f"search_debug_{name}.html", "w", encoding="utf-8") as f:
                f.write(r.text)
            for t, sn in res[:2]:
                print("   -", t[:60], "|", sn[:80])
        except Exception as e:
            print(f"{name}: error {e}")
