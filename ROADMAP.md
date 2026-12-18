# Roadmap

## Gas
- Gas Works Monitor from Northern Gas Networks' posts shipped in 1.00.8.
- DfT Street Manager gas and electricity works shipped in 1.01.0 (optional receiver). Possible next steps: classify more independent operators' names as they appear, and use the USRN (street ID) to match works on exactly your street.
- Other gas distribution networks (Cadent, SGN, Wales & West) for nationwide coverage, if they publish similar posts.

## Power cuts: nationwide coverage
- All 14 regional networks in Great Britain shipped in 1.00.9.
- Electricity North West and SP Energy Networks confirmed against real records (Dec 2026). SP Energy Networks' dataset holds only its own outages. Electricity North West's richer national-format dataset is restricted to government bodies and utilities; if that ever opens up, switch to it for postcodes and voltage.
- UK Power Networks' live feed has no voltage for some incidents (planned work, and faults not yet in its national dataset). These count only by postcode or substation.
- Northern Ireland (NIE Networks): check whether its power cut map has a usable feed.
- Substation matching is Northern Powergrid-only for now. UK Power Networks and SSEN publish network detail that could support it.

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
