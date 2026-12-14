"""
GB grid data: carbon intensity (NESO Carbon Intensity API) and market /
system data (Elexon Insights). No API keys. No Indigo imports, so it can be
tested anywhere (see tests/run_grid_live.py).

Endpoints were checked against live responses in Dec 2026:

Carbon Intensity (https://api.carbonintensity.org.uk)
  /regional/postcode/{outward}   current half-hour for the region. Regional
                                 data has a *forecast* figure only, no "actual".
                                 Also carries the regional generation mix.
  /intensity                     national current half-hour; "actual" is
                                 often null until the period ends.
  /generation                    national generation mix.
  /regional/intensity/{from}/fw48h/postcode/{outward}   regional forecast
  /intensity/{from}/fw48h        national forecast

Elexon (https://data.elexon.co.uk/bmrs/api/v1)
  /balancing/settlement/system-prices/{settlementDate}  48 half-hours a day,
                                 published with a lag, so today may be empty
  /demand/outturn/summary        ~5-minute demand outturn, oldest first
  /datasets/FUELINST/stream      5-minute generation by fuel, including every
                                 interconnector (INT*) and pumped storage (PS)
"""

import json
import re
import time
from datetime import datetime, timedelta, timezone

CARBON = "https://api.carbonintensity.org.uk"
ELEXON = "https://data.elexon.co.uk/bmrs/api/v1"
CACHE_SECS = 240      # shared between devices; sources update every 5-30 min

POSTCODE_RE = re.compile(r"^[A-Z]{1,2}[0-9][A-Z0-9]?[0-9][A-Z]{2}$")
OUTWARD_RE = re.compile(r"^[A-Z]{1,2}[0-9][A-Z0-9]?$")

# FUELINST interconnector codes -> Grid Intensity state groups
INTERCONNECTORS = {
    "INTNEM": "Belgium",                                        # Nemo Link
    "INTVKL": "Denmark",                                        # Viking Link
    "INTFR": "France", "INTIFA2": "France", "INTELEC": "France",  # IFA, IFA2, ElecLink
    "INTIRL": "Ireland", "INTEW": "Ireland", "INTGRNL": "Ireland",  # Moyle, East-West, Greenlink
    "INTNED": "Netherlands",                                    # BritNed
    "INTNSL": "Norway",                                         # North Sea Link
}


class GridDataError(Exception):
    pass


def outward_code(text):
    """Accept 'SW1A', 'sw1a 1aa' or 'SW1A1AA'; return 'SW1A' or '' if unusable."""
    pc = "".join((text or "").split()).upper()
    if POSTCODE_RE.match(pc):
        return pc[:-3]
    if OUTWARD_RE.match(pc):
        return pc
    return ""


def _dt(text):
    try:
        return datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None


def _num(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


class GridData:
    def __init__(self, session, timeout=20):
        self.session = session
        self.timeout = timeout
        self._cache = {}

    # -- plumbing -------------------------------------------------------
    def _get(self, url, params=None):
        key = url + json.dumps(params or {}, sort_keys=True)
        hit = self._cache.get(key)
        if hit and time.time() - hit[0] < CACHE_SECS:
            return hit[1]
        try:
            resp = self.session.get(url, params=params, timeout=self.timeout)
        except Exception as exc:
            raise GridDataError(f"{exc.__class__.__name__} fetching {url}") from exc
        if resp.status_code != 200:
            raise GridDataError(f"HTTP {resp.status_code} from {url}")
        try:
            data = resp.json()
        except ValueError as exc:
            raise GridDataError(f"non-JSON response from {url}") from exc
        self._cache[key] = (time.time(), data)
        return data

    # -- carbon intensity -----------------------------------------------
    def current(self, outward="", fallback=True):
        """Current half-hour. Regional if an outward code is given, else national.
        With fallback=False a regional failure raises instead of returning national.

        Returns dict: region, intensity, index, mix (list of {fuel, perc}), regional (bool)
        """
        if outward:
            try:
                d = self._get(f"{CARBON}/regional/postcode/{outward}")["data"][0]
                period = d["data"][0]
                return {
                    "region": d.get("shortname") or outward,
                    "intensity": _num(period["intensity"].get("forecast")),
                    "index": period["intensity"].get("index") or "",
                    "mix": period.get("generationmix") or [],
                    "regional": True,
                }
            except (GridDataError, KeyError, IndexError, TypeError) as exc:
                if not fallback:
                    raise GridDataError(f"regional data for {outward}: {exc}") from exc
                # otherwise fall back to national below; caller logs once
        d = self._get(f"{CARBON}/intensity")["data"][0]["intensity"]
        value = d.get("actual") if d.get("actual") is not None else d.get("forecast")
        mix = []
        try:
            mix = self._get(f"{CARBON}/generation")["data"]["generationmix"]
        except (GridDataError, KeyError, TypeError):
            pass
        return {"region": "National", "intensity": _num(value), "index": d.get("index") or "",
                "mix": mix, "regional": False}

    def forecast(self, outward="", fallback=True):
        """Next 48h of half-hours: list of {from, to, forecast, index}, sorted."""
        start = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ")
        rows = None
        if outward:
            try:
                rows = self._get(f"{CARBON}/regional/intensity/{start}/fw48h/postcode/{outward}")["data"]["data"]
            except (GridDataError, KeyError, TypeError) as exc:
                if not fallback:
                    raise GridDataError(f"regional forecast for {outward}: {exc}") from exc
                rows = None
        if rows is None:
            rows = self._get(f"{CARBON}/intensity/{start}/fw48h")["data"]
        out = []
        for r in rows:
            f, t = _dt(r.get("from")), _dt(r.get("to"))
            val = _num((r.get("intensity") or {}).get("forecast"))
            if f and val is not None:
                out.append({"from": f, "to": t, "forecast": val,
                            "index": (r.get("intensity") or {}).get("index") or ""})
        return sorted(out, key=lambda x: x["from"])

    # -- Elexon ---------------------------------------------------------
    def prices(self):
        """System price (GBP/MWh) for the latest published half-hour, and the
        average over the last 48 published half-hours."""
        today = datetime.now().date()   # settlement dates are UK local dates
        rows = []
        for day in (today - timedelta(days=1), today):
            try:
                rows += self._get(f"{ELEXON}/balancing/settlement/system-prices/{day.isoformat()}")["data"]
            except (GridDataError, KeyError, TypeError):
                continue
        rows = [r for r in rows if _num(r.get("systemSellPrice")) is not None]
        if not rows:
            raise GridDataError("no system prices published")
        rows.sort(key=lambda r: (r.get("settlementDate", ""), r.get("settlementPeriod", 0)))
        last48 = [_num(r["systemSellPrice"]) for r in rows[-48:]]
        return {"price": _num(rows[-1]["systemSellPrice"]),
                "avg_price": sum(last48) / len(last48)}

    def demand(self):
        """Latest national demand outturn (GW) and its 24h average."""
        rows = self._get(f"{ELEXON}/demand/outturn/summary")
        rows = [r for r in rows if _num(r.get("demand")) is not None and _dt(r.get("startTime"))]
        if not rows:
            raise GridDataError("no demand data")
        rows.sort(key=lambda r: r["startTime"])
        cutoff = _dt(rows[-1]["startTime"]) - timedelta(hours=24)
        day = [_num(r["demand"]) for r in rows if _dt(r["startTime"]) > cutoff]
        return {"demand": _num(rows[-1]["demand"]) / 1000.0,
                "avg_demand": sum(day) / len(day) / 1000.0}

    def fuelinst(self):
        """Latest 5-minute generation snapshot (GW): total domestic generation,
        net interconnector transfers, per-country flows and pumped storage."""
        now = datetime.now(timezone.utc).replace(second=0, microsecond=0)
        rows = self._get(f"{ELEXON}/datasets/FUELINST/stream", params={
            "publishDateTimeFrom": (now - timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "publishDateTimeTo": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        })
        if not rows:
            raise GridDataError("no FUELINST data in the last 30 minutes")
        latest = max(r.get("startTime", "") for r in rows)
        snap = {r["fuelType"]: _num(r.get("generation")) or 0.0
                for r in rows if r.get("startTime") == latest and r.get("fuelType")}
        countries = {c: 0.0 for c in set(INTERCONNECTORS.values())}
        transfers = 0.0
        domestic = 0.0
        for fuel, mw in snap.items():
            if fuel.startswith("INT"):
                transfers += mw
                if fuel in INTERCONNECTORS:
                    countries[INTERCONNECTORS[fuel]] += mw
            else:
                domestic += mw
        return {
            "generation": domestic / 1000.0,
            "transfers": transfers / 1000.0,
            "countries": {c: v / 1000.0 for c, v in countries.items()},
            "pumped": snap.get("PS", 0.0) / 1000.0,
            "at": _dt(latest),
        }


# ----------------------------------------------------------------------
# Additions in 1.00.4
# ----------------------------------------------------------------------
from zoneinfo import ZoneInfo   # noqa: E402  (stdlib, Python 3.9+)

UK = ZoneInfo("Europe/London")

# NESO warning types that mean "short of spare generation". Negative reserve
# (too much generation) notices are deliberately excluded.
SHORTAGE_WARNINGS = ("MARGIN NOTICE", "DEMAND REDUCTION", "DEMAND CONTROL")
_PERIOD_RE = re.compile(r"from (\d{1,2}):(\d{2}) hrs to (\d{1,2}):(\d{2}) hrs on \w+ (\d{2})/(\d{2})/(\d{4})", re.I)
_SHORTFALL_RE = re.compile(r"shortfall\s+(\d+)\s*MW", re.I)


def best_window(forecast, hours, within_hours, now=None):
    """Lowest-average run of consecutive half-hours lasting `hours`, starting
    no earlier than the current half-hour and finishing within `within_hours`.
    Returns {"start", "end", "average"} or None if the forecast is too short."""
    now = now or datetime.now(timezone.utc)
    need = max(1, int(round(hours * 2)))
    limit = now + timedelta(hours=within_hours)
    periods = [p for p in forecast if p["to"] and p["to"] > now and p["to"] <= limit]
    best = None
    for i in range(0, len(periods) - need + 1):
        run = periods[i:i + need]
        # must be contiguous half-hours
        if any(run[j + 1]["from"] != run[j]["to"] for j in range(need - 1)):
            continue
        avg = sum(p["forecast"] for p in run) / need
        if best is None or avg < best["average"]:
            best = {"start": run[0]["from"], "end": run[-1]["to"], "average": avg}
    return best


def _clean(text):
    return " ".join(str(text or "").replace("\\n", " ").replace("\\r", " ").split())


def parse_warnings(rows):
    """Turn SYSWARN rows into current shortage notices.

    Later notices for the same window replace earlier ones (shortfall updates);
    cancellations remove the window. Returns a list of
    {"type", "start", "end", "shortfall", "issued", "text"} sorted by start.
    """
    notices = {}
    for row in sorted(rows, key=lambda r: r.get("publishTime", "")):
        wtype = (row.get("warningType") or "").upper()
        if not any(k in wtype for k in SHORTAGE_WARNINGS):
            continue
        text = _clean(row.get("warningText"))
        m = _PERIOD_RE.search(text)
        if not m:
            continue
        h1, m1, h2, m2, dd, mm, yyyy = (int(x) for x in m.groups())
        try:
            start = datetime(yyyy, mm, dd, h1 % 24, m1, tzinfo=UK)
            end = datetime(yyyy, mm, dd, h2 % 24, m2, tzinfo=UK)
        except ValueError:
            continue
        if end <= start:
            end += timedelta(days=1)
        key = (start, end)
        if "CANCELLATION" in text.upper() or "HAS BEEN CANCELLED" in text.upper():
            notices.pop(key, None)
            continue
        sf = _SHORTFALL_RE.search(text)
        notices[key] = {"type": wtype.title(), "start": start, "end": end,
                        "shortfall": int(sf.group(1)) if sf else None,
                        "issued": _dt(row.get("publishTime")), "text": text}
    return sorted(notices.values(), key=lambda n: n["start"])


def _market_rows_ok(rows):
    return [r for r in rows if _num(r.get("price")) is not None and (_num(r.get("volume")) or 0) > 0]


class GridDataExtras:
    """Mixed into GridData below."""

    def market_price(self):
        """Latest wholesale market index price (GBP/MWh, APX/EPEX half-hourly)."""
        now = datetime.now(timezone.utc)
        rows = self._get(f"{ELEXON}/balancing/pricing/market-index", params={
            "from": (now - timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "to": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        }).get("data", [])
        rows = _market_rows_ok(rows)
        if not rows:
            raise GridDataError("no market index price in the last 3 hours")
        latest = max(rows, key=lambda r: r.get("startTime", ""))
        return {"price": _num(latest["price"]), "at": _dt(latest.get("startTime"))}

    def warnings(self, days=3):
        """Current and upcoming grid shortage notices (see parse_warnings)."""
        now = datetime.now(timezone.utc)
        rows = self._get(f"{ELEXON}/datasets/SYSWARN", params={
            "publishDateTimeFrom": (now - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "publishDateTimeTo": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        })
        rows = rows.get("data", rows) if isinstance(rows, dict) else rows
        return [n for n in parse_warnings(rows) if n["end"] > now]


for _name, _fn in vars(GridDataExtras).items():
    if callable(_fn) and not _name.startswith("__"):
        setattr(GridData, _name, _fn)
