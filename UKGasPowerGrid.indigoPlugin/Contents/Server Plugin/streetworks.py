"""
Reads the Street Manager permit store written by the separate Street Works
receiver (StreetworksReceiver/store.py): the latest state of every gas and
electricity works permit in England, from DfT's Street Manager open data.

Read-only. If the store isn't there (most users won't run a receiver), every
query returns an empty list, so the feature quietly does nothing.
"""

import math
import os
import sqlite3
from dataclasses import dataclass
from datetime import date, datetime
from typing import Optional

DEFAULT_PATH = "~/Library/Application Support/StreetworksReceiver/streetworks.db"
DONE_WORK = ("completed", "cancelled")
DONE_PERMIT = ("cancelled", "refused", "revoked", "closed")


@dataclass
class StreetWork:
    ref: str
    utility: str               # "gas" / "electricity"
    promoter: str
    category: str              # Minor / Standard / Major / Immediate - urgent / Immediate - emergency
    activity: str
    status: str                # planned / in_progress
    street: str
    town: str
    lat: float
    lng: float
    start: Optional[date]
    end: Optional[date]
    updated: Optional[datetime]
    km: float = 0.0

    @property
    def immediate(self):
        return (self.category or "").lower().startswith("immediate")

    @property
    def supply_works(self):
        return "disconnection or alteration of supply" in (self.activity or "").lower()

    @property
    def place(self):
        return ", ".join(p.title() for p in (self.street, self.town) if p)

    @property
    def who(self):
        return tidy_promoter(self.promoter)


def tidy_promoter(name):
    n = (name or "").strip()
    lower = n.lower()
    for key, short in (("electricity network company", "GTC (electricity)"), ("gas transportation co", "GTC (gas)"),
                       ("northern gas networks", "Northern Gas Networks"), ("cadent", "Cadent"),
                       ("southern gas networks", "SGN"), ("scotland gas networks", "SGN"),
                       ("wales & west", "Wales & West Utilities"), ("northern powergrid", "Northern Powergrid"),
                       ("uk power networks", "UK Power Networks"), ("national grid electricity", "National Grid"),
                       ("ssepd", "SSEN"), ("scottish and southern", "SSEN"), ("electricity north west", "Electricity North West"),
                       ("sp manweb", "SP Energy Networks"), ("sp distribution", "SP Energy Networks")):
        if key in lower:
            return short
    return n.title() if n.isupper() else n


def _date(text):
    if not text:
        return None
    try:
        return datetime.fromisoformat(str(text).replace("Z", "+00:00")).date()
    except ValueError:
        return None


def _km(lat1, lng1, lat2, lng2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lng2 - lng1) / 2) ** 2
    return 6371.0088 * 2 * math.asin(math.sqrt(a))


class StreetWorksStore:
    def __init__(self, path=DEFAULT_PATH):
        self.path = os.path.expanduser(path or "")

    @property
    def available(self):
        return bool(self.path) and os.path.exists(self.path)

    def near(self, lat, lng, radius_km, utility=None, today=None):
        """Current and upcoming works within radius_km, nearest first."""
        if not self.available:
            return []
        today = today or date.today()
        dlat = radius_km / 111.0
        dlng = radius_km / (111.0 * max(0.2, math.cos(math.radians(lat))))
        sql = ("SELECT permit_ref, utility, promoter, category, activity, work_status, permit_status, street, town, "
               "lat, lng, proposed_start, proposed_end, actual_start, actual_end, updated FROM permits "
               "WHERE lat BETWEEN ? AND ? AND lng BETWEEN ? AND ?")
        args = [lat - dlat, lat + dlat, lng - dlng, lng + dlng]
        if utility:
            sql += " AND utility = ?"
            args.append(utility)
        db = sqlite3.connect(f"file:{self.path}?mode=ro", uri=True, timeout=10)
        try:
            rows = db.execute(sql, args).fetchall()
        finally:
            db.close()
        out = []
        for (ref, util, promoter, category, activity, wstatus, pstatus, street, town, plat, plng,
             pstart, pend, astart, aend, updated) in rows:
            if (wstatus or "") in DONE_WORK or (pstatus or "") in DONE_PERMIT or plat is None:
                continue
            start = _date(astart) or _date(pstart)
            end = _date(aend) or _date(pend)
            if end and end < today and wstatus != "in_progress":
                continue
            km = _km(lat, lng, plat, plng)
            if km > radius_km:
                continue
            try:
                upd = datetime.fromisoformat(updated) if updated else None
            except ValueError:
                upd = None
            out.append(StreetWork(ref, util, promoter or "", category or "", activity or "", wstatus or "",
                                  street or "", town or "", plat, plng, start, end, upd, km))
        out.sort(key=lambda w: (not w.immediate, w.km))
        return out
