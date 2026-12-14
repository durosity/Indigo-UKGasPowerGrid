"""Live smoke test of grid_data.py against the real APIs: python3 tests/run_grid_live.py [postcode]"""
import os, sys, requests
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "UKGasPowerGrid.indigoPlugin", "Contents", "Server Plugin"))
from grid_data import GridData, best_window, outward_code
g = GridData(requests.Session())
oc = outward_code(sys.argv[1] if len(sys.argv) > 1 else "NE1 8QH")
for label, fn in [("regional now", lambda: g.current(oc)), ("national now", lambda: g.current("")),
                  ("forecast", lambda: (lambda f: f"{len(f)} periods, first {f[0]['from']} {f[0]['forecast']}, last {f[-1]['to']}")(g.forecast(oc))),
                  ("prices", g.prices), ("demand", g.demand), ("fuelinst", g.fuelinst),
                  ("market price", g.market_price), ("warnings", g.warnings),
                  ("best 3h/24h", lambda: best_window(g.forecast(oc), 3, 24))]:
    try: r = fn()
    except Exception as e: r = f"FAILED: {e}"
    if isinstance(r, dict) and "mix" in r: r = {**r, "mix": f"{len(r['mix'])} fuels"}
    print(f"{label:13}: {r}")
print("outward tests:", [outward_code(x) for x in ("NE1 8QH", "ne18qh", "NE1", "SW1A 1AA", "M1", "junk", "")])
