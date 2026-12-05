"""One read-only hydro-observation refresh for the navigation map."""
import json
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from map_server import load_network
from okno.navigation import NavigationService, RUNTIME

if __name__ == "__main__":
    service = NavigationService(load_network, directory=os.environ.get("MAP_NAVIGATION_DIRECTORY", str(RUNTIME)))
    result = service.refresh(force=True)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if result["state"] not in ("ok", "busy", "cached"):
        raise SystemExit(1)
