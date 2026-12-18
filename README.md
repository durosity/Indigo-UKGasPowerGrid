# UK Gas & Power Grid for Indigo

Live data about the electricity and gas networks where you live, in [Indigo](https://www.indigodomo.com):

- **Grid Intensity Monitor**: regional carbon intensity, generation mix, the intensity forecast, plus Elexon system price, demand, generation and interconnector flows. Use it to run appliances, EV charging or heating when the grid is cleanest or cheapest.
- **Power Cut Monitor**: live power cuts and planned work near your home, from your network operator's open data, with triggers for when the power goes off and comes back.
- **Gas Works Monitor**: gas incidents, emergency repairs and planned works near your home.

UK Gas & Power Grid replaces the **UK Power Grid** and **Grid Intensity** plugins. See [Moving from an earlier plugin](#moving-from-an-earlier-plugin).

## Grid Intensity Monitor

| Group | States |
| --- | --- |
| Intensity | `currentIntensity` (gCO2/kWh), `currentIntensityIndex` (very low to very high), `currentRegion` |
| Generation mix (%) | `currentBiomass`, `currentCoal`, `currentImports`, `currentGas`, `currentNuclear`, `currentOther`, `currentHydro`, `currentSolar`, `currentWind`, `currentRenewables` (solar + wind + hydro), `currentFossil` (gas + coal) |
| Elexon | `currentPrice` (system price, £/MWh), `currentDemand`, `currentGeneration`, `currentTransfers` (net interconnector imports) (GW) |
| Interconnectors (GW, + = importing) | `currentBelgium`, `currentDenmark`, `currentFrance`, `currentIreland`, `currentNetherlands`, `currentNorway`, `currentPumpedStorage`, `currentBatteryStorage` |
| Forecast | `forecastNextLowIntensity`, `forecastData` (JSON list of time, intensity, index) |
| Averages | `today24hAvgIntensity` (next 24h forecast), `today24hAvgPrice` (last 48 half-hours), `today24hAvgDemand` (last 24h) |
| Trend | `forecastNextIntensity`, `intensityTrend` (rising / falling / steady) |
| Cleanest window | `bestWindowStart`, `bestWindowEnd`, `bestWindowAverage`, `bestWindowStartsIn`, `bestWindowNow`, `bestWindowSummary` |
| Market | `marketPrice` (wholesale market index price, £/MWh) |
| Grid warnings | `gridWarningActive`, `gridWarningUpcoming`, `gridWarningType`, `gridWarningStart`, `gridWarningEnd`, `gridWarningShortfall` (MW), `gridWarningSummary` |
| Status | `lastUpdate`, `elexonEnabled` |

Notes:

- With a postcode, intensity and the generation mix are for your region. Regional intensity is the half-hour forecast; regions don't publish an "actual" figure. Without a postcode, national data is used.
- The system price is the latest half-hour Elexon has published, which usually lags by an hour or two.
- `currentBatteryStorage` is kept for compatibility but stays blank, because no public feed for it has been found yet.

**Triggers.**
- Intensity below or above a threshold.
- Intensity index changes (to any or a given level).
- Price below a threshold, using either the system or the market price.
- Renewables above a threshold.
- Cleanest Window Started.
- Grid Warning Issued.
- Grid Warning Period Started.

Threshold triggers fire **once when the threshold is crossed**, not on every update while the condition holds.

**Cleanest window.** Set a length (e.g. 3 hours for a dishwasher or EV top-up) and a look-ahead in the device. The plugin keeps the lowest-carbon run of that length up to date as the forecast changes. The forecast often reaches only 9 to 24 hours ahead, and `bestWindowSummary` says when it falls short of your look-ahead.

**Grid warnings.** When the grid is short of spare generation, NESO issues an *Electricity Margin Notice* for a time window, e.g. weekday evenings in a cold snap. The plugin tracks these, including updates and cancellations, so you can trim non-essential use or join in demand-flexibility events.

**Actions.** *Force Update (Grid Intensity)*, *Get Forecast Data* (next N hours into a variable) and *Find Cleanest Time*, which writes JSON with the start, end and average for any length into a variable.

**Settings.** Postcode (full, first part only, or blank for national), update frequency (5 to 60 minutes), switches for forecast, generation mix, Elexon data and grid warnings, and the cleanest window length and look-ahead.

## Power Cut Monitor

Covers **every regional electricity network in Great Britain**. *Automatic* picks yours from your supply number:

| Operator | Area | Supply numbers | Key needed |
| --- | --- | --- | --- |
| Northern Powergrid | North East, Yorkshire, northern Lincolnshire | 15, 23 | No (optional key adds substation matching) |
| UK Power Networks | London, East of England, South East | 10, 12, 19 | No |
| National Grid | East and West Midlands, South Wales, South West | 11, 14, 21, 22 | No |
| SSEN | North of Scotland, Southern England | 17, 20 | No |
| Electricity North West | Greater Manchester, Lancashire, Cumbria | 16 | Yes, free (log in first) |
| SP Energy Networks | Merseyside, Cheshire, North Wales, central and southern Scotland | 13, 18 | Yes, free |

Keys are set in the plugin settings, with instructions next to each field. Northern Ireland (NIE Networks) isn't covered.

What each operator publishes differs, and the plugin uses whatever is available:

- **Affected-area outlines** (SP Energy Networks; Electricity North West's planned work): if your home is inside one, you're affected, whatever the postcode or distance.
- **Postcodes** (most operators): an exact match with your postcode or a watched one counts.
- **Voltage** (most operators): high-voltage faults within your radius count; low-voltage ones elsewhere show as *nearby*.
- **Electricity North West's live faults** give only a map point and customer count, so a fault with 250 or more customers off is treated as high-voltage scale. Its planned work is published by day, without times.

The device is a sensor, so it works with HomeKit bridges. It turns on for unplanned power cuts affecting your area, and optionally for planned work too.

Each monitor watches your postcode, any extra postcodes you add, and everything within a radius you choose. What counts as affecting you:

- Any incident at your postcode or a watched postcode turns the device on.
- High-voltage or "Large Area" faults within the radius turn it on too, since they can cut supply over a wider area.
- Low-voltage faults found only by radius are shown as *nearby* (`nearbyPowerCut`, `nearbySummary`) without turning the device on, because they only affect the streets fed by one local substation. Extra postcodes help on new-build estates run by an independent network operator (IDNO, such as GTC). Faults on the main network that feed your estate show up against neighbouring streets supplied directly by the operator, even if your own postcode never appears.

**Supply number (recommended).** Choose the first two digits of the long number on your electricity bill (the 13-digit supply number or MPAN). That tells the plugin exactly which network your home is on, e.g. 15 for Northern Powergrid or 27 for GTC, an independent network common on new-build estates. It also tells the plugin who to call. Only those two digits are stored.

**Substation matching (optional).** Add a free Northern Powergrid API key in the plugin settings. To get one, sign in at northernpowergrid.opendatasoft.com, then go to Account, Portal Settings, API keys, and *Generate a new API key*; "Browse all datasets" is enough. The monitor then finds the distribution substation serving your home and the upstream site feeding it, and counts:

- any fault in your substation's area;
- any high-voltage fault fed from the same upstream site.

This works even when no postcode near you is listed. It follows Northern Powergrid's model of its own network. On an independent network, your house power detection (below) is still the final word on whether you're actually off.

**House power detection (optional).** Point the monitor at any Indigo device state that knows when your mains supply drops. Choose either *Equals a value*, e.g. a UPS "on battery" state equal to `true` or a mains-only sensor's online state, or *Is below a number*, e.g. the UPS's **input** voltage below 200. A UPS keeps its *output* voltage up during a cut, so don't use that. Numeric readings must rise 5 above the threshold to count as back on. The plugin then:

- reacts the moment that state changes;
- checks the operator feed straight away, and every 2 minutes while you're off;
- explains what's happening in `diagnosis`. That's either "Northern Powergrid reports INCD-…, estimated back by 03:00", or "not reported yet, check your consumer unit; if it's not tripped, contact …". Fill in *Who to call if not reported* with your IDNO, e.g. "GTC on 0800 032 6990".

With house detection set, house power decides whether the device is on, since operator listings can lag behind restoration or name a neighbouring street on a different network.

**History.** The monitor records power cuts for about 13 months: `lastPowerCut`, `lastPowerCutDuration`, `lastPowerCutReference` and `powerCutsLast12Months`. With house detection these are real outages at home. Without it, they're unplanned incidents affecting you.

**States.** status, powerCut, plannedWork, plannedUpcoming, incidentCount, reference, nature, networkLevel, cause, progress (the operator's own update), reason, matchedBy, matchedPostcodes, distance, customersAffected, startTime, estimatedRestoration, restorationWindow, minutesToRestoration, otherIncidents, recentlyRestored, nearbyPowerCut, nearbyCount, nearbySummary, networkOperator, networkType, emergencyNumber, substation, upstreamSite, housePower, diagnosis, lastPowerCut, lastPowerCutDuration, lastPowerCutMinutes, lastPowerCutReference, powerCutsLast12Months, provider, feedOk, lastError, lastUpdate.

**Triggers.** Each can target one monitor or any monitor:
- Power Cut Started Nearby (can include or ignore planned work).
- Power Restored (can include or ignore planned work).
- Estimated Restoration Time Changed.
- Planned Work Announced.
- Planned Work Starting Soon (a set number of minutes before).
- House Power Lost.
- House Power Restored.

When the plugin starts, incidents already in progress are recorded without firing triggers, so restarting Indigo doesn't set off your automations. Northern Powergrid doesn't document its `isaffected` field; the plugin reads 1 as "power still off at this postcode". Please open an issue if a monitor disagrees with reality. In an emergency, call **105**.

### Extras on the Power Cut Monitor

- **Weather warnings.** Met Office warnings that name your council area, with *Issued* and *Comes Into Force* triggers filterable by level (yellow, amber, red) and hazard (wind, snow, ice…). Storms are when most power cuts happen.
- **Spoken summary.** `announcement` is a ready-made sentence for HomePod or notifications, e.g. *"The power is off at home. Northern Powergrid reports a fault and expects power back by 3:30 am."*
- **Countdown.** `restorationCountdown` ("1 hour 25 minutes") updates every minute.
- **UPS runtime.** Choose your UPS and its charge state (and its runtime state if it reports one; otherwise the plugin estimates runtime from how fast the charge falls). During a cut, *UPS Won't Last Until Power Returns* fires when runtime plus a safety margin is shorter than the time to the operator's estimated restoration, in time to shut computers and storage down cleanly. *UPS Runtime Low* fires at a set number of minutes regardless.
- **Device check after power returns.** Needs house power detection. When the power goes, the plugin notes which Indigo devices were healthy and talking regularly. A set time after it returns (default 10 minutes), any that are silent or in error get a status request, then the ones still missing are listed in `devicesNotRecoveredList` and *Devices Not Back After Power Cut* fires. Devices you expect to stay off can be ignored by name.
- **Calendar.** With the *Calendars & Reminders* plugin, planned power work affecting you is added to a calendar of your choice, with an optional reminder before it starts (both monitors).
- **Reliability.** Cuts and minutes without power this year and over 12 months, longest and average cut, and supply availability. The *Log Power Supply Reliability Report* menu item lists recent cuts.

## Gas Works Monitor

Watches **Northern Gas Networks**' posts about gas incidents, emergency repairs and planned mains upgrades. NGN covers the North East, Cumbria and most of Yorkshire. Anything within your chosen radius is reported.

- **Locations.** Taken from each post's title (or a postcode in the post) and looked up on OpenStreetMap. `nearestPrecision` says whether a location is known to street level or only town level.
- **On/off.** The device turns on for emergency repairs, incidents and reported supply interruptions nearby. Planned upgrades are mostly roadworks with gas left on, so by default they only show in the states (there's an option to have them turn the device on).
- **States.** status, gasWorksNearby, emergencyNearby, supplyOffNearby, plannedNearby, plannedUpcoming, worksCount, nearestTitle, nearestType, nearestLocation, nearestDistance, nearestPrecision, nearestStart, nearestEnd, nearestPosted, nearestLink, nearestSupplyOff, otherWorks, feedOk, lastError, lastUpdate.
- **Triggers.** Gas Works Announced Nearby (optionally ignoring planned works), Gas Supply Interruption Nearby, Planned Gas Works Starting Soon.

Be aware this is news, not a live feed. NGN posts a few times a month across its whole region, sometimes after work has started, and genuine supply interruptions are usually handled with letters and door-knocking rather than posts. Treat it as useful early warning, not a guarantee. In a gas emergency, call **0800 111 999**.

## Street works (optional, England)

With the **Street Works receiver** running (see [`streetworks-receiver/`](streetworks-receiver/)), the plugin also uses DfT **Street Manager** open data, the official register of every street works permit in England:

- the **Gas Works Monitor** includes every gas network's works near you, with exact positions and dates, including independent networks such as GTC;
- the **Power Cut Monitor** shows electricity network works near you (`electricWorksNearby`, `electricEmergencyWorks`, `electricSupplyWorks`, `electricWorksSummary`…) and can fire *Electricity Street Works Nearby*.

The receiver needs an always-on machine, a public HTTPS address and a free registration with DfT. Without it, these features simply stay quiet.

## Plugin settings and menu

- How often to check for power cuts (default 5 minutes; all monitors share one download) and debug logging.
- Menu: *Update All Devices Now*, *Log Power Cuts Near Each Monitor*, *Log Power Supply Reliability Report*, *Log Gas Works Near Each Monitor* and *Toggle Debug Logging*.
- High-churn states (`lastUpdate`, `forecastData`, `bestWindowStartsIn`, `minutesToRestoration`, `lastPowerCutMinutes`, `lastPowerCutDuration`) are excluded from SQL Logger history automatically.

## Moving from an earlier plugin

UK Gas & Power Grid has a new plugin ID, so Indigo treats it as a separate plugin and existing devices don't carry over automatically. The device types and all state names are unchanged, so moving is quick:

1. Install UK Gas & Power Grid and recreate your monitors with the same settings. Copy your Northern Powergrid API key into the new plugin's settings if you use one.
2. Point your triggers, control pages and scripts at the new devices.
3. Disable the old plugin.

**From UK Power Grid (1.00.4 or 1.00.5):** everything works the same. Only the name and plugin ID changed. Power cut history doesn't carry over.

**From Grid Intensity (1.00.x):** create a **Grid Intensity Monitor** with the same postcode. Two behaviour changes:

- The threshold triggers fire once on crossing instead of on every update.
- Most Elexon values, regional intensity and the 48-hour forecast now actually populate.

## Requirements and install

Indigo 2022.1 or later (Python 3). Download the `UKGasPowerGrid…indigoPlugin.zip` file from the [latest release](../../releases/latest), unzip it and double-click to install. Indigo installs `requests` on first start.

## Credits

This plugin uses data from:

- **Carbon Intensity API**, by NESO.
- **Elexon Insights (BMRS)**.
- **Northern Powergrid Open Data**, under the Northern Powergrid Open Data Licence.
- **UK Power Networks Open Data Portal**, **National Grid Electricity Distribution Connected Data**, **SSEN Powertrack**, **Electricity North West** and **SP Energy Networks** open data portals.
- **[postcodes.io](https://postcodes.io)**, using Ordnance Survey, Royal Mail and ONS data.
- **Northern Gas Networks**' published works and incident posts.
- **OpenStreetMap** place lookups via Nominatim, © OpenStreetMap contributors (ODbL).
- **DfT Street Manager** open data, Open Government Licence v3.
- **Met Office** weather warnings, © Crown copyright.

UK Gas & Power Grid is independent and isn't affiliated with National Grid, NESO, Elexon, UK Power Networks, Northern Powergrid or any other network operator.

## Licence

MIT, Durosity
