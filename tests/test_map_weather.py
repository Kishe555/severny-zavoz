import copy
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

import requests
from fastapi.testclient import TestClient

from okno import map_weather as weather
from okno.flood_store import atomic_json, update_lock
from map_server import create_app, load_network

NOW = datetime(2026, 7, 1, 6, 30, tzinfo=timezone.utc)
POINTS = [dict(id="a", name="A", lat=62., lon=129.),
          dict(id="b", name="B", lat=63., lon=130.)]
NETWORK = dict(points=POINTS, routes=[dict(id="ab", origin="a", destination="b")])


def envelope(point=POINTS[0], *, fetched=NOW, wind=5., gust=8., cold=8., precip=0.):
    begin = fetched.replace(hour=0, minute=0, second=0, microsecond=0)
    payload = dict(timezone="GMT", utc_offset_seconds=0,
                   hourly_units={"wind_speed_10m": "m/s", "wind_gusts_10m": "m/s",
                                 "temperature_2m": "°C", "precipitation": "mm"},
                   hourly=dict(time=[(begin + timedelta(hours=i)).strftime("%Y-%m-%dT%H:%M") for i in range(168)],
                               wind_speed_10m=[wind] * 168, wind_gusts_10m=[gust] * 168,
                               temperature_2m=[cold] * 168, precipitation=[precip] * 168))
    result = dict(payload=payload, fetched_at=fetched.isoformat(), source=weather.handling_wind.API,
                  kind="weather_forecast", latitude=point["lat"], longitude=point["lon"],
                  url=weather.handling_wind.API)
    rehash(result)
    return result


def rehash(result):
    result["sha256"] = hashlib.sha256(json.dumps(result["payload"], sort_keys=True,
                                                separators=(",", ":")).encode()).hexdigest()


class AssessmentTests(unittest.TestCase):
    def assess(self, item, point=POINTS[0], now=NOW):
        return weather.assess_point(point, item, now, 7200)

    def test_exact_thresholds_and_hourly_time_window(self):
        row = self.assess(envelope(wind=10, gust=15, precip=2, cold=-30))
        self.assertEqual(row["level"], "attention")
        self.assertEqual(len(row["alerts"]), 4)
        self.assertEqual(len(row["hours"]), 24)
        self.assertGreater(weather.stamp(row["hours"][0]["valid_at"]), NOW)
        self.assertEqual(self.assess(envelope(wind=15))["level"], "high")

    def test_missing_stale_future_or_wrong_point_never_looks_calm(self):
        self.assertEqual(self.assess({})["level"], "unknown")
        self.assertEqual(self.assess(envelope(), now=NOW + timedelta(hours=3))["freshness"], "stale")
        self.assertEqual(self.assess(envelope(), now=NOW + timedelta(hours=3))["level"], "unknown")
        self.assertEqual(self.assess(envelope(fetched=NOW + timedelta(minutes=1)))["level"], "unknown")
        self.assertEqual(self.assess(envelope(POINTS[1]))["freshness"], "invalid")

    def test_hash_units_missing_values_and_time_gaps_are_not_accepted(self):
        bad = envelope(); bad["sha256"] = "wrong"
        self.assertEqual(self.assess(bad)["level"], "unknown")
        bad = envelope(); bad["payload"]["hourly_units"]["wind_speed_10m"] = "km/h"; rehash(bad)
        self.assertEqual(self.assess(bad)["freshness"], "invalid")
        bad = envelope(); bad["payload"]["hourly"]["wind_speed_10m"][10] = None; rehash(bad)
        self.assertEqual(self.assess(bad)["coverage"], "incomplete")
        bad = envelope()
        for values in bad["payload"]["hourly"].values():
            del values[10]
        rehash(bad)
        self.assertEqual(self.assess(bad)["coverage"], "incomplete")

    def test_one_missing_endpoint_cannot_make_route_calm(self):
        a = self.assess(envelope())
        b = self.assess({}, POINTS[1])
        row = weather.assess_routes(NETWORK, [a, b])[0]
        self.assertEqual(row["level"], "unknown")
        self.assertTrue(row["coverage_partial"])
        a = self.assess(envelope(gust=25))
        row = weather.assess_routes(NETWORK, [a, b])[0]
        self.assertEqual(row["level"], "high")
        self.assertEqual(row["affected_points"], ["a"])


class CacheAndWorkerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.now = NOW
        self.calls = []
        self.fail = False
        def fetch(lat, lon, *, directory):
            self.calls.append((lat, lon))
            if self.fail:
                raise requests.ConnectionError("offline")
            return envelope(dict(lat=lat, lon=lon), fetched=self.now)
        self.service = weather.WeatherService(lambda: NETWORK, directory=self.temp.name,
                                               clock=lambda: self.now, fetcher=fetch)

    def test_read_only_snapshot_does_not_trigger_network(self):
        self.assertEqual(self.service.snapshot()["counts"]["unknown"], 2)
        self.assertEqual(self.calls, [])

    def test_refresh_reuses_cache_until_due_and_manual_click_has_cooldown(self):
        self.assertEqual(self.service.refresh_due()["state"], "ok")
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(self.service.refresh_due()["state"], "cached")
        self.assertEqual(self.service.refresh_due(force=True)["state"], "cached")
        self.assertEqual(len(self.calls), 2)
        self.now += timedelta(minutes=6)
        self.assertEqual(self.service.refresh_due(force=True)["state"], "ok")
        self.assertEqual(len(self.calls), 4)

    def test_failure_retains_last_good_file_exposes_staleness_and_backs_off(self):
        self.service.refresh_due()
        path = weather.point_path(self.temp.name, POINTS[0]); before = path.read_bytes()
        self.now += timedelta(hours=2, seconds=1); self.fail = True
        self.assertEqual(self.service.refresh_due()["state"], "partial")
        self.assertEqual(path.read_bytes(), before)
        row = self.service.snapshot()["points"][0]
        self.assertEqual(row["level"], "unknown")
        self.assertEqual(row["last_attempt"]["state"], "error")
        count = len(self.calls)
        self.service.refresh_due()
        self.assertEqual(len(self.calls), count)

    def test_partial_refresh_does_not_drop_other_points(self):
        self.service.refresh_due()
        self.now += timedelta(hours=3)
        def partial(lat, lon, *, directory):
            if lat == POINTS[1]["lat"]:
                raise requests.Timeout()
            return envelope(dict(lat=lat, lon=lon), fetched=self.now, gust=25)
        self.service.fetcher = partial; self.service.refresh_due()
        snapshot = self.service.snapshot()
        self.assertEqual(snapshot["routes"][0]["level"], "high")
        self.assertTrue(snapshot["routes"][0]["coverage_partial"])

    def test_changed_coordinates_invalidate_a_previously_cached_point(self):
        self.service.refresh_due()
        changed = copy.deepcopy(NETWORK); changed["points"][0]["lat"] += 1
        self.service.network_loader = lambda: changed
        self.assertEqual(self.service.snapshot()["points"][0]["freshness"], "invalid")

    def test_invalid_fetch_cannot_overwrite_a_good_file(self):
        self.service.refresh_due()
        before = weather.point_path(self.temp.name, POINTS[0]).read_bytes()
        self.now += timedelta(hours=3)
        self.service.fetcher = lambda lat, lon, **kw: envelope(POINTS[1], fetched=self.now + timedelta(hours=1))
        self.service.refresh_due()
        self.assertEqual(weather.point_path(self.temp.name, POINTS[0]).read_bytes(), before)

    def test_cross_process_lock_prevents_duplicate_downloads(self):
        with update_lock(Path(self.temp.name) / "refresh.lock"):
            self.assertEqual(self.service.refresh_due()["state"], "busy")
        self.assertEqual(self.calls, [])

    def test_background_refresh_is_nonblocking_and_coalesces_requests(self):
        entered = threading.Event(); release = threading.Event()
        real = self.service.fetcher
        def slow(*args, **kwargs):
            entered.set(); release.wait(3)
            return real(*args, **kwargs)
        self.service.fetcher = slow
        self.assertTrue(self.service.request_refresh())
        self.assertTrue(entered.wait(2))
        self.assertFalse(self.service.request_refresh())
        release.set(); self.service._worker.join(3)
        self.assertFalse(self.service._worker.is_alive())
        self.assertEqual(len(self.calls), 2)

    def test_old_crashed_refresh_is_not_displayed_as_running_forever(self):
        atomic_json(Path(self.temp.name) / "status.json",
                    dict(state="updating", started_at=(NOW - timedelta(hours=1)).isoformat()))
        self.assertFalse(self.service.snapshot()["updating"])


class ApiAndSharedForecastTests(unittest.TestCase):
    def test_api_is_available_without_weather_and_explicit_refresh_works(self):
        with tempfile.TemporaryDirectory() as directory:
            service = weather.WeatherService(load_network, directory=directory, clock=lambda: NOW,
                fetcher=lambda lat, lon, **kw: envelope(dict(lat=lat, lon=lon)))
            with patch.dict("os.environ", {"OKNO_MAP_WEATHER_AUTO_REFRESH": "0"}):
                with TestClient(create_app(service)) as client:
                    self.assertEqual(client.get("/api/health").status_code, 200)
                    data = client.get("/api/weather").json()
                    self.assertEqual(data["counts"]["unknown"], len(load_network()["points"]))
                    self.assertFalse(data["auto_refresh"])
                    for asset in ("/", "/app.js", "/weather.js", "/weather.css"):
                        self.assertEqual(client.get(asset).status_code, 200)
                    self.assertEqual(client.post("/api/weather/refresh").status_code, 202)
                    service._worker.join(5)
                    self.assertEqual(client.get("/api/weather").json()["counts"]["calm"], len(load_network()["points"]))

    def test_lifespan_enables_and_stops_scheduler(self):
        with tempfile.TemporaryDirectory() as directory:
            service = weather.WeatherService(load_network, directory=directory)
            with patch.dict("os.environ", {"OKNO_MAP_WEATHER_AUTO_REFRESH": "1", "OKNO_NAV_AUTO_REFRESH": "0"}), \
                    patch.object(service, "start") as start, patch.object(service, "stop") as stop:
                with TestClient(create_app(service)):
                    start.assert_called_once()
                stop.assert_called_once()

    def test_m3_reads_new_map_cache_but_never_leaks_future_weather_into_archive(self):
        from okno import northern_conditions as conditions
        with tempfile.TemporaryDirectory() as directory, patch.object(conditions, "RUNTIME", Path(directory)):
            old = envelope(fetched=datetime(2023, 8, 15, 12, tzinfo=timezone.utc))
            recent = envelope()
            atomic_json(Path(directory) / "weather_a.json", old)
            atomic_json(weather.point_path(Path(directory) / "map_weather", POINTS[0]), recent)
            self.assertEqual(conditions.weather_envelope("a", "2023-08-15")["fetched_at"], old["fetched_at"])
            self.assertEqual(conditions.weather_envelope("a", "2026-07-01")["fetched_at"], recent["fetched_at"])


if __name__ == "__main__":
    unittest.main()
