"""Live point forecasts for the reference map; never navigation permissions.

Reuses handling_wind's Open-Meteo loader, UTC/unit/hash checks and flood_store's
atomic files and process lock. Forecasts are kept outside the training archives.
"""
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
from pathlib import Path
import tempfile
import threading
import pandas as pd

from . import handling_wind
from .flood_store import atomic_json, read_json, update_lock

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DIRECTORY = ROOT / "data/northern_supply/runtime/map_weather"
POLICY = {
    "wind_attention_ms": 10, "wind_high_ms": 15,
    "gust_attention_ms": 15, "gust_high_ms": 20,
    "precip_attention_mm": 2, "precip_high_mm": 5,
    "cold_attention_c": -30, "cold_high_c": -40,
}
LEVELS = {"unknown": 0, "calm": 1, "attention": 2, "high": 3}
NOTICE = ("Погодные факторы рассчитаны в обзорных точках на ближайшие 24 часа. "
          "Пороги — допущения прототипа. Они не подтверждают глубину, состояние льда, "
          "открытие зимника, возможность полёта или разрешение на навигацию.")


def utc_now():
    return datetime.now(timezone.utc)


def stamp(value):
    result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if result.tzinfo is None:
        raise ValueError("Weather timestamps must include a timezone")
    return result.astimezone(timezone.utc)


def point_path(directory, point):
    # IDs come from the reference catalogue; never interpret them as paths.
    key = point["id"]
    if not key or any(c not in "abcdefghijklmnopqrstuvwxyz0123456789_-" for c in key):
        raise ValueError("Invalid weather point ID")
    return Path(directory) / "points" / (key + ".json")


def network_fingerprint(network):
    data = [(p["id"], p["lat"], p["lon"]) for p in network["points"]]
    return hashlib.sha256(json.dumps(sorted(data)).encode()).hexdigest()


def assess_point(point, envelope, now, interval_seconds):
    result = {"id": point["id"], "name": point["name"], "lat": point["lat"],
              "lon": point["lon"], "freshness": "missing", "level": "unknown",
              "alerts": [], "hours": [], "fetched_at": None, "age_minutes": None,
              "summary": None, "coverage": "no_data"}
    if not envelope:
        return result
    try:
        fetched = stamp(envelope["fetched_at"])
        if fetched > now:
            raise ValueError("Forecast was fetched in the future")
        if any(abs(float(envelope[k]) - point[v]) > .001
               for k, v in (("latitude", "lat"), ("longitude", "lon"))):
            raise ValueError("Forecast belongs to another point")
        # Validate even old cache at its original availability time. Freshness is
        # evaluated separately, so a failed refresh never makes old data green.
        frame = handling_wind.parse(envelope, fetched)
        result.update(fetched_at=fetched.isoformat(),
                      age_minutes=round((now - fetched).total_seconds() / 60, 1),
                      source=envelope["source"], sha256=envelope["sha256"],
                      source_url=envelope.get("url", envelope["source"]))
        result["freshness"] = ("fresh" if now - fetched <= timedelta(seconds=interval_seconds)
                               else "stale")
        # Report future hourly valid times; gusts/precipitation refer to the
        # preceding hour, as in the reused parser. These are forecasts, not sensors.
        start = frame.index.searchsorted(now)
        window = frame.iloc[start:start + 24]
        fields = ["temperature_2m", "wind_speed_10m", "wind_gusts_10m", "precipitation"]
        if len(window) != 24 or any(k not in window for k in fields) or window[fields].isna().any().any():
            result["coverage"] = "incomplete"
            return result
        expected = pd.date_range(window.index[0], periods=24, freq="h")
        if not window.index.equals(expected):
            result["coverage"] = "incomplete"
            return result
        for valid_at, row in window.iterrows():
            result["hours"].append({"valid_at": valid_at.isoformat(),
                                    **{k: round(float(row[k]), 2) for k in fields}})
        result["coverage"] = "24h"
        result["summary"] = dict(wind_max_ms=float(window.wind_speed_10m.max()),
                                 gust_max_ms=float(window.wind_gusts_10m.max()),
                                 temperature_min_c=float(window.temperature_2m.min()),
                                 precipitation_max_mm=float(window.precipitation.max()))
        checks = [
            ("wind_speed_10m", "wind", "Ветер", "м/с", POLICY["wind_attention_ms"], POLICY["wind_high_ms"], False),
            ("wind_gusts_10m", "gust", "Порывы", "м/с", POLICY["gust_attention_ms"], POLICY["gust_high_ms"], False),
            ("precipitation", "precipitation", "Осадки за час", "мм", POLICY["precip_attention_mm"], POLICY["precip_high_mm"], False),
            ("temperature_2m", "cold", "Мороз", "°C", POLICY["cold_attention_c"], POLICY["cold_high_c"], True),
        ]
        for field, code, label, unit, warning, high, inverse in checks:
            series = window[field]
            warning_mask = series <= warning if inverse else series >= warning
            high_mask = series <= high if inverse else series >= high
            if warning_mask.any():
                peak = float(series.min() if inverse else series.max())
                result["alerts"].append({"code": code, "level": "high" if high_mask.any() else "attention",
                                         "message": f"{label}: до {peak:g} {unit}",
                                         "first_at": series.index[warning_mask][0].isoformat()})
        if result["freshness"] == "fresh":
            result["level"] = max((a["level"] for a in result["alerts"]),
                                  key=LEVELS.get, default="calm")
        return result
    except (ValueError, KeyError, TypeError, OverflowError):
        result.update(freshness="invalid", coverage="invalid", level="unknown", hours=[])
        return result


def assess_routes(network, points):
    result = []
    by_id = {p["id"]: p for p in points}
    for route in network["routes"]:
        samples = [by_id[key] for key in dict.fromkeys((route["origin"], route["destination"]))]
        known = [p for p in samples if p["level"] != "unknown"]
        worst = max((p["level"] for p in known), key=LEVELS.get, default="unknown")
        incomplete = len(known) < len(samples)
        if incomplete and worst == "calm":
            worst = "unknown"
        result.append({"id": route["id"], "level": worst, "coverage_partial": incomplete,
                       "point_ids": [p["id"] for p in samples], "coverage": "endpoints_only",
                       "affected_points": [p["id"] for p in known if p["level"] in ("attention", "high")],
                       "advice": ("Проверьте время отправки и погрузки, доступность транспорта и ограничения участка."
                                  if worst in ("attention", "high") else
                                  "Нужны свежие прогнозы в обоих пунктах." if worst == "unknown" else
                                  "Погодные пороги в пунктах не превышены. Доступность пути проверяется отдельно.")})
    return result


class WeatherService:
    def __init__(self, network_loader, *, directory=DEFAULT_DIRECTORY, interval_seconds=7200,
                 retry_seconds=900, fetcher=None, clock=utc_now):
        if not math.isfinite(interval_seconds) or not 900 <= interval_seconds <= 86400:
            raise ValueError("Weather refresh interval must be between 15 minutes and 24 hours")
        self.network_loader = network_loader
        self.directory = Path(directory)
        self.interval_seconds = float(interval_seconds)
        self.retry_seconds = min(self.interval_seconds, max(300, retry_seconds))
        self.fetcher = fetcher or handling_wind.fetch
        self.clock = clock
        self.auto_refresh = False
        self._stop = threading.Event()
        self._guard = threading.Lock()
        self._worker = None
        self._scheduler = None

    def _read(self, point):
        return read_json(point_path(self.directory, point))

    def _due(self, point, attempts, now, force=False):
        attempt = attempts.get(point["id"], {})
        last = stamp(attempt["at"]) if attempt.get("at") else None
        if last and now - last < timedelta(seconds=300 if force else self.retry_seconds):
            return False
        if force:
            return True
        row = assess_point(point, self._read(point), now, self.interval_seconds)
        return row["freshness"] != "fresh" or row["coverage"] != "24h"

    def refresh_due(self, *, force=False):
        with update_lock(self.directory / "refresh.lock") as acquired:
            if not acquired:
                return {"state": "busy"}
            now = self.clock()
            network = self.network_loader()
            previous = read_json(self.directory / "status.json")
            ids = {p["id"] for p in network["points"]}
            attempts = {k: v for k, v in previous.get("points", {}).items() if k in ids}
            due = [p for p in network["points"] if self._due(p, attempts, now, force)]
            if not due:
                return {"state": "cached", "requested_points": 0}
            state = {"state": "updating", "started_at": now.isoformat(), "points": attempts}
            atomic_json(self.directory / "status.json", state)

            def download(point):
                if self._stop.is_set():
                    raise RuntimeError("Weather service stopped")
                # The original loader preserves raw responses; retain the latest
                # validated envelope per point instead of accumulating endless files.
                with tempfile.TemporaryDirectory(prefix="northern-weather-") as temp:
                    envelope = self.fetcher(point["lat"], point["lon"], directory=Path(temp))
                row = assess_point(point, envelope, self.clock(), self.interval_seconds)
                if row["freshness"] != "fresh" or row["coverage"] != "24h":
                    raise ValueError("Incomplete, stale or mismatched forecast")
                atomic_json(point_path(self.directory, point), envelope)
                return envelope["fetched_at"]

            with ThreadPoolExecutor(max_workers=4) as executor:
                pending = {executor.submit(download, p): p for p in due}
                for future in as_completed(pending):
                    point = pending[future]
                    attempt = {"at": now.isoformat()}
                    try:
                        attempt.update(state="ok", fetched_at=future.result())
                    except Exception as exc:
                        # Preserve the last good forecast; expose failure on the map.
                        attempt.update(state="error", error=type(exc).__name__)
                    attempts[point["id"]] = attempt
            state.update(state="ok" if all(a["state"] == "ok" for a in attempts.values()) else "partial",
                         finished_at=self.clock().isoformat(), requested_points=len(due))
            atomic_json(self.directory / "status.json", state)
            return state

    def snapshot(self):
        now = self.clock()
        network = self.network_loader()
        state = read_json(self.directory / "status.json")
        points = [assess_point(p, self._read(p), now, self.interval_seconds) for p in network["points"]]
        for point in points:
            point["last_attempt"] = state.get("points", {}).get(point["id"])
        published_running = (state.get("state") == "updating" and state.get("started_at")
                             and now - stamp(state["started_at"]) < timedelta(minutes=15))
        return {"checked_at": now.isoformat(), "network_sha256": network_fingerprint(network),
                "auto_refresh": self.auto_refresh, "refresh_interval_minutes": self.interval_seconds / 60,
                "retry_interval_minutes": self.retry_seconds / 60,
                "updating": bool(self._worker and self._worker.is_alive()) or bool(published_running),
                "last_refresh": {k: v for k, v in state.items() if k != "points"},
                "source": handling_wind.API, "source_docs": "https://open-meteo.com/en/docs",
                "forecast_kind": "model_forecast", "policy": POLICY, "notice": NOTICE,
                "counts": {level: sum(p["level"] == level for p in points) for level in LEVELS},
                "points": points, "routes": assess_routes(network, points)}

    def request_refresh(self, *, force=False):
        with self._guard:
            if self._worker and self._worker.is_alive():
                return False
            def run():
                try:
                    self.refresh_due(force=force)
                except Exception:
                    # A storage/network error must not kill the periodic scheduler.
                    import logging
                    logging.getLogger(__name__).exception("Weather refresh failed")
            self._worker = threading.Thread(target=run, daemon=True, name="map-weather-refresh")
            self._worker.start()
            return True

    def start(self):
        if self._scheduler and self._scheduler.is_alive():
            return
        self.auto_refresh = True
        self._stop.clear()
        def loop():
            while not self._stop.is_set():
                self.request_refresh()
                self._stop.wait(30)
        self._scheduler = threading.Thread(target=loop, daemon=True, name="map-weather-scheduler")
        self._scheduler.start()

    def stop(self):
        self._stop.set()
        self.auto_refresh = False
        if self._scheduler:
            self._scheduler.join(timeout=1)
