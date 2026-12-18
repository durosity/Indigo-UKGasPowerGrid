#! /usr/bin/env python
# -*- coding: utf-8 -*-
"""
UK Gas & Power Grid - Indigo plugin

Two device types:
  Grid Intensity Monitor  carbon intensity, generation mix, forecast and
                          Elexon price / demand / interconnector data
                          (carried over from the Grid Intensity plugin with
                          identical state IDs; data layer in grid_data.py)
  Power Cut Monitor       live power cuts and planned work near your home
                          from the network operators' open data. v1 covers
                          Northern Powergrid; each region is a provider in
                          providers/, matching lives in matching.py.

Devices share downloads: one power cut feed download per check for all
monitors, and grid data is cached for a few minutes across devices.

MIT License - Durosity
"""

import json
import re
import time
from datetime import timedelta
from datetime import datetime, timezone

import indigo  # noqa
import requests

from grid_data import GridData, GridDataError, best_window, outward_code
import gas_ngn
import weather
from streetworks import DEFAULT_PATH as SW_DEFAULT_PATH, StreetWorksStore
from geocode import Geocoder
from networks import describe as describe_network, menu_items as network_menu_items
from npg_network import NetworkDataError, NpgNetwork
from matching import (OFF, PLANNED_OFF, PLANNED_UPCOMING, RESTORED,
                      Watch, haversine_km, match_incidents)
from providers import PROVIDERS, ProviderError, normalise_postcode, pretty_postcode

POSTCODES_IO = "https://api.postcodes.io/postcodes/"
POSTCODE_RE = re.compile(r"^[A-Z]{1,2}[0-9][A-Z0-9]?[0-9][A-Z]{2}$")
MIN_POLL_MIN, MAX_POLL_MIN = 2, 60
FAILS_BEFORE_ERROR = 3          # consecutive failed downloads tolerated quietly
KM_PER_MILE = 1.609344
NPG_REGIONS = ("North East", "Yorkshire and The Humber")
AUTO = "auto"                   # provider chosen from the supply number

# States that change on every poll; kept out of the SQL Logger history
SQL_IGNORE = {
    "powerCutMonitor": "lastUpdate,minutesToRestoration,minutesToRestoration.ui,restorationCountdown,lastPowerCutMinutes,lastPowerCutDuration",
    "gridIntensity": "lastUpdate,forecastData,bestWindowStartsIn,bestWindowStartsIn.ui",
    "gasWorksMonitor": "lastUpdate",
}
GAS_POLL_MIN_DEFAULT = 30
SW_REFRESH_SECS = 300
WEATHER_SECS = 15 * 60          # Met Office warnings feed
TICK_SECS = 60                  # restoration countdown refresh
UPS_MIN_SAMPLE_SECS = 5 * 60    # watch the charge this long before estimating runtime
UPS_MIN_DROP = 1.0              # ...and for at least this many % of drop
RECHECK_SECS = 5 * 60           # device check: second look after nudging stragglers
ACTIVE_WINDOW = timedelta(hours=1)
CALENDAR_PLUGIN = "com.durosity.indigo.calendar"      # Calendars & Reminders   # a device "talks regularly" if heard from in this window before the cut           # re-read the local Street Manager store this often       # NGN posts a few times a month; no need to check often
GEO_CACHE_MAX = 600
AREA_LOOKUP_KM = 25            # look up substation areas for incidents this close
AREA_LOOKUPS_PER_POLL = 30
AREA_RETRY_SECS = 15 * 60
HISTORY_DAYS = 400             # power cut history kept per monitor
HOUSE_POLL_SECS = 120           # check the feed this often while the house is off
HOUSE_HYSTERESIS = 5.0          # numeric mode: must rise this far above the threshold to count as back on
LOW_INTENSITY = 100             # gCO2/kWh for forecastNextLowIntensity (as in Grid Intensity)
GRID_FUELS = {"biomass": "currentBiomass", "coal": "currentCoal", "imports": "currentImports",
              "gas": "currentGas", "nuclear": "currentNuclear", "other": "currentOther",
              "hydro": "currentHydro", "solar": "currentSolar", "wind": "currentWind"}
GRID_COUNTRIES = {"Belgium": "currentBelgium", "Denmark": "currentDenmark", "France": "currentFrance",
                  "Ireland": "currentIreland", "Netherlands": "currentNetherlands", "Norway": "currentNorway"}


def fmt_time(dt):
    """Local time: '14:30' today, otherwise 'Mon 15 Dec 14:30'."""
    if not dt:
        return ""
    local = dt.astimezone()
    if local.date() == datetime.now().date():
        return local.strftime("%H:%M")
    return local.strftime("%a %d %b %H:%M")


class Plugin(indigo.PluginBase):

    def __init__(self, pluginId, pluginDisplayName, pluginVersion, pluginPrefs, **kwargs):
        super().__init__(pluginId, pluginDisplayName, pluginVersion, pluginPrefs, **kwargs)
        self.debug = pluginPrefs.get("showDebugInfo", False)
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": f"Indigo-UKGasPowerGrid/{pluginVersion} (+https://github.com/durosity/Indigo-UKGasPowerGrid)",
            "Accept": "application/json",
        })
        self.runtime = {}       # power cut dev.id -> per-device memory used for events
        self.grid_rt = {}       # grid intensity dev.id -> schedule, previous values, error flags
        self.grid = GridData(self.session)
        self.house_watch = {}   # watched device id -> set of monitor ids
        self.npg = NpgNetwork(self.session)
        self.inc_areas = {}     # incident ref -> substation area (or None)
        self.area_logged = ""   # last substation-lookup error logged (logged once)
        self.gas_rt = {}        # gas monitor dev.id -> event memory
        self.gas_feed = {"works": [], "ok": False, "fetched": None, "fails": 0, "error": "", "logged": False}
        self.gas_coords = {}    # NGN post id -> {"lat","lng","precision"} or None
        self.next_gas_poll = 0
        self.next_sw_refresh = 0
        self.weather = {"warnings": [], "ok": False, "next": 0, "fails": 0, "logged": False}
        self.districts = {}     # power monitor dev.id -> council area (postcodes.io admin_district)
        self.next_tick = 0
        try:
            self.calendar_done = json.loads(pluginPrefs.get("calendarDone", "{}") or "{}")
        except ValueError:
            self.calendar_done = {}
        self.sw = StreetWorksStore(pluginPrefs.get("streetworksDb", SW_DEFAULT_PATH))
        try:
            geo_cache = json.loads(pluginPrefs.get("geoCache", "{}") or "{}")
        except ValueError:
            geo_cache = {}
        self.geocoder = Geocoder(self.session, f"Indigo-UKGasPowerGrid/{pluginVersion} "
                                 "(+https://github.com/durosity/Indigo-UKGasPowerGrid)", cache=geo_cache)
        try:
            self.history = json.loads(pluginPrefs.get("history", "{}") or "{}")
        except ValueError:
            self.history = {}
        self.feeds = {}         # provider id -> latest download result
        self.triggers = {}      # trigger.id -> trigger
        self.next_poll = 0

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------
    def startup(self):
        self.logger.debug("UK Gas & Power Grid starting")
        indigo.devices.subscribeToChanges()   # for house mains detection

    def shutdown(self):
        self.session.close()

    def deviceStartComm(self, dev):
        dev.stateListOrDisplayStateIdChanged()
        self._set_sql_ignore(dev)
        if dev.deviceTypeId == "gasWorksMonitor":
            self.gas_rt[dev.id] = {"baseline": False, "seen": set(), "supply": set(), "soon": set()}
            self.next_gas_poll = 0
            self.logger.debug(f"{dev.name}: started")
            return
        if dev.deviceTypeId == "gridIntensity":
            # regional_ok: once regional data has worked for this postcode, a later regional
            # failure keeps the last values instead of flipping to national (which would
            # jump the figures and could fire threshold triggers falsely)
            self.grid_rt[dev.id] = {"next": 0, "prev": {}, "failing": set(), "warned": "",
                                    "regional_ok": "", "notices": None}
            self.logger.debug(f"{dev.name}: started")
            return
        self.runtime[dev.id] = {
            "baseline": False,      # first result after start is recorded silently
            "off": {},              # ref -> planned? for incidents that were off
            "upcoming": set(),
            "etr": {},              # ref -> etr datetime
            "house": None,          # True = house mains off, False = on, None = unknown / not set
            "soon": set(),          # (trigger id, ref) already fired for "starting soon"
            "area": None,           # home substation area, if looked up
            "area_checked": 0,
        }
        self._register_house(dev)
        self._house_check(dev, render=False)
        provider = self._provider_for(dev)
        dev.updateStateOnServer("provider", provider.name if provider else "")
        self.next_poll = 0          # check straight away
        self.logger.debug(f"{dev.name}: started")

    def deviceStopComm(self, dev):
        self.runtime.pop(dev.id, None)
        for ids in self.house_watch.values():
            ids.discard(dev.id)
        self.grid_rt.pop(dev.id, None)
        self.gas_rt.pop(dev.id, None)

    def triggerStartProcessing(self, trigger):
        self.triggers[trigger.id] = trigger

    def triggerStopProcessing(self, trigger):
        self.triggers.pop(trigger.id, None)

    def runConcurrentThread(self):
        try:
            while True:
                if time.time() >= self.next_poll:
                    self._poll_all()
                    self.next_poll = time.time() + self._poll_seconds()
                if time.time() >= self.next_tick:
                    self.next_tick = time.time() + TICK_SECS
                    self._tick_countdowns()
                if self.gas_rt and (time.time() >= self.next_gas_poll or time.time() >= self.next_sw_refresh):
                    fetch = time.time() >= self.next_gas_poll
                    try:
                        self._poll_gas(fetch=fetch)
                    except Exception:
                        self.logger.exception("Gas works check failed")
                    if fetch:
                        self.next_gas_poll = time.time() + self._gas_poll_seconds()
                    self.next_sw_refresh = time.time() + SW_REFRESH_SECS
                for dev_id, rt in list(self.grid_rt.items()):
                    if time.time() < rt["next"]:
                        continue
                    try:
                        dev = indigo.devices[dev_id]
                    except KeyError:
                        continue
                    if not (dev.enabled and dev.configured):
                        continue
                    try:
                        self._update_grid(dev, rt)
                    except Exception:
                        self.logger.exception(f"{dev.name}: error updating")
                    rt["next"] = time.time() + self._grid_seconds(dev)
                self.sleep(1)
        except self.StopThread:
            pass

    def _set_sql_ignore(self, dev):
        wanted = SQL_IGNORE.get(dev.deviceTypeId)
        props = dev.sharedProps
        if wanted and props.get("sqlLoggerIgnoreStates") != wanted:
            props["sqlLoggerIgnoreStates"] = wanted
            dev.replaceSharedPropsOnServer(props)

    @staticmethod
    def _grid_seconds(dev):
        try:
            return max(300, int(dev.pluginProps.get("updateFrequency", 900)))
        except (TypeError, ValueError):
            return 900

    def _poll_seconds(self):
        try:
            mins = int(self.pluginPrefs.get("pollMinutes", 5))
        except (TypeError, ValueError):
            mins = 5
        secs = max(MIN_POLL_MIN, min(MAX_POLL_MIN, mins)) * 60
        if any(rt.get("house") for rt in self.runtime.values()):
            secs = min(secs, HOUSE_POLL_SECS)   # watch closely while the house is off
        return secs

    # ------------------------------------------------------------------
    # Plugin config
    # ------------------------------------------------------------------
    def validatePrefsConfigUi(self, valuesDict):
        errors = indigo.Dict()
        try:
            mins = int(valuesDict.get("pollMinutes", 5))
            if not MIN_POLL_MIN <= mins <= MAX_POLL_MIN:
                raise ValueError
        except (TypeError, ValueError):
            errors["pollMinutes"] = f"Enter a whole number from {MIN_POLL_MIN} to {MAX_POLL_MIN}."
        if errors:
            return False, valuesDict, errors
        return True, valuesDict

    def closedPrefsConfigUi(self, valuesDict, userCancelled):
        if not userCancelled:
            self.sw = StreetWorksStore(valuesDict.get("streetworksDb", SW_DEFAULT_PATH))
            self.next_sw_refresh = 0
            self.debug = valuesDict.get("showDebugInfo", False)
            self.logger.info(f"Debug logging {'enabled' if self.debug else 'disabled'}")
            self.next_poll = time.time() + self._poll_seconds()

    # ------------------------------------------------------------------
    # Device config
    # ------------------------------------------------------------------
    def _provider_id(self, props):
        """The monitor's operator: its own choice, or from the supply number when 'auto'."""
        pid = props.get("provider", AUTO) or AUTO
        if pid == AUTO:
            net = describe_network(props.get("distributorId", ""))
            pid = net["provider"] if net and net["provider"] else ""
        return pid

    def _provider_for(self, dev):
        return PROVIDERS.get(self._provider_id(dev.pluginProps))

    def providerList(self, filter="", valuesDict=None, typeId="", targetId=0):
        items = [(AUTO, "Automatic (from your supply number)")]
        items += [(p.id, f"{p.name} ({p.region})") for p in PROVIDERS.values()]
        return items

    def getDeviceList(self, filter="", valuesDict=None, typeId="", targetId=0):
        """Grid Intensity devices, for Grid Intensity events and actions."""
        return [(str(d.id), d.name) for d in indigo.devices.iter("self.gridIntensity")]

    def monitorListWithAny(self, filter="", valuesDict=None, typeId="", targetId=0):
        items = [("any", "Any monitor")]
        items += [(str(d.id), d.name) for d in indigo.devices.iter("self.powerCutMonitor")]
        return items

    def gasMonitorListWithAny(self, filter="", valuesDict=None, typeId="", targetId=0):
        return [("any", "Any gas monitor")] + [(str(d.id), d.name) for d in indigo.devices.iter("self.gasWorksMonitor")]

    def getDeviceConfigUiValues(self, pluginProps, typeId, devId):
        """Open the settings sections that are already in use, so nothing configured is hidden."""
        values = indigo.Dict(pluginProps)
        errors = indigo.Dict()
        used = lambda k: values.get(k, "none") not in ("", "none", None)
        if typeId == "powerCutMonitor":
            values["sectionHouse"] = bool(values.get("sectionHouse")) or used("houseDevice")
            values["sectionUps"] = bool(values.get("sectionUps")) or used("upsDevice")
            values["sectionExtras"] = bool(values.get("sectionExtras")) or (
                values.get("weatherWarnings") is False or str(values.get("streetWorksRadius", "0.5")) not in ("0.5", ""))
        if typeId in ("powerCutMonitor", "gasWorksMonitor"):
            values["sectionCalendar"] = bool(values.get("sectionCalendar")) or bool(
                str(values.get("calendarName", "")).strip() or str(values.get("reminderList", "")).strip())
        values["houseModeView"] = values.get("houseMode", "equals") if values.get("sectionHouse") else "off"
        return values, errors

    def sectionChanged(self, valuesDict, typeId="", devId=0):
        valuesDict["houseModeView"] = valuesDict.get("houseMode", "equals") if valuesDict.get("sectionHouse") else "off"
        return valuesDict

    def _apply_sections(self, valuesDict, typeId):
        """A section that's switched off switches its feature off."""
        if typeId == "powerCutMonitor":
            if not valuesDict.get("sectionHouse"):
                valuesDict["houseDevice"] = "none"
            if not valuesDict.get("sectionUps"):
                valuesDict["upsDevice"] = "none"
        if typeId in ("powerCutMonitor", "gasWorksMonitor") and not valuesDict.get("sectionCalendar"):
            valuesDict["calendarName"] = ""
            valuesDict["reminderList"] = ""
        return valuesDict

    def houseDeviceList(self, filter="", valuesDict=None, typeId="", targetId=0):
        items = [(d.name, str(d.id)) for d in indigo.devices.iter()
                 if d.pluginId != self.pluginId and d.id != targetId]
        return [("none", "None (don't watch house power)")] + [(i, n) for n, i in sorted(items, key=lambda x: x[0].lower())]

    def houseStateList(self, filter="", valuesDict=None, typeId="", targetId=0):
        hid = (valuesDict or {}).get("houseDevice", "none")
        try:
            states = indigo.devices[int(hid)].states
        except (KeyError, TypeError, ValueError):
            return [("", "Choose a device first")]
        return [(k, f"{k}  (now: {v})") for k, v in sorted(states.items()) if not k.endswith(".ui")]

    def upsStateList(self, filter="", valuesDict=None, typeId="", targetId=0):
        hid = (valuesDict or {}).get("upsDevice", "none")
        try:
            states = indigo.devices[int(hid)].states
        except (KeyError, TypeError, ValueError):
            return [("batteryCharge", "Choose a UPS device first")]
        items = [(k, f"{k}  (now: {v})") for k, v in sorted(states.items()) if not k.endswith(".ui")]
        if filter == "runtime":
            items = [("none", "None - estimate from the charge")] + items
        return items

    def upsDeviceChanged(self, valuesDict, typeId="", devId=0):
        """Refresh the UPS state menus and pick sensible defaults for the chosen device."""
        try:
            states = indigo.devices[int(valuesDict.get("upsDevice"))].states
        except (KeyError, TypeError, ValueError):
            return valuesDict
        names = [k for k in states if not k.endswith(".ui")]
        if "batteryCharge" in names:
            valuesDict["upsChargeState"] = "batteryCharge"
        else:
            guess = [k for k in names if "charge" in k.lower()] or names[:1]
            valuesDict["upsChargeState"] = guess[0] if guess else ""
        runtime = [k for k in names if "runtime" in k.lower()]
        valuesDict["upsRuntimeState"] = runtime[0] if runtime else "none"
        return valuesDict

    def houseDeviceChanged(self, valuesDict, typeId="", devId=0):
        valuesDict["houseState"] = ""
        return valuesDict

    def validateDeviceConfigUi(self, valuesDict, typeId, devId):
        valuesDict = self._apply_sections(valuesDict, typeId)
        if typeId == "gridIntensity":
            return self._validate_grid(valuesDict)
        if typeId == "gasWorksMonitor":
            return self._validate_gas(valuesDict)
        errors = indigo.Dict()
        net = describe_network(valuesDict.get("distributorId", ""))
        chosen = valuesDict.get("provider", AUTO) or AUTO
        if chosen == AUTO:
            if not net:
                errors["provider"] = ("Automatic needs your supply number. Set 'Supply number starts with', "
                                      "or choose your operator here.")
            elif net["independent"]:
                errors["provider"] = (f"Supply number {net['id']} is {net['label']}, an independent network. "
                                      "Choose the regional operator for your area here; its feed covers the "
                                      "network your estate connects to.")
        elif net and not net["independent"] and net["provider"] and net["provider"] != chosen:
            self.logger.warning(f"Supply number {net['id']} is {net['label']}, but this monitor is set to "
                                f"{PROVIDERS[chosen].name}. Choose Automatic unless you mean to watch another area.")
        if valuesDict.get("houseDevice", "none") not in ("", "none"):
            if not valuesDict.get("houseState"):
                errors["houseState"] = "Choose the state that shows mains power."
            if valuesDict.get("houseMode", "equals") == "below":
                try:
                    float(valuesDict.get("houseThreshold", ""))
                except (TypeError, ValueError):
                    errors["houseThreshold"] = "Enter a number, e.g. 200 for input voltage."
            elif not str(valuesDict.get("houseOffValue", "")).strip():
                errors["houseOffValue"] = "Enter the value that means mains is off, e.g. true."

        if chosen != AUTO and chosen not in PROVIDERS:
            errors["provider"] = "Choose a network operator."
        pid = self._provider_id(valuesDict)
        if pid in PROVIDERS and PROVIDERS[pid].key_pref and not str(self.pluginPrefs.get(PROVIDERS[pid].key_pref, "")).strip():
            self.logger.warning(f"{PROVIDERS[pid].name} needs a free API key in the plugin settings before "
                                "this monitor can see power cuts.")

        home = normalise_postcode(valuesDict.get("homePostcode", ""))
        if not POSTCODE_RE.match(home):
            errors["homePostcode"] = "Enter a full UK postcode, e.g. SW1A 1AA."
        else:
            found = self._lookup_postcode(home)
            if found is None:
                errors["homePostcode"] = "Couldn't look up that postcode just now. Check your connection and try again."
            elif found is False:
                errors["homePostcode"] = "That postcode wasn't found. Check it and try again."
            else:
                valuesDict["homeLat"] = str(found["latitude"])
                valuesDict["homeLng"] = str(found["longitude"])
                valuesDict["homePostcode"] = pretty_postcode(home)
                valuesDict["homeDistrict"] = found.get("admin_district") or ""
                region = found.get("region") or ""
                if pid == "northernPowergrid" and region not in NPG_REGIONS:
                    self.logger.warning(
                        f"{pretty_postcode(home)} is in {region or 'an area'} that Northern Powergrid "
                        f"may not supply. The monitor will work but may never see incidents.")

        extras, bad = [], []
        for item in re.split(r"[,;\n]+", valuesDict.get("extraPostcodes", "")):
            pc = normalise_postcode(item)
            if not pc:
                continue
            if POSTCODE_RE.match(pc):
                if pc not in extras and pc != home:
                    extras.append(pc)
            else:
                bad.append(item.strip())
        if bad:
            errors["extraPostcodes"] = f"Not valid postcode(s): {', '.join(bad)}"
        else:
            valuesDict["extraPostcodes"] = ", ".join(pretty_postcode(p) for p in extras)

        try:
            radius = float(valuesDict.get("radius", "1") or 0)
            if not 0 <= radius <= 50:
                raise ValueError
        except (TypeError, ValueError):
            errors["radius"] = "Enter a distance from 0 to 50."

        if errors:
            return False, valuesDict, errors
        valuesDict["address"] = valuesDict["homePostcode"]
        return True, valuesDict

    def _validate_grid(self, valuesDict):
        raw = valuesDict.get("postcode", "").strip()
        if raw:
            oc = outward_code(raw)
            if not oc:
                errors = indigo.Dict()
                errors["postcode"] = "Enter a UK postcode (e.g. SW1A 1AA) or its first part (e.g. SW1A), or leave blank for national data."
                return False, valuesDict, errors
            full = normalise_postcode(raw)
            valuesDict["postcode"] = pretty_postcode(full) if len(full) > len(oc) else oc
        valuesDict["address"] = outward_code(raw) or "National"
        return True, valuesDict

    def closedDeviceConfigUi(self, valuesDict, userCancelled, typeId, devId):
        if not userCancelled:
            self.next_poll = 0
            self.next_gas_poll = 0
            if devId in self.runtime:
                try:
                    dev = indigo.devices[devId]
                    self._register_house(dev)
                    self.runtime[devId]["house"] = None    # re-read without firing events
                    self._house_check(dev, render=False)
                except KeyError:
                    pass
            if devId in self.grid_rt:
                self.grid_rt[devId]["next"] = 0

    def _lookup_postcode(self, postcode):
        """postcodes.io lookup. Returns result dict, False if unknown, None on error."""
        try:
            resp = self.session.get(POSTCODES_IO + postcode, timeout=15)
        except Exception as exc:
            self.logger.debug(f"postcodes.io lookup failed: {exc}")
            return None
        if resp.status_code == 404:
            return False
        if resp.status_code != 200:
            self.logger.debug(f"postcodes.io returned HTTP {resp.status_code}")
            return None
        try:
            return resp.json().get("result") or False
        except ValueError:
            return None

    # ------------------------------------------------------------------
    # Polling
    # ------------------------------------------------------------------
    def _monitors(self):
        for dev_id in list(self.runtime):
            try:
                dev = indigo.devices[dev_id]
            except KeyError:
                continue
            if dev.enabled and dev.configured:
                yield dev

    def _poll_all(self):
        monitors = list(self._monitors())
        if not monitors:
            return
        if time.time() >= self.weather["next"] and any(d.pluginProps.get("weatherWarnings", True) for d in monitors):
            self._fetch_weather()
        for pid in {self._provider_id(d.pluginProps) for d in monitors}:
            if pid in PROVIDERS:
                self._fetch(PROVIDERS[pid])
        for dev in monitors:
            try:
                self._update_device(dev)
            except Exception:
                self.logger.exception(f"{dev.name}: error updating")

    def _fetch(self, provider):
        feed = self.feeds.setdefault(provider.id, {
            "incidents": [], "ok": False, "fetched": None, "fails": 0, "error": "", "error_logged": False,
        })
        try:
            key = str(self.pluginPrefs.get(provider.key_pref, "") or "").strip() if provider.key_pref else None
            incidents = provider.fetch(self.session, api_key=key)
        except ProviderError as exc:
            feed["fails"] += 1
            feed["ok"] = False
            feed["error"] = str(exc)
            if feed["fails"] >= FAILS_BEFORE_ERROR and not feed["error_logged"]:
                self.logger.error(f"{exc} (failed {feed['fails']} times in a row; will keep trying)")
                feed["error_logged"] = True
            else:
                self.logger.debug(f"{exc} (attempt {feed['fails']})")
            return
        if feed["error_logged"]:
            self.logger.info(f"{provider.name} feed is back")
        feed.update(incidents=incidents, ok=True, fetched=datetime.now(timezone.utc),
                    fails=0, error="", error_logged=False)
        self.logger.debug(f"{provider.name}: {len(incidents)} incidents in feed")

    # ------------------------------------------------------------------
    # Device update
    # ------------------------------------------------------------------
    def _watch_for(self, dev):
        p = dev.pluginProps
        try:
            lat, lng = float(p.get("homeLat")), float(p.get("homeLng"))
        except (TypeError, ValueError):
            lat = lng = None
        try:
            radius = float(p.get("radius", 1) or 0)
        except (TypeError, ValueError):
            radius = 0.0
        if p.get("units", "miles") == "miles":
            radius *= KM_PER_MILE
        extras = {normalise_postcode(x) for x in p.get("extraPostcodes", "").split(",") if x.strip()}
        rt = self.runtime.get(dev.id) or {}
        home_area = rt.get("area") if self._areas_enabled(dev) else None
        return Watch(normalise_postcode(p.get("homePostcode", "")), lat, lng, radius, extras,
                     home_area, self.inc_areas if home_area else {})

    def _distance_for(self, dev, km):
        if km is None:
            return 0.0, ""
        if dev.pluginProps.get("units", "miles") == "miles":
            val = round(km / KM_PER_MILE, 2)
            return val, f"{val:.1f} mi"
        val = round(km, 2)
        return val, f"{val:.1f} km"

    def _update_device(self, dev):
        rt = self.runtime.get(dev.id)
        provider = self._provider_for(dev)
        feed = self.feeds.get(provider.id) if provider else None
        now = datetime.now(timezone.utc)

        if not feed or not feed["ok"]:
            # Keep the last known incident states; just flag the feed problem.
            last = fmt_time(feed["fetched"]) if feed and feed["fetched"] else "never"
            house = rt.get("house") if rt else None
            status = f"Feed unavailable (last data {last})"
            if house:
                status = "Power off at home (operator feed unreachable)"
            dev.updateStatesOnServer([
                {"key": "feedOk", "value": False},
                {"key": "lastError", "value": feed["error"] if feed else "No data yet"},
                {"key": "status", "value": status},
            ] + self._house_states(dev, house, [], provider) + self._history_states(dev))
            self._set_on(dev, self._house_turns_on(dev, house))
            return

        self._refresh_areas(dev, rt, feed["incidents"])
        matches = match_incidents(feed["incidents"], self._watch_for(dev), now)
        nearby = [m for m in matches if not m.counts and m.state in (OFF, PLANNED_OFF)]
        matches = [m for m in matches if m.counts]
        off = [m for m in matches if m.state == OFF]
        planned_off = [m for m in matches if m.state == PLANNED_OFF]
        upcoming = [m for m in matches if m.state == PLANNED_UPCOMING]
        restored = [m for m in matches if m.state == RESTORED]
        live = off + planned_off + upcoming
        primary = live[0] if live else None

        include_planned = dev.pluginProps.get("includePlanned", False)
        house = rt.get("house") if rt else None
        on = bool(off) or (include_planned and bool(planned_off))
        if house is not None:
            # A working house power device is the ground truth for "affecting you":
            # an operator listing can lag behind restoration, or name a neighbouring
            # street on a different (e.g. IDNO) network.
            on = self._house_turns_on(dev, house)

        states = [
            {"key": "powerCut", "value": bool(off)},
            {"key": "plannedWork", "value": bool(planned_off)},
            {"key": "plannedUpcoming", "value": bool(upcoming)},
            {"key": "incidentCount", "value": len(off) + len(planned_off)},
            {"key": "otherIncidents", "value": ", ".join(m.incident.reference for m in live[1:])},
            {"key": "recentlyRestored", "value": ", ".join(m.incident.reference for m in restored)},
            {"key": "nearbyPowerCut", "value": bool(nearby)},
            {"key": "nearbyCount", "value": len(nearby)},
            {"key": "nearbySummary", "value": "; ".join(self._nearby_text(dev, m) for m in nearby)},
            {"key": "feedOk", "value": True},
            {"key": "lastError", "value": ""},
            {"key": "lastUpdate", "value": datetime.now().strftime("%Y-%m-%d %H:%M:%S")},
        ]
        states += self._primary_states(dev, primary, now)
        status = self._status_text(dev, primary, len(live), nearby)
        if house is False and (off or planned_off):
            status = f"Power on ({(off + planned_off)[0].incident.reference} listed for your area)"
        if house:
            reported = off + planned_off
            status = (f"Power off at home ({reported[0].incident.reference} reported"
                      + (f", back by {fmt_time(reported[0].incident.etr)})" if reported[0].incident.etr else ")")
                      if reported else "Power off at home (not reported yet)")
        states.append({"key": "status", "value": status})
        states += self._house_states(dev, house, off + planned_off, provider)
        states += self._network_states(dev, rt)
        states += self._electric_works_states(dev, rt)
        states += self._weather_states(dev, rt)
        if rt is not None:
            rt["countdown_etr"] = (off + planned_off)[0].incident.etr if (off or planned_off) else None
        states.append({"key": "restorationCountdown", "value": self._countdown(rt.get("countdown_etr") if rt else None)})
        states += self._ups_states(dev, rt)
        states.append({"key": "announcement",
                       "value": self._announce(dev, house, off, planned_off, upcoming, nearby, provider, states)})

        self._handle_events(dev, rt, off + planned_off, upcoming, now)
        for m in [x for x in planned_off + upcoming if x.counts]:
            inc = m.incident
            self._add_to_calendar(dev, inc.reference, f"Planned power cut ({provider.name if provider else 'electricity'})",
                                  inc.logged, inc.etr, all_day=False,
                                  where=dev.pluginProps.get("homePostcode", ""),
                                  reminder=f"Planned power cut {self._say_time(inc.logged)}: charge devices and check the UPS")
        states += self._history_states(dev)
        dev.updateStatesOnServer(states)
        self._set_on(dev, on)

    def _primary_states(self, dev, m, now):
        if not m:
            blank = ["reference", "nature", "networkLevel", "cause", "progress", "reason", "matchedBy",
                     "matchedPostcodes", "startTime", "estimatedRestoration", "restorationWindow"]
            return ([{"key": k, "value": ""} for k in blank] +
                    [{"key": "distance", "value": 0.0, "uiValue": ""},
                     {"key": "customersAffected", "value": 0},
                     {"key": "minutesToRestoration", "value": 0}])
        inc = m.incident
        dist, dist_ui = self._distance_for(dev, m.nearest_km)
        window = ""
        if inc.etr_start and inc.etr_end:
            window = f"{fmt_time(inc.etr_start)} to {fmt_time(inc.etr_end)}"
        mins = int((inc.etr - now).total_seconds() // 60) if inc.etr else 0
        by = {"home": "Your postcode", "postcode": "Watched postcode",
              "area": "Inside the affected area", "sectorHV": "High-voltage fault in your postcode sector",
              "substation": "Your substation area", "upstreamHV": "High-voltage fault upstream",
              "radiusHV": "High-voltage fault within radius", "nearby": "Nearby"}[m.matched_by]
        return [
            {"key": "reference", "value": inc.reference},
            {"key": "nature", "value": inc.nature},
            {"key": "networkLevel", "value": self._level(inc)},
            {"key": "cause", "value": inc.cause},
            {"key": "progress", "value": inc.stage_message},
            {"key": "reason", "value": inc.reason},
            {"key": "matchedBy", "value": by},
            {"key": "matchedPostcodes", "value": ", ".join(pretty_postcode(p) for p in m.matched_postcodes)},
            {"key": "distance", "value": dist, "uiValue": dist_ui},
            {"key": "customersAffected", "value": inc.customers},
            {"key": "startTime", "value": fmt_time(inc.logged)},
            {"key": "estimatedRestoration", "value": fmt_time(inc.etr)},
            {"key": "restorationWindow", "value": window},
            {"key": "minutesToRestoration", "value": max(mins, 0)},
        ]

    @staticmethod
    def _level(inc):
        v = (inc.voltage or "").upper()
        if "HV" in v:
            return "High voltage"
        if v == "LV":
            return "Low voltage"
        return v

    def _nearby_text(self, dev, m):
        _, d = self._distance_for(dev, m.nearest_km)
        inc = m.incident
        bits = [inc.reference, d, f"{inc.customers} customers" if inc.customers else ""]
        if inc.etr:
            bits.append(f"back by {fmt_time(inc.etr)}")
        return ", ".join(b for b in bits if b)

    def _status_text(self, dev, m, count, nearby=()):
        if not m:
            if nearby:
                _, d = self._distance_for(dev, nearby[0].nearest_km)
                return f"No power cuts here ({len(nearby)} nearby, closest {d})"
            return "No power cuts"
        inc = m.incident
        if m.state == PLANNED_UPCOMING:
            text = f"Planned work from {fmt_time(inc.logged)}" if inc.logged else "Planned work upcoming"
        else:
            text = "Planned work" if m.state == PLANNED_OFF else "Power cut"
            if m.matched_by == "home":
                text += " at your postcode"
            elif m.matched_by == "area":
                text += " covering your home"
            elif m.matched_by == "substation":
                text += " in your substation area"
            elif m.matched_by == "upstreamHV":
                text += " on your upstream network"
            else:
                _, dist_ui = self._distance_for(dev, m.nearest_km)
                text += f" {dist_ui} away" if dist_ui else " nearby"
            if inc.etr:
                text += f", back by {fmt_time(inc.etr)}"
        if count > 1:
            text += f" (+{count - 1} more)"
        return text

    # ------------------------------------------------------------------
    # Events
    # ------------------------------------------------------------------
    def _handle_events(self, dev, rt, off_matches, upcoming_matches, now=None):
        if rt is None:
            return
        now = now or datetime.now(timezone.utc)
        house_mode = self._house_config(dev) is not None
        now_off = {m.incident.reference: m.incident.planned for m in off_matches}
        now_etr = {m.incident.reference: m.incident.etr for m in off_matches}
        now_upcoming = {m.incident.reference for m in upcoming_matches}
        by_ref = {m.incident.reference: m for m in off_matches + upcoming_matches}

        if not rt["baseline"]:
            rt.update(baseline=True, off=now_off, etr=now_etr, upcoming=now_upcoming)
            if now_off:
                self.logger.info(f"{dev.name}: {len(now_off)} incident(s) already in progress")
            if not house_mode:
                # pick up cuts already in progress, close any left open from before a restart
                for e in self._hist(dev):
                    if e["end"] is None and e["source"] == "operator" and not set(e["refs"]) & set(now_off):
                        e["end"] = now.isoformat()
                for ref, planned in now_off.items():
                    if not planned and not any(ref in e["refs"] for e in self._hist(dev)):
                        self._hist_start(dev, by_ref[ref].incident.logged or now, "operator", ref)
                self._save_history()
            return

        for ref, planned in now_off.items():
            if ref not in rt["off"]:
                m = by_ref[ref]
                kind = "Planned work" if planned else "Power cut"
                cause = f", {m.incident.cause}" if m.incident.cause else ""
                etr = f", estimated back by {fmt_time(m.incident.etr)}" if m.incident.etr else ""
                self.logger.info(f"{dev.name}: {kind} {ref}{cause}{etr}")
                self._fire("powerCutStarted", dev, planned)
                if not planned:
                    if house_mode:
                        self._hist_add_ref(dev, ref)
                    else:
                        self._hist_start(dev, m.incident.logged or now, "operator", ref)
            elif now_etr.get(ref) != rt["etr"].get(ref) and now_etr.get(ref):
                self.logger.info(f"{dev.name}: {ref} restoration estimate now {fmt_time(now_etr[ref])}")
                self._fire("restorationTimeChanged", dev, planned)

        for ref, planned in rt["off"].items():
            if ref not in now_off:
                self.logger.info(f"{dev.name}: power restored ({ref})")
                self._fire("powerRestored", dev, planned)
                if not planned and not house_mode:
                    self._hist_end(dev, now, ref)

        for ref in now_upcoming - rt["upcoming"]:
            when = by_ref[ref].incident.logged
            self.logger.info(f"{dev.name}: planned work {ref} announced" +
                             (f" for {fmt_time(when)}" if when else ""))
            self._fire("plannedWorkAnnounced", dev, True)

        # "planned work starting soon": once per trigger per job
        for m in upcoming_matches:
            start = m.incident.logged
            if not start:
                continue
            mins = (start - now).total_seconds() / 60
            for trigger in list(self.triggers.values()):
                if trigger.pluginTypeId != "plannedWorkStartingSoon":
                    continue
                tp = trigger.pluginProps
                if tp.get("deviceId", "any") not in ("any", str(dev.id)):
                    continue
                try:
                    lead = float(tp.get("minutes", 60))
                except (TypeError, ValueError):
                    lead = 60
                key = (trigger.id, m.incident.reference)
                if 0 <= mins <= lead and key not in rt["soon"]:
                    rt["soon"].add(key)
                    self.logger.info(f"{dev.name}: planned work {m.incident.reference} starts at {fmt_time(start)}")
                    indigo.trigger.execute(trigger)

        rt.update(off=now_off, etr=now_etr, upcoming=now_upcoming)


    # ------------------------------------------------------------------
    # Gas Works Monitor (Northern Gas Networks posts)
    # ------------------------------------------------------------------
    def _gas_poll_seconds(self):
        try:
            mins = int(self.pluginPrefs.get("gasPollMinutes", GAS_POLL_MIN_DEFAULT))
        except (TypeError, ValueError):
            mins = GAS_POLL_MIN_DEFAULT
        return max(15, min(240, mins)) * 60

    def _validate_gas(self, valuesDict):
        errors = indigo.Dict()
        home = normalise_postcode(valuesDict.get("homePostcode", ""))
        if not POSTCODE_RE.match(home):
            errors["homePostcode"] = "Enter a full UK postcode, e.g. SW1A 1AA."
        else:
            found = self._lookup_postcode(home)
            if found is None:
                errors["homePostcode"] = "Couldn't look up that postcode just now. Check your connection and try again."
            elif found is False:
                errors["homePostcode"] = "That postcode wasn't found. Check it and try again."
            else:
                valuesDict["homeLat"] = str(found["latitude"])
                valuesDict["homeLng"] = str(found["longitude"])
                valuesDict["homePostcode"] = pretty_postcode(home)
        try:
            radius = float(valuesDict.get("radius", "2") or 0)
            if not 0.1 <= radius <= 50:
                raise ValueError
        except (TypeError, ValueError):
            errors["radius"] = "Enter a distance from 0.1 to 50."
        try:
            days = int(valuesDict.get("soonDays", "2") or 0)
            if not 0 <= days <= 30:
                raise ValueError
        except (TypeError, ValueError):
            errors["soonDays"] = "Enter a whole number of days from 0 to 30."
        if errors:
            return False, valuesDict, errors
        valuesDict["address"] = valuesDict["homePostcode"]
        return True, valuesDict

    def _gas_locate(self, work):
        """Coordinates for a work, from a postcode in the post or its title place. Cached."""
        if work.id in self.gas_coords:
            return self.gas_coords[work.id]
        where = None
        if work.postcode:
            found = self._lookup_postcode(normalise_postcode(work.postcode))
            if found:
                where = {"lat": found["latitude"], "lng": found["longitude"], "precision": "postcode"}
        if where is None and work.location:
            hit = self.geocoder.lookup_place(work.location)   # may raise on network errors
            if hit:
                where = {"lat": hit["lat"], "lng": hit["lng"], "precision": hit["precision"]}
        self.gas_coords[work.id] = where
        return where

    def _save_geo_cache(self):
        cache = self.geocoder.cache
        if len(cache) > GEO_CACHE_MAX:
            for k in list(cache)[:len(cache) - GEO_CACHE_MAX]:
                del cache[k]
        self.pluginPrefs["geoCache"] = json.dumps(cache)

    def _poll_gas(self, fetch=True):
        monitors = [indigo.devices[i] for i in list(self.gas_rt) if i in indigo.devices]
        monitors = [d for d in monitors if d.enabled and d.configured]
        if not monitors:
            return
        feed = self.gas_feed
        if not fetch:
            today = datetime.now().date()
            live = [w for w in feed["works"] if w.end >= today]
            for dev in monitors:
                try:
                    self._update_gas(dev, live, today)
                except Exception:
                    self.logger.exception(f"{dev.name}: error updating")
            return
        try:
            works = gas_ngn.fetch(self.session)
        except Exception as exc:
            feed["fails"] += 1
            feed["ok"] = False
            feed["error"] = f"Northern Gas Networks: {exc.__class__.__name__}"
            if feed["fails"] >= FAILS_BEFORE_ERROR and not feed["logged"]:
                self.logger.error(f"{feed['error']} (failed {feed['fails']} times in a row; will keep trying)")
                feed["logged"] = True
            for dev in monitors:
                dev.updateStatesOnServer([{"key": "feedOk", "value": False},
                                          {"key": "lastError", "value": feed["error"]}])
            return self._poll_gas(fetch=False)     # still show Street Manager works
        if feed["logged"]:
            self.logger.info("Northern Gas Networks feed is back")
        feed.update(works=works, ok=True, fetched=datetime.now(timezone.utc), fails=0, error="", logged=False)
        today = datetime.now().date()
        live = [w for w in works if w.end >= today]
        for w in live:
            try:
                self._gas_locate(w)
            except Exception as exc:
                self.logger.debug(f"Gas works location lookup failed for '{w.location}': {exc}")
                break           # try the rest next time; nothing is cached for this one
        self._save_geo_cache()
        self.logger.debug(f"Northern Gas Networks: {len(works)} recent posts, {len(live)} current or upcoming")
        for dev in monitors:
            try:
                self._update_gas(dev, live, today)
            except Exception:
                self.logger.exception(f"{dev.name}: error updating")

    @staticmethod
    def _sw_as_gaswork(sw, today):
        start = sw.start or today
        return gas_ngn.GasWork(
            id="SM:" + sw.ref, kind="emergency" if sw.immediate else "planned",
            title=f"{sw.who}: {sw.activity} ({sw.category})", link="",
            posted=sw.updated or datetime.now(timezone.utc), location=sw.place, postcode="",
            start=start, end=sw.end or start, supply_off=False)

    def _gas_matches(self, dev, live, today):
        p = dev.pluginProps
        try:
            lat, lng = float(p.get("homeLat")), float(p.get("homeLng"))
            radius = float(p.get("radius", 2) or 2)
        except (TypeError, ValueError):
            return []
        if p.get("units", "miles") == "miles":
            radius *= KM_PER_MILE
        include_planned = p.get("includePlanned", True)
        out = []
        for w in live:
            if w.kind == "planned" and not include_planned:
                continue
            where = self.gas_coords.get(w.id)
            if not where:
                continue
            km = haversine_km(lat, lng, where["lat"], where["lng"])
            if km > radius:
                continue
            state = "current" if w.start <= today else "upcoming"
            out.append((w, km, where["precision"], state))
        for sw in self.sw.near(lat, lng, radius, "gas", today):
            w = self._sw_as_gaswork(sw, today)
            if w.kind == "planned" and not include_planned:
                continue
            state = "current" if sw.status == "in_progress" or w.start <= today else "upcoming"
            out.append((w, sw.km, "exact", state))
        # emergencies and incidents first, then current before upcoming, then nearest
        out.sort(key=lambda m: (m[0].kind == "planned", m[3] != "current", m[1]))
        return out

    @staticmethod
    def _day(d):
        return d.strftime("%a %d %b") if d else ""

    def _update_gas(self, dev, live, today):
        rt = self.gas_rt.get(dev.id)
        matches = self._gas_matches(dev, live, today)
        current = [m for m in matches if m[3] == "current"]
        emergency = [m for m in current if m[0].kind != "planned"]
        planned_now = [m for m in current if m[0].kind == "planned"]
        upcoming = [m for m in matches if m[3] == "upcoming"]
        supply = [m for m in current if m[0].supply_off]
        planned_on = dev.pluginProps.get("plannedTurnsOn", False)
        on = bool(emergency or supply) or (planned_on and bool(planned_now))

        states = [
            {"key": "gasWorksNearby", "value": bool(matches)},
            {"key": "emergencyNearby", "value": bool(emergency)},
            {"key": "supplyOffNearby", "value": bool(supply)},
            {"key": "plannedNearby", "value": bool(planned_now)},
            {"key": "plannedUpcoming", "value": bool(upcoming)},
            {"key": "worksCount", "value": len(matches)},
            {"key": "otherWorks", "value": "; ".join(f"{m[0].location or m[0].title} ({m[0].kind})" for m in matches[1:])},
            {"key": "feedOk", "value": True},
            {"key": "lastError", "value": ""},
            {"key": "lastUpdate", "value": datetime.now().strftime("%Y-%m-%d %H:%M:%S")},
        ]
        if matches:
            w, km, precision, state = matches[0]
            dist, dist_ui = self._distance_for(dev, km)
            kind = {"incident": "Gas incident", "emergency": "Emergency gas repair", "planned": "Planned gas works"}[w.kind]
            if supply:
                status = f"Gas supply interruption {dist_ui} away"
            elif state == "upcoming":
                status = f"{kind} from {self._day(w.start)}, {dist_ui} away"
            else:
                status = f"{kind} {dist_ui} away"
                if w.kind == "planned":
                    status += f", until {self._day(w.end)}"
            if len(matches) > 1:
                status += f" (+{len(matches) - 1} more)"
            states += [
                {"key": "nearestTitle", "value": w.title},
                {"key": "nearestType", "value": kind},
                {"key": "nearestLocation", "value": w.location},
                {"key": "nearestDistance", "value": dist, "uiValue": dist_ui},
                {"key": "nearestSource", "value": "Street Manager permit" if str(w.id).startswith("SM:")
                 else "Northern Gas Networks post"},
                {"key": "nearestPrecision", "value": {"street": "Street", "postcode": "Postcode", "exact": "Exact (Street Manager)",
                                                      "area": "Approximate (town or area)"}.get(precision, precision)},
                {"key": "nearestStart", "value": self._day(w.start)},
                {"key": "nearestEnd", "value": self._day(w.end)},
                {"key": "nearestPosted", "value": self._when(w.posted)},
                {"key": "nearestLink", "value": w.link},
                {"key": "nearestSupplyOff", "value": bool(w.supply_off)},
            ]
        else:
            status = "No gas works nearby"
            states += [{"key": k, "value": ""} for k in ("nearestTitle", "nearestType", "nearestLocation", "nearestSource",
                       "nearestPrecision", "nearestStart", "nearestEnd", "nearestPosted", "nearestLink")]
            states += [{"key": "nearestDistance", "value": 0.0, "uiValue": ""},
                       {"key": "nearestSupplyOff", "value": False}]
        states.append({"key": "status", "value": status})
        if supply:
            say = "Gas supplies are reported interrupted near you."
        elif emergency:
            _, d = self._distance_for(dev, emergency[0][1])
            say = f"There's emergency gas work {d.replace(' mi', ' miles').replace(' km', ' kilometres')} away."
        elif planned_now:
            say = f"Planned gas works are under way nearby, until {self._day(planned_now[0][0].end)}."
        elif upcoming:
            say = f"Planned gas works start nearby on {self._day(upcoming[0][0].start)}."
        else:
            say = "No gas works are reported near you."
        states.append({"key": "announcement", "value": say})
        dev.updateStatesOnServer(states)
        self._set_on(dev, on, labels=("gas works", "clear"))
        self._gas_events(dev, rt, matches, supply, upcoming, today)
        for w, _km, _prec, _state in [m for m in matches if m[0].kind == "planned"]:
            start = datetime.combine(w.start, datetime.min.time()).astimezone()
            end = datetime.combine(w.end or w.start, datetime.min.time()).astimezone()
            self._add_to_calendar(dev, str(w.id), f"Gas works: {w.location or w.title}", start, end, all_day=True,
                                  where=w.location, reminder=f"Gas works nearby from {self._day(w.start)}: {w.location or w.title}")

    def _gas_events(self, dev, rt, matches, supply, upcoming, today):
        if rt is None:
            return
        ids = {m[0].id for m in matches}
        supply_ids = {m[0].id for m in supply}
        if not rt["baseline"]:
            rt.update(baseline=True, seen=ids, supply=supply_ids)
            return
        for w, km, _p, _s in matches:
            if w.id in rt["seen"]:
                continue
            _, d = self._distance_for(dev, km)
            self.logger.info(f"{dev.name}: {w.title} ({d} away)")
            for trigger in list(self.triggers.values()):
                if trigger.pluginTypeId != "gasWorksAnnounced":
                    continue
                tp = trigger.pluginProps
                if tp.get("deviceId", "any") not in ("any", str(dev.id)):
                    continue
                if w.kind == "planned" and not tp.get("includePlanned", True):
                    continue
                indigo.trigger.execute(trigger)
        for w in [m[0] for m in supply if m[0].id not in rt["supply"]]:
            self.logger.warning(f"{dev.name}: gas supply interruption reported nearby: {w.title}")
            self._fire_simple("gasSupplyOffNearby", dev)
        try:
            soon_days = int(dev.pluginProps.get("soonDays", 2))
        except (TypeError, ValueError):
            soon_days = 2
        for w, _km, _p, _s in upcoming:
            if w.kind == "planned" and 0 <= (w.start - today).days <= soon_days and w.id not in rt["soon"]:
                rt["soon"].add(w.id)
                self.logger.info(f"{dev.name}: planned gas works start {self._day(w.start)}: {w.title}")
                self._fire_simple("gasPlannedStartingSoon", dev)
        rt.update(seen=rt["seen"] | ids, supply=supply_ids)

    def menuLogGasWorks(self):
        today = datetime.now().date()
        live = [w for w in self.gas_feed["works"] if w.end >= today]
        if not self.gas_feed["ok"]:
            self.logger.info("No gas works data yet")
            return
        self.logger.info(f"Northern Gas Networks: {len(live)} current or upcoming works across its region")
        for dev in [indigo.devices[i] for i in list(self.gas_rt) if i in indigo.devices]:
            matches = self._gas_matches(dev, live, today)
            self.logger.info(f"{dev.name}: {len(matches)} within range")
            for w, km, precision, state in matches:
                _, d = self._distance_for(dev, km)
                self.logger.info(f"   {w.kind:9} {state:8} {d:>8}  {self._day(w.start)} to {self._day(w.end)}  "
                                 f"{w.title}  [{precision}]  {w.link}")

    # ------------------------------------------------------------------
    # Planned works into Calendars & Reminders
    # ------------------------------------------------------------------
    def _calendar_plugin(self):
        try:
            plugin = indigo.server.getPlugin(CALENDAR_PLUGIN)
            return plugin if plugin.isEnabled() else None
        except Exception:
            return None

    def _add_to_calendar(self, dev, ref, title, start, end, all_day, where, reminder):
        """Once per job: a calendar event and/or a reminder, via the Calendars & Reminders plugin."""
        p = dev.pluginProps
        calendar = p.get("calendarName", "").strip()
        rlist = p.get("reminderList", "").strip()
        if not (calendar or rlist) or not start:
            return
        done = self.calendar_done.setdefault(str(dev.id), [])
        if ref in done:
            return
        plugin = self._calendar_plugin()
        if plugin is None:
            if not getattr(self, "_calendar_warned", False):
                self.logger.warning("Calendar entries need the Calendars & Reminders plugin installed and enabled")
                self._calendar_warned = True
            return
        start_l = start.astimezone()
        end_l = (end or start + timedelta(hours=4)).astimezone()
        ok = True
        if calendar:
            props = {"targetCalendar": calendar, "eventName": title, "allDay": all_day,
                     "startDate": start_l.strftime("%Y-%m-%d"), "endDate": end_l.strftime("%Y-%m-%d"),
                     "startTime": "" if all_day else start_l.strftime("%H:%M"),
                     "endTime": "" if all_day else end_l.strftime("%H:%M"), "location": where or ""}
            try:
                plugin.executeAction("createEvent", props=props)
                self.logger.info(f"{dev.name}: added to calendar '{calendar}': {title} {self._when(start)}")
            except Exception as exc:
                ok = False
                self.logger.warning(f"{dev.name}: couldn't add '{title}' to calendar '{calendar}': {exc}")
        if rlist:
            try:
                hours = float(p.get("reminderHoursBefore", 12) or 12)
            except (TypeError, ValueError):
                hours = 12.0
            due = start_l - timedelta(hours=hours)
            if due < datetime.now().astimezone():
                due = datetime.now().astimezone() + timedelta(minutes=5)
            props = {"targetList": rlist, "reminderName": reminder, "hasDueDate": True,
                     "dueDate": due.strftime("%Y-%m-%d"), "dueTime": due.strftime("%H:%M"),
                     "priority": 0, "notes": f"{title}, {self._when(start)}. Added by UK Gas & Power Grid ({ref})."}
            try:
                result = plugin.executeAction("createReminder", props=props)
                if isinstance(result, dict) and result.get("success") is False:
                    raise RuntimeError(result.get("error") or "refused")
                self.logger.info(f"{dev.name}: reminder added to '{rlist}' for {self._when(due)}")
            except Exception as exc:
                ok = False
                self.logger.warning(f"{dev.name}: couldn't add reminder to '{rlist}': {exc}")
        if ok:
            done.append(ref)
            self.calendar_done[str(dev.id)] = done[-200:]
            self.pluginPrefs["calendarDone"] = json.dumps(self.calendar_done)

    # ------------------------------------------------------------------
    # Device check after power returns
    # ------------------------------------------------------------------
    def _device_check_enabled(self, dev):
        return dev.pluginProps.get("deviceCheck", True) and self._house_config(dev) is not None

    def _device_snapshot(self, dev, rt):
        """At the start of a cut: which devices were healthy, and which were talking regularly."""
        if not self._device_check_enabled(dev):
            return
        skip = {cfg["id"] for cfg in [self._ups_config(dev)] if cfg}
        house = self._house_config(dev)
        if house:
            skip.add(house[0])
        ignore = [s.strip().lower() for s in dev.pluginProps.get("deviceCheckIgnore", "").split(",") if s.strip()]
        now_local = datetime.now()
        snap = {}
        for d in indigo.devices.iter():
            if d.id in skip or getattr(d, "pluginId", "") == self.pluginId or not getattr(d, "enabled", True):
                continue
            if any(word in d.name.lower() for word in ignore):
                continue
            if getattr(d, "errorState", ""):
                continue                                   # already unhappy before the cut
            last = getattr(d, "lastSuccessfulComm", None)
            active = bool(last and isinstance(last, datetime) and now_local - last <= ACTIVE_WINDOW)
            snap[d.id] = {"name": d.name, "active": active}
        rt["dc_snapshot"] = snap
        rt["dc_due"] = None
        self.logger.debug(f"{dev.name}: device check snapshot of {len(snap)} devices "
                          f"({sum(v['active'] for v in snap.values())} talking regularly)")

    def _schedule_device_check(self, dev, rt):
        if not rt.get("dc_snapshot") or not self._device_check_enabled(dev):
            return
        try:
            mins = max(1, int(dev.pluginProps.get("deviceCheckMinutes", 10) or 10))
        except (TypeError, ValueError):
            mins = 10
        rt.update(dc_due=time.time() + mins * 60, dc_stage="first", dc_restored=datetime.now(), dc_flagged=[])
        dev.updateStatesOnServer([{"key": "deviceCheckStatus", "value": f"Checking devices {mins} min after power returned"}])

    def _stragglers(self, rt, ids):
        out = []
        restored = rt["dc_restored"]
        for did in ids:
            info = rt["dc_snapshot"].get(did)
            try:
                d = indigo.devices[did]
            except KeyError:
                continue
            if not getattr(d, "enabled", True):
                continue
            err = getattr(d, "errorState", "")
            last = getattr(d, "lastSuccessfulComm", None)
            silent = info and info["active"] and (not isinstance(last, datetime) or last < restored)
            if err or silent:
                out.append((did, d.name, err or "no contact since power returned"))
        return out

    def _run_device_check(self, dev, rt):
        retry = dev.pluginProps.get("deviceCheckRetry", True)
        if rt.get("dc_stage") == "first":
            flagged = self._stragglers(rt, list(rt["dc_snapshot"]))
            if flagged and retry:
                for did, name, _why in flagged:
                    try:
                        indigo.device.statusRequest(did)
                    except Exception:
                        pass
                self.logger.info(f"{dev.name}: {len(flagged)} device(s) not back yet; asked them for status, "
                                 f"checking again in {RECHECK_SECS // 60} min")
                rt.update(dc_stage="second", dc_due=time.time() + RECHECK_SECS, dc_flagged=[f[0] for f in flagged])
                return
            final = flagged
        else:
            final = self._stragglers(rt, rt.get("dc_flagged", []))
        rt["dc_due"] = None
        total = len(rt["dc_snapshot"])
        if final:
            names = ", ".join(n for _, n, _ in final)
            status = f"{len(final)} of {total} devices not back after the power cut: {names}"
            self.logger.warning(f"{dev.name}: {status}")
            for _, name, why in final:
                self.logger.info(f"   {name}: {why}")
            self._fire_simple("devicesNotRecovered", dev)
        else:
            status = f"All {total} devices back after the power cut"
            self.logger.info(f"{dev.name}: {status}")
        dev.updateStatesOnServer([{"key": "devicesNotRecovered", "value": len(final)},
                                  {"key": "devicesNotRecoveredList", "value": ", ".join(n for _, n, _ in final)},
                                  {"key": "deviceCheckStatus", "value": status}])

    # ------------------------------------------------------------------
    # UPS runtime against the restoration estimate
    # ------------------------------------------------------------------
    def _ups_config(self, dev_or_id):
        try:
            dev = indigo.devices[dev_or_id] if isinstance(dev_or_id, int) else dev_or_id
        except KeyError:
            return None
        p = dev.pluginProps
        if p.get("upsDevice", "none") in ("", "none", None):
            return None
        try:
            uid = int(p.get("upsDevice"))
        except (TypeError, ValueError):
            return None
        return {"id": uid, "charge": p.get("upsChargeState", "batteryCharge") or "batteryCharge",
                "runtime": p.get("upsRuntimeState", "none") or "none",
                "runtime_units": p.get("upsRuntimeUnits", "seconds"),
                "margin": float(p.get("upsMarginMinutes", 15) or 0),
                "low": float(p.get("upsLowMinutes", 20) or 0)}

    def _ups_read(self, cfg):
        try:
            states = indigo.devices[cfg["id"]].states
        except KeyError:
            return None, None
        def num(key):
            try:
                return float(states.get(key))
            except (TypeError, ValueError):
                return None
        charge = num(cfg["charge"])
        runtime = num(cfg["runtime"]) if cfg["runtime"] != "none" else None
        if runtime is not None and cfg["runtime_units"] == "seconds":
            runtime /= 60.0
        return charge, runtime

    @staticmethod
    def _estimate_runtime(samples):
        """Minutes left from the charge's rate of fall, or None until there's enough to go on."""
        if len(samples) < 2:
            return None
        (t0, c0), (t1, c1) = samples[0], samples[-1]
        secs, drop = t1 - t0, c0 - c1
        if secs < UPS_MIN_SAMPLE_SECS or drop < UPS_MIN_DROP:
            return None
        return c1 / (drop / (secs / 60.0))

    def _ups_states(self, dev, rt):
        cfg = self._ups_config(dev)
        blank = [{"key": "upsCharge", "value": 0}, {"key": "upsRuntimeMinutes", "value": 0},
                 {"key": "upsLastsUntilRestoration", "value": True}, {"key": "upsShortfallMinutes", "value": 0},
                 {"key": "upsStatus", "value": ""}]
        if not cfg or rt is None:
            return blank
        charge, runtime = self._ups_read(cfg)
        on_battery = bool(rt.get("house"))
        if not on_battery:
            return [{"key": "upsCharge", "value": round(charge or 0)}, {"key": "upsRuntimeMinutes", "value": 0},
                    {"key": "upsLastsUntilRestoration", "value": True}, {"key": "upsShortfallMinutes", "value": 0},
                    {"key": "upsStatus", "value": f"On mains, {charge:.0f}% charged" if charge is not None else "On mains"}]
        samples = rt.setdefault("ups_samples", [])
        if charge is not None and (not samples or samples[-1][1] != charge or time.time() - samples[-1][0] > 60):
            samples.append((time.time(), charge))
        estimated = runtime is None
        if estimated:
            runtime = self._estimate_runtime(samples)
        etr = rt.get("countdown_etr")
        to_etr = (etr - datetime.now(timezone.utc)).total_seconds() / 60 if etr else None
        lasts, shortfall = True, 0
        if runtime is not None and to_etr is not None:
            shortfall = max(0, int(to_etr + cfg["margin"] - runtime))
            lasts = shortfall == 0
        if runtime is None:
            status = f"On battery, {charge:.0f}% (working out runtime)" if charge is not None else "On battery"
        else:
            status = f"On battery, {charge:.0f}%, about {self._countdown_mins(runtime)} left" + (" (estimated)" if estimated else "")
            if to_etr is not None:
                status += (f"; power due back in {self._countdown_mins(to_etr)}" +
                           ("" if lasts else f", about {self._countdown_mins(shortfall)} short"))
        self._ups_events(dev, rt, cfg, runtime, lasts, to_etr)
        return [{"key": "upsCharge", "value": round(charge or 0)},
                {"key": "upsRuntimeMinutes", "value": int(runtime) if runtime is not None else 0},
                {"key": "upsLastsUntilRestoration", "value": lasts},
                {"key": "upsShortfallMinutes", "value": shortfall},
                {"key": "upsStatus", "value": status}]

    @staticmethod
    def _countdown_mins(mins):
        mins = max(0, int(mins))
        h, m = divmod(mins, 60)
        return f"{h}h {m:02d}m" if h else f"{m} min"

    def _ups_events(self, dev, rt, cfg, runtime, lasts, to_etr):
        fired = rt.setdefault("ups_fired", set())
        checks = []
        if runtime is not None and to_etr is not None and not lasts:
            checks.append(("upsWontLast", f"UPS won't last until power is due back "
                                          f"(about {self._countdown_mins(runtime)} left, power due in {self._countdown_mins(to_etr)})"))
        if runtime is not None and cfg["low"] and runtime <= cfg["low"]:
            checks.append(("upsRuntimeLow", f"UPS runtime low (about {self._countdown_mins(runtime)} left)"))
        for kind, msg in checks:
            if kind in fired:
                continue
            fired.add(kind)
            self.logger.warning(f"{dev.name}: {msg}")
            self._fire_simple(kind, dev)

    # ------------------------------------------------------------------
    # Spoken summary and restoration countdown
    # ------------------------------------------------------------------
    @staticmethod
    def _say_time(dt):
        """'3:30 am', 'tomorrow at 9 am', 'on Monday at 9 am' (local time)."""
        if not dt:
            return ""
        local = dt.astimezone()
        hour = local.strftime("%I").lstrip("0") or "12"
        clock = f"{hour}{':' + local.strftime('%M') if local.minute else ''} {local.strftime('%p').lower()}"
        if local.hour == 12 and local.minute == 0:
            clock = "midday"
        elif local.hour == 0 and local.minute == 0:
            clock = "midnight"
        days = (local.date() - datetime.now().date()).days
        if days == 0:
            return clock
        if days == 1:
            return f"tomorrow at {clock}"
        if 1 < days < 7:
            return f"on {local.strftime('%A')} at {clock}"
        return f"on {local.strftime('%A')} {local.day} {local.strftime('%B')} at {clock}"

    @staticmethod
    def _countdown(etr):
        if not etr:
            return ""
        mins = int((etr - datetime.now(timezone.utc)).total_seconds() // 60)
        if mins <= 0:
            return "overdue"
        h, m = divmod(mins, 60)
        if h == 0:
            return f"{m} minute{'s' if m != 1 else ''}"
        return f"{h} hour{'s' if h != 1 else ''}" + (f" {m} minute{'s' if m != 1 else ''}" if m else "")

    def _tick_countdowns(self):
        for dev_id, rt in list(self.runtime.items()):
            if rt.get("dc_due") and time.time() >= rt["dc_due"]:
                try:
                    self._run_device_check(indigo.devices[dev_id], rt)
                except KeyError:
                    rt["dc_due"] = None
        for dev_id, rt in list(self.runtime.items()):
            if rt.get("house") and self._ups_config(dev_id):
                try:
                    dev = indigo.devices[dev_id]
                    dev.updateStatesOnServer(self._ups_states(dev, rt))
                except KeyError:
                    pass
        for dev_id, rt in list(self.runtime.items()):
            etr = rt.get("countdown_etr")
            if not etr:
                continue
            try:
                dev = indigo.devices[dev_id]
            except KeyError:
                continue
            mins = max(0, int((etr - datetime.now(timezone.utc)).total_seconds() // 60))
            dev.updateStatesOnServer([{"key": "minutesToRestoration", "value": mins},
                                      {"key": "restorationCountdown", "value": self._countdown(etr)}])

    def _announce(self, dev, house, off, planned_off, upcoming, nearby, provider, states):
        """A sentence or two for HomePod / notification use."""
        pname = provider.name if provider else "The network operator"
        net = describe_network(dev.pluginProps.get("distributorId", ""))
        who_to_call = dev.pluginProps.get("idnoContact", "").strip() or (
            f"{net['name']} on {net['emergency']}" if net and net["independent"] else "105")
        reported = off + planned_off
        parts = []
        if house:
            if reported:
                inc = reported[0].incident
                kind = "planned work" if inc.planned else "a fault"
                back = f" and expects power back by {self._say_time(inc.etr)}" if inc.etr else ""
                parts.append(f"The power is off at home. {pname} reports {kind}{back}.")
            else:
                parts.append(f"The power is off at home, and {pname} hasn't reported a fault for your area yet. "
                             f"Check your consumer unit, then call {who_to_call}.")
        elif reported:
            inc = reported[0].incident
            what = "Planned power work" if inc.planned else "A power cut"
            back = f", expected to be fixed by {self._say_time(inc.etr)}" if inc.etr else ""
            if house is False:
                parts.append(f"Your power is on, but {pname} lists {what.lower()} in your area{back}.")
            else:
                parts.append(f"{what} is affecting your area{back}.")
        elif upcoming:
            inc = upcoming[0].incident
            parts.append(f"Planned power work is scheduled near you {self._say_time(inc.logged)}.")
        elif nearby:
            _, d = self._distance_for(dev, nearby[0].nearest_km)
            parts.append(f"There's a power cut {d.replace(' mi', ' miles').replace(' km', ' kilometres')} away, "
                         "but it shouldn't affect you.")
        else:
            parts.append("No power cuts are reported near you.")
        sv = {s["key"]: s["value"] for s in states}
        if house and sv.get("upsRuntimeMinutes") and not sv.get("upsLastsUntilRestoration", True):
            parts.append(f"The UPS has about {self._countdown_mins(sv['upsRuntimeMinutes'])} left, "
                         "which won't last until the power is due back.")
        if sv.get("weatherWarning"):
            level = sv.get("weatherWarningLevel", "").lower()
            hazards = (sv.get("weatherWarningTypes") or "").replace(", ", " and ")
            if sv.get("weatherWarningActive"):
                parts.append(f"There's a Met Office {level} warning of {hazards} in force.")
            else:
                parts.append(f"The Met Office has issued a {level} warning of {hazards}.")
        return " ".join(parts)

    # ------------------------------------------------------------------
    # Met Office weather warnings
    # ------------------------------------------------------------------
    def _fetch_weather(self):
        w = self.weather
        w["next"] = time.time() + WEATHER_SECS
        try:
            w["warnings"] = weather.fetch(self.session)
            w["ok"] = True
            if w["logged"]:
                self.logger.info("Met Office warnings feed is back")
            w.update(fails=0, logged=False)
        except Exception as exc:
            w["fails"] += 1
            if w["fails"] >= FAILS_BEFORE_ERROR and not w["logged"]:
                self.logger.warning(f"Met Office warnings unavailable ({exc.__class__.__name__}); will keep trying")
                w["logged"] = True

    def _district(self, dev):
        """The monitor's council area, e.g. 'Newcastle upon Tyne' (looked up once)."""
        d = dev.pluginProps.get("homeDistrict") or self.districts.get(dev.id)
        if d:
            return d
        found = self._lookup_postcode(normalise_postcode(dev.pluginProps.get("homePostcode", "")))
        if found:
            d = found.get("admin_district") or ""
            self.districts[dev.id] = d
        return d or ""

    def _weather_states(self, dev, rt):
        blank = [{"key": "weatherWarning", "value": False}, {"key": "weatherWarningActive", "value": False},
                 {"key": "weatherWarningLevel", "value": ""}, {"key": "weatherWarningTypes", "value": ""},
                 {"key": "weatherWarningStart", "value": ""}, {"key": "weatherWarningEnd", "value": ""},
                 {"key": "weatherWarningSummary", "value": "None"}]
        if not dev.pluginProps.get("weatherWarnings", True) or not self.weather["ok"]:
            return blank if self.weather["ok"] or not dev.pluginProps.get("weatherWarnings", True) else []
        district = self._district(dev)
        now = datetime.now(timezone.utc)
        mine = [w for w in self.weather["warnings"] if w.covers(district) and (w.end is None or w.end > now)]
        mine.sort(key=lambda w: (-(w.start is None or w.start <= now), -w.rank, w.start or now))
        self._weather_events(dev, rt, mine, now)
        if not mine:
            return blank
        w = mine[0]
        active = w.start is None or w.start <= now
        hazards = " and ".join(w.types)
        when = f"until {self._when(w.end)}" if active else f"from {self._when(w.start)} to {self._when(w.end)}"
        summary = f"{w.level} warning of {hazards} {when}" + (f" (+{len(mine) - 1} more)" if len(mine) > 1 else "")
        return [{"key": "weatherWarning", "value": True}, {"key": "weatherWarningActive", "value": active},
                {"key": "weatherWarningLevel", "value": w.level}, {"key": "weatherWarningTypes", "value": ", ".join(w.types)},
                {"key": "weatherWarningStart", "value": self._when(w.start)}, {"key": "weatherWarningEnd", "value": self._when(w.end)},
                {"key": "weatherWarningSummary", "value": summary}]

    def _weather_events(self, dev, rt, mine, now):
        if rt is None:
            return
        issued = {w.id for w in mine}
        active = {w.id for w in mine if w.start is None or w.start <= now}
        if rt.get("wx_seen") is None:
            rt["wx_seen"], rt["wx_active"] = issued, active
            return
        for w in mine:
            for kind, seen in (("weatherWarningIssued", rt["wx_seen"]), ("weatherWarningStarted", rt["wx_active"])):
                if w.id in seen or (kind == "weatherWarningStarted" and w.id not in active):
                    continue
                if kind == "weatherWarningIssued":
                    self.logger.info(f"{dev.name}: Met Office {w.level.lower()} warning of {' and '.join(w.types)} "
                                     f"for {self._when(w.start)} to {self._when(w.end)}")
                for trigger in list(self.triggers.values()):
                    if trigger.pluginTypeId != kind:
                        continue
                    tp = trigger.pluginProps
                    if tp.get("deviceId", "any") not in ("any", str(dev.id)):
                        continue
                    if w.rank < int(tp.get("minLevel", 1) or 1):
                        continue
                    hazard = tp.get("hazard", "any")
                    if hazard != "any" and hazard not in w.types:
                        continue
                    indigo.trigger.execute(trigger)
        rt["wx_seen"] = rt["wx_seen"] | issued
        rt["wx_active"] = rt["wx_active"] | active

    # ------------------------------------------------------------------
    # Electricity street works (Street Manager store)
    # ------------------------------------------------------------------
    def _electric_works_states(self, dev, rt):
        p = dev.pluginProps
        blank = [{"key": "electricWorksNearby", "value": False}, {"key": "electricEmergencyWorks", "value": False},
                 {"key": "electricSupplyWorks", "value": False}, {"key": "electricWorksCount", "value": 0},
                 {"key": "electricWorksSummary", "value": ""}, {"key": "electricWorksList", "value": ""}]
        if not self.sw.available:
            return blank
        try:
            lat, lng = float(p.get("homeLat")), float(p.get("homeLng"))
            radius = float(p.get("streetWorksRadius", 0.5) or 0)
        except (TypeError, ValueError):
            return blank
        if radius <= 0:
            return blank
        if p.get("units", "miles") == "miles":
            radius *= KM_PER_MILE
        try:
            works = self.sw.near(lat, lng, radius, "electricity")
        except Exception as exc:
            self.logger.debug(f"Street works store unreadable: {exc}")
            return blank
        if not works:
            self._electric_works_events(dev, rt, [])
            return blank
        w = works[0]
        _, d = self._distance_for(dev, w.km)
        when = (f"from {self._day(w.start)}" if w.start and w.start > datetime.now().date() and w.status != "in_progress"
                else "now" if w.status == "in_progress" else f"{self._day(w.start)} to {self._day(w.end)}")
        summary = f"{w.who}: {w.activity.lower()} ({w.category.lower()}) on {w.place}, {d} away, {when}"
        lines = []
        for x in works[:10]:
            _, dx = self._distance_for(dev, x.km)
            lines.append(f"{x.who} {x.category.lower()} {x.place} {dx} {self._day(x.start)}-{self._day(x.end)}")
        self._electric_works_events(dev, rt, works)
        return [{"key": "electricWorksNearby", "value": True},
                {"key": "electricEmergencyWorks", "value": any(x.immediate for x in works)},
                {"key": "electricSupplyWorks", "value": any(x.supply_works for x in works)},
                {"key": "electricWorksCount", "value": len(works)},
                {"key": "electricWorksSummary", "value": summary},
                {"key": "electricWorksList", "value": "; ".join(lines)}]

    def _electric_works_events(self, dev, rt, works):
        if rt is None:
            return
        refs = {w.ref for w in works}
        if rt.get("sw_seen") is None:
            rt["sw_seen"] = refs           # baseline after start-up: no events
            return
        for w in works:
            if w.ref in rt["sw_seen"]:
                continue
            _, d = self._distance_for(dev, w.km)
            self.logger.info(f"{dev.name}: {w.who} {w.category.lower()} works on {w.place} ({d} away)")
            for trigger in list(self.triggers.values()):
                if trigger.pluginTypeId != "electricWorksAnnounced":
                    continue
                tp = trigger.pluginProps
                if tp.get("deviceId", "any") not in ("any", str(dev.id)):
                    continue
                if tp.get("immediateOnly", False) and not w.immediate:
                    continue
                indigo.trigger.execute(trigger)
        rt["sw_seen"] = rt["sw_seen"] | refs

    # ------------------------------------------------------------------
    # Network model: distributor and substation areas
    # ------------------------------------------------------------------
    def _api_key(self):
        return str(self.pluginPrefs.get("npgApiKey", "") or "").strip()

    def _areas_enabled(self, dev):
        return (self._provider_id(dev.pluginProps) == "northernPowergrid"
                and dev.pluginProps.get("useSubstation", True) and bool(self._api_key()))

    def _log_area_error(self, msg):
        if msg != self.area_logged:
            self.area_logged = msg
            self.logger.warning(f"Substation matching: {msg}")

    def _refresh_areas(self, dev, rt, incidents):
        if rt is None or not self._areas_enabled(dev):
            if rt is not None:
                rt["area"] = None
            return
        p = dev.pluginProps
        try:
            lat, lng = float(p.get("homeLat")), float(p.get("homeLng"))
        except (TypeError, ValueError):
            return
        key = self._api_key()
        due = time.time() - rt["area_checked"] > (24 * 3600 if rt["area"] else AREA_RETRY_SECS)
        if due:
            rt["area_checked"] = time.time()
            try:
                area = self.npg.home_area(lat, lng, key)
                if area != rt["area"]:
                    where = (f"{area['substation']} substation" + (f", fed from {area['upstream']}" if area["upstream"] else "")
                             ) if area else "outside Northern Powergrid's mapped substation areas"
                    self.logger.info(f"{dev.name}: home is in {where}")
                rt["area"] = area
                self.area_logged = ""
            except NetworkDataError as exc:
                self._log_area_error(str(exc))
                return
        if not rt["area"]:
            return
        live = {i.reference for i in incidents}
        for ref in [r for r in self.inc_areas if r not in live]:
            del self.inc_areas[ref]
        lookups = 0
        for inc in incidents:
            if inc.reference in self.inc_areas or lookups >= AREA_LOOKUPS_PER_POLL:
                continue
            pts = [pt for pt in inc.points if pt.lat is not None and pt.lng is not None]
            if not pts:
                self.inc_areas[inc.reference] = None
                continue
            pt = min(pts, key=lambda q: haversine_km(lat, lng, q.lat, q.lng))
            if haversine_km(lat, lng, pt.lat, pt.lng) > AREA_LOOKUP_KM:
                continue          # too far to matter; not cached, so it's rechecked if needed
            lookups += 1
            try:
                self.inc_areas[inc.reference] = self.npg.area_at(pt.lat, pt.lng, key)
            except NetworkDataError as exc:
                self._log_area_error(str(exc))
                return

    def _network_states(self, dev, rt):
        net = describe_network(dev.pluginProps.get("distributorId", ""))
        area = (rt or {}).get("area") if self._areas_enabled(dev) else None
        return [{"key": "networkOperator", "value": net["label"] if net else ""},
                {"key": "networkType", "value": net["type"] if net else ""},
                {"key": "emergencyNumber", "value": net["emergency"] if net else "105"},
                {"key": "substation", "value": area["substation"] if area else ""},
                {"key": "upstreamSite", "value": area["upstream"] if area else ""}]

    def distributorList(self, filter="", valuesDict=None, typeId="", targetId=0):
        return network_menu_items()

    # ------------------------------------------------------------------
    # House mains detection
    # ------------------------------------------------------------------
    def _house_config(self, dev):
        p = dev.pluginProps
        hid = p.get("houseDevice", "none")
        if hid in ("", "none", None):
            return None
        try:
            hid = int(hid)
        except (TypeError, ValueError):
            return None
        mode = p.get("houseMode", "equals")
        try:
            threshold = float(p.get("houseThreshold", 200))
        except (TypeError, ValueError):
            threshold = 200.0
        return hid, p.get("houseState", ""), mode, str(p.get("houseOffValue", "")).strip().lower(), threshold

    def _register_house(self, dev):
        for ids in self.house_watch.values():
            ids.discard(dev.id)
        cfg = self._house_config(dev)
        if cfg:
            self.house_watch.setdefault(cfg[0], set()).add(dev.id)

    def _house_off(self, dev):
        """True if the chosen device says mains is off, False if on, None if unknown."""
        cfg = self._house_config(dev)
        if not cfg:
            return None
        hid, state, mode, off_value, threshold = cfg
        try:
            value = indigo.devices[hid].states.get(state)
        except KeyError:
            return None
        if value is None:
            return None
        if mode == "below":
            try:
                number = float(value)
            except (TypeError, ValueError):
                return None
            was_off = (self.runtime.get(dev.id) or {}).get("house")
            # once off, it must climb back past the threshold plus a margin, so a
            # reading hovering at the threshold doesn't flip it on and off
            return number < (threshold + HOUSE_HYSTERESIS if was_off else threshold)
        return str(value).strip().lower() == off_value

    def _house_turns_on(self, dev, house):
        return bool(house) and dev.pluginProps.get("houseOffTurnsOn", True)

    def deviceUpdated(self, origDev, newDev):
        super().deviceUpdated(origDev, newDev)
        for mid in list(self.house_watch.get(newDev.id, ())):
            try:
                self._house_check(indigo.devices[mid])
            except KeyError:
                continue

    def _house_check(self, dev, render=True):
        rt = self.runtime.get(dev.id)
        if rt is None:
            return
        off = self._house_off(dev)
        was = rt["house"]
        if off is None and was is not None:
            # an unreadable value (e.g. the UPS briefly "unavailable") isn't new
            # information: keep the last known state rather than forgetting a cut
            return
        rt["house"] = off
        if off == was:
            return
        now = datetime.now(timezone.utc)
        if was is not None and off is not None:      # a real transition, not start-up
            rt["ups_samples"], rt["ups_fired"] = [], set()
            if off:
                self.logger.warning(f"{dev.name}: house power lost")
                self._fire_simple("housePowerLost", dev)
                self._hist_start(dev, now, "house")
                self.next_poll = 0                     # see if the operator knows yet
                self._device_snapshot(dev, rt)
            else:
                open_e = next((e for e in self._hist(dev) if e["end"] is None and e["source"] == "house"), None)
                dur = ""
                if open_e:
                    dur = " after " + self._duration((now - datetime.fromisoformat(open_e["start"])).total_seconds())
                self.logger.info(f"{dev.name}: house power restored{dur}")
                self._fire_simple("housePowerRestored", dev)
                self._schedule_device_check(dev, rt)
                self._hist_end(dev, now)
            self._save_history()
        elif was is None and off:
            # already off when the plugin started: record it if not already open
            if not any(e["end"] is None and e["source"] == "house" for e in self._hist(dev)):
                self._hist_start(dev, now, "house")
                self._save_history()
        if render and dev.id in self.runtime:
            try:
                self._update_device(indigo.devices[dev.id])
            except Exception:
                self.logger.exception(f"{dev.name}: error updating")

    def _house_states(self, dev, house, reported, provider):
        if self._house_config(dev) is None:
            return [{"key": "housePower", "value": "not set"}, {"key": "diagnosis", "value": ""}]
        pname = provider.name if provider else "The network operator"
        idno = dev.pluginProps.get("idnoContact", "").strip()
        net = describe_network(dev.pluginProps.get("distributorId", ""))
        if not idno and net and net["independent"]:
            idno = f"{net['name']} on {net['emergency']}"
        if house is None:
            text = "House power unknown (check the chosen device and state)"
        elif house:
            if reported:
                inc = reported[0].incident
                text = f"Power off at home. {pname} reports {inc.reference}"
                text += f", estimated back by {fmt_time(inc.etr)}." if inc.etr else "."
            else:
                text = (f"Power off at home, but {pname} hasn't reported a fault here yet. "
                        "Check your consumer unit")
                text += f"; if it's not tripped, contact {idno}." if idno else "; if it's not tripped, call 105."
        else:
            text = (f"Power on. {pname} reports a power cut in your area that isn't affecting you."
                    if reported else "Power on.")
        return [{"key": "housePower", "value": "unknown" if house is None else "off" if house else "on"},
                {"key": "diagnosis", "value": text}]

    def _set_on(self, dev, on, labels=("power cut", "clear")):
        dev.updateStateOnServer("onOffState", on, uiValue=labels[0] if on else labels[1])
        dev.updateStateImageOnServer(indigo.kStateImageSel.SensorTripped if on
                                     else indigo.kStateImageSel.SensorOff)

    def _fire_simple(self, event_id, dev):
        for trigger in list(self.triggers.values()):
            if trigger.pluginTypeId == event_id and \
                    trigger.pluginProps.get("deviceId", "any") in ("any", str(dev.id)):
                indigo.trigger.execute(trigger)

    # ------------------------------------------------------------------
    # Power cut history (stored in plugin prefs)
    # ------------------------------------------------------------------
    def _hist(self, dev):
        return self.history.setdefault(str(dev.id), [])

    def _hist_start(self, dev, start, source, ref=None):
        self._hist(dev).append({"start": start.isoformat(), "end": None, "source": source,
                                "refs": [ref] if ref else []})
        self._save_history()

    def _hist_add_ref(self, dev, ref):
        for e in reversed(self._hist(dev)):
            if e["end"] is None and ref not in e["refs"]:
                e["refs"].append(ref)
                self._save_history()
                return

    def _hist_end(self, dev, end, ref=None):
        for e in reversed(self._hist(dev)):
            if e["end"] is None and (ref is None or ref in e["refs"]):
                e["end"] = end.isoformat()
                self._save_history()
                return

    def _save_history(self):
        cutoff = datetime.now(timezone.utc) - timedelta(days=HISTORY_DAYS)
        for key, entries in list(self.history.items()):
            self.history[key] = [e for e in entries
                                 if e["end"] is None or datetime.fromisoformat(e["end"]) > cutoff][-200:]
        self.pluginPrefs["history"] = json.dumps(self.history)
        try:
            self.savePluginPrefs()
        except Exception:
            pass   # older Indigo: prefs are saved at shutdown

    @staticmethod
    def _duration(secs):
        mins = int(secs // 60)
        if mins < 60:
            return f"{mins}m"
        h, m = divmod(mins, 60)
        if h < 48:
            return f"{h}h {m:02d}m"
        return f"{h // 24}d {h % 24}h"

    def _history_states(self, dev):
        now = datetime.now(timezone.utc)
        year_ago = now - timedelta(days=365)
        entries = [e for e in self._hist(dev) if datetime.fromisoformat(e["start"]) > year_ago]
        if not entries:
            return [{"key": "lastPowerCut", "value": "None recorded"},
                    {"key": "lastPowerCutDuration", "value": ""},
                    {"key": "lastPowerCutMinutes", "value": 0},
                    {"key": "lastPowerCutReference", "value": ""},
                    {"key": "powerCutsLast12Months", "value": 0}] + self._reliability_states(dev)
        last = max(entries, key=lambda e: e["start"])
        start = datetime.fromisoformat(last["start"])
        end = datetime.fromisoformat(last["end"]) if last["end"] else None
        secs = ((end or now) - start).total_seconds()
        return [{"key": "lastPowerCut", "value": self._when(start)},
                {"key": "lastPowerCutDuration",
                 "value": self._duration(secs) + ("" if end else " so far")},
                {"key": "lastPowerCutMinutes", "value": int(secs // 60)},
                {"key": "lastPowerCutReference", "value": ", ".join(last["refs"])},
                {"key": "powerCutsLast12Months", "value": len(entries)}] + self._reliability_states(dev)

    def _reliability(self, dev):
        """Totals from the recorded history: this calendar year and the last 12 months."""
        now = datetime.now(timezone.utc)
        year_start = datetime(now.astimezone().year, 1, 1).astimezone()
        year_ago = now - timedelta(days=365)
        def span(entries, since):
            mins, longest, count = 0, 0, 0
            for e in entries:
                start = datetime.fromisoformat(e["start"])
                end = datetime.fromisoformat(e["end"]) if e["end"] else now
                if end <= since:
                    continue
                m = max(0, (end - max(start, since)).total_seconds() / 60)
                mins += m
                longest = max(longest, m)
                count += 1
            return {"count": count, "minutes": int(mins), "longest": int(longest),
                    "average": int(mins / count) if count else 0}
        hist = self._hist(dev)
        return span(hist, year_start), span(hist, year_ago)

    def _reliability_states(self, dev):
        year, last12 = self._reliability(dev)
        avail = 100.0 - last12["minutes"] / (365 * 24 * 60) * 100
        return [{"key": "powerCutsThisYear", "value": year["count"]},
                {"key": "minutesOffThisYear", "value": year["minutes"]},
                {"key": "minutesOffLast12Months", "value": last12["minutes"], "uiValue": self._duration(last12["minutes"] * 60)},
                {"key": "longestPowerCutMinutes", "value": last12["longest"], "uiValue": self._duration(last12["longest"] * 60)},
                {"key": "averagePowerCutMinutes", "value": last12["average"]},
                {"key": "supplyAvailability", "value": round(avail, 4), "uiValue": f"{avail:.3f}%"}]

    def menuReliabilityReport(self):
        monitors = [indigo.devices[i] for i in list(self.runtime) if i in indigo.devices]
        if not monitors:
            self.logger.info("No power cut monitors set up yet")
            return
        for dev in monitors:
            year, last12 = self._reliability(dev)
            src = "house power" if self._house_config(dev) else "operator-reported cuts at your address"
            self.logger.info(f"{dev.name} reliability (from {src}):")
            self.logger.info(f"   this year: {year['count']} power cut(s), {self._duration(year['minutes'] * 60)} without power")
            self.logger.info(f"   last 12 months: {last12['count']} power cut(s), {self._duration(last12['minutes'] * 60)} in total, "
                             f"longest {self._duration(last12['longest'] * 60)}, average {self._duration(last12['average'] * 60)}, "
                             f"supply available {100.0 - last12['minutes'] / (365 * 24 * 60) * 100:.3f}% of the time")
            for e in sorted(self._hist(dev), key=lambda e: e["start"], reverse=True)[:10]:
                start = datetime.fromisoformat(e["start"])
                end = datetime.fromisoformat(e["end"]) if e["end"] else None
                dur = self._duration(((end or datetime.now(timezone.utc)) - start).total_seconds()) + ("" if end else " so far")
                self.logger.info(f"     {self._when(start):>18}  {dur:>10}  {', '.join(e['refs'])}")

    def _fire(self, event_id, dev, planned):
        for trigger in list(self.triggers.values()):
            if trigger.pluginTypeId != event_id:
                continue
            p = trigger.pluginProps
            if p.get("deviceId", "any") not in ("any", str(dev.id)):
                continue
            if planned and event_id in ("powerCutStarted", "powerRestored") and not p.get("includePlanned", False):
                continue
            indigo.trigger.execute(trigger)


    # ------------------------------------------------------------------
    # Grid Intensity Monitor
    # ------------------------------------------------------------------
    def _source(self, dev, rt, name, fn):
        """Run one data source; log its first failure and its recovery only."""
        try:
            result = fn()
        except GridDataError as exc:
            if name not in rt["failing"]:
                rt["failing"].add(name)
                self.logger.warning(f"{dev.name}: {name} unavailable ({exc}); keeping last values")
            else:
                self.logger.debug(f"{dev.name}: {name} still unavailable: {exc}")
            return None
        if name in rt["failing"]:
            rt["failing"].discard(name)
            self.logger.info(f"{dev.name}: {name} is back")
        return result

    def _update_grid(self, dev, rt):
        p = dev.pluginProps
        raw = p.get("postcode", "").strip()
        oc = outward_code(raw)
        states = []
        now = datetime.now(timezone.utc)

        strict = bool(oc) and rt.get("regional_ok") == oc
        cur = self._source(dev, rt, "carbon intensity", lambda: self.grid.current(oc, fallback=not strict))
        if cur and cur["regional"]:
            rt["regional_ok"] = oc
        if cur:
            if oc and not cur["regional"]:
                if rt["warned"] != oc:
                    self.logger.warning(f"{dev.name}: regional data for {oc} unavailable, using national")
                    rt["warned"] = oc
            else:
                rt["warned"] = ""
            if cur["intensity"] is not None:
                states.append({"key": "currentIntensity", "value": round(cur["intensity"]),
                               "uiValue": f"{cur['intensity']:.0f} gCO2/kWh"})
            states += [{"key": "currentIntensityIndex", "value": cur["index"] or "unknown"},
                       {"key": "currentRegion", "value": cur["region"]}]

            if p.get("enableGeneration", True) and cur["mix"]:
                perc = {}
                for f in cur["mix"]:
                    fuel = str(f.get("fuel", "")).lower()
                    try:
                        perc[fuel] = float(f.get("perc", 0))
                    except (TypeError, ValueError):
                        continue
                for fuel, key in GRID_FUELS.items():
                    if fuel in perc:
                        states.append({"key": key, "value": round(perc[fuel], 1)})
                renew = sum(perc.get(f, 0) for f in ("solar", "wind", "hydro"))
                fossil = sum(perc.get(f, 0) for f in ("gas", "coal"))
                states += [{"key": "currentRenewables", "value": round(renew, 1)},
                           {"key": "currentFossil", "value": round(fossil, 1)}]

        if p.get("enableForecast", True):
            fc = self._source(dev, rt, "forecast", lambda: self.grid.forecast(oc, fallback=not strict))
            if fc:
                upcoming = [x for x in fc if x["from"] > now]
                low = next((x for x in upcoming if x["forecast"] < LOW_INTENSITY), None)
                day = [x["forecast"] for x in fc if x["from"] <= now + timedelta(hours=24)]
                compact = [{"time": x["from"].astimezone().strftime("%Y-%m-%d %H:%M"),
                            "intensity": int(x["forecast"]), "index": x["index"]} for x in fc]
                states += [
                    {"key": "forecastNextLowIntensity",
                     "value": low["from"].astimezone().strftime("%Y-%m-%d %H:%M") if low else "None in next 48h"},
                    {"key": "forecastData", "value": json.dumps(compact, separators=(",", ":"))},
                ]
                if day:
                    states.append({"key": "today24hAvgIntensity", "value": round(sum(day) / len(day), 1)})
                states += self._trend_states(cur, upcoming)
                states += self._window_states(dev, fc, now)

        elexon = p.get("enableElexon", True)
        if elexon:
            pr = self._source(dev, rt, "Elexon system price", self.grid.prices)
            if pr:
                states += [{"key": "currentPrice", "value": round(pr["price"], 2),
                            "uiValue": f"£{pr['price']:.2f}/MWh"},
                           {"key": "today24hAvgPrice", "value": round(pr["avg_price"], 2)}]
            dm = self._source(dev, rt, "Elexon demand", self.grid.demand)
            if dm:
                states += [{"key": "currentDemand", "value": round(dm["demand"], 2)},
                           {"key": "today24hAvgDemand", "value": round(dm["avg_demand"], 2)}]
            fi = self._source(dev, rt, "Elexon generation", self.grid.fuelinst)
            if fi:
                states += [{"key": "currentGeneration", "value": round(fi["generation"], 2)},
                           {"key": "currentTransfers", "value": round(fi["transfers"], 2)},
                           {"key": "currentPumpedStorage", "value": round(fi["pumped"], 2)}]
                states += [{"key": GRID_COUNTRIES[c], "value": round(v, 2)}
                           for c, v in fi["countries"].items() if c in GRID_COUNTRIES]
            mk = self._source(dev, rt, "Elexon market price", self.grid.market_price)
            if mk:
                states.append({"key": "marketPrice", "value": round(mk["price"], 2),
                               "uiValue": f"£{mk['price']:.2f}/MWh"})
            # currentBatteryStorage: no public feed found yet; state kept, left unchanged

        if p.get("enableWarnings", True):
            notices = self._source(dev, rt, "grid warnings", self.grid.warnings)
            if notices is not None:
                states += self._warning_states(dev, rt, notices, now)

        states += [{"key": "elexonEnabled", "value": bool(elexon)},
                   {"key": "lastUpdate", "value": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}]
        self._format_grid_states(states)
        dev.updateStatesOnServer(states)
        self._grid_triggers(dev, rt, {s["key"]: s["value"] for s in states})

    @staticmethod
    def _format_grid_states(states):
        """Give every numeric state a tidy display value (Indigo otherwise shows
        float artefacts such as 78.09999999999999)."""
        pct = set(GRID_FUELS.values()) | {"currentRenewables", "currentFossil"}
        gw = set(GRID_COUNTRIES.values()) | {"currentDemand", "currentGeneration", "currentTransfers",
                                             "currentPumpedStorage", "today24hAvgDemand"}
        gco2 = {"today24hAvgIntensity", "bestWindowAverage", "forecastNextIntensity"}
        money = {"today24hAvgPrice"}
        for s in states:
            v = s.get("value")
            if "uiValue" in s or isinstance(v, bool) or not isinstance(v, (int, float)):
                continue
            k = s["key"]
            if k in pct:
                s["value"], s["uiValue"] = round(v, 1), f"{v:.1f}%"
            elif k in gw:
                s["value"], s["uiValue"] = round(v, 2), f"{v:.2f} GW"
            elif k in gco2:
                s["value"], s["uiValue"] = round(v, 1), f"{v:.0f} gCO2/kWh"
            elif k in money:
                s["value"], s["uiValue"] = round(v, 2), f"£{v:.2f}/MWh"

    def _grid_triggers(self, dev, rt, new):
        """Edge-triggered: each event fires once when its condition becomes true."""
        prev = rt["prev"]
        cur = {
            "intensity": new.get("currentIntensity", prev.get("intensity")),
            "index": new.get("currentIntensityIndex", prev.get("index")),
            "price": new.get("currentPrice", prev.get("price")),
            "market": new.get("marketPrice", prev.get("market")),
            "renewables": new.get("currentRenewables", prev.get("renewables")),
            "windowNow": new.get("bestWindowNow", prev.get("windowNow")),
            "warningActive": new.get("gridWarningActive", prev.get("warningActive")),
        }
        rt["prev"] = cur
        if not prev:
            rt["_issued_this_update"] = False
            return   # first reading after start: baseline only

        def crossed_below(key, th):
            return prev.get(key) is not None and cur[key] is not None and prev[key] >= th > cur[key]

        def crossed_above(key, th):
            return prev.get(key) is not None and cur[key] is not None and prev[key] <= th < cur[key]

        for trigger in list(self.triggers.values()):
            tp = trigger.pluginProps
            if str(tp.get("deviceId", "")) != str(dev.id):
                continue
            kind = trigger.pluginTypeId
            try:
                th = float(tp.get("threshold", 0))
            except (TypeError, ValueError):
                th = 0.0
            fire = False
            if kind == "intensityBelowThreshold":
                fire = crossed_below("intensity", th)
            elif kind == "intensityAboveThreshold":
                fire = crossed_above("intensity", th)
            elif kind == "priceBelowThreshold":
                fire = crossed_below("market" if tp.get("priceSource") == "market" else "price", th)
            elif kind == "bestWindowStarted":
                fire = bool(cur["windowNow"]) and not prev.get("windowNow")
            elif kind == "gridWarningStarted":
                fire = bool(cur["warningActive"]) and not prev.get("warningActive")
            elif kind == "gridWarningIssued":
                fire = bool(rt.get("_issued_this_update"))
            elif kind == "renewablesAboveThreshold":
                fire = crossed_above("renewables", th)
            elif kind == "intensityIndexChanged":
                target = tp.get("targetIndex", "any")
                fire = (prev.get("index") and cur["index"] != prev["index"]
                        and target in ("any", cur["index"]))
            if fire:
                self.logger.debug(f"{dev.name}: firing {trigger.name}")
                indigo.trigger.execute(trigger)
        rt["_issued_this_update"] = False

    @staticmethod
    def _when(dt):
        """'14:30' today, 'Tomorrow 14:30', else 'Mon 15 Dec 14:30' (local)."""
        if not dt:
            return ""
        local = dt.astimezone()
        today = datetime.now().date()
        if local.date() == today:
            return local.strftime("%H:%M")
        if local.date() == today + timedelta(days=1):
            return "Tomorrow " + local.strftime("%H:%M")
        return local.strftime("%a %d %b %H:%M")

    @staticmethod
    def _trend_states(cur, upcoming):
        if not upcoming:
            return []
        nxt = upcoming[0]["forecast"]
        trend = ""
        if cur and cur.get("intensity") is not None:
            diff = nxt - cur["intensity"]
            # ignore jitter: 5 g or 5%, whichever is larger
            band = max(5.0, abs(cur["intensity"]) * 0.05)
            trend = "rising" if diff > band else "falling" if diff < -band else "steady"
        return [{"key": "forecastNextIntensity", "value": round(nxt)},
                {"key": "intensityTrend", "value": trend}]

    def _window_settings(self, props):
        try:
            hours = min(24.0, max(0.5, float(props.get("bestWindowHours", 3) or 3)))
        except (TypeError, ValueError):
            hours = 3.0
        try:
            within = min(48.0, max(hours, float(props.get("bestWindowWithin", 24) or 24)))
        except (TypeError, ValueError):
            within = 24.0
        return hours, within

    def _window_states(self, dev, fc, now):
        hours, within = self._window_settings(dev.pluginProps)
        best = best_window(fc, hours, within, now)
        horizon = max((p["to"] for p in fc), default=None)
        reach = f" (forecast reaches {self._when(horizon)})" if horizon and horizon < now + timedelta(hours=within) else ""
        if not best:
            return [{"key": "bestWindowStart", "value": ""}, {"key": "bestWindowEnd", "value": ""},
                    {"key": "bestWindowAverage", "value": 0}, {"key": "bestWindowNow", "value": False},
                    {"key": "bestWindowStartsIn", "value": 0, "uiValue": ""},
                    {"key": "bestWindowSummary", "value": f"Not enough forecast for {hours:g}h{reach}"}]
        mins = int((best["start"] - now).total_seconds() // 60)
        inside = best["start"] <= now < best["end"]
        summary = (f"Cleanest {hours:g}h: {self._when(best['start'])} to {self._when(best['end'])}, "
                   f"avg {best['average']:.0f} g{reach}")
        return [{"key": "bestWindowStart", "value": self._when(best["start"])},
                {"key": "bestWindowEnd", "value": self._when(best["end"])},
                {"key": "bestWindowAverage", "value": round(best["average"], 1)},
                {"key": "bestWindowNow", "value": inside},
                {"key": "bestWindowStartsIn", "value": max(mins, 0),
                 "uiValue": "now" if inside else f"{max(mins, 0)} min"},
                {"key": "bestWindowSummary", "value": summary}]

    def _warning_states(self, dev, rt, notices, now):
        keys = {(n["start"], n["end"]) for n in notices}
        if rt["notices"] is not None:
            for n in notices:
                if (n["start"], n["end"]) not in rt["notices"]:
                    rt["_issued_this_update"] = True
                    sf = f", shortfall {n['shortfall']} MW" if n["shortfall"] else ""
                    self.logger.info(f"{dev.name}: NESO {n['type']} for {self._when(n['start'])} "
                                     f"to {self._when(n['end'])}{sf}")
        rt["notices"] = keys
        active = [n for n in notices if n["start"] <= now < n["end"]]
        upcoming = [n for n in notices if n["start"] > now]
        n = (active or upcoming or [None])[0]
        if not n:
            summary = "None"
        else:
            sf = f", shortfall {n['shortfall']} MW" if n["shortfall"] else ""
            prefix = "In force" if active else "Upcoming"
            summary = f"{prefix}: {n['type']} {self._when(n['start'])} to {self._when(n['end'])}{sf}"
            if len(notices) > 1:
                summary += f" (+{len(notices) - 1} more)"
        return [{"key": "gridWarningActive", "value": bool(active)},
                {"key": "gridWarningUpcoming", "value": bool(upcoming)},
                {"key": "gridWarningType", "value": n["type"] if n else ""},
                {"key": "gridWarningStart", "value": self._when(n["start"]) if n else ""},
                {"key": "gridWarningEnd", "value": self._when(n["end"]) if n else ""},
                {"key": "gridWarningShortfall", "value": (n["shortfall"] or 0) if n else 0},
                {"key": "gridWarningSummary", "value": summary}]

    def findCleanestTime(self, action, dev=None):
        """Work out the cleanest window and write it to a variable as JSON."""
        try:
            dev = indigo.devices[int(action.props.get("deviceId", 0))]
            var_id = int(action.props.get("variableId", 0))
        except (KeyError, TypeError, ValueError):
            self.logger.error("Find Cleanest Time: check the device and variable settings")
            return
        hours, within = self._window_settings({"bestWindowHours": action.props.get("hours", 3),
                                               "bestWindowWithin": action.props.get("within", 24)})
        try:
            fc = self.grid.forecast(outward_code(dev.pluginProps.get("postcode", "")))
        except GridDataError as exc:
            self.logger.error(f"Find Cleanest Time: forecast unavailable ({exc})")
            return
        best = best_window(fc, hours, within)
        if best:
            value = json.dumps({"start": best["start"].astimezone().strftime("%Y-%m-%d %H:%M"),
                                "end": best["end"].astimezone().strftime("%Y-%m-%d %H:%M"),
                                "average": round(best["average"], 1), "hours": hours})
            self.logger.info(f"Cleanest {hours:g}h within {within:g}h: {self._when(best['start'])} to "
                             f"{self._when(best['end'])}, average {best['average']:.0f} gCO2/kWh")
        else:
            value = ""
            self.logger.info(f"Find Cleanest Time: the forecast doesn't cover {hours:g} hours yet")
        if var_id:
            indigo.variable.updateValue(var_id, value=value)

    def forceUpdate(self, action, dev=None):
        try:
            dev_id = int(action.props.get("deviceId", 0))
        except (TypeError, ValueError):
            dev_id = 0
        if dev_id in self.grid_rt:
            self.grid_rt[dev_id]["next"] = 0
        else:
            self.logger.error("Force Update: choose a Grid Intensity Monitor device")

    def getForecast(self, action, dev=None):
        """Write the next N hours of forecast to a variable (same format as Grid Intensity)."""
        try:
            dev = indigo.devices[int(action.props.get("deviceId", 0))]
            hours = int(action.props.get("hoursAhead", 24))
            var_id = int(action.props.get("variableId", 0))
        except (KeyError, TypeError, ValueError):
            self.logger.error("Get Forecast Data: check the device, hours and variable settings")
            return
        try:
            fc = self.grid.forecast(outward_code(dev.pluginProps.get("postcode", "")))
        except GridDataError as exc:
            self.logger.error(f"Get Forecast Data: forecast unavailable ({exc})")
            return
        now = datetime.now(timezone.utc)
        end = now + timedelta(hours=hours)
        rows = [{"time": x["from"].astimezone().strftime("%Y-%m-%d %H:%M"),
                 "intensity": str(int(x["forecast"]))} for x in fc if now <= x["from"] <= end]
        if var_id:
            indigo.variable.updateValue(var_id, value=str(rows))
            self.logger.info(f"Stored {len(rows)} forecast periods in variable {indigo.variables[var_id].name}")

    # ------------------------------------------------------------------
    # Actions and menus
    # ------------------------------------------------------------------
    def actionRefreshNow(self, action, dev=None):
        self.next_poll = 0

    def actionControlUniversal(self, action, dev):
        if action.deviceAction == indigo.kUniversalAction.RequestStatus:
            if dev.id in self.gas_rt:
                self.next_gas_poll = 0
            elif dev.id in self.grid_rt:
                self.grid_rt[dev.id]["next"] = 0
            else:
                self.next_poll = 0

    def menuRefreshAll(self):
        self.logger.info("Updating all devices now")
        self.next_poll = 0
        self.next_gas_poll = 0
        for rt in self.grid_rt.values():
            rt["next"] = 0

    def menuToggleDebug(self):
        self.debug = not self.debug
        self.pluginPrefs["showDebugInfo"] = self.debug
        self.logger.info(f"Debug logging {'enabled' if self.debug else 'disabled'}")

    def menuLogNearby(self):
        now = datetime.now(timezone.utc)
        monitors = list(self._monitors())
        if not monitors:
            self.logger.info("No power cut monitors set up yet")
            return
        for dev in monitors:
            feed = self.feeds.get(self._provider_id(dev.pluginProps))
            if not feed or not feed["ok"]:
                self.logger.info(f"{dev.name}: no feed data yet")
                continue
            matches = match_incidents(feed["incidents"], self._watch_for(dev), now)
            if not matches:
                self.logger.info(f"{dev.name}: nothing in the feed near {dev.pluginProps.get('homePostcode')}")
                continue
            self.logger.info(f"{dev.name}: {len(matches)} incident(s) in range")
            for m in matches:
                _, d = self._distance_for(dev, m.nearest_km)
                inc = m.incident
                self.logger.info(f"   {inc.reference}  {m.state}  {'counts' if m.counts else 'nearby only'}  "
                                 f"{inc.nature} ({self._level(inc) or 'level unknown'})  {d}  "
                                 f"{inc.customers} customers  ETR {fmt_time(inc.etr) or 'n/a'}  - {inc.stage_message}")
