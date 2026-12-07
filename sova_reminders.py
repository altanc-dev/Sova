"""Sova reminders: "remind me to call Marco tomorrow at 5", "remind me in 20 minutes to check the oven".
Stored in B:\\sova\\data\\reminders.json, checked every 15 seconds. When one is due Sova tells you (notification,
console, and voice if the laptop speaker is on). Also gives an evening heads-up about tomorrow.

parse_when(text) is shared with the calendar tool.
"""
import datetime as dt
import json
import re
import threading
import time

hub = None
_path_override = None
BRIEF_HOUR = 20                 # evening heads-up about tomorrow
CHECK_EVERY = 15
brief_extra = None              # set by sova_calendar: function(day_start, day_end) -> list of "9:00 Title" strings

WEEKDAYS = {"monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3, "friday": 4, "saturday": 5, "sunday": 6,
            "mon": 0, "tue": 1, "tues": 1, "wed": 2, "thu": 3, "thur": 3, "thurs": 3, "fri": 4, "sat": 5, "sun": 6}
MONTHS = {m: i + 1 for i, m in enumerate(["january", "february", "march", "april", "may", "june", "july", "august",
                                          "september", "october", "november", "december"])}
MONTHS.update({"jan": 1, "feb": 2, "mar": 3, "apr": 4, "jun": 6, "jul": 7, "aug": 8, "sep": 9, "sept": 9,
               "oct": 10, "nov": 11, "dec": 12})
NUMWORDS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
            "nine": 9, "ten": 10, "fifteen": 15, "twenty": 20, "thirty": 30, "forty": 40, "forty-five": 45, "sixty": 60}
_num = r"(\d+|" + "|".join(NUMWORDS) + r")"
_wd = "|".join(sorted(WEEKDAYS, key=len, reverse=True))
_mo = "|".join(sorted(MONTHS, key=len, reverse=True))


def setup(h):
    global hub
    hub = h
    threading.Thread(target=_scheduler, daemon=True).start()


# ---------------------------------------------------------------- time parsing
def parse_when(text, now=None):
    """Finds a date/time inside `text`. Returns (datetime or None, text without the time words)."""
    now = (now or dt.datetime.now()).replace(second=0, microsecond=0)
    t = " " + text.lower().replace("a.m.", "am").replace("p.m.", "pm") + " "
    t = re.sub(rf"\b({_num}\s*(?:minute|min|hour|day|week)s?)\s+(?:later|from now)\b", r"in \1", t)   # "two minutes later"
    spans = []
    date = None
    hour = minute = None
    delta = None

    def take(m):
        spans.append(m.span())

    # relative: in 20 minutes / in an hour / in half an hour
    m = re.search(rf"\bin\s+half\s+an\s+hour\b", t)
    if m:
        delta = dt.timedelta(minutes=30)
        take(m)
    else:
        m = re.search(rf"\bin\s+{_num}\s*(minute|min|hour|day|week)s?\b", t)
        if m:
            n = NUMWORDS.get(m.group(1)) or int(m.group(1))
            unit = m.group(2)
            delta = {"minute": dt.timedelta(minutes=n), "min": dt.timedelta(minutes=n), "hour": dt.timedelta(hours=n),
                     "day": dt.timedelta(days=n), "week": dt.timedelta(weeks=n)}[unit]
            take(m)
    if delta is not None:
        due = now + delta
        if delta >= dt.timedelta(days=1):                 # "in 2 days" keeps today's time of day unless a time is given
            date = due.date()
            delta = None
        else:
            return due, _clean(t, spans)

    # day words
    for pat, fn in ((r"\bday after tomorrow\b", lambda: now.date() + dt.timedelta(days=2)),
                    (r"\btomorrow\b", lambda: now.date() + dt.timedelta(days=1)),
                    (r"\btoday\b", lambda: now.date()),
                    (r"\btonight\b", lambda: now.date())):
        m = re.search(pat, t)
        if m:
            date = fn()
            take(m)
            if "tonight" in pat and hour is None:
                hour, minute = 20, 0
            break
    if date is None:
        m = re.search(rf"\b(?:on\s+)?(?:(next|this)\s+)?({_wd})\b", t)
        if m:
            wd = WEEKDAYS[m.group(2)]
            ahead = (wd - now.weekday()) % 7
            if ahead == 0 and (m.group(1) == "next"):
                ahead = 7
            date = now.date() + dt.timedelta(days=ahead)
            weekday_today = ahead == 0
            take(m)
    if date is None:
        m = re.search(rf"\b(?:on\s+)?(?:the\s+)?({_mo})\s+(\d{{1,2}})(?:st|nd|rd|th)?\b", t) or None
        m2 = re.search(rf"\b(?:on\s+)?(?:the\s+)?(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?({_mo})\b", t)
        mm = None
        if m:
            mm = (MONTHS[m.group(1)], int(m.group(2)), m)
        elif m2:
            mm = (MONTHS[m2.group(2)], int(m2.group(1)), m2)
        if mm:
            month, day, mt = mm
            try:
                d = dt.date(now.year, month, day)
                if d < now.date():
                    d = dt.date(now.year + 1, month, day)
                date = d
                take(mt)
            except ValueError:
                pass
    if date is None:
        m = re.search(r"\bon\s+the\s+(\d{1,2})(?:st|nd|rd|th)\b", t)
        if m:
            day = int(m.group(1))
            y, mo = now.year, now.month
            try:
                d = dt.date(y, mo, day)
                if d < now.date():
                    mo, y = (1, y + 1) if mo == 12 else (mo + 1, y)
                    d = dt.date(y, mo, day)
                date = d
                take(m)
            except ValueError:
                pass

    # time of day
    if hour is None:
        m = re.search(r"\b(?:at\s+)?(\d{1,2})(?::(\d{2}))?\s*(am|pm)\b", t) \
            or re.search(r"\bat\s+(\d{1,2})(?::(\d{2}))?()\b", t) \
            or re.search(r"\b(\d{1,2}):(\d{2})()\b", t)
        if m:
            h, mi, mer = int(m.group(1)), int(m.group(2) or 0), m.group(3)
            if 0 <= h <= 23 and 0 <= mi <= 59:
                if mer == "pm" and h < 12:
                    h += 12
                elif mer == "am" and h == 12:
                    h = 0
                hour, minute = h, mi
                ambiguous = not mer and h <= 12
                take(m)
                if ambiguous:
                    hour = ("ambiguous", h)
        else:
            for word, (h, mi) in (("noon", (12, 0)), ("midnight", (0, 0)), ("this morning", (9, 0)), ("in the morning", (9, 0)),
                                  ("morning", (9, 0)), ("this afternoon", (15, 0)), ("in the afternoon", (15, 0)),
                                  ("afternoon", (15, 0)), ("this evening", (19, 0)), ("in the evening", (19, 0)),
                                  ("evening", (19, 0))):
                m = re.search(rf"\b(?:at\s+)?{word}\b", t)
                if m:
                    hour, minute = h, mi
                    take(m)
                    break

    if date is None and hour is None:
        return None, text.strip()

    base_date = date or now.date()
    if isinstance(hour, tuple):                           # "at 5" with no am/pm: next time that clock shows 5
        h = hour[1]
        if date is not None and date != now.date():         # another day: 1-6 means afternoon/evening, 7-11 morning
            h24 = h + 12 if 1 <= h <= 6 else (12 if h == 12 else h)
            due = dt.datetime.combine(base_date, dt.time(h24 % 24, minute))
        else:                                                # today: the next time the clock shows that hour
            options = [h % 12, h % 12 + 12] if h <= 12 else [h]
            cands = [dt.datetime.combine(base_date, dt.time(o, minute)) for o in options]
            future = [c for c in cands if c > now]
            due = min(future) if future else min(cands) + dt.timedelta(days=1)
    else:
        if hour is None:
            hour, minute = 9, 0
        due = dt.datetime.combine(base_date, dt.time(hour, minute))
        if date is None and due <= now:
            due += dt.timedelta(days=1)
    return due, _clean(t, spans)


def _clean(t, spans):
    out, last = [], 0
    for a, b in sorted(spans):
        out.append(t[last:a])
        last = b
    out.append(t[last:])
    s = " ".join("".join(out).split())
    s = re.sub(r"^(?:to|that|about|for)\s+", "", s)
    s = re.sub(r"\s+(?:on|at|in|by|for|and)$", "", s)
    s = re.sub(r"^(?:on|at|in|by|and)\s+", "", s)
    return s.strip(" ,.")


def when_phrase(d, now=None):
    now = now or dt.datetime.now()
    days = (d.date() - now.date()).days
    clock = d.strftime("%H:%M")
    if days == 0:
        return f"today at {clock}"
    if days == 1:
        return f"tomorrow at {clock}"
    if 1 < days < 7:
        return f"{d.strftime('%A')} at {clock}"
    return f"{d.strftime('%B')} {d.day} at {clock}"


# ---------------------------------------------------------------- storage
def _file():
    return _path_override or hub.data_path("reminders.json")


def _load():
    try:
        with open(_file(), "r", encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        d = {}
    d.setdefault("items", [])
    d.setdefault("brief_date", "")
    return d


def _save(d):
    with open(_file(), "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)


def add_reminder(text, due):
    d = _load()
    rid = max([i["id"] for i in d["items"]] + [0]) + 1
    d["items"].append({"id": rid, "text": text, "due": due.timestamp(), "done": False})
    _save(d)
    return rid


# ---------------------------------------------------------------- scheduler
def _scheduler():
    first = True
    while True:
        try:
            _tick(first)
        except Exception as e:
            print(f"[reminders] tick failed: {e}")
        first = False
        time.sleep(CHECK_EVERY)


def _tick(first=False, now=None):
    now = now or dt.datetime.now()
    d = _load()
    changed = False
    for it in d["items"]:
        if not it["done"] and it["due"] <= now.timestamp():
            late = now.timestamp() - it["due"] > 300
            hub.say(("Missed reminder: " if late else "Reminder: ") + it["text"], "Sova reminder")
            it["done"] = True
            changed = True
    today = now.date().isoformat()
    if now.hour >= BRIEF_HOUR and d.get("brief_date") != today:
        d["brief_date"] = today
        changed = True
        tomorrow = now.date() + dt.timedelta(days=1)
        a = dt.datetime.combine(tomorrow, dt.time(0, 0))
        b = a + dt.timedelta(days=1)
        parts = [f"{dt.datetime.fromtimestamp(i['due']).strftime('%H:%M')} {i['text']}"
                 for i in d["items"] if not i["done"] and a.timestamp() <= i["due"] < b.timestamp()]
        if brief_extra:
            try:
                parts += brief_extra(a, b)
            except Exception as e:
                print(f"[reminders] calendar heads-up failed: {e}")
        if parts:
            hub.say("Heads-up for tomorrow: " + "; ".join(parts[:5]) + ".", "Sova")
    if changed:
        _save(d)
    d["items"] = [i for i in d["items"] if not i["done"] or i["due"] > now.timestamp() - 86400 * 7]


# ---------------------------------------------------------------- voice commands
REMIND_RE = re.compile(r"^(?:please\s+)?(?:remind me|set (?:a )?reminder|add (?:a )?reminder|reminder)\s*(.*)$")
LIST_RE = re.compile(r"^(?:what(?:'s| are| is)?|list|read|show)\s+(?:me\s+)?(?:my\s+|the\s+)?(?:upcoming\s+)?reminders?(?:\s+(?:do i have|i have))?$|^what reminders do i have$")
_NUM = r"(?:\d+|a|an|one|two|three|four|five|ten|fifteen|twenty|thirty|forty|forty-five|sixty|half an?)"
TIME_FIRST_RE = re.compile(r"^(?:(?:in|after)\s+)?" + _NUM + r"\s+(?:minutes?|hours?|days?)\s+to\s+\S+|"
                           r"^(?:tomorrow|tonight|today)(?:\s+(?:morning|afternoon|evening))?(?:\s+at\s+[\w:]+(?:\s*[ap]\.?m\.?)?)?\s+to\s+\S+|"
                           r"^at\s+\d[\w:]*(?:\s*[ap]\.?m\.?)?\s+to\s+\S+|"
                           r"^on\s+(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)(?:\s+at\s+[\w:]+(?:\s*[ap]\.?m\.?)?)?\s+to\s+\S+")
CANCEL_RE = re.compile(r"^(?:cancel|delete|remove)\s+(?:my\s+|the\s+)?reminder\s+(?:about\s+|to\s+|for\s+)?(.+)$")
CLEAR_RE = re.compile(r"^(?:clear|delete|cancel)\s+(?:all\s+)?(?:my\s+)?reminders$")


def handle(low, ws=None):
    t = low.strip(" .,!?")
    if CLEAR_RE.match(t):
        n = len([i for i in _load()["items"] if not i["done"]])
        if not n:
            return "You have no reminders."
        return hub.confirm("reminders_clear", {}, f"I'm about to delete {n} reminders", _do_clear)
    if LIST_RE.match(t):
        items = sorted([i for i in _load()["items"] if not i["done"]], key=lambda i: i["due"])
        if not items:
            return "You have no reminders."
        now = dt.datetime.now()
        return f"You have {len(items)}: " + "; ".join(
            f"{i['text']}, {when_phrase(dt.datetime.fromtimestamp(i['due']), now)}" for i in items[:4]) + "."
    m = CANCEL_RE.match(t)
    if m:
        q = m.group(1).strip().lower()
        d = _load()
        hit = [i for i in d["items"] if not i["done"] and (q in i["text"].lower() or i["text"].lower() in q)]
        if not hit:
            return f"I couldn't find a reminder about {q}."
        for i in hit:
            i["done"] = True
        _save(d)
        return f"Cancelled the reminder about {hit[0]['text']}."
    m = REMIND_RE.match(t)
    if not m and TIME_FIRST_RE.match(t):          # "tomorrow at 5 to study": the mic often loses the first words
        t2 = t if re.match(r"^(?:in|after)\b", t) or not re.match(r"^" + _NUM + r"\s+(?:minutes?|hours?|days?)\b", t) else "in " + t
        m = REMIND_RE.match("remind me " + t2.replace("after ", "in ", 1))
    if m:
        rest = m.group(1).strip()
        due, text = parse_when(rest)
        if not due:
            return "When should I remind you? Say for example: remind me to call Marco tomorrow at 5."
        if not text:
            text = "your reminder"
        add_reminder(text, due)
        return f"Okay, I'll remind you to {text} {when_phrase(due)}."
    return None


def _do_clear(_data):
    d = _load()
    for i in d["items"]:
        i["done"] = True
    _save(d)
    return "All reminders cleared."


# ---------------------------------------------------------------- self test
def selftest():
    import os
    import tempfile
    global _path_override, hub
    fails = []
    now = dt.datetime(2026, 12, 6, 15, 0)                # Sunday 15:00
    cases = [
        ("call marco tomorrow at 5", dt.datetime(2026, 12, 7, 17, 0), "call marco"),
        ("call marco tomorrow at 5 pm", dt.datetime(2026, 12, 7, 17, 0), "call marco"),
        ("to check the oven in 20 minutes", dt.datetime(2026, 12, 6, 15, 20), "check the oven"),
        ("in half an hour take the pizza out", dt.datetime(2026, 12, 6, 15, 30), "take the pizza out"),
        ("at 6 call mom", dt.datetime(2026, 12, 6, 18, 0), "call mom"),
        ("to study tonight", dt.datetime(2026, 12, 6, 20, 0), "study"),
        ("on friday at 3:30 pm to go to the gig", dt.datetime(2026, 12, 11, 15, 30), "go to the gig"),
        ("on december 12th at 4 pm for the exam", dt.datetime(2026, 12, 12, 16, 0), "the exam"),
        ("to call the bank tomorrow", dt.datetime(2026, 12, 7, 9, 0), "call the bank"),
        ("tomorrow morning to send the email", dt.datetime(2026, 12, 7, 9, 0), "send the email"),
        ("at 9 to wake up", dt.datetime(2026, 12, 6, 21, 0), "wake up"),
        ("in 2 hours to leave", dt.datetime(2026, 12, 6, 17, 0), "leave"),
        ("buy cake on the 15th of january at noon", dt.datetime(2027, 1, 15, 12, 0), "buy cake"),
    ]
    for text, want_dt, want_text in cases:
        got, rest = parse_when(text, now)
        if got != want_dt:
            fails.append(f"reminders parse {text!r}: {got} != {want_dt}")
        elif want_text not in rest and rest != want_text:
            fails.append(f"reminders text {text!r}: {rest!r} != {want_text!r}")
    if parse_when("buy 5 apples", now)[0] is not None:
        fails.append("reminders: '5 apples' must not be a time")

    old_path, old_hub = _path_override, hub
    _path_override = os.path.join(tempfile.mkdtemp(), "r.json")
    fired = []

    class FakeHub:
        @staticmethod
        def say(text, title=""):
            fired.append(text)

        @staticmethod
        def confirm(kind, data, prompt, ex):
            return prompt + ". Say confirm, or cancel."
    hub = FakeHub
    try:
        r = handle("remind me to call marco in 10 minutes")
        if not r or "call marco" not in r:
            fails.append(f"reminders handle: {r!r}")
        if "need" in (handle("remind me to call marco") or "").lower() or "When should" not in (handle("remind me to call marco") or ""):
            fails.append("reminders: should ask when")
        if "1" not in (handle("what are my reminders") or ""):
            fails.append("reminders: list")
        _tick(now=dt.datetime.now() + dt.timedelta(minutes=11))
        if not any("call marco" in f for f in fired):
            fails.append("reminders: did not fire")
        if "Cancelled" in (handle("cancel my reminder about zzz") or ""):
            fails.append("reminders: cancel of unknown")
    finally:
        _path_override, hub = old_path, old_hub
    return fails
