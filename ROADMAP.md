# Roadmap

## Gas (planned; the reason for the rename)
Each item is to be checked against live data before building.
- Gas system warnings from National Gas (the gas transmission operator) when supply is tight, the gas counterpart of the electricity Margin Notices.
- Gas system data (demand, supply, linepack) from the National Gas data portal.
- Daily gas system average price.
- Identifying the gas network from the gas supply number (MPRN), if that proves reliable.
- Local gas supply interruptions. This may not be possible: independent gas transporters' incident searches are CAPTCHA-protected, and an open feed from the gas distribution networks hasn't been confirmed.

## Power cuts: nationwide coverage
- Add providers for other operators with open live feeds: UK Power Networks, National Grid Electricity Distribution, SSEN.
- Electricity North West and SP Energy Networks need a sign-in for live data. Investigate API keys.
- Pick the operator automatically from the supply number (done for identification in 1.00.5; each regional operator still needs its own feed provider).
- Look at the Energy Networks Association's National Energy Outage API (access on request) as a single nationwide source.
- Northern Ireland (NIE Networks). Note that grid intensity data covers Great Britain only.

## Power cuts: Northern Powergrid extras
- Substation matching shipped in 1.00.5. About half of Northern Powergrid's substation areas have no upstream site recorded, so upstream matching only works where the data has one.
- The IDNO zones dataset isn't used: it misses some estates (an IDNO estate confirmed by its supply number wasn't mapped). The supply number is used instead because it's definitive.
- Confirm the meaning of `isaffected` and planned-work timing during real incidents nearby.

## Independent networks (IDNOs)
- Not pursued: a live feed from IDNOs such as GTC. Their incident searches are reCAPTCHA-protected, and with house power detection plus the upstream operator's feed, it would mostly confirm what the plugin already knows. The supply number setting covers who to call.

## Ideas not yet built
- Live grid frequency (Elexon FREQ, every 15 seconds). Left out because a sample every 5 to 60 minutes isn't meaningful and would bloat history. It would need its own fast poll.
- Negative reserve notices (too much generation, i.e. a good time to use power): the data is there but they're excluded from grid warnings for now.
- Demand Flexibility Service events from NESO, if a public feed for them is published.
- An HTML control-page tile summarising the grid and power cut status.
- Restoration countdown ticking every minute between feed checks.
- Confirm "Planned Work Starting Soon" against a real upcoming planned job (only tested on simulated data so far).

## Grid Intensity
- Populate `currentBatteryStorage` if a public battery storage feed appears.
- Option to share one postcode between a Grid Intensity Monitor and a Power Cut Monitor at the same location.
