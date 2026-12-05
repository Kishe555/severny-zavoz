"""Reference transport map and regularly refreshed point weather forecasts."""

import json
import os
from pathlib import Path
from contextlib import asynccontextmanager

from fastapi import FastAPI, Body, HTTPException, Request
from fastapi.responses import JSONResponse, FileResponse
from starlette.concurrency import run_in_threadpool
from fastapi.staticfiles import StaticFiles
from okno.map_weather import WeatherService
from okno.navigation import NavigationService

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


def create_app(weather=None, navigation=None):
    weather = weather or WeatherService(load_network,
        interval_seconds=float(os.environ.get("MAP_WEATHER_REFRESH_MINUTES", "120")) * 60,
        directory=os.environ.get("MAP_WEATHER_DIRECTORY", str(ROOT / "data/northern_supply/runtime/map_weather")))
    navigation = navigation or NavigationService(load_network,
        directory=os.environ.get("MAP_NAVIGATION_DIRECTORY", str(ROOT / "data/northern_supply/runtime/navigation")))

    @asynccontextmanager
    async def lifespan(app):
        if os.environ.get("OKNO_MAP_WEATHER_AUTO_REFRESH", "1") == "1":
            weather.start()
        if os.environ.get("OKNO_NAV_AUTO_REFRESH", os.environ.get("OKNO_MAP_WEATHER_AUTO_REFRESH", "1")) == "1":
            navigation.start()
        try:
            yield
        finally:
            weather.stop()
            navigation.stop()

    app = FastAPI(title="Северный завоз · План и условия доставки", version="0.3.0", lifespan=lifespan)
    app.state.weather = weather
    app.state.navigation = navigation

    @app.get("/api/health")
    def health():
        network = load_network()
        return {"status": "ok", "points": len(network["points"]), "connections": len(network["routes"]),
                "weather_auto_refresh": weather.auto_refresh, "navigation_auto_refresh": navigation.auto_refresh}

    @app.get("/api/network")
    def get_network():
        return load_network()

    @app.get("/api/network.geojson")
    def get_geojson():
        return JSONResponse(as_geojson(load_network()), media_type="application/geo+json",
                            headers={"Content-Disposition": 'attachment; filename="yakutia-reference-network.geojson"'})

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

    @app.get('/plan')
    def planning_page():
        return FileResponse(ROOT / 'web/plan.html')

    @app.get('/api/planning/scenarios')
    def planning_cases():
        from okno.supply_economics import DEMO_CASES
        return {'cases': [dict(id=key, title=value['title'], description=value['description'])
                          for key, value in DEMO_CASES.items()]}

    @app.get('/api/planning/scenarios/{key}')
    def planning_case(key: str):
        from okno.supply_economics import load_demo_case
        try:
            return load_demo_case(key)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post('/api/planning/compare')
    async def planning_compare(request: Request):
        # Bound the uploaded JSON before parsing; computation uses the original Python M3.
        raw = bytearray()
        async for chunk in request.stream():
            raw.extend(chunk)
            if len(raw) > 2_000_000:
                raise HTTPException(status_code=413, detail='Сценарий JSON ограничен 2 МБ')
        try:
            payload = json.loads(raw)
            from okno.supply_workbench import calculate
            result = await run_in_threadpool(calculate, payload)
            return JSONResponse(result, headers={'Cache-Control': 'no-store'})
        except (ValueError, KeyError, TypeError, UnicodeError) as exc:
            raise HTTPException(status_code=400, detail='Проверьте входные данные: ' + str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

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
