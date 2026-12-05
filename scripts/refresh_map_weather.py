"""One weather refresh for external scheduling while the map server is stopped."""
import argparse
import json
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from map_server import load_network
from okno.map_weather import WeatherService, DEFAULT_DIRECTORY

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Обновить погоду во всех точках карты")
    parser.add_argument("--force", action="store_true", help="Обновить свежие точки с защитой от повторов чаще 5 минут")
    args = parser.parse_args()
    service = WeatherService(load_network,
        directory=os.environ.get("MAP_WEATHER_DIRECTORY", str(DEFAULT_DIRECTORY)),
        interval_seconds=float(os.environ.get("MAP_WEATHER_REFRESH_MINUTES", "120")) * 60)
    status = service.refresh_due(force=args.force)
    print(json.dumps(status, ensure_ascii=False, indent=2))
    if status["state"] not in ("ok", "cached", "busy"):
        raise SystemExit(1)
