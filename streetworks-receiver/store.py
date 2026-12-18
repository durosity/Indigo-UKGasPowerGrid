"""
Street Manager permit store: the latest state of every gas and electricity
works permit, kept in SQLite so the Indigo plugin can query it.

Only gas and electricity network operators are kept (water, telecoms and
council works are dropped). Finished or cancelled works are removed after
KEEP_DONE_DAYS; anything whose planned end is long past is removed too.
"""

import json
import re
import sqlite3
import time
from datetime import datetime, timedelta, timezone

from bng import wkt_centre

KEEP_DONE_DAYS = 7
KEEP_STALE_DAYS = 30

GAS = re.compile(r"\bGAS\b|CADENT|SGN\b|SCOTLAND GAS|SOUTHERN GAS|WALES & WEST|WALES AND WEST|"
                 r"GAS TRANSPORTATION|INDEPENDENT PIPELINES|FULCRUM PIPELINES|ESP PIPELINES|"
                 r"BRITISH GAS PIPELINES|QUADRANT PIPELINES|ENERGY ASSETS PIPELINES", re.I)
ELECTRICITY = re.compile(r"POWERGRID|POWER NETWORKS|ELECTRICITY|POWER DISTRIBUTION|SSEPD|"
                         r"SCOTTISH AND SOUTHERN|SCOTTISH HYDRO|SP MANWEB|SP DISTRIBUTION|SP ENERGY|"
                         r"INDEPENDENT POWER|ENERGETICS|LAST MILE|HARLAXTON|MURPHY POWER|"
                         r"ENERGY ASSETS NETWORKS|LEEP ELECTRICITY|FORBURY|VATTENFALL NETWORK|"
                         r"NATIONAL GRID", re.I)
NOT_ENERGY = re.compile(r"WATER|COUNCIL|BOROUGH|TELECOM|\bBT\b|VIRGIN|OPENREACH|FIBRE|HIGHWAYS", re.I)

SCHEMA = """
CREATE TABLE IF NOT EXISTS permits (
  permit_ref TEXT PRIMARY KEY,
  work_ref TEXT, utility TEXT, promoter TEXT,
  category TEXT, category_ref TEXT, activity TEXT,
  work_status TEXT, permit_status TEXT,
  street TEXT, town TEXT, area TEXT, highway_authority TEXT, usrn TEXT,
  lat REAL, lng REAL,
  proposed_start TEXT, proposed_end TEXT, actual_start TEXT, actual_end TEXT,
  event_type TEXT, event_time TEXT, updated TEXT
);
CREATE INDEX IF NOT EXISTS permits_latlng ON permits(lat, lng);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
"""


def classify(promoter):
    p = promoter or ""
    if GAS.search(p) and not NOT_ENERGY.search(p):
        return "gas"
    if ELECTRICITY.search(p) and not NOT_ENERGY.search(p):
        return "electricity"
    return None


def _v(value):
    return None if value in (None, "", "None", "null") else str(value)


def open_db(path):
    db = sqlite3.connect(path, timeout=30)
    db.execute("PRAGMA journal_mode=WAL")
    db.executescript(SCHEMA)
    return db


def store_event(db, message):
    """Record one Street Manager event (the decoded SNS Message). Returns the
    utility kept ('gas'/'electricity') or None if it isn't energy works."""
    if message.get("object_type") != "PERMIT":
        return None
    o = message.get("object_data") or {}
    utility = classify(o.get("promoter_organisation"))
    if not utility:
        return None
    ref = o.get("permit_reference_number") or message.get("object_reference")
    if not ref:
        return None
    event_time = message.get("event_time") or ""
    row = db.execute("SELECT event_time FROM permits WHERE permit_ref=?", (ref,)).fetchone()
    if row and row[0] and row[0] > event_time:
        return utility                      # an older event arriving late: keep the newer state
    centre = wkt_centre(o.get("works_location_coordinates"))
    lat, lng = centre if centre else (None, None)
    db.execute("""INSERT OR REPLACE INTO permits VALUES
        (?,?,?,?, ?,?,?, ?,?, ?,?,?,?,?, ?,?, ?,?,?,?, ?,?,?)""", (
        ref, _v(o.get("work_reference_number")), utility, _v(o.get("promoter_organisation")),
        _v(o.get("work_category")), _v(o.get("work_category_ref")), _v(o.get("activity_type")),
        _v(o.get("work_status_ref")), _v(o.get("permit_status")),
        _v(o.get("street_name")), _v(o.get("town")), _v(o.get("area_name")), _v(o.get("highway_authority")),
        _v(o.get("usrn")), lat, lng,
        _v(o.get("proposed_start_date")), _v(o.get("proposed_end_date")),
        _v(o.get("actual_start_date_time")), _v(o.get("actual_end_date_time")),
        _v(message.get("event_type")), event_time, datetime.now(timezone.utc).isoformat()))
    db.commit()
    return utility


def prune(db):
    now = datetime.now(timezone.utc)
    done_before = (now - timedelta(days=KEEP_DONE_DAYS)).isoformat()
    stale_before = (now - timedelta(days=KEEP_STALE_DAYS)).strftime("%Y-%m-%d")
    cur = db.execute("""DELETE FROM permits WHERE
        (work_status IN ('completed','cancelled') OR permit_status IN ('cancelled','refused','revoked','closed'))
          AND updated < ?""", (done_before,))
    removed = cur.rowcount
    cur = db.execute("""DELETE FROM permits WHERE work_status != 'in_progress'
        AND COALESCE(actual_end, proposed_end, '9999') < ?""", (stale_before,))
    removed += cur.rowcount
    db.execute("INSERT OR REPLACE INTO meta VALUES ('pruned', ?)", (now.isoformat(),))
    db.commit()
    return removed
