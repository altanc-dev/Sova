"""Sova Google Calendar: "what's on my calendar tomorrow", "add dentist to my calendar on friday at 3".

One-time setup (in a terminal, in B:\\sova):
    py -m pip install google-api-python-client google-auth-httplib2 google-auth-oauthlib
    py sova_calendar.py
A browser opens, you sign in and allow access. The login is stored in C:\\sova_private\\gcal_token.json (never in the repo).
The OAuth file (credentials.json, "Desktop app" type from Google Cloud) is looked for in the paths below.
Until it is set up, "add ... to my calendar" saves a local reminder instead.
"""
import datetime as dt
import os
import re

import sova_reminders as rem

hub = None
CREDENTIAL_PATHS = [r"C:\sova_private\credentials.json", r"B:\sova\credentials.json", "credentials.json"]
TOKEN_PATH = r"C:\sova_private\gcal_token.json"
SCOPES = ["https://www.googleapis.com/auth/calendar"]
_service = None
_fake = None                                # tests can put a fake backend here: {"events": fn, "add": fn}


def setup(h):
    global hub
    hub = h
    rem.brief_extra = lambda a, b: [f"{s} {t}" for s, t in _events(a, b)]


def configured():
    return _fake is not None or os.path.exists(TOKEN_PATH)


def _get_service():
    global _service
    if _service:
        return _service
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build
    creds = Credentials.from_authorized_user_file(TOKEN_PATH, SCOPES)
    _service = build("calendar", "v3", credentials=creds, cache_discovery=False)
    return _service


def _events(a, b):
    """Returns [(start text, title)] between two naive local datetimes."""
    if _fake:
        return _fake["events"](a, b)
    tz = dt.datetime.now().astimezone().tzinfo
    res = _get_service().events().list(
        calendarId="primary", timeMin=a.replace(tzinfo=tz).isoformat(), timeMax=b.replace(tzinfo=tz).isoformat(),
        singleEvents=True, orderBy="startTime", maxResults=15).execute()
    out = []
    for ev in res.get("items", []):
        st = ev["start"].get("dateTime")
        label = dt.datetime.fromisoformat(st).strftime("%H:%M") if st else "all day"
        out.append((label, ev.get("summary", "(no title)")))
    return out


def _add(title, start, minutes=60):
    if _fake:
        return _fake["add"](title, start, minutes)
    tz = dt.datetime.now().astimezone().tzinfo
    end = start + dt.timedelta(minutes=minutes)
    body = {"summary": title, "start": {"dateTime": start.replace(tzinfo=tz).isoformat()},
            "end": {"dateTime": end.replace(tzinfo=tz).isoformat()}}
    _get_service().events().insert(calendarId="primary", body=body).execute()


READ_RE = re.compile(r"^(?:what(?:'s| is| do i have| have i got)?|do i have anything|show|read|tell me)\s*(?:me\s+)?(?:on\s+)?(?:my\s+)?"
                     r"(?:calendar|schedule|agenda|plans)?\s*(.*)$")
ADD_RE = re.compile(r"^(?:please\s+)?(?:add|put|schedule|create)\s+(.+?)\s+(?:to|on|in|into)\s+(?:my\s+)?(?:google\s+)?calendar\s*(.*)$|"
                    r"^(?:please\s+)?schedule\s+(.+)$")


def _day_range(text, now):
    due, _ = rem.parse_when(text, now)
    if "week" in text:
        a = dt.datetime.combine(now.date(), dt.time(0, 0))
        return a, a + dt.timedelta(days=7), "this week"
    if due is None:
        due = now
    a = dt.datetime.combine(due.date(), dt.time(0, 0))
    return a, a + dt.timedelta(days=1), rem.when_phrase(a, now).replace(" at 00:00", "")


def handle(low, ws=None):
    t = low.strip(" .,!?")
    now = dt.datetime.now()
    m = ADD_RE.match(t)
    if m:
        title = (m.group(1) or "").strip()
        when_text = (m.group(2) or "").strip()
        if not title and m.group(3):
            due, title = rem.parse_when(m.group(3), now)
            when_text = ""
        else:
            due, extra = rem.parse_when(when_text or title, now)
            if due and not when_text:
                title = extra
        if not due:
            return "When should I put it? For example: add dentist to my calendar on friday at 3."
        title = title or "event"
        if configured():
            try:
                _add(title, due)
                return f"Added {title} to your calendar, {rem.when_phrase(due, now)}."
            except Exception as e:
                print(f"[calendar] add failed: {e}")
                return "I couldn't reach your calendar. Is it set up?"
        rem.add_reminder(title, due)
        return f"Your calendar isn't connected yet, so I saved a reminder for {title} {rem.when_phrase(due, now)}."
    if re.search(r"\b(?:calendar|schedule|agenda)\b", t) or re.match(r"^what do i have\b", t) or re.match(r"^do i have anything\b", t):
        if not re.match(r"^(?:what|do i|show|read|tell|am i)", t):
            return None
        a, b, label = _day_range(t, now)
        items = []
        if configured():
            try:
                items = [f"{s} {title}" for s, title in _events(a, b)]
            except Exception as e:
                print(f"[calendar] read failed: {e}")
                return "I couldn't reach your calendar. Is it set up?"
        reminders = [f"{dt.datetime.fromtimestamp(i['due']).strftime('%H:%M')} {i['text']}"
                     for i in rem._load()["items"] if not i["done"] and a.timestamp() <= i["due"] < b.timestamp()]
        if not configured() and not reminders:
            return "Your calendar isn't connected yet. Run py sova_calendar.py in a terminal once to connect it."
        allitems = items + reminders
        if not allitems:
            return f"You have nothing {label}."
        return f"{label.capitalize()} you have: " + "; ".join(allitems[:6]) + "."
    return None


def authorize():
    from google_auth_oauthlib.flow import InstalledAppFlow
    cred = next((p for p in CREDENTIAL_PATHS if os.path.exists(p)), None)
    if not cred:
        print("credentials.json not found. Put it in C:\\sova_private\\ (Google Cloud, OAuth client, Desktop app).")
        return
    flow = InstalledAppFlow.from_client_secrets_file(cred, SCOPES)
    creds = flow.run_local_server(port=0)
    os.makedirs(os.path.dirname(TOKEN_PATH), exist_ok=True)
    with open(TOKEN_PATH, "w") as f:
        f.write(creds.to_json())
    print("Calendar connected.")


def selftest():
    import tempfile
    global _fake, hub
    fails = []
    old_fake, old_path, old_hub = _fake, rem._path_override, hub
    rem._path_override = os.path.join(tempfile.mkdtemp(), "r.json")
    added = []
    _fake = {"events": lambda a, b: [("15:00", "Dentist")], "add": lambda t, s, m: added.append((t, s))}
    try:
        r = handle("what's on my calendar tomorrow")
        if not r or "Dentist" not in r:
            fails.append(f"calendar read: {r!r}")
        r = handle("add band rehearsal to my calendar on friday at 7 pm")
        if not r or "Added band rehearsal" not in r or not added or added[0][1].hour != 19:
            fails.append(f"calendar add: {r!r} {added}")
        r = handle("schedule dentist tomorrow at 3 pm")
        if not r or "Added dentist" not in r:
            fails.append(f"calendar schedule: {r!r}")
        _fake = None
        old_exists = os.path.exists
        os.path.exists = lambda p: False if p == TOKEN_PATH else old_exists(p)
        try:
            r = handle("add dentist to my calendar tomorrow at 3 pm")
            if not r or "saved a reminder" not in r:
                fails.append(f"calendar fallback: {r!r}")
        finally:
            os.path.exists = old_exists
        if handle("add a drummer to the band") is not None or handle("what is the weather") is not None:
            fails.append("calendar: unrelated sentence matched")
    finally:
        _fake, rem._path_override, hub = old_fake, old_path, old_hub
    return fails


if __name__ == "__main__":
    authorize()
