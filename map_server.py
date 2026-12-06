"""Reference transport map and regularly refreshed point weather forecasts."""

import json
import os
from pathlib import Path
from contextlib import asynccontextmanager

from fastapi import FastAPI, Body, HTTPException, Query
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from okno.map_weather import WeatherService
from okno.navigation import NavigationService
from okno.route_atlas import load_atlas, journey_geojson, find_paths, reach
from okno.winter_refresh import WinterService
from okno.gauge_water import WaterService

ROOT = Path(__file__).resolve().parent
NETWORK_PATH = ROOT / "data/routes/yakutia.json"


def load_network(path: Path = NETWORK_PATH) -> dict:
    network = json.loads(path.read_text(encoding="utf-8"))
    points = {p["id"]: p for p in network["points"]}
    sources = {s["id"] for s in network["sources"]}
    basins = {b["id"] for b in network.get("basins", [])}
    if len(points) != len(network["points"]):
        raise ValueError("Duplicate point IDs")
    routes = network["routes"]
    if len({r["id"] for r in routes}) != len(routes):
        raise ValueError("Duplicate connection IDs")
    for point in points.values():
        if not (-90 <= point["lat"] <= 90 and -180 <= point["lon"] <= 180):
            raise ValueError("Invalid coordinates")
    for route in routes:
        if route["mode"] not in {"water", "winter", "air", "rail", "road"}:
            raise ValueError("Unknown transport mode")
        if route["evidence"] not in {"documented", "service", "candidate"}:
            raise ValueError("Unknown evidence status")
        if route["origin"] not in points or route["destination"] not in points:
            raise ValueError("Unknown endpoint")
        if not route["source_ids"] or not set(route["source_ids"]) <= sources:
            raise ValueError("Unknown source")
        if basins and (not route.get("basins") or not set(route["basins"]) <= basins):
            raise ValueError("Unknown river basin")
        if route["ready_for_optimization"] or route["geometry_kind"] != "schematic_connection":
            raise ValueError("This dataset contains schematic reference connections only")
    return network


def as_geojson(network: dict) -> dict:
    points = {p["id"]: p for p in network["points"]}
    features = []
    for point in points.values():
        features.append({"type": "Feature", "geometry": {
            "type": "Point", "coordinates": [point["lon"], point["lat"]]},
            "properties": {k: v for k, v in point.items() if k not in {"lat", "lon"}}})
    for route in network["routes"]:
        ends = [points[route["origin"]], points[route["destination"]]]
        features.append({"type": "Feature", "geometry": {
            "type": "LineString", "coordinates": [[p["lon"], p["lat"]] for p in ends]},
            "properties": {**route, "geometry_notice": network["geometry_notice"]}})
    return {"type": "FeatureCollection", "features": features}


def create_app(weather=None, navigation=None, winter=None, water=None):
    weather = weather or WeatherService(load_network,
        interval_seconds=float(os.environ.get("MAP_WEATHER_REFRESH_MINUTES", "120")) * 60,
        directory=os.environ.get("MAP_WEATHER_DIRECTORY", str(ROOT / "data/northern_supply/runtime/map_weather")))
    navigation = navigation or NavigationService(load_network,
        directory=os.environ.get("MAP_NAVIGATION_DIRECTORY", str(ROOT / "data/northern_supply/runtime/navigation")))
    winter = winter or WinterService(
        directory=os.environ.get('MAP_WINTER_DIRECTORY', str(ROOT/'data/northern_supply/runtime/winter')),
        interval_seconds=float(os.environ.get('MAP_WINTER_REFRESH_HOURS', '24'))*3600)
    water = water or WaterService(
        directory=os.environ.get('MAP_WATER_DIRECTORY', str(ROOT/'data/northern_supply/runtime/gauge_water')),
        interval_seconds=float(os.environ.get('MAP_WATER_REFRESH_HOURS', '24'))*3600)

    @asynccontextmanager
    async def lifespan(app):
        if os.environ.get("OKNO_MAP_WEATHER_AUTO_REFRESH", "1") == "1":
            weather.start()
        if os.environ.get("OKNO_NAV_AUTO_REFRESH", os.environ.get("OKNO_MAP_WEATHER_AUTO_REFRESH", "1")) == "1":
            navigation.start()
        if os.environ.get('OKNO_WINTER_AUTO_REFRESH', os.environ.get('OKNO_MAP_WEATHER_AUTO_REFRESH', '1'))=='1':
            winter.start()
        if os.environ.get('OKNO_WATER_AUTO_REFRESH', os.environ.get('OKNO_MAP_WEATHER_AUTO_REFRESH', '1'))=='1':
            water.start()
        try:
            yield
        finally:
            weather.stop()
            navigation.stop()
            winter.stop()
            water.stop()

    app = FastAPI(title="Северный завоз · Пути доставки", version="0.4.0", lifespan=lifespan)
    app.state.weather = weather
    app.state.navigation = navigation
    app.state.winter = winter
    app.state.water = water

    @app.get("/api/health")
    def health():
        network = load_network()
        return {"status": "ok", "points": len(network["points"]), "connections": len(network["routes"]),
                "weather_auto_refresh": weather.auto_refresh, "navigation_auto_refresh": navigation.auto_refresh,
                "water_auto_refresh": water.auto_refresh}

    @app.get("/api/network")
    def get_network():
        return load_network()

    @app.get("/api/network.geojson")
    def get_geojson():
        return JSONResponse(as_geojson(load_network()), media_type="application/geo+json",
                            headers={"Content-Disposition": 'attachment; filename="yakutia-reference-network.geojson"'})

    @app.get('/api/atlas')
    def get_atlas():
        return JSONResponse(load_atlas(), headers={'Cache-Control': 'no-store'})

    @app.get('/api/atlas/paths')
    def get_paths(origin: str, destination: str, mode: list[str] | None = Query(default=None),
                  limit: int = Query(default=8, ge=1, le=20)):
        try:
            result = find_paths(load_atlas(), origin, destination, mode, limit)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return JSONResponse(result, headers={'Cache-Control': 'no-store'})

    @app.get('/api/atlas/reach')
    def get_reach(mode: list[str] | None = Query(default=None)):
        try:
            result = reach(load_atlas(), mode)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return JSONResponse(result, headers={'Cache-Control': 'no-store'})

    @app.get('/api/winter')
    def get_winter(load_t: float = Query(default=20, gt=0, le=100), days: int = Query(default=14, ge=1, le=30)):
        return JSONResponse(winter.snapshot(load_t, days), headers={'Cache-Control':'no-store'})

    @app.get('/api/gauge-water')
    def get_gauge_water(days: int = Query(default=14, ge=1, le=30)):
        return JSONResponse(water.snapshot(days), headers={'Cache-Control':'no-store'})

    @app.post('/api/gauge-water/refresh', status_code=202)
    def refresh_gauge_water():
        return dict(started=water.request_refresh())

    @app.post('/api/winter/refresh', status_code=202)
    def refresh_winter():
        return dict(started=winter.request_refresh())

    @app.get('/api/atlas/journeys/{journey_id}.geojson')
    def get_journey(journey_id: str):
        catalogue = load_atlas()
        try:
            data = journey_geojson(catalogue, journey_id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return JSONResponse(data, media_type='application/geo+json', headers={
            'Content-Disposition': 'attachment; filename="yakutia-delivery-route.geojson"'})

    @app.get("/api/weather")
    def get_weather():
        return JSONResponse(weather.snapshot(), headers={"Cache-Control": "no-store"})

    @app.post("/api/weather/refresh", status_code=202)
    def refresh_weather():
        return {"started": weather.request_refresh(force=True),
                "notice": "Повторная загрузка одной точки ограничена интервалом 5 минут."}

    @app.get("/api/navigation")
    def get_navigation(as_of: str | None = None, departure_at: str | None = None, demo: bool = False):
        try:
            return JSONResponse(navigation.snapshot(as_of, departure_at, demo), headers={"Cache-Control": "no-store"})
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/navigation/check")
    def check_navigation(value: dict = Body(...)):
        try:
            return navigation.check(value)
        except (ValueError, KeyError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/navigation/refresh", status_code=202)
    def refresh_navigation():
        return {"started": navigation.request_refresh(force=True),
                "notice": "Обновляются наблюдения гидропоста. Извещения и календарь — из сохранённого проверенного реестра."}

    app.mount("/", StaticFiles(directory=ROOT / "web", html=True), name="web")
    return app


app = create_app()

if __name__ == "__main__":
    import argparse
    import uvicorn

    parser = argparse.ArgumentParser(description="Карта транспортных связей Якутии")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", "3000")))
    # Uvicorn already exits if the requested port is unavailable.
    parser.add_argument("--strictPort", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    uvicorn.run(app, host=args.host, port=args.port)
