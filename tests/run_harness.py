"""
Offline harness: runs plugin.py against saved Northern Powergrid payloads
using a minimal fake 'indigo' module. Usage: python3 tests/run_harness.py
"""
import copy, json, os, sys, types
import time
HERE = os.path.dirname(os.path.abspath(__file__))
SP = os.path.join(HERE, "..", "UKGasPowerGrid.indigoPlugin", "Contents", "Server Plugin")
sys.path.insert(0, SP)

log = []
class Logger:
    def __getattr__(self, lvl): return lambda msg, *a, **k: log.append((lvl, msg))
class Dev:
    def __init__(self, id, name, props, typeId="powerCutMonitor"):
        self.id, self.name, self.pluginProps, self.sharedProps = id, name, props, {}
        self.deviceTypeId = typeId
        self.pluginId = "com.durosity.indigoplugin.ukgaspowergrid"
        self.enabled = self.configured = True; self.states = {}
    def updateStatesOnServer(self, lst):
        for s in lst: self.states[s["key"]] = s["value"]
    def updateStateOnServer(self, k, v, uiValue=None): self.states[k] = v
    def updateStateImageOnServer(self, i): pass
    def stateListOrDisplayStateIdChanged(self): pass
    def replaceSharedPropsOnServer(self, p): self.sharedProps = p
saved = []
class Devices(dict):
    def subscribeToChanges(self): pass
    def iter(self, f=""):
        t = f.split(".", 1)[1] if "." in f else None
        return [d for d in self.values() if t is None or d.deviceTypeId == t]
class PluginBase:
    class StopThread(Exception): pass
    def __init__(self, pid, name, ver, prefs, **k):
        self.pluginPrefs, self.logger, self.pluginId = prefs, Logger(), pid
    def deviceUpdated(self, o, n): pass
    def savePluginPrefs(self): saved.append(1)
fired = []
indigo = types.SimpleNamespace(
    PluginBase=PluginBase, Dict=dict, devices=Devices(),
    kStateImageSel=types.SimpleNamespace(SensorTripped=1, SensorOff=0),
    trigger=types.SimpleNamespace(execute=lambda t: fired.append(t.pluginTypeId)),
    variables={7: types.SimpleNamespace(name="forecastVar")},
    variable=types.SimpleNamespace(updateValue=lambda vid, value: stored.__setitem__(vid, value)))
stored = {}
sys.modules["indigo"] = indigo
import plugin as P
from providers import PROVIDERS

rows = json.load(open(os.path.join(HERE, "npg_sample_2026-12-13.json")))
plug = P.Plugin("x", "UK Gas & Power Grid", "1.02.2", {"pollMinutes": 5})
from streetworks import StreetWorksStore as _SWS
plug.sw = _SWS("/nonexistent/streetworks.db")   # never the real store in tests
plug.weather.update(ok=True, warnings=[], next=float("inf"))   # no live Met Office calls in tests
class Trig:
    def __init__(s, i, t, props): s.id, s.pluginTypeId, s.pluginProps = i, t, props
for i, t in enumerate(["powerCutStarted", "powerRestored", "restorationTimeChanged", "plannedWorkAnnounced"]):
    plug.triggerStartProcessing(Trig(i, t, {"deviceId": "any", "includePlanned": False}))
Trig.name = "t"

dev = Dev(1, "Test Monitor", {"provider": "northernPowergrid", "homePostcode": "BD2 4ZZ",
          "homeLat": "53.83", "homeLng": "-1.74", "radius": "1.5", "units": "miles",
          "extraPostcodes": "BD2 4HE", "includePlanned": False})
indigo.devices[1] = dev
near = Dev(3, "Radius Only", {"provider": "northernPowergrid", "homePostcode": "BD2 4ZZ",
           "homeLat": "53.83", "homeLng": "-1.74", "radius": "1.5", "units": "miles",
           "extraPostcodes": "", "includePlanned": False})
indigo.devices[3] = near
plug.deviceStartComm(near)
plug.deviceStartComm(dev)

def run(data, label):
    PROVIDERS["northernPowergrid"].fetch = lambda s, timeout=30, **k: PROVIDERS["northernPowergrid"]._group(data)
    fired.clear(); log.clear(); plug._poll_all()
    print(f"\n== {label}\n status: {dev.states['status']}\n on: {dev.states['onOffState']}  ref: {dev.states['reference']}"
          f"  by: {dev.states['matchedBy']} ({dev.states['networkLevel']})  dist: {dev.states['distance']}  ETR: {dev.states['estimatedRestoration']}  window: {dev.states['restorationWindow']}")
    print(" fired:", fired); [print(" log:", m) for _, m in log if _ == "info"]
    print(f" [radius-only monitor] on: {near.states['onOffState']}  status: {near.states['status']}  "
          f"nearby: {near.states['nearbyPowerCut']} {near.states['nearbySummary']!r}")

run(rows, "1. startup baseline (no events expected)")
later = copy.deepcopy(rows)
for r in later:
    if r["reference"] == "INCD-848257-A": r["estimatedtimetillresolution"] = "2026-12-14T05:00:00+00:00"
run(later, "2. ETR moved")
gone = [r for r in later if r["reference"] != "INCD-848257-A"]
run(gone, "3. incident cleared")
run(later, "4. incident back (new cut)")
def fail(s, timeout=30, **k): raise P.ProviderError("Northern Powergrid: HTTP 503")
PROVIDERS["northernPowergrid"].fetch = fail
for n in range(3): plug._poll_all()
print("\n== 5. feed down x3\n status:", dev.states["status"], "| feedOk:", dev.states["feedOk"], "| errors:", [m for l, m in log if l == "error"])
print("\nsql ignore:", dev.sharedProps)


# ---------------------------------------------------------------- Grid Intensity
print("\n\n######## GRID INTENSITY")
g = Dev(2, "Grid NE1", {"postcode": "NE1 8QH", "updateFrequency": "900", "enableForecast": True,
        "enableGeneration": True, "enableElexon": True}, "gridIntensity")
indigo.devices[2] = g
plug.deviceStartComm(g)
gtrigs = [("intensityBelowThreshold", {"threshold": "100"}), ("intensityAboveThreshold", {"threshold": "200"}),
          ("intensityIndexChanged", {"targetIndex": "any"}), ("priceBelowThreshold", {"threshold": "50"}),
          ("renewablesAboveThreshold", {"threshold": "50"})]
for i, (t, props) in enumerate(gtrigs, start=100):
    plug.triggerStartProcessing(Trig(i, t, {"deviceId": "2", **props}))
plug.triggerStartProcessing(Trig(200, "intensityBelowThreshold", {"deviceId": "999", "threshold": "100"}))

fired.clear(); log.clear()
plug._update_grid(g, plug.grid_rt[2])            # LIVE APIs
print("live update states:")
for k in ["currentIntensity","currentIntensityIndex","currentRegion","currentWind","currentRenewables","currentFossil",
          "currentPrice","today24hAvgPrice","currentDemand","today24hAvgDemand","currentGeneration","currentTransfers",
          "currentFrance","currentNorway","currentIreland","currentPumpedStorage","forecastNextLowIntensity",
          "today24hAvgIntensity","elexonEnabled","lastUpdate"]:
    print(f"   {k:26} {g.states.get(k)!r}")
print("   forecastData", str(g.states.get("forecastData"))[:110], "...")
print(" fired on first (baseline) update:", fired, "| warnings:", [m for l, m in log if l in ("warning","error")])

# scripted readings to test crossings
import grid_data
seq = [  # intensity, index, price, renewables(wind)
    (150, "moderate", 80, 40),   # 1: nothing crosses
    (90,  "low",      45, 55),   # 2: below100, index change, price<50, renew>50
    (80,  "low",      40, 60),   # 3: still below -> must NOT re-fire
    (210, "high",     60, 30),   # 4: above200, index change
    (220, "high",     70, 30),   # 5: nothing
]
def fake(intensity, index, price, wind):
    plug.grid.current = lambda oc, **k: {"region": "North East England", "intensity": intensity, "index": index,
        "mix": [{"fuel": "wind", "perc": wind}], "regional": True}
    plug.grid.prices = lambda: {"price": price, "avg_price": price}
plug.grid.forecast = lambda oc, **k: []
plug.grid.demand = lambda: {"demand": 30, "avg_demand": 31}
plug.grid.fuelinst = lambda: {"generation": 28, "transfers": 1, "countries": {"France": 1}, "pumped": 0}
plug.grid_rt[2]["prev"] = {}
for n, vals in enumerate(seq, 1):
    fake(*vals); fired.clear()
    plug._update_grid(g, plug.grid_rt[2])
    print(f" step {n} {vals}: fired {fired}")

def bad(*a, **k): raise grid_data.GridDataError("HTTP 503")
plug.grid.prices = bad; log.clear()
for _ in range(3): plug._update_grid(g, plug.grid_rt[2])
print(" price source down x3 -> warnings logged:", [m for l, m in log if l == "warning"], "| price kept:", g.states["currentPrice"])
plug.grid.prices = lambda: {"price": 55, "avg_price": 55}; log.clear(); plug._update_grid(g, plug.grid_rt[2])
print(" recovery:", [m for l, m in log if l == "info"])

plug.grid.forecast = grid_data.GridData(plug.session).forecast
plug.getForecast(types.SimpleNamespace(props={"deviceId": "2", "hoursAhead": "3", "variableId": "7"}))
print(" getForecast variable:", stored.get(7, "")[:120])
print(" device list for events:", plug.getDeviceList())
print(" sql ignore grid:", g.sharedProps)

# ---- regional blip must not flip to national
print("\n######## REGIONAL BLIP")
real = grid_data.GridData(plug.session)
g2 = Dev(4, "Blip test", {"postcode": "NE1", "updateFrequency": "900", "enableForecast": False,
         "enableGeneration": True, "enableElexon": False}, "gridIntensity")
indigo.devices[4] = g2; plug.deviceStartComm(g2)
plug.grid.current = real.current
plug._update_grid(g2, plug.grid_rt[4])
print(" before:", g2.states["currentRegion"], g2.states["currentIntensity"])
orig_get = real._get
def flaky(url, params=None):
    if "/regional/" in url: raise grid_data.GridDataError("HTTP 502")
    return orig_get(url, params)
real._get = flaky; log.clear(); fired.clear()
plug._update_grid(g2, plug.grid_rt[4])
print(" during blip:", g2.states["currentRegion"], g2.states["currentIntensity"], "| warnings:", [m for l, m in log if l == "warning"])
real._get = orig_get; log.clear()
plug._update_grid(g2, plug.grid_rt[4])
print(" after:", g2.states["currentRegion"], g2.states["currentIntensity"], "| info:", [m for l, m in log if l == "info"])

# ======================================================================
# 1.00.4 features
# ======================================================================
from datetime import datetime, timezone, timedelta
print("\n######## HOUSE MAINS DETECTION + HISTORY")
ups = Dev(50, "UPS", {}, "ups"); ups.pluginId = "other.plugin"; ups.states = {"onBattery": False}
indigo.devices[50] = ups
home = Dev(60, "Home Power", {"provider": "northernPowergrid", "homePostcode": "NE1 8QH",
           "homeLat": "54.978423", "homeLng": "-1.610589", "radius": "0.2", "units": "miles", "extraPostcodes": "",
           "includePlanned": False, "houseDevice": "50", "houseState": "onBattery", "houseOffValue": "true",
           "houseOffTurnsOn": True, "idnoContact": "GTC on 0800 032 6990"})
indigo.devices[60] = home
for i, t in enumerate(["housePowerLost", "housePowerRestored"], start=300):
    plug.triggerStartProcessing(Trig(i, t, {"deviceId": "any"}))
PROVIDERS["northernPowergrid"].fetch = lambda s, timeout=30, **k: PROVIDERS["northernPowergrid"]._group(rows)
plug.deviceStartComm(home)
plug._poll_all()
print(" startup:", home.states["status"], "|", home.states["housePower"], "|", home.states["diagnosis"], "| on:", home.states["onOffState"])

def ups_set(v):
    old = copy.deepcopy(ups.states); ups.states["onBattery"] = v
    plug.deviceUpdated(types.SimpleNamespace(id=50, states=old), ups)
fired.clear(); log.clear()
ups_set(True)
print(" mains lost:", home.states["status"], "| on:", home.states["onOffState"], "| fired:", fired)
print("   diagnosis:", home.states["diagnosis"])
print("   poll interval while off:", plug._poll_seconds(), "s | next_poll reset:", plug.next_poll == 0)
print("   history:", home.states["lastPowerCut"], home.states["lastPowerCutDuration"], home.states["powerCutsLast12Months"])
# operator then reports an incident at our postcode
rep_rows = copy.deepcopy([r for r in rows if r["reference"] == "INCD-848257-A"])
for r in rep_rows: r["postcode"] = ["NE1 8QH"]; r["lat"], r["lng"] = 54.978423, -1.610589
PROVIDERS["northernPowergrid"].fetch = lambda s, timeout=30, **k: PROVIDERS["northernPowergrid"]._group(rows + rep_rows)
fired.clear(); plug._poll_all()
print(" operator reports it:", home.states["status"], "| fired:", fired)
print("   diagnosis:", home.states["diagnosis"], "| history ref:", home.states["lastPowerCutReference"])
# backdate the open entry 95 minutes so the duration is visible, then restore
plug.history[str(home.id)][-1]["start"] = (datetime.now(timezone.utc) - timedelta(minutes=95)).isoformat()
fired.clear(); log.clear(); ups_set(False)
print(" mains back:", home.states["status"], "| on:", home.states["onOffState"], "| fired:", fired)
print("   log:", [m for l, m in log if l == "info"])
print("   history:", home.states["lastPowerCut"], "|", home.states["lastPowerCutDuration"], "|",
      home.states["lastPowerCutMinutes"], "min |", home.states["lastPowerCutReference"], "| count", home.states["powerCutsLast12Months"])
print("   saved to prefs:", "history" in plug.pluginPrefs, "| poll interval back to", plug._poll_seconds(), "s")
# no-device monitor shows 'not set'
print(" monitor without house device:", dev.states.get("housePower"), "| history from operator feed:",
      dev.states.get("lastPowerCut"), dev.states.get("lastPowerCutReference"), dev.states.get("powerCutsLast12Months"))
ups_set(True); ups_set(False)
print(" history count after a second outage:", home.states["powerCutsLast12Months"])

print("\n######## PLANNED WORK STARTING SOON")
plug.triggerStartProcessing(Trig(400, "plannedWorkStartingSoon", {"deviceId": "any", "minutes": "60"}))
soon = copy.deepcopy([r for r in rows if r["reference"] == "PPCR81747"])
start = datetime.now(timezone.utc) + timedelta(minutes=45)
for r in soon:
    r["loggedtime"] = start.isoformat(); r["isaffected"] = 0; r["reference"] = "PPCR99999"
    r["postcode"] = ["NE1 8QH"]; r["lat"], r["lng"] = 54.978423, -1.610589
PROVIDERS["northernPowergrid"].fetch = lambda s, timeout=30, **k: PROVIDERS["northernPowergrid"]._group(rows + soon)
fired.clear(); log.clear(); plug._poll_all()
print(" first poll:", home.states["status"], "| plannedUpcoming:", home.states["plannedUpcoming"], "| fired:", fired)
fired.clear(); plug._poll_all()
print(" second poll (must not repeat):", fired)

print("\n######## NEW GRID TRIGGERS")
g3 = Dev(70, "Grid triggers", {"postcode": "NE1", "enableForecast": True, "enableGeneration": True,
         "enableElexon": True, "enableWarnings": True, "bestWindowHours": "1", "bestWindowWithin": "24"}, "gridIntensity")
indigo.devices[70] = g3; plug.deviceStartComm(g3)
for i, (t, props) in enumerate([("bestWindowStarted", {}), ("gridWarningIssued", {}), ("gridWarningStarted", {}),
                                ("priceBelowThreshold", {"threshold": "100", "priceSource": "market"})], start=500):
    plug.triggerStartProcessing(Trig(i, t, {"deviceId": "70", **props}))
now = datetime.now(timezone.utc).replace(second=0, microsecond=0)
half = now - timedelta(minutes=now.minute % 30)
def fc_from(offset_low):
    # forecast where the cleanest hour starts `offset_low` half-hours from now
    return [{"from": half + timedelta(minutes=30 * i), "to": half + timedelta(minutes=30 * (i + 1)),
             "forecast": 10 if offset_low <= i < offset_low + 2 else 200, "index": ""} for i in range(16)]
notice = lambda st, en: {"type": "Electricity Margin Notice", "start": st, "end": en, "shortfall": 900, "issued": now, "text": ""}
plug.grid.current = lambda oc, **k: {"region": "North East England", "intensity": 150, "index": "moderate", "mix": [], "regional": True}
plug.grid.demand = lambda: {"demand": 30, "avg_demand": 31}
plug.grid.prices = lambda: {"price": 120, "avg_price": 110}
plug.grid.fuelinst = lambda: {"generation": 28, "transfers": 1, "countries": {}, "pumped": 0}
scenarios = [
    ("baseline", 3, [], 130),
    ("nothing changes", 3, [], 125),
    ("new margin notice issued (upcoming)", 3, [notice(now + timedelta(hours=2), now + timedelta(hours=5))], 120),
    ("window begins + notice in force + market < 100", 0, [notice(now - timedelta(minutes=1), now + timedelta(hours=3))], 95),
    ("still in window, notice still on, price still low", 0, [notice(now - timedelta(minutes=1), now + timedelta(hours=3))], 90),
]
for label, off, notices, mprice in scenarios:
    plug.grid.forecast = lambda oc, fallback=True, f=fc_from(off): f
    plug.grid.warnings = lambda n=notices: n
    plug.grid.market_price = lambda p=mprice: {"price": p, "at": now}
    fired.clear(); log.clear(); plug._update_grid(g3, plug.grid_rt[70])
    print(f" {label}: fired {fired}")
print("   states:", g3.states["bestWindowSummary"], "|", g3.states["gridWarningSummary"], "| market", g3.states["marketPrice"])


# ======================================================================
# 1.00.5: supply number + substation matching
# ======================================================================
print("\n######## SUPPLY NUMBER + SUBSTATION AREAS")
from npg_network import NetworkDataError
HOME_AREA = {"substation": "Example Substation", "spid": "100000001", "upstream": "Example Upstream"}
lookups = []
def fake_area_at(lat, lng, key, max_age=None):
    lookups.append((round(lat, 3), round(lng, 3)))
    if key == "bad":
        raise NetworkDataError("Northern Powergrid didn't accept the API key (HTTP 401); check it in the plugin settings")
    if abs(lat - 54.978423) < 0.001:
        return HOME_AREA
    return {"substation": "Somewhere Else", "spid": "999", "upstream": "Example Upstream"}
plug.npg.area_at = fake_area_at
plug.npg.home_area = lambda lat, lng, key: fake_area_at(lat, lng, key)

sub = Dev(80, "Substation Monitor", {"provider": "northernPowergrid", "homePostcode": "NE1 8QH",
          "homeLat": "54.978423", "homeLng": "-1.610589", "radius": "0", "units": "miles", "extraPostcodes": "",
          "includePlanned": False, "distributorId": "27", "useSubstation": True,
          "houseDevice": "none", "idnoContact": ""})
indigo.devices[80] = sub
plug.deviceStartComm(sub)

# an LV fault in the home substation area (different postcode, radius 0) and an HV fault elsewhere upstream
lv_rows = copy.deepcopy([r for r in rows if r["reference"] == "INCD-848259-A"])
for r in lv_rows: r["reference"] = "INCD-LV-HOME"; r["postcode"] = ["NE1 8ZZ"]; r["lat"], r["lng"] = 54.978623, -1.610089
hv_rows = copy.deepcopy([r for r in rows if r["reference"] == "INCD-836650-A"])
for r in hv_rows: r["reference"] = "INCD-HV-UP"; r["postcode"] = ["NE4 5AA"]; r["lat"], r["lng"] = 55.018423, -1.660589; r["isaffected"] = 1
lv_far = copy.deepcopy(lv_rows)
for r in lv_far: r["reference"] = "INCD-LV-OTHER"; r["lat"], r["lng"] = 55.028423, -1.650589

def feed(extra):
    PROVIDERS["northernPowergrid"].fetch = lambda s, timeout=30, **k: PROVIDERS["northernPowergrid"]._group(rows + extra)

# 1) no API key: network states from the supply number only, no lookups
plug.pluginPrefs["npgApiKey"] = ""
feed(lv_rows); lookups.clear(); plug._poll_all()
print(" no key:", sub.states["status"], "| network:", sub.states["networkOperator"], "|", sub.states["networkType"],
      "| emergency:", sub.states["emergencyNumber"], "| substation:", repr(sub.states["substation"]), "| lookups:", len(lookups))

# 2) with key: LV fault in home substation area counts even with radius 0
plug.pluginPrefs["npgApiKey"] = "good"
plug.runtime[80]["area_checked"] = 0
fired.clear(); log.clear(); lookups.clear(); plug._poll_all()
print(" key, LV in my area:", sub.states["status"], "| by:", sub.states["matchedBy"], "| on:", sub.states["onOffState"],
      "| substation:", sub.states["substation"], "/", sub.states["upstreamSite"], "| lookups:", len(lookups))
print("   log:", [m for l, m in log if l == "info" and "Substation" in m or "home is in" in m])
lookups.clear(); plug._poll_all()
print(" next poll lookups (cached, expect 1 for the far Yorkshire ones within 25km? none):", len(lookups))

# 3) HV fault elsewhere on the same upstream counts; LV fault in another area of the upstream doesn't
feed(hv_rows + lv_far); fired.clear(); plug._poll_all()
print(" HV upstream + LV other area:", sub.states["status"], "| by:", sub.states["matchedBy"], "| nearby:", sub.states["nearbySummary"] or "-")

# 4) bad key: one warning, monitor keeps working on postcode/radius
plug.pluginPrefs["npgApiKey"] = "bad"; plug.runtime[80]["area_checked"] = 0; plug.area_logged = ""
log.clear(); plug._poll_all(); plug.runtime[80]["area_checked"] = 0; plug._poll_all()
print(" bad key warnings (expect 1):", [m for l, m in log if l == "warning"])

# 5) diagnosis uses GTC's number from the supply number when the house loses power
plug.pluginPrefs["npgApiKey"] = ""
sub.pluginProps.update({"houseDevice": "50", "houseState": "onBattery", "houseOffValue": "true"})
plug._register_house(sub); plug.runtime[80]["house"] = None; plug._house_check(sub, render=False)
feed([]); ups_set(True)
print(" house off, unreported:", sub.states["diagnosis"])
ups_set(False)


# ======================================================================
# 1.00.7: numeric house power (input voltage below a threshold)
# ======================================================================
print("\n######## HOUSE POWER BY INPUT VOLTAGE")
ups2 = Dev(90, "UPS volts", {}, "ups"); ups2.pluginId = "other.plugin"; ups2.states = {"inputVoltage": 243.3}
indigo.devices[90] = ups2
vm = Dev(91, "Voltage Monitor", {"provider": "northernPowergrid", "homePostcode": "NE1 8QH",
          "homeLat": "54.978423", "homeLng": "-1.610589", "radius": "0", "units": "miles", "extraPostcodes": "",
          "includePlanned": False, "distributorId": "27", "useSubstation": False,
          "houseDevice": "90", "houseState": "inputVoltage", "houseMode": "below", "houseThreshold": "200",
          "houseOffTurnsOn": True, "idnoContact": ""})
indigo.devices[91] = vm
plug.deviceStartComm(vm)
feed([]); plug._poll_all()
def volts(v):
    old = copy.deepcopy(ups2.states); ups2.states["inputVoltage"] = v
    fired.clear(); plug.deviceUpdated(types.SimpleNamespace(id=90, states=old), ups2)
    return f"{v!r:>8} V -> housePower {vm.states['housePower']:4}  on {vm.states['onOffState']!s:5}  fired {fired}"
for v in (243.3, 238.0, 0.0, 202.0, 204.9, 236.0, 199.5, "unavailable", 241.0):
    print(" ", volts(v))
print(" menu 'Not set' id:", [i for i in plug.distributorList() if i[1] == "Not set"])
print(" 'none' describes as:", __import__("networks").describe("none"))


# ======================================================================
# Gas Works Monitor (Northern Gas Networks)
# ======================================================================
print("\n######## GAS WORKS MONITOR")
import gas_ngn
from datetime import date
HOME = (54.978423, -1.610589)                       # NE1 8QH (Newcastle Civic Centre)
def W(id, kind, loc, dlat, start_off, end_off, supply=False):
    t = date.today()
    return gas_ngn.GasWork(id=id, kind=kind, title=f"{kind.title()} works: {loc}", link=f"https://example/{id}",
                           posted=datetime.now(timezone.utc), location=loc, postcode="",
                           start=t + timedelta(days=start_off), end=t + timedelta(days=end_off), supply_off=supply)
places = {}
def fake_place(loc):
    return places.get(loc)
plug.geocoder.lookup_place = fake_place
gm = Dev(95, "Gas Monitor", {"homePostcode": "NE1 8QH", "homeLat": str(HOME[0]), "homeLng": str(HOME[1]),
         "radius": "2", "units": "miles", "includePlanned": True, "plannedTurnsOn": False, "soonDays": "2"},
         "gasWorksMonitor")
indigo.devices[95] = gm
plug.deviceStartComm(gm)
for i, t in enumerate(["gasWorksAnnounced", "gasSupplyOffNearby", "gasPlannedStartingSoon"], start=600):
    plug.triggerStartProcessing(Trig(i, t, {"deviceId": "any", "includePlanned": True}))

def run_gas(works, label):
    for w in works:
        places.setdefault(w.location, {"lat": HOME[0] + places_offset[w.location], "lng": HOME[1], "precision": "street"})
    gas_ngn.fetch = lambda session, timeout=30, lookback_days=120, ws=works: list(ws)
    fired.clear(); log.clear(); plug._poll_gas()
    print(f" {label}\n   status: {gm.states['status']}  | on: {gm.states['onOffState']}  | count: {gm.states['worksCount']}"
          f"  | emergency {gm.states['emergencyNearby']} supplyOff {gm.states['supplyOffNearby']} planned {gm.states['plannedNearby']}/{gm.states['plannedUpcoming']}")
    print(f"   fired: {[f for f in fired if f.startswith('gas')]}")

places_offset = {"Grey Street, Newcastle": 0.007, "Shields Road, Byker": 0.015, "Durham Road, Sedgefield": 0.4,
                 "Northumberland Street, Newcastle": 0.004, "Pilgrim Street, Newcastle": 0.003}
base = [W(1, "planned", "Shields Road, Byker", 0.015, 5, 40),          # ~1 mi, starts in 5 days
        W(2, "emergency", "Durham Road, Sedgefield", 0.4, -1, 10)]    # ~28 mi, out of range
run_gas(base, "1. startup baseline (no events expected)")
w3 = W(3, "emergency", "Grey Street, Newcastle", 0.007, 0, 7)
run_gas(base + [w3], "2. new emergency repair 0.5 mi away")
w4 = W(4, "planned", "Northumberland Street, Newcastle", 0.004, 1, 30)
run_gas(base + [w3, w4], "3. planned works announced, starting tomorrow")
run_gas(base + [w3, w4], "4. same again (nothing should repeat)")
w5 = W(5, "incident", "Pilgrim Street, Newcastle", 0.003, 0, 3, supply=True)
run_gas(base + [w3, w4, w5], "5. incident with loss of supply")
run_gas(base, "6. all nearby work finished/removed")
gas_ngn.fetch = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("timeout"))
log.clear()
for _ in range(3): plug._poll_gas()
print(" feed down x3:", gm.states["feedOk"], [m for l, m in log if l == "error"])

print("\n######## GAS PARSER ON REAL POSTS")
import json as _json
real = _json.load(open(os.path.join(HERE, "ngn_sample_2026-12-18.json")))
parsed = [gas_ngn.parse_post(p) for p in real]
parsed = [p for p in parsed if p]
print(" posts parsed:", len(parsed), "| with location:", sum(1 for p in parsed if p.location),
      "| supply-off:", sum(1 for p in parsed if p.supply_off))
for p in parsed[:3]:
    print(f"   {p.kind:9} {p.location[:40]:40} {p.start}..{p.end}")


# ======================================================================
# 1.00.9: all regional operators
# ======================================================================
print("\n######## ALL OPERATORS")
import csv as _csv
from providers import PROVIDERS as _P
from providers.neo_keyed import neo_incident
_ukpn = _P["ukPowerNetworks"].parse(_json.load(open(os.path.join(HERE, "ukpn_live_2026-12-18.json"))),
                                    {r["fault_id"]: r["voltage"] for r in _json.load(open(os.path.join(HERE, "ukpn_neo_2026-12-18.json")))})
_nged = _P["nationalGrid"].parse(list(_csv.DictReader(open(os.path.join(HERE, "nged_2026-12-18.csv"), encoding="utf-8-sig"))))
_ssen = _P["ssen"].parse(_json.load(open(os.path.join(HERE, "ssen_2026-12-18.json")))["Faults"])
for name, incs in (("UK Power Networks", _ukpn), ("National Grid", _nged), ("SSEN", _ssen)):
    print(f" {name:18} {len(incs):3} active | planned {sum(i.planned for i in incs)} | HV {sum('HV' in i.voltage for i in incs)}"
          f" | unknown voltage {sum(not i.voltage for i in incs)} | postcodes {sum(len(i.points) for i in incs)}")

# NEO rows built from the published field lists (ENW / SPEN), incl. awkward value forms
enw_rows = [
    {"fault_id": "ENW-1", "location_latitude": 53.48, "location_longitude": -2.24, "postcode": "M1 1AA, M1 1AB",
     "voltagelevel": "hv", "status": "In Progress", "etr": "2026-12-18T22:00:00+00:00", "confirmedoff": 120,
     "planned": False, "outage_start_date": "2026-12-18T15:00:00+00:00", "date_time_of_restoration": None},
    {"fault_id": "ENW-2", "geo_point_2d": {"lat": 53.5, "lon": -2.3}, "postcode": "['M2 2AA']", "voltagelevel": "LV",
     "status": "Restored", "planned": "false", "date_time_of_restoration": "2026-12-18T12:00:00+00:00"},
    {"fault_id": "ENW-3", "location_latitude": 53.4, "location_longitude": -2.2, "postcode": "M3 3AA",
     "voltagelevel": "LV", "status": "Awaiting", "planned": "true", "outage_start_date": "2099-01-01T09:00:00"},
]
_enw = [i for i in (neo_incident(_P["electricityNorthWest"], r) for r in enw_rows) if i]
print(" ENW (synthetic):", [(i.reference, i.voltage, i.planned, any(p.affected for p in i.points), [p.postcode for p in i.points]) for i in _enw])
spen_rows = [{"fault_id": "SP-1", "dno": "SP Distribution", "status": "In Progress", "planned": 0, "voltage": "LV",
              "location_latitude": 55.86, "location_longitude": -4.25, "post_code": "G1 1AA"},
             {"fault_id": "UK-9", "dno": "UK Power Networks", "status": "In Progress", "planned": 0, "voltage": "LV",
              "location_latitude": 51.5, "location_longitude": -0.1, "post_code": "SW1A 1AA"}]
print(" SPEN keeps own rows only:", [i.reference for i in _P["spEnergyNetworks"].parse(spen_rows)])
try:
    _P["electricityNorthWest"].fetch(plug.session, api_key="")
except Exception as e:
    print(" ENW without key:", e)

# automatic operator selection
print(" auto from supply number:", {d: plug._provider_id({"provider": "auto", "distributorId": d}) or "-"
                                    for d in ("10", "11", "13", "15", "16", "17", "20", "23", "27", "none")})
print(" explicit choice wins:", plug._provider_id({"provider": "ssen", "distributorId": "15"}))
plug._lookup_postcode = lambda pc: {"latitude": 54.97, "longitude": -1.61, "region": "North East"}
def _val(props):
    log.clear(); r = plug.validateDeviceConfigUi(dict({"homePostcode": "NE1 8QH", "radius": "1", "extraPostcodes": "",
                                                        "houseDevice": "none"}, **props), "powerCutMonitor", 0)
    return ("ok" if r[0] else f"error: {dict(r[2])}") + (f" | warnings: {[m for l, m in log if l == 'warning']}" if log else "")
print(" validate auto + 15:", _val({"provider": "auto", "distributorId": "15"}))
print(" validate auto + 27 (IDNO):", _val({"provider": "auto", "distributorId": "27"})[:120])
print(" validate auto, no supply no.:", _val({"provider": "auto", "distributorId": "none"})[:90])
print(" validate NPg + 27:", _val({"provider": "northernPowergrid", "distributorId": "27"}))
print(" validate ENW, no key:", _val({"provider": "electricityNorthWest", "distributorId": "16"})[:160])


# ======================================================================
# Street Manager works (receiver store)
# ======================================================================
print("\n######## STREET MANAGER WORKS")
import sqlite3, tempfile
from streetworks import StreetWorksStore
SW_SCHEMA = """CREATE TABLE permits (permit_ref TEXT PRIMARY KEY, work_ref TEXT, utility TEXT, promoter TEXT,
  category TEXT, category_ref TEXT, activity TEXT, work_status TEXT, permit_status TEXT, street TEXT, town TEXT,
  area TEXT, highway_authority TEXT, usrn TEXT, lat REAL, lng REAL, proposed_start TEXT, proposed_end TEXT,
  actual_start TEXT, actual_end TEXT, event_type TEXT, event_time TEXT, updated TEXT)"""
swdb = os.path.join(tempfile.mkdtemp(), "streetworks.db")
con = sqlite3.connect(swdb); con.execute(SW_SCHEMA)
def permit(ref, utility, promoter, category, activity, status, dlat, start_off, end_off, pstatus="granted"):
    t = date.today()
    con.execute("INSERT OR REPLACE INTO permits VALUES (?,?,?,?, ?,?,?, ?,?, ?,?,?,?,?, ?,?, ?,?,?,?, ?,?,?)", (
        ref, ref[:-3], utility, promoter, category, category.lower(), activity, status, pstatus,
        "TEST STREET " + ref[-2:], "NEWCASTLE", "", "", "", HOME[0] + dlat, HOME[1],
        (t + timedelta(days=start_off)).isoformat() + "T00:00:00.000Z", (t + timedelta(days=end_off)).isoformat() + "T00:00:00.000Z",
        None, None, "PERMIT_GRANTED", datetime.now(timezone.utc).isoformat(), datetime.now(timezone.utc).isoformat()))
    con.commit()
permit("GAS-A-01", "gas", "GAS TRANSPORTATION CO LTD", "Immediate - emergency", "Utility repair and maintenance works", "in_progress", 0.002, -1, 3)
permit("GAS-B-01", "gas", "NORTHERN GAS NETWORKS", "Standard", "Utility asset works", "planned", 0.01, 6, 12)
permit("ELE-A-01", "electricity", "Electricity Network Company Limited", "Minor", "Disconnection or alteration of supply", "planned", 0.003, 2, 3)
permit("ELE-B-01", "electricity", "NORTHERN POWERGRID", "Major", "Utility asset works", "completed", 0.003, -10, -1)   # done: ignored
permit("ELE-C-01", "electricity", "NORTHERN POWERGRID", "Standard", "Utility asset works", "planned", 0.2, 1, 5)     # 14 mi away: ignored

plug.sw = StreetWorksStore(swdb)
print(" store query (2 mi, gas):", [(w.ref, w.who, w.category, round(w.km, 2)) for w in plug.sw.near(HOME[0], HOME[1], 3.2, "gas")])
print(" store query (2 mi, electricity):", [(w.ref, w.who, w.supply_works) for w in plug.sw.near(HOME[0], HOME[1], 3.2, "electricity")])
print(" missing store -> empty:", StreetWorksStore("/nonexistent/x.db").near(HOME[0], HOME[1], 5))

# gas monitor picks up Street Manager gas permits (NGN feed empty)
gas_ngn.fetch = lambda *a, **k: []
plug.gas_rt[95] = {"baseline": False, "seen": set(), "supply": set(), "soon": set()}
fired.clear(); plug._poll_gas()
print(" gas baseline:", gm.states["status"], "| source:", gm.states["nearestSource"], "| precision:", gm.states["nearestPrecision"],
      "| on:", gm.states["onOffState"], "| fired:", [f for f in fired if f.startswith("gas")])
permit("GAS-C-01", "gas", "CADENT GAS LIMITED", "Immediate - urgent", "Utility repair and maintenance works", "in_progress", 0.001, 0, 2)
fired.clear(); plug._poll_gas(fetch=False)
print(" new urgent gas permit:", gm.states["status"], "| count:", gm.states["worksCount"], "| fired:", [f for f in fired if f.startswith("gas")])

# power cut monitor: electricity works states and trigger
pm = Dev(97, "Power SW", {"provider": "northernPowergrid", "homePostcode": "NE1 8QH", "homeLat": str(HOME[0]), "homeLng": str(HOME[1]),
         "radius": "0", "units": "miles", "extraPostcodes": "", "includePlanned": False, "houseDevice": "none",
         "streetWorksRadius": "0.5", "distributorId": "none"})
indigo.devices[97] = pm; plug.deviceStartComm(pm)
plug.triggerStartProcessing(Trig(700, "electricWorksAnnounced", {"deviceId": "any", "immediateOnly": False}))
plug.triggerStartProcessing(Trig(701, "electricWorksAnnounced", {"deviceId": "any", "immediateOnly": True}))
PROVIDERS["northernPowergrid"].fetch = lambda s, timeout=30, **k: []
fired.clear(); plug._poll_all()
print(" electricity baseline:", pm.states["electricWorksNearby"], pm.states["electricWorksCount"], "|", pm.states["electricWorksSummary"],
      "| supply works:", pm.states["electricSupplyWorks"], "| on:", pm.states["onOffState"], "| fired:", [f for f in fired if f.startswith("electric")])
permit("ELE-D-01", "electricity", "NORTHERN POWERGRID", "Immediate - emergency", "Utility repair and maintenance works", "in_progress", -0.002, 0, 1)
fired.clear(); plug._poll_all()
print(" new emergency electricity permit: count", pm.states["electricWorksCount"], "| emergency:", pm.states["electricEmergencyWorks"],
      "| fired:", [f for f in fired if f.startswith("electric")])
print("   summary:", pm.states["electricWorksSummary"])
fired.clear(); plug._poll_all()
print(" again (nothing new):", [f for f in fired if f.startswith("electric")])


# ======================================================================
# SP Energy Networks (real record) + "inside the affected area" matching
# ======================================================================
print("\n######## SPEN + AFFECTED AREAS")
from providers.neo_keyed import neo_incident as _neo
from matching import Watch as _W, match_incidents as _match, point_in_polygon
REAL = {"fault_id": "INCD-2524508-i", "dno": "SPEN", "licence_area": "SP Manweb", "status": "Awaiting", "planned": 0,
        "planned_outage_start_date": None, "date_of_reported_fault": "2026-12-15T05:57:00+00:00",
        "etr": "2026-12-15T13:30:00+00:00", "date_of_restoration": None, "voltage": "LV",
        "location_latitude": 52.3282, "location_longitude": -3.94654, "post_code": "SY23 4",
        "geo_shape": {"type": "Feature", "geometry": {"type": "MultiPolygon", "coordinates": [[[[-3.9413, 52.3263], [-3.9439, 52.3277],
            [-3.945, 52.3286], [-3.94, 52.3316], [-3.9453, 52.333], [-3.9507, 52.3309], [-3.9481, 52.3262], [-3.9476, 52.3224],
            [-3.946, 52.3213], [-3.9413, 52.3263]]]]}}}
spen = _P["spEnergyNetworks"]
print(" real record, ETR 3 days past:", _neo(spen, REAL), "(stale -> skipped)")
live = dict(REAL, etr=(datetime.now(timezone.utc) + timedelta(hours=2)).isoformat())
inc = _neo(spen, live)
print(" same record, ETR in 2h:", inc.reference, inc.voltage, "| polygons:", len(inc.areas), "| sectors:", [p.postcode for p in inc.points])
planned_now = dict(REAL, fault_id="INCD-701170-r", planned=1, etr=None,
                   planned_outage_start_date=(datetime.now(timezone.utc) - timedelta(hours=3)).isoformat())
print(" planned, started 3h ago, still Awaiting:", (lambda i: (i.reference, i.planned, any(p.affected for p in i.points)))(_neo(spen, planned_now)))
inside = (52.3282, -3.9465); outside = (52.3400, -3.9300)
print(" point in polygon: inside", point_in_polygon(inside[1], inside[0], inc.areas[0]), "| outside", point_in_polygon(outside[1], outside[0], inc.areas[0]))
now_ = datetime.now(timezone.utc)
def show(label, w, i=inc):
    ms = _match([i], w, now_)
    print(f" {label:44} -> {[(m.matched_by, m.counts) for m in ms] or 'no match'}")
show("home inside outline, radius 0, other postcode", _W("SY999ZZ", inside[0], inside[1], 0.0))
show("home outside outline, radius 0", _W("SY999ZZ", outside[0], outside[1], 0.0))
noshape_lv = dict(live); noshape_lv.pop("geo_shape")
show("no outline, LV, home in sector SY23 4", _W("SY234AB", outside[0], outside[1], 0.0), _neo(spen, noshape_lv))
show("no outline, HV, home in sector SY23 4", _W("SY234AB", outside[0], outside[1], 0.0), _neo(spen, dict(noshape_lv, voltage="HV")))
show("no outline, HV, home in another sector", _W("SY245AB", outside[0], outside[1], 0.0), _neo(spen, dict(noshape_lv, voltage="HV")))


# ======================================================================
# Electricity North West (real records from its Open datasets)
# ======================================================================
print("\n######## ELECTRICITY NORTH WEST")
enw = _P["electricityNorthWest"]
soon = (datetime.now(timezone.utc) + timedelta(hours=3)).isoformat()
LIVE = [
    {"geo_point_2d": {"lon": -2.0991873678, "lat": 53.5837341328}, "geo_shape": {"type": "Feature", "geometry": {"coordinates": [-2.0991873678, 53.5837341328], "type": "Point"}, "properties": {}},
     "incident_num": "INC 149016955", "incident_type": "Underground Main", "outage_time": "2026-12-17T14:01:47+00:00", "customers_affected": 52, "customers_off_supply": 47,
     "incident_status": "Dispatched", "estimated_restoration_time": "2026-12-18T18:00:00+00:00", "local_authority_name": "Oldham District", "county_name": "Greater Manchester"},
    {"geo_point_2d": {"lon": -3.0512010858, "lat": 54.3762116969}, "geo_shape": {"type": "Feature", "geometry": {"coordinates": [-3.0512010858, 54.3762116969], "type": "Point"}, "properties": {}},
     "incident_num": "INC 149016988", "incident_type": "Underground Main", "outage_time": "2026-12-18T16:10:46+00:00", "customers_affected": 7, "customers_off_supply": 6,
     "incident_status": "Dispatched", "estimated_restoration_time": soon, "local_authority_name": "Westmorland and Furness", "county_name": "Cumbria"},
]
BIG = dict(LIVE[1], incident_num="INC 9", customers_off_supply=612, customers_affected=640)
PSI = [{"cifms_no": "09658N2026", "outage_date": date.today().isoformat(), "outage_end_date": date.today().isoformat(),
        "geo_point_2d": {"lon": -3.33137354928949, "lat": 54.65878485734959},
        "geo_shape": {"type": "Feature", "geometry": {"type": "Polygon", "coordinates": [[[-3.3156, 54.6578], [-3.3389, 54.6623], [-3.3399, 54.6622],
                      [-3.3415, 54.6609], [-3.3382, 54.6563], [-3.3273, 54.6568], [-3.3156, 54.6576], [-3.3156, 54.6578]]]}}},
       {"cifms_no": "FUTURE1", "outage_date": (date.today() + timedelta(days=9)).isoformat(), "outage_end_date": (date.today() + timedelta(days=9)).isoformat(),
        "geo_point_2d": {"lon": -3.33137354928949, "lat": 54.65878485734959},
        "geo_shape": {"type": "Feature", "geometry": {"type": "Polygon", "coordinates": [[[-3.3156, 54.6578], [-3.3389, 54.6623], [-3.3415, 54.6609], [-3.3382, 54.6563], [-3.3156, 54.6578]]]}}}]
incs = enw.parse(LIVE + [BIG], PSI)
for i in incs:
    print(f"  {i.reference:14} {i.nature[:34]:34} planned={i.planned!s:5} voltage={i.voltage or '-':3} customers={i.customers:3}"
          f" off={any(p.affected for p in i.points)!s:5} outlines={len(i.areas)} etr={i.etr:%d %b %H:%M}")
inside_psi = (54.6590, -3.3300)
for label, w in (("home inside today's planned area", _W("CA999ZZ", inside_psi[0], inside_psi[1], 0.0)),
                 ("home 0.3 mi from small Cumbria fault, radius 1 mi", _W("LA999ZZ", 54.3800, -3.0480, 1.609)),
                 ("home 0.3 mi from 612-customer fault, radius 1 mi", _W("LA999ZZ", 54.3800, -3.0480, 1.609))):
    pool = [i for i in incs if i.reference != ("INC 149016988" if "612" in label else "INC 9")]
    print(f"  {label:48} -> {[(m.incident.reference, m.state, m.matched_by, m.counts) for m in _match(pool, w, datetime.now(timezone.utc))]}")


# ======================================================================
# Met Office weather warnings
# ======================================================================
print("\n######## WEATHER WARNINGS")
import weather as _wx
xml = open(os.path.join(HERE, "metoffice_warnings_examples.xml")).read()
ws = _wx.parse(xml)
now_ = datetime.now(timezone.utc)
ne = next(w for w in ws if "North East" in w.region)
other = [w for w in ws if w is not ne]
def shift(w, start_h, end_h, wid=None):
    import copy as _c
    x = _c.copy(w); x.start = now_ + timedelta(hours=start_h); x.end = now_ + timedelta(hours=end_h)
    if wid: x.id = wid
    return x
wm = Dev(98, "Weather Monitor", {"provider": "northernPowergrid", "homePostcode": "NE1 8QH", "homeLat": str(HOME[0]), "homeLng": str(HOME[1]),
         "homeDistrict": "Newcastle upon Tyne", "radius": "0", "units": "miles", "extraPostcodes": "", "includePlanned": False,
         "houseDevice": "none", "streetWorksRadius": "0", "distributorId": "none", "weatherWarnings": True})
indigo.devices[98] = wm; plug.deviceStartComm(wm)
for i, (t_, props) in enumerate([("weatherWarningIssued", {"minLevel": "1", "hazard": "any"}),
                                 ("weatherWarningIssued", {"minLevel": "2", "hazard": "snow"}),
                                 ("weatherWarningStarted", {"minLevel": "2", "hazard": "wind"})], start=800):
    plug.triggerStartProcessing(Trig(i, t_, {"deviceId": "98", **props}))
def wx(warnings, label):
    plug.weather["warnings"] = warnings
    fired.clear(); plug._poll_all()
    print(f" {label:44} -> {wm.states['weatherWarningSummary']} | active {wm.states['weatherWarningActive']} | fired {[f for f in fired if f.startswith('weather')]}")
wx(other, "1. baseline: warnings elsewhere only")
wx(other + [shift(ne, 30, 45)], "2. amber wind issued for tomorrow")
wx(other + [shift(ne, 30, 45)], "3. same again")
wx(other + [shift(ne, -1, 14)], "4. it comes into force")
wx(other, "5. it ends")
print(" disabled monitor:", (lambda d: (d.pluginProps.update({"weatherWarnings": False}), plug._poll_all(), d.states["weatherWarningSummary"])[2])(wm))


# ======================================================================
# Spoken summary + restoration countdown
# ======================================================================
print("\n######## SPOKEN SUMMARY")
ups.states["onBattery"] = False
sm = Dev(99, "Summary Monitor", {"provider": "northernPowergrid", "homePostcode": "NE1 8QH", "homeLat": str(HOME[0]), "homeLng": str(HOME[1]),
         "homeDistrict": "Newcastle upon Tyne", "radius": "1", "units": "miles", "extraPostcodes": "", "includePlanned": False,
         "houseDevice": "50", "houseState": "onBattery", "houseOffValue": "true", "houseMode": "equals", "houseOffTurnsOn": True,
         "idnoContact": "", "streetWorksRadius": "0", "distributorId": "27", "weatherWarnings": True})
indigo.devices[99] = sm; plug.deviceStartComm(sm)
plug.weather["warnings"] = []
base_inc = copy.deepcopy([r for r in rows if r["reference"] == "INCD-848257-A"])
def at_home(rowset, pc="NE1 8QH", etr_mins=95, ref="INCD-HOME-1", planned=False, start_off=0):
    out = copy.deepcopy(rowset)
    for r in out:
        r["reference"] = ref; r["postcode"] = [pc]; r["lat"], r["lng"] = HOME[0], HOME[1]
        r["estimatedtimetillresolution"] = (datetime.now(timezone.utc) + timedelta(minutes=etr_mins)).isoformat()
        if planned:
            r["natureofoutage"] = "Planned Work on System"; r["isaffected"] = 0 if start_off > 0 else 1
            r["loggedtime"] = (datetime.now(timezone.utc) + timedelta(days=start_off)).isoformat()
    return out
def say(label, data, house=None):
    if house is not None:
        ups_set(house)
    feed(data); plug._poll_all()
    print(f" {label:34} -> {sm.states['announcement']}")
    if sm.states.get("restorationCountdown"):
        print(f" {'':34}    countdown: {sm.states['restorationCountdown']}")
say("nothing happening", [], house=False)
say("house off, not reported", [], house=True)
say("house off, reported, ETR 95 min", at_home(base_inc), house=True)
say("house back, operator still lists it", at_home(base_inc), house=False)
plug.runtime[99]["house"] = None; sm.pluginProps["houseDevice"] = "none"; plug._register_house(sm)
say("no UPS set, cut at postcode", at_home(base_inc))
say("planned work in 3 days", at_home(base_inc, planned=True, start_off=3, ref="PPCR-SAY-1"))
far = at_home(base_inc, pc="NE1 9ZZ"); [r.update(lat=HOME[0] + 0.006) for r in far]
say("LV fault 0.4 mi away", far)
plug.weather["warnings"] = [shift(ne, -1, 10)]
say("quiet + amber wind in force", [])
plug.weather["warnings"] = []
# countdown ticks without a feed check
feed(at_home(base_inc, etr_mins=61)); plug._poll_all()
print(" countdown at poll:", sm.states["restorationCountdown"], "|", sm.states["minutesToRestoration"], "min")
plug.runtime[99]["countdown_etr"] -= timedelta(minutes=30); plug._tick_countdowns()
print(" countdown after tick (30 min later):", sm.states["restorationCountdown"], "|", sm.states["minutesToRestoration"], "min")
print(" gas monitor says:", gm.states.get("announcement"))


# ======================================================================
# UPS runtime vs restoration estimate
# ======================================================================
print("\n######## UPS RUNTIME")
ups.states.update({"onBattery": False, "batteryCharge": 100, "batteryRuntime": 0})
um = Dev(101, "UPS Monitor", {"provider": "northernPowergrid", "homePostcode": "NE1 8QH", "homeLat": str(HOME[0]), "homeLng": str(HOME[1]),
         "homeDistrict": "Newcastle upon Tyne", "radius": "1", "units": "miles", "extraPostcodes": "", "includePlanned": False,
         "houseDevice": "50", "houseState": "onBattery", "houseOffValue": "true", "houseMode": "equals", "houseOffTurnsOn": True,
         "upsDevice": "50", "upsChargeState": "batteryCharge", "upsRuntimeState": "none", "upsMarginMinutes": "15", "upsLowMinutes": "20",
         "streetWorksRadius": "0", "distributorId": "27", "weatherWarnings": False})
indigo.devices[101] = um; plug.deviceStartComm(um)
for i, t_ in enumerate(["upsWontLast", "upsRuntimeLow"], start=900):
    plug.triggerStartProcessing(Trig(i, t_, {"deviceId": "101"}))
feed(at_home(base_inc, etr_mins=120)); plug._poll_all()
print(" on mains:", um.states["upsStatus"])
ups_set(True); feed(at_home(base_inc, etr_mins=120)); fired.clear(); plug._poll_all()
print(" just lost power:", um.states["upsStatus"], "| fired", [f for f in fired if f.startswith("ups")])
rt = plug.runtime[101]
rt["ups_samples"] = [(time.time() - 600, 100.0)]          # 10 minutes ago at 100%
ups.states["batteryCharge"] = 90; fired.clear(); plug._tick_countdowns()
print(" 10 min later, 90%:", um.states["upsStatus"], "| lasts", um.states["upsLastsUntilRestoration"],
      "| shortfall", um.states["upsShortfallMinutes"], "| fired", [f for f in fired if f.startswith("ups")])
fired.clear(); ups.states["batteryCharge"] = 89; plug._tick_countdowns()
print(" a minute on (no repeat):", [f for f in fired if f.startswith("ups")])
print(" summary:", (plug._poll_all(), um.states["announcement"])[1])
rt["ups_samples"] = [(time.time() - 4800, 100.0)]          # 80 minutes in, 18% left
ups.states["batteryCharge"] = 18; fired.clear(); plug._tick_countdowns()
print(" 80 min in, 18%:", um.states["upsStatus"], "| fired", [f for f in fired if f.startswith("ups")])
ups_set(False); plug._poll_all()
print(" power back:", um.states["upsStatus"], "| samples reset:", plug.runtime[101]["ups_samples"] == [])
# a UPS that reports its own runtime
um.pluginProps.update({"upsRuntimeState": "batteryRuntime", "upsRuntimeUnits": "seconds"})
ups.states.update({"batteryCharge": 95, "batteryRuntime": 9000})
ups_set(True); fired.clear(); plug._poll_all()
print(" reported runtime 150 min, ETR 120 min:", um.states["upsStatus"], "| lasts", um.states["upsLastsUntilRestoration"], "| fired", [f for f in fired if f.startswith("ups")])
ups_set(False)


# ======================================================================
# Device check after power returns
# ======================================================================
print("\n######## DEVICE CHECK")
plug.pluginId = "com.durosity.indigoplugin.ukgaspowergrid"     # as in Indigo
nudged = []
indigo.device = types.SimpleNamespace(statusRequest=lambda did: nudged.append(did))
now_l = datetime.now()
def house_dev(did, name, err="", last_mins_ago=5, plugin="com.other"):
    d = Dev(did, name, {}, "thing"); d.pluginId = plugin; d.enabled = True; d.errorState = err
    d.lastSuccessfulComm = now_l - timedelta(minutes=last_mins_ago) if last_mins_ago is not None else None
    indigo.devices[did] = d; return d
for d in list(indigo.devices.values()):          # earlier test devices: our own plugin's, so excluded
    d.pluginId = getattr(d, "pluginId", plug.pluginId) or plug.pluginId
ups.pluginId = "other.plugin"; ups.enabled = True; ups.errorState = ""
lamp   = house_dev(1001, "Lounge Lamp (Z-Wave)")
plugw  = house_dev(1002, "Office Wi-Fi Plug")
hub    = house_dev(1003, "Hue Bridge")
slow   = house_dev(1004, "Garage Sensor")
idle   = house_dev(1005, "Spare Socket", last_mins_ago=600)        # not heard from in 10 h: not "active"
broken = house_dev(1006, "Old Broken Thing", err="no ack")           # already unhappy before the cut
xmas   = house_dev(1007, "Christmas Lights Plug")
dc = Dev(102, "Check Monitor", {"provider": "northernPowergrid", "homePostcode": "NE1 8QH", "homeLat": str(HOME[0]), "homeLng": str(HOME[1]),
         "radius": "0", "units": "miles", "extraPostcodes": "", "includePlanned": False, "houseDevice": "50", "houseState": "onBattery",
         "houseOffValue": "true", "houseMode": "equals", "deviceCheck": True, "deviceCheckMinutes": "10", "deviceCheckRetry": True,
         "deviceCheckIgnore": "christmas, xmas", "streetWorksRadius": "0", "distributorId": "none", "weatherWarnings": False})
dc.pluginId = plug.pluginId
indigo.devices[102] = dc; plug.deviceStartComm(dc)
plug.triggerStartProcessing(Trig(950, "devicesNotRecovered", {"deviceId": "102"}))
feed([]); plug._poll_all()
ups_set(True)
snap = plug.runtime[102]["dc_snapshot"]
print(" snapshot:", sorted(v["name"] + ("*" if v["active"] else "") for v in snap.values()), "(* = talking regularly)")
# during the cut nothing talks; power returns
ups_set(False)
rt = plug.runtime[102]
print(" scheduled:", dc.states["deviceCheckStatus"])
# 10 minutes later: lamp, hub and ignored xmas plug are back; Wi-Fi plug silent; garage sensor silent; lamp fine
later = datetime.now() + timedelta(minutes=10)
for d in (lamp, hub, xmas):
    d.lastSuccessfulComm = later
plugw.lastSuccessfulComm = now_l - timedelta(minutes=30)
slow.lastSuccessfulComm = now_l - timedelta(minutes=30)
hub.errorState = ""
lamp.errorState = ""
zw = house_dev(1008, "Landing Light (Z-Wave)")   # added after the snapshot: not checked
rt["dc_due"] = time.time() - 1; fired.clear(); log.clear(); plug._tick_countdowns()
print(" first check -> nudged:", sorted(indigo.devices[i].name for i in nudged), "| stage:", rt.get("dc_stage"))
slow.lastSuccessfulComm = datetime.now() + timedelta(minutes=15)      # the nudge worked for the garage sensor
rt["dc_due"] = time.time() - 1; fired.clear(); log.clear(); plug._tick_countdowns()
print(" second check ->", dc.states["deviceCheckStatus"], "| count", dc.states["devicesNotRecovered"], "| fired", [f for f in fired if f.startswith("devices")])
print("   log:", [m for l, m in log if l in ("warning", "info")])


# ======================================================================
# Planned works -> Calendars & Reminders
# ======================================================================
print("\n######## CALENDAR")
cal_calls = []
class FakeCal:
    enabled = True
    def isEnabled(self): return self.enabled
    def executeAction(self, action, props=None):
        cal_calls.append((action, dict(props)))
        return {"success": True, "reminderId": "R1"} if action == "createReminder" else None
fakecal = FakeCal()
indigo.server = types.SimpleNamespace(getPlugin=lambda pid: fakecal if pid == "com.durosity.indigo.calendar" else None)
cm = Dev(103, "Calendar Monitor", {"provider": "northernPowergrid", "homePostcode": "NE1 8QH", "homeLat": str(HOME[0]), "homeLng": str(HOME[1]),
         "radius": "0", "units": "miles", "extraPostcodes": "", "includePlanned": False, "houseDevice": "none",
         "streetWorksRadius": "0", "distributorId": "none", "weatherWarnings": False,
         "calendarName": "Home", "reminderList": "Household", "reminderHoursBefore": "12"})
indigo.devices[103] = cm; plug.deviceStartComm(cm)
job = at_home(base_inc, planned=True, start_off=2, ref="PPCR-CAL-1", etr_mins=2 * 24 * 60 + 240)
feed(job); cal_calls.clear(); plug._poll_all()
for a, pr in cal_calls:
    print(f"  {a}: " + ", ".join(f"{k}={v!r}" for k, v in pr.items() if k != "notes"))
cal_calls.clear(); plug._poll_all()
print("  second poll (no duplicates):", cal_calls)
plug.deviceStartComm(cm); plug._poll_all()
print("  after a device restart (still none):", cal_calls)
fakecal.enabled = False; plug._calendar_warned = False
feed(at_home(base_inc, planned=True, start_off=4, ref="PPCR-CAL-2")); log.clear(); plug._poll_all()
print("  calendar plugin disabled:", [m for l, m in log if l == "warning"], "| remembered as done:", "PPCR-CAL-2" in plug.calendar_done.get("103", []))
fakecal.enabled = True
# gas: planned works within radius go in as all-day events
gm.pluginProps.update({"calendarName": "Home", "reminderList": ""})
plug.sw = StreetWorksStore(swdb)
cal_calls.clear(); plug._poll_gas(fetch=False)
print("  gas planned works:", [(a, pr["eventName"], pr["allDay"], pr["startDate"], pr["endDate"]) for a, pr in cal_calls])

# ======================================================================
# Reliability report
# ======================================================================
print("\n######## RELIABILITY")
nowu = datetime.now(timezone.utc)
plug.history[str(um.id)] = [
    {"start": (nowu - timedelta(days=400)).isoformat(), "end": (nowu - timedelta(days=400) + timedelta(hours=9)).isoformat(), "source": "house", "refs": ["OLD"]},
    {"start": (nowu - timedelta(days=200)).isoformat(), "end": (nowu - timedelta(days=200) + timedelta(minutes=95)).isoformat(), "source": "house", "refs": ["INCD-1"]},
    {"start": (nowu - timedelta(days=20)).isoformat(), "end": (nowu - timedelta(days=20) + timedelta(minutes=25)).isoformat(), "source": "house", "refs": []},
    {"start": (nowu - timedelta(hours=2)).isoformat(), "end": (nowu - timedelta(hours=1, minutes=20)).isoformat(), "source": "house", "refs": ["INCD-2"]},
]
sv = {s["key"]: s.get("uiValue", s["value"]) for s in plug._history_states(um)}
print(" ", {k: sv[k] for k in ("lastPowerCut", "lastPowerCutDuration", "powerCutsLast12Months", "powerCutsThisYear",
                               "minutesOffThisYear", "minutesOffLast12Months", "longestPowerCutMinutes", "averagePowerCutMinutes", "supplyAvailability")})
log.clear(); plug.menuReliabilityReport()
print("\n".join("  " + m for l, m in log if l == "info" and ("UPS Monitor" in m or m.startswith("   ") or m.startswith("     ")))[:1400])

# ======================================================================
# Settings sections
# ======================================================================
print("\n######## SETTINGS SECTIONS")
existing = {"provider": "northernPowergrid", "homePostcode": "NE1 8QH", "houseDevice": "50", "houseMode": "below",
            "upsDevice": "none", "calendarName": "Home", "weatherWarnings": True, "streetWorksRadius": "0.5"}
vals, _ = plug.getDeviceConfigUiValues(existing, "powerCutMonitor", 1)
print(" existing setup opens:", {k: vals[k] for k in ("sectionHouse", "sectionUps", "sectionCalendar", "sectionExtras", "houseModeView")})
fresh, _ = plug.getDeviceConfigUiValues({}, "powerCutMonitor", 0)
print(" new device opens:", {k: fresh[k] for k in ("sectionHouse", "sectionUps", "sectionCalendar", "sectionExtras", "houseModeView")})
print(" tick house section:", plug.sectionChanged({"sectionHouse": True, "houseMode": "equals"})["houseModeView"],
      "| untick:", plug.sectionChanged({"sectionHouse": False, "houseMode": "equals"})["houseModeView"])
off = plug._apply_sections(dict(existing, sectionHouse=False, sectionUps=False, sectionCalendar=False), "powerCutMonitor")
print(" sections switched off clear:", {k: off[k] for k in ("houseDevice", "upsDevice", "calendarName", "reminderList")})
kept = plug._apply_sections(dict(existing, sectionHouse=True, sectionUps=False, sectionCalendar=True), "powerCutMonitor")
print(" sections left on keep:", {k: kept[k] for k in ("houseDevice", "calendarName")})
g, _ = plug.getDeviceConfigUiValues({"reminderList": "Household"}, "gasWorksMonitor", 2)
print(" gas monitor with a reminder list opens calendar section:", g["sectionCalendar"])
print("\n######## UPS DEVICE CHOSEN")
v = plug.upsDeviceChanged({"upsDevice": "50", "upsChargeState": "", "upsRuntimeState": ""})
print(" UPS with batteryCharge + batteryRuntime ->", v["upsChargeState"], "/", v["upsRuntimeState"])
nut = Dev(1100, "Other UPS", {}, "ups"); nut.states = {"charge_pct": 80, "load": 12}; indigo.devices[1100] = nut
v = plug.upsDeviceChanged({"upsDevice": "1100"})
print(" UPS without runtime ->", v["upsChargeState"], "/", v["upsRuntimeState"])
print(" charge list now offers:", [k for k, _ in plug.upsStateList(valuesDict={"upsDevice": "1100"})])
