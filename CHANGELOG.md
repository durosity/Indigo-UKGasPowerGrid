# Changelog

Versions follow the Indigo Plugin Store format (max 8 characters), e.g. `1.00.0`.

## 1.02.2 (2026-12-18)

- Fixed: the UPS *Charge state* and *Runtime state* menus didn't fill in after choosing a UPS. Choosing one now lists its states and picks sensible defaults (`batteryCharge` if it has it, and its runtime state if it reports one, otherwise "estimate from the charge").

## 1.02.1 (2026-12-18)

- **Tidier settings.** The Power Cut Monitor's optional features are now in sections that open with a tick: *House power detection* (including the device check), *UPS runtime*, *Calendar & reminders*, and *Weather warnings & street works*. A new monitor shows 8 settings instead of 34. Sections already in use open automatically, and switching a section off switches that feature off. The Gas Works Monitor's calendar settings work the same way.
- The settings now run top to bottom: location and network, planned work, house power, UPS, calendar, then weather and street works.

## 1.02.0 (2026-12-18)

**Power Cut Monitor**
- *Met Office weather warnings* that name your council area (taken from your postcode). New states: `weatherWarning`, `weatherWarningActive`, `weatherWarningLevel`, `weatherWarningTypes`, `weatherWarningStart`, `weatherWarningEnd`, `weatherWarningSummary`. New triggers: Met Office Warning Issued and Met Office Warning Comes Into Force, each filterable by level and hazard.
- *Spoken summary* (`announcement`), a sentence or two ready for HomePod or a notification. For example: "The power is off at home, and Northern Powergrid hasn't reported a fault for your area yet. Check your consumer unit, then call GTC on 0800 032 6990." The Gas Works Monitor has one too.
- *Restoration countdown* (`restorationCountdown`, e.g. "1 hour 25 minutes"), refreshed every minute between feed checks.
- *UPS runtime against the restoration estimate.* Uses the UPS's reported runtime, or estimates it from how fast its charge falls. New states: `upsCharge`, `upsRuntimeMinutes`, `upsLastsUntilRestoration`, `upsShortfallMinutes`, `upsStatus`. New triggers: UPS Won't Last Until Power Returns (with a safety margin) and UPS Runtime Low. These are meant for shutting things down cleanly.
- *Device check after power returns.* When the power goes, the plugin notes which devices were healthy and talking regularly. A set time after it returns, it nudges any that are silent or in error with a status request, then reports those still missing. New states: `devicesNotRecovered`, `devicesNotRecoveredList`, `deviceCheckStatus`. New trigger: Devices Not Back After Power Cut. Devices can be ignored by name.
- *Reliability report.* New states: `powerCutsThisYear`, `minutesOffThisYear`, `minutesOffLast12Months`, `longestPowerCutMinutes`, `averagePowerCutMinutes`, `supplyAvailability`. New menu item: *Log Power Supply Reliability Report*.

**Both monitors**
- *Planned works into your calendar* via the Calendars & Reminders plugin: an event, and optionally a reminder a set number of hours before (default 12). Each job is added once.

## 1.01.0 (2026-12-18)

Combines 1.00.8 (Gas Works Monitor) and 1.00.9 (all of Great Britain), plus:

**Electricity North West and SP Energy Networks confirmed against real data**
- **SP Energy Networks:** status, planned flag, voltage, postcode sectors and affected-area outlines all confirmed. Unplanned records left "Awaiting" more than 12 hours past their restoration estimate are treated as stale, because some are never closed.
- **Electricity North West:** its national-format dataset is restricted to government bodies and utilities, so the plugin now uses its two *Open* datasets (Live Incidents and Future Planned Supply Interruptions), which a free key can read. Live faults give a map point but no postcodes or voltage. As an approximation, faults with 250 or more customers off are treated as high-voltage scale. Planned work publishes whole days, not times.

**"Inside the affected area" matching**
- Where an operator publishes outlines of affected areas (SP Energy Networks for faults and planned work, Electricity North West for planned work), a monitor whose home is inside one counts as affected, whatever the postcode or radius. `matchedBy` reads "Inside the affected area".
- Published postcode *sectors* (e.g. "SY21 0") match homes in that sector: high-voltage faults count, low-voltage ones show as nearby.


**Street works from DfT Street Manager** (optional, England)
- A separate receiver (`streetworks-receiver/`, with setup instructions) takes Street Manager's open data and keeps the latest state of every gas and electricity works permit.
- **Gas Works Monitor:** adds every gas network's permits near you, with exact positions and dates, alongside Northern Gas Networks' posts. This includes independent networks such as GTC. New state `nearestSource` says where each item came from.
- **Power Cut Monitor:** new states `electricWorksNearby`, `electricEmergencyWorks`, `electricSupplyWorks`, `electricWorksCount`, `electricWorksSummary` and `electricWorksList`, for electricity network works within a separate *Electricity street works within* distance (default 0.5). New trigger: Electricity Street Works Nearby (optionally emergency and urgent only). These never turn the device on.
- Plugin setting *Street works store* gives the store's location. If it isn't there, street works are skipped.

## 1.00.9 (2026-12-18)

**Power Cut Monitor: all of Great Britain**
- New operators, each checked against its live feed:
  - **UK Power Networks** (London, East, South East): open data, no key. Voltage comes from its National Energy Outage dataset.
  - **National Grid** (Midlands, South Wales, South West): open data, no key.
  - **SSEN** (North of Scotland, Southern England): the feed behind SSEN's power cut map, no key. It isn't a documented open data product, so it could change.
  - **Electricity North West** and **SP Energy Networks**: need a free API key each, set in the plugin settings. They use the industry's National Energy Outage format. Their parsers are built from the datasets' published field lists and still need confirming against real records with a key.
- **Automatic operator** (now the default for new monitors) picks your regional operator from your supply number. On an independent network (e.g. GTC), choose the regional operator for your area instead. Existing monitors keep their chosen operator.
- Warnings when the chosen operator doesn't match your supply number, or needs a key that isn't set.

## 1.00.8 (2026-12-18)

**Gas Works Monitor** (new device)
- Watches the incidents, emergency repairs and planned mains upgrades that Northern Gas Networks posts for its region (North East, Cumbria and most of Yorkshire), and reports anything within your chosen radius.
- Locations are read from each post's title, or from a postcode in the post, and looked up on OpenStreetMap. Lookups are limited to NGN's region and cached, so each place is only looked up once. The `nearestPrecision` state says whether a location is known to street or only town level.
- Works windows are read from dates written in each post. A loss of supply is only flagged when a post describes one and doesn't also say supplies are unaffected.
- Turns on for emergency repairs, incidents and supply interruptions nearby. Planned upgrades are shown in states, and can optionally turn it on too.
- Triggers: Gas Works Announced Nearby, Gas Supply Interruption Nearby, Planned Gas Works Starting Soon.
- Menu: *Log Gas Works Near Each Monitor*. Setting: how often to check (default 30 minutes).
- These are news posts, usually a few a month across NGN's whole region, not a live status feed.

## 1.00.7 (2026-12-14)

**Power Cut Monitor**
- *House power from a number.* "Mains is off when state" can now be *Is below a number* as well as *Equals a value*, e.g. a UPS's input voltage below 200. Once off, the reading must rise 5 above the threshold to count as back on, so a sagging supply can't flap the device. Use the UPS's *input* voltage, not its output voltage, which the UPS keeps up during a cut.
- An unreadable house power value (e.g. the UPS briefly reporting "unavailable") no longer clears a power cut in progress. The last known state is kept, so House Power Restored still fires and the history entry closes properly.
- Grid Intensity Monitor numbers now display tidily (e.g. `78.1%`, `0.88 GW`, `£137.18/MWh`) instead of float artefacts like `78.09999999999999`.
- Fixed the *Supply number starts with* menu. Its "Not set" option used an empty ID, which Indigo rejects ("UI dynamic list function returned illegal ID string"), so the menu fell back to the first operator and logged false warnings. If yours shows 10 without you choosing it, set it again.

## 1.00.6 (2026-12-14)

- Renamed **UK Gas & Power Grid** (plugin ID `com.durosity.indigoplugin.ukgaspowergrid`), ahead of planned gas network monitoring. It replaces UK Power Grid; see the README for moving across. No functional changes from 1.00.5.

## 1.00.5 (2026-12-14)

**Power Cut Monitor**
- *Supply number.* New setting for the first two digits of your electricity supply number (MPAN), e.g. 15 for Northern Powergrid or 27 for GTC. It identifies exactly which network your home is on, including independent networks (IDNOs) on new-build estates. New states: `networkOperator`, `networkType` and `emergencyNumber`. When your house power is off and unreported, the diagnosis names the right operator and number automatically (*Who to call* still overrides it). Only the two digits are stored.
- *Substation matching.* With a free Northern Powergrid API key in the plugin settings, the monitor finds the distribution substation serving your home and the upstream site feeding it. New states: `substation` and `upstreamSite`. Any fault in your substation's area counts, and so does a high-voltage fault anywhere fed from the same upstream site, even if no postcode near you is listed. This follows the actual network rather than distance. Lookups are cached: home once a day, each incident once. Without a key, nothing changes.
- `matchedBy` can now read "Your substation area" or "High-voltage fault upstream".

## 1.00.4 (2026-12-14)

**Grid Intensity Monitor**
- *Cleanest window finder.* Finds the lowest-carbon run of a set length (default 3 hours) within a look-ahead (default 24 hours). New states: `bestWindowStart`, `bestWindowEnd`, `bestWindowAverage`, `bestWindowStartsIn`, `bestWindowNow` and `bestWindowSummary`. New trigger: Cleanest Window Started. New action: Find Cleanest Time, which writes JSON to a variable for any length, e.g. a one-off 2-hour wash.
- *Trend.* New `forecastNextIntensity` and `intensityTrend` states (rising, falling or steady; small changes are ignored).
- *Wholesale market price.* New `marketPrice` state (market index price, £/MWh), which tracks the spot price more closely than the system price. Price Below Threshold can now use either price; existing triggers keep using the system price.
- *Grid warnings.* NESO Electricity Margin Notices and other supply-shortage warnings, with superseded and cancelled notices handled. New states: `gridWarningActive`, `gridWarningUpcoming`, `gridWarningType`, `gridWarningStart`, `gridWarningEnd`, `gridWarningShortfall` and `gridWarningSummary`. New triggers: Grid Warning Issued and Grid Warning Period Started. They can be switched off in the device settings.

**Power Cut Monitor**
- *House power detection.* Point a monitor at any device state that knows when your mains supply drops, such as a UPS "on battery" state. The plugin reacts the instant it changes and checks the operator feed straight away, then every 2 minutes while you're off. A `diagnosis` state says whether the cut has been reported, or suggests checking your consumer unit and who to call. That's handy on an IDNO estate (e.g. "contact GTC on 0800 032 6990"). When set, house power decides whether the device is on, because operator listings can lag behind restoration. New states: `housePower` and `diagnosis`. New triggers: House Power Lost and House Power Restored.
- *History.* New states `lastPowerCut`, `lastPowerCutDuration`, `lastPowerCutMinutes`, `lastPowerCutReference` and `powerCutsLast12Months`. With house detection, the history records real outages at home, tagged with any operator reference. Without it, the history records unplanned incidents affecting you. It's stored in the plugin preferences and kept for about 13 months.
- *Planned Work Starting Soon* trigger: fires once per planned job affecting you, a set number of minutes before it starts.

## 1.00.3 (2026-12-14)

**Power Cut Monitor**
- Low-voltage faults found only by radius no longer turn the device on or fire power cut triggers. A low-voltage fault only affects the streets fed by one local substation, so a fault a few streets away can't reach you. These now appear in new `nearbyPowerCut`, `nearbyCount` and `nearbySummary` states, and in the status (e.g. "No power cuts here (1 nearby, closest 0.8 mi)").
- High-voltage and "Large Area" faults within the radius still turn the device on, as do any faults at your postcode or a watched postcode.
- New `networkLevel` state (Low voltage / High voltage). `matchedBy` can now read "High-voltage fault within radius".

**Grid Intensity Monitor**
- Once a device has received regional data, a brief regional outage now keeps the last values instead of switching to national figures for one update. The switch could jump intensity sharply and fire threshold or index triggers falsely.

## 1.00.2 (2026-12-14)

First release (as UK Power Grid). It replaced the Grid Intensity plugin and adds power cut monitoring.

**Grid Intensity Monitor** (carried over with identical device type and state IDs)
- Regional intensity now works. Grid Intensity read an "actual" figure that regional data doesn't have, so it always showed 0. Regional data now uses the half-hour forecast.
- The forecast now covers the full window ahead. Grid Intensity only fetched the current half-hour, so the next low-intensity period and the 24h average are now meaningful.
- The generation mix is regional when a postcode is set (national otherwise).
- Elexon data now populates. Price, demand, generation, net transfers, all six interconnector groups, pumped storage and the 24h average price and demand were never filled in by 1.00.x, because the endpoints it used were wrong or retired. Battery storage stays blank because no public feed was found.
- Number states now hold numbers rather than text.
- Threshold triggers fire once when the threshold is crossed, and Intensity Index Changed only fires on a real change.
- The Force Update and Get Forecast Data actions now run (they had no callback in 1.00.x). Forecast times are now local time.
- The postcode field accepts a full postcode or just its first part.
- Each data source logs its first failure and its recovery, instead of logging on every update.

**Power Cut Monitor** (new)
- Northern Powergrid live power cuts, matched by home postcode, extra watched postcodes and radius (miles or km).
- Unplanned cuts, planned work in progress and upcoming planned work tracked separately.
- Triggers: power cut started, power restored, restoration time changed, planned work announced.
- Provider framework ready for other UK network operators.

**Testing**
- `tests/run_harness.py` runs both device types against a fake Indigo, with a saved Northern Powergrid snapshot and the live grid APIs.
- `tests/run_grid_live.py` smoke-tests every grid data source.
