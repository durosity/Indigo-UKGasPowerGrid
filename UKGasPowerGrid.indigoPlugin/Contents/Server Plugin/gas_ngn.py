"""
Northern Gas Networks (NGN) gas works and incidents, from the posts NGN
publishes on its website (WordPress REST API, no key needed).

Categories (checked Dec 2026): 39 Incident, 45 Emergency repair, 9 Planned
upgrade. About three posts a month across NGN's whole region (North East,
Cumbria and most of Yorkshire). These are news posts, not a live status feed.

parse_post() turns one post into a GasWork with:
  kind       "incident" / "emergency" / "planned"
  location   place text taken from the title, e.g. "Scotland Lane, Horsforth, Leeds"
  postcode   a full postcode found in the post, if any (more precise than the title)
  start/end  the works window, from dates written in the post, best effort
  supply_off True only when the post talks about loss of supply and does
             NOT say supply is unaffected
"""

import html
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Optional

POSTS_URL = "https://www.northerngasnetworks.co.uk/wp-json/wp/v2/posts"
CATEGORIES = {39: "incident", 45: "emergency", 9: "planned"}
LOOKBACK_DAYS = 120
EMERGENCY_DAYS = 14          # how long an emergency post stays "current" if no end date given
PLANNED_DAYS = 60            # planned works with a start but no end date

MONTHS = {m: i for i, m in enumerate(
    ["january", "february", "march", "april", "may", "june", "july", "august",
     "september", "october", "november", "december"], 1)}
MONTHS.update({k[:3]: v for k, v in list(MONTHS.items())})
MONTHS["sept"] = 9
_MON = r"(January|February|March|April|May|June|July|August|September|October|November|December|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sept|Sep|Oct|Nov|Dec)"
DATE_DM = re.compile(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+{_MON}\b(?:,?\s+(\d{{4}}))?", re.I)
DATE_MD = re.compile(rf"\b{_MON}\s+(\d{{1,2}})(?:st|nd|rd|th)?,?\s+(\d{{4}})\b", re.I)
END_OF_MONTH = re.compile(rf"\bend of\s+{_MON}\b(?:\s+(\d{{4}}))?", re.I)
START_WORDS = re.compile(r"\b(begin|began|start|starting|commenc\w*|from)\b", re.I)
POSTCODE = re.compile(r"\b([A-Z]{1,2}\d[A-Z\d]?)\s?(\d[A-Z]{2})\b")

TITLE_PREFIXES = re.compile(
    r"^(?:update\s*[:\-–]\s*)*(?:(?:essential|emergency|important)[^:]{0,60}|gas mains[^:]{0,40}|update)\s*:\s*",
    re.I)
LOCATION_PATTERNS = [
    re.compile(r"\bloss of (?:gas|supply)\s*,\s*(.+?)(?:\s+area)?$", re.I),
    re.compile(r"\bjunction of\s+(.+)$", re.I),
    # "Gas repair works - Scotland Road, Penrith": the place is the last dash-separated part
    re.compile(r"\s-\s(?!.*\s-\s)([^-]*?(?:,|\b[A-Z]{1,2}\d)[^-]*?)(?:\s+area)?$"),
    re.compile(r"\b(?:in|at|on|near|under)\s+(.+?)(?:\s+-\s+.*|,\s+with\b.*|\s+area\b.*)?$", re.I),
]

SUPPLY_WORDS = ("loss of gas", "loss of supply", "without gas", "off supply", "no gas",
                "restore gas", "restore supplies", "restoring gas", "restoring supplies",
                "supplies have been restored", "supply has been restored", "gas supplies were")
SUPPLY_FINE = re.compile(
    r"(supply|supplies)[^.]{0,60}\b(not be affected|not affected|won't be affected|will remain on|remain on|unaffected|"
    r"will not be interrupted|not be interrupted)", re.I)


@dataclass
class GasWork:
    id: int
    kind: str
    title: str
    link: str
    posted: datetime
    location: str
    postcode: str
    start: Optional[date]
    end: Optional[date]
    supply_off: bool


def clean_text(s):
    s = html.unescape(re.sub(r"<[^>]+>", " ", s or ""))
    return re.sub(r"\s+", " ", s.replace("\u2019", "'").replace("\u2013", "-").replace("\u2014", "-")).strip()


def location_from_title(title):
    t = clean_text(title)
    stripped = TITLE_PREFIXES.sub("", t)
    if stripped != t and stripped:
        return stripped.strip(" .-")
    for pat in LOCATION_PATTERNS:
        m = pat.search(t)
        if m:
            return m.group(1).strip(" .-")
    return ""


def _year_for(month, day, ref):
    """Pick the year that puts the date nearest to the reference date."""
    best = None
    for y in (ref.year - 1, ref.year, ref.year + 1):
        try:
            d = date(y, month, day)
        except ValueError:
            continue
        if best is None or abs((d - ref).days) < abs((best - ref).days):
            best = d
    return best


def find_dates(text, ref):
    """All dates written in the text, with their character positions."""
    found = []
    for m in DATE_DM.finditer(text):
        day, mon, year = int(m.group(1)), MONTHS[m.group(2).lower()], m.group(3)
        try:
            d = date(int(year), mon, day) if year else _year_for(mon, day, ref)
        except ValueError:
            continue
        if d:
            found.append((m.start(), d))
    for m in DATE_MD.finditer(text):
        try:
            found.append((m.start(), date(int(m.group(3)), MONTHS[m.group(1).lower()], int(m.group(2)))))
        except ValueError:
            continue
    for m in END_OF_MONTH.finditer(text):
        mon = MONTHS[m.group(1).lower()]
        year = int(m.group(2)) if m.group(2) else _year_for(mon, 1, ref).year
        nxt = date(year + (mon == 12), mon % 12 + 1, 1)
        found.append((m.start(), nxt - timedelta(days=1)))
    return sorted(found)


def work_window(kind, text, posted):
    ref = posted.date()
    dates = find_dates(text, ref)
    if not dates:
        start = ref
        end = ref + timedelta(days=EMERGENCY_DAYS if kind != "planned" else PLANNED_DAYS)
        return start, end, False
    start = None
    for pos, d in dates:
        if START_WORDS.search(text[max(0, pos - 40):pos]):
            start = d
            break
    if start is None:
        start = min(d for _, d in dates)
    end = max(d for _, d in dates)
    if end <= start:
        end = start + timedelta(days=EMERGENCY_DAYS if kind != "planned" else PLANNED_DAYS)
    return start, end, True


def supply_off(text):
    low = text.lower()
    if not any(w in low for w in SUPPLY_WORDS):
        return False
    return not SUPPLY_FINE.search(text)


def parse_post(p):
    cats = p.get("categories") or []
    kind = next((CATEGORIES[c] for c in (39, 45, 9) if c in cats), None)
    if not kind:
        return None
    title = clean_text(p.get("title", {}).get("rendered", ""))
    body = clean_text(p.get("content", {}).get("rendered", ""))
    posted = datetime.fromisoformat(p.get("date_gmt", p.get("date")).replace("Z", "")).replace(tzinfo=timezone.utc)
    start, end, _ = work_window(kind, body, posted)
    pc = POSTCODE.search(body) or POSTCODE.search(title)
    return GasWork(id=p["id"], kind=kind, title=title, link=p.get("link", ""), posted=posted,
                   location=location_from_title(title), postcode=(pc.group(1) + " " + pc.group(2)) if pc else "",
                   start=start, end=end, supply_off=supply_off(title + ". " + body))


def fetch(session, timeout=30, lookback_days=LOOKBACK_DAYS):
    """Recent NGN works posts as GasWork objects. Raises on network errors."""
    after = (datetime.now(timezone.utc) - timedelta(days=lookback_days)).strftime("%Y-%m-%dT%H:%M:%S")
    resp = session.get(POSTS_URL, timeout=timeout, params={
        "categories": ",".join(str(c) for c in CATEGORIES), "after": after, "per_page": 100,
        "_fields": "id,date,date_gmt,title,content,link,categories"})
    resp.raise_for_status()
    works = []
    for p in resp.json():
        w = parse_post(p)
        if w:
            works.append(w)
    return works
