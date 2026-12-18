"""
Met Office severe weather warnings (National Severe Weather Warnings Service).

One UK-wide RSS feed lists every warning in force or coming up. Format,
unchanged across examples from 2021 to 2025:
  title        "Yellow warning of rain, wind affecting South West England"
  description  "<title>: <council areas, comma-separated> valid from 1500 Fri 06 Dec
               to 2100 Sat 07 Dec"
  link         ...uk-warnings#?date=2024-12-06&id=<uuid>&referrer=rss
A monitor matches a warning when its council area (from postcodes.io, e.g.
"Newcastle upon Tyne") is in the list. (c) Crown copyright, Met Office.
"""

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import datetime
from typing import List, Optional
from zoneinfo import ZoneInfo

FEED = "https://www.metoffice.gov.uk/public/data/PWSCache/WarningsRSS/Region/uk"
UK = ZoneInfo("Europe/London")
LEVELS = {"yellow": 1, "amber": 2, "red": 3}
_TITLE = re.compile(r"^(yellow|amber|red)\s+warning\s+of\s+(.+?)\s+affecting\s+(.+)$", re.I)
_VALID = re.compile(r"valid from (\d{4}) (\w{3}) (\d{1,2}) (\w{3}) to (\d{4}) (\w{3}) (\d{1,2}) (\w{3})", re.I)
_DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
_MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug",
                                         "sep", "oct", "nov", "dec"], 1)}


@dataclass
class Warning:
    id: str
    level: str                 # Yellow / Amber / Red
    rank: int                  # 1..3
    types: List[str]           # ["rain", "wind"]
    region: str
    areas: List[str]
    start: Optional[datetime]
    end: Optional[datetime]
    link: str
    title: str = ""
    extra: dict = field(default_factory=dict)

    def covers(self, district):
        d = (district or "").strip().lower()
        return bool(d) and any(d == a.lower() or d in a.lower() or a.lower() in d for a in self.areas)


def _when(hhmm, weekday, day, mon, ref):
    """The feed gives no year: pick the nearby year where the weekday matches."""
    month = _MONTHS.get(mon[:3].lower())
    if not month:
        return None
    wd = _DAYS.index(weekday[:3].lower()) if weekday[:3].lower() in _DAYS else None
    best = None
    for year in range(ref.year - 7, ref.year + 2):
        try:
            dt = datetime(year, month, int(day), int(hhmm[:2]) % 24, int(hhmm[2:]), tzinfo=UK)
        except ValueError:
            continue
        right_day = wd is None or dt.weekday() == wd
        key = (not right_day, abs((dt - ref).total_seconds()))
        if best is None or key < best[0]:
            best = (key, dt)
    return best[1] if best else None


def parse(xml_text, ref=None):
    ref = ref or datetime.now(UK)
    root = ET.fromstring(xml_text)
    out = []
    for item in root.iter("item"):
        title = (item.findtext("title") or "").strip()
        desc = " ".join((item.findtext("description") or "").split())
        link = (item.findtext("link") or "").strip()
        m = _TITLE.match(title)
        if not m:
            continue
        level, types, region = m.group(1).title(), m.group(2), m.group(3).strip()
        body = desc.split(":", 1)[1] if ":" in desc else ""
        areas_text = re.split(r"\s+valid from\s+", body, maxsplit=1, flags=re.I)[0]
        areas = [a.strip() for a in areas_text.split(",") if a.strip()]
        v = _VALID.search(desc)
        start = _when(v.group(1), v.group(2), v.group(3), v.group(4), ref) if v else None
        end = _when(v.group(5), v.group(6), v.group(7), v.group(8), start or ref) if v else None
        wid = (re.search(r"[?&]id=([0-9a-f-]+)", link) or re.search(r"(.+)", title)).group(1)
        out.append(Warning(id=wid, level=level, rank=LEVELS[level.lower()],
                           types=[t.strip().lower() for t in re.split(r",|\band\b", types) if t.strip()],
                           region=region, areas=areas, start=start, end=end, link=link, title=title))
    return out


def fetch(session, timeout=20):
    resp = session.get(FEED, timeout=timeout, headers={"User-Agent": "Mozilla/5.0 (Indigo UK Gas & Power Grid)"})
    resp.raise_for_status()
    return parse(resp.text)
