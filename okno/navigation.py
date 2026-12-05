"""Dated navigation context and conservative checks of a proposed river voyage.

Planned aids, ice events, gauge levels, channel depths and transport permission
are separate data. Nothing here converts a gauge reading into channel depth.
"""
from datetime import date, datetime, time, timedelta, timezone
from functools import lru_cache
import hashlib
import json
import math
from pathlib import Path
import threading
from zoneinfo import ZoneInfo

from . import flood_observations
from .flood_store import atomic_json, read_json, update_lock

ROOT = Path(__file__).resolve().parents[1]
CATALOGUE = ROOT / "data/navigation/catalogue.json"
RUNTIME = ROOT / "data/northern_supply/runtime/navigation"
YAKUTSK = ZoneInfo("Asia/Yakutsk")
UTC = timezone.utc
LABELS = {"outside_plan": "Вне планового окна", "aids_closed": "Обстановка снята",
          "late": "Плановый срок превышен",
          "restricted": "Есть ограничение", "shallow": "Недостаточная глубина",
          "in_plan": "В плановом периоде", "unknown": "Нет полного допуска",
          "conditional": "Условия примера выполнены", "not_water": "Не речное плечо"}


def now_utc():
    return datetime.now(UTC)


def timestamp(value):
    if not isinstance(value, str):
        raise ValueError("Ожидалась дата со временем и часовым поясом")
    result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if result.tzinfo is None:
        raise ValueError("У времени должен быть часовой пояс")
    return result.astimezone(UTC)


def decision_time(value=None, now=None):
    now = now or now_utc()
    if value is None:
        return now
    if not isinstance(value, str):
        raise ValueError("Дата оценки должна быть строкой ISO")
    if len(value) == 10:
        day = date.fromisoformat(value)
        if day > now.astimezone(YAKUTSK).date():
            raise ValueError("Дата оценки не может быть в будущем")
        return min(now, datetime.combine(day, time.max, YAKUTSK).astimezone(UTC))
    result = timestamp(value)
    if result > now:
        raise ValueError("Дата оценки не может быть в будущем")
    return result


def day_start(value):
    return datetime.combine(date.fromisoformat(value), time.min, YAKUTSK).astimezone(UTC)


def finite(value, label, lo, hi, *, optional=True):
    if value is None and optional:
        return None
    if isinstance(value, bool):
        raise ValueError("Некорректное поле: " + label)
    try:
        result = float(value)
    except (ValueError, TypeError):
        raise ValueError("Нужно число: " + label) from None
    if not math.isfinite(result) or not lo <= result <= hi:
        raise ValueError(f"{label}: допустимо от {lo:g} до {hi:g}")
    return result


def load_catalogue(path=CATALOGUE):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    sections = {s["id"]: s for s in data["sections"]}
    sources = {s["id"]: s for s in data["sources"]}
    if len(sections) != len(data["sections"]) or len(sources) != len(data["sources"]):
        raise ValueError("Повторяющийся участок или источник навигации")
    for source in sources.values():
        if not source["url"].startswith("https://"):
            raise ValueError("Нужен HTTPS-источник навигации")
        timestamp(source["available_at"])
    for section in sections.values():
        for row in section.get("calendar", []):
            if row["source_id"] not in sources or row["opens"] >= row["closes"]:
                raise ValueError("Некорректный навигационный календарь")
            if date.fromisoformat(row["opens"]).year != row["year"] or date.fromisoformat(row["closes"]).year != row["year"]:
                raise ValueError("Календарь относится к другому сезону")
    for binding in data["route_bindings"].values():
        if not binding["section_ids"] or not set(binding["section_ids"]) <= sections.keys():
            raise ValueError("Неизвестный лимитирующий участок")
    for notice in data.get("notices", []):
        if not set(notice["section_ids"]) <= sections.keys() or notice["source_id"] not in sources:
            raise ValueError("Некорректная привязка извещения")
    return data


def validate_conditions(rows, catalogue):
    if not isinstance(rows, list) or len(rows) > 200:
        raise ValueError("Ожидалось не более 200 записей условий")
    sections = {s["id"] for s in catalogue["sections"]}
    result = []
    for row in rows:
        if not isinstance(row, dict) or row.get("section_id") not in sections:
            raise ValueError("Укажите существующий section_id из карточки направления")
        value = dict(row)
        value["depth_m"] = finite(row.get("depth_m"), "Глубина, м", .01, 50, optional=False)
        for key in ("observed_at", "available_at", "valid_from", "valid_until"):
            timestamp(row.get(key))
        if timestamp(row["valid_until"]) < timestamp(row["valid_from"]):
            raise ValueError("Конец срока действия глубины раньше начала")
        if timestamp(row["observed_at"]) > timestamp(row["available_at"]):
            raise ValueError("Замер не может быть позже его доступности")
        if row.get("evidence") not in ("operator", "synthetic"):
            raise ValueError("Глубины ввода должны быть помечены operator или synthetic")
        if not str(row.get("source_url", "")).startswith("https://"):
            raise ValueError("Для глубины нужна ссылка на источник")
        result.append(value)
    return result


def depth_for_passage(rows, start, end, cutoff):
    """Independent depth conditions must cover the entire outbound/return interval.

    Overlapping contradictory values use the smaller depth. Gaps never become
    unlimited capacity. An operator specifies validity, not merely a measurement.
    """
    known = [r for r in rows if timestamp(r["available_at"]) <= cutoff
             and timestamp(r["observed_at"]) <= cutoff]
    usable = [r for r in known if timestamp(r["valid_until"]) >= start
              and timestamp(r["valid_from"]) <= end]
    if not usable:
        return dict(known=False, depth_m=None, coverage="missing")
    cursor = start
    for row in sorted(usable, key=lambda r: timestamp(r["valid_from"])):
        begin, finish = timestamp(row["valid_from"]), timestamp(row["valid_until"])
        if begin > cursor:
            return dict(known=False, depth_m=min(r["depth_m"] for r in usable), coverage="gap")
        cursor = max(cursor, finish)
    return dict(known=cursor >= end, depth_m=min(r["depth_m"] for r in usable),
                coverage="complete" if cursor >= end else "short",
                evidence=sorted({r["evidence"] for r in usable}),
                sources=sorted({r["source_url"] for r in usable}))


def check_voyage(network, catalogue, request, *, now=None, catalogue_changed=False):
    cutoff = decision_time(request.get("as_of"), now)
    route = next((r for r in network["routes"] if r["id"] == request.get("route_id")), None)
    if route is None:
        raise ValueError("Неизвестная транспортная связь")
    departure = timestamp(request["departure_at"]) if request.get("departure_at") else cutoff
    hours = finite(request.get("travel_hours"), "Путь в одну сторону, ч", .01, 2160)
    back = finite(request.get("return_hours"), "Возврат, ч", .01, 2160)
    draft = finite(request.get("draft_m"), "Осадка загруженного судна, м", .01, 20)
    reserve = finite(request.get("ukc_m"), "Запас под килем, м", .01, 5)
    tonnes = finite(request.get("tonnes"), "Объём поставки, т", 0, 10000000)
    deadline = timestamp(request["deadline_at"]) if request.get("deadline_at") else None
    if back is not None and hours is None:
        raise ValueError("Для возврата сначала задайте время доставки")
    arrival = departure + timedelta(hours=hours) if hours is not None else None
    finish = arrival + timedelta(hours=back or 0) if arrival else departure
    rows = validate_conditions(request.get("conditions", []), catalogue)
    if any(r["evidence"] == "synthetic" for r in rows) and not request.get("demo"):
        raise ValueError("Синтетические глубины разрешены только в подписанном демо")
    base = dict(route_id=route["id"], as_of=cutoff.isoformat(), departure_at=departure.isoformat(),
                arrival_at=arrival.isoformat() if arrival else None,
                finish_at=finish.isoformat() if arrival else None,
                travel_hours=hours, return_hours=back, draft_m=draft, ukc_m=reserve,
                required_depth_m=draft + reserve if draft is not None and reserve is not None else None,
                sections=[], notices=[], unknown_reasons=[], sources=[],
                status="unknown", risk="unknown", permit_confirmed=False,
                scenario="synthetic_demo" if request.get("demo") else "operator_input",
                catalogue_sha256=hashlib.sha256(json.dumps(catalogue, sort_keys=True).encode()).hexdigest(),
                deadline_at=deadline.isoformat() if deadline else None,
                late_by_hours=max(0., (arrival - deadline).total_seconds() / 3600) if arrival and deadline else None,
                potential_affected_t=None, tonnes=tonnes)
    if route["mode"] != "water":
        base.update(status="not_water", label=LABELS["not_water"])
        return base
    binding = catalogue["route_bindings"].get(route["id"])
    if not binding:
        base["unknown_reasons"].append("Нет реестра участков для этой связи")
        base["label"] = LABELS["unknown"]
        return base
    sources = {s["id"]: s for s in catalogue["sources"]}
    available = {k: v for k, v in sources.items() if timestamp(v["available_at"]) <= cutoff}
    by_id = {s["id"]: s for s in catalogue["sections"]}
    calendars = []
    insufficient = False
    for key in binding["section_ids"]:
        section = by_id[key]
        year = departure.astimezone(YAKUTSK).year
        calendar = next((c for c in section.get("calendar", []) if c["year"] == year
                         and c["source_id"] in available), None)
        if catalogue_changed:
            calendar = None
        matching = [r for r in rows if r["section_id"] == key]
        depth = depth_for_passage(matching, departure, finish, cutoff)
        sufficient = (depth["known"] and base["required_depth_m"] is not None
                      and depth["depth_m"] + 1e-9 >= base["required_depth_m"])
        if depth["known"] and base["required_depth_m"] is not None and not sufficient:
            insufficient = True
        row = dict(id=key, name=section["name"], river=section["river"], depth=depth,
                   required_depth_m=base["required_depth_m"], sufficient=sufficient,
                   calendar=calendar, inside_plan=None)
        if calendar:
            # Source gives dates, not times. Finish strictly before the date of
            # removal; never assume the full closing day is available.
            row["inside_plan"] = (departure >= day_start(calendar["opens"])
                                  and finish < day_start(calendar["closes"]))
            calendars.append(calendar)
            base["sources"].append(available[calendar["source_id"]])
        base["sections"].append(row)
    for notice in catalogue.get("notices", []):
        if notice["source_id"] not in available or not set(notice["section_ids"]) & set(binding["section_ids"]):
            continue
        if finish >= day_start(notice["starts"]) and departure <= day_start(notice["ends"]) + timedelta(days=1):
            base["notices"].append(notice)
            base["sources"].append(available[notice["source_id"]])
    base["sources"] = list({s["id"]: s for s in base["sources"]}.values())
    all_calendars = len(calendars) == len(binding["section_ids"])
    if all_calendars:
        opening = max(c["opens"] for c in calendars)
        closing = min(c["closes"] for c in calendars)
        base["planned_window"] = dict(opens=opening, closes=closing, closing_time_policy="before_00_00_yakutsk")
        base["latest_departure_at"] = (day_start(closing) - timedelta(hours=hours + (back or 0))).isoformat() if hours else None
    else:
        base["planned_window"] = None
        base["latest_departure_at"] = None
        base["unknown_reasons"].append("Нет полного календаря этого сезона, доступного на дату оценки")
    if binding.get("coverage") != "complete_demo":
        base["unknown_reasons"].append("Привязка обзорная: полный состав лимитирующих участков не подтверждён")
    if hours is None:
        base["unknown_reasons"].append("Не задана длительность рейса")
    if draft is None or reserve is None:
        base["unknown_reasons"].append("Нужны осадка загруженного судна и запас под килем")
    if not all(s["depth"]["known"] for s in base["sections"]):
        base["unknown_reasons"].append("Не хватает независимых глубин на весь интервал рейса и возврата")
    status = "in_plan" if all_calendars else "unknown"
    if not base["unknown_reasons"]:
        status = "conditional"
    if any(s["inside_plan"] is False for s in base["sections"]):
        status = "outside_plan"
    if insufficient:
        status = "shallow"
    if base["notices"]:
        status = "aids_closed" if any(n["kind"] == "navigation_aids_closed" for n in base["notices"]) else "restricted"
    base["passage_status"] = status
    if (base["late_by_hours"] or 0) > 0 and status in ("conditional", "in_plan", "unknown"):
        status = "late"
    base.update(status=status, label=LABELS[status])
    if status in ("outside_plan", "shallow", "aids_closed") or (base["late_by_hours"] or 0) > 0:
        base["risk"] = "high"
        base["potential_affected_t"] = tonnes
    elif status == "restricted":
        base["risk"] = "watch"
        base["potential_affected_t"] = tonnes
    elif status == "conditional":
        base["risk"] = "conditional"
    base["risk_notice"] = "Это проверка введённого плана, не вероятность срыва и не факт недопоставки."
    base["input_sha256"] = hashlib.sha256(json.dumps(request, sort_keys=True).encode()).hexdigest()
    return base


def demo_catalogue(catalogue):
    """Explicit independent depths for the Lena 2023 demonstration, never live."""
    data = json.loads(json.dumps(catalogue))
    source = dict(id="demo2023", title="Синтетические условия команды: Лена 2023",
                  url="https://github.com/Kishe555/severny-zavoz/tree/kir/data/navigation",
                  kind="synthetic", available_at="2023-08-15T00:00:00+00:00")
    data["sources"].append(source)
    for key, name in [("demo_yakutsk", "Демо: Якутск — Жатай"), ("demo_sangar", "Демо: Жатай — Сангар")]:
        data["sections"].append(dict(id=key, name=name, river="Лена", calendar=[dict(
            year=2023, opens="2023-05-25", closes="2023-10-16", reference_depth_m=None,
            depth_kind="synthetic_calendar", source_id="demo2023")]))
    data["route_bindings"].update({"lena-yakutsk-zhatay": dict(section_ids=["demo_yakutsk"], coverage="complete_demo"),
                                   "lena-zhatay-sangar": dict(section_ids=["demo_sangar"], coverage="complete_demo")})
    conditions = []
    for key, depth in [("demo_yakutsk", 1.8), ("demo_sangar", 1.1)]:
        conditions.append(dict(section_id=key, depth_m=depth,
            observed_at="2023-08-15T00:00:00+00:00", available_at="2023-08-15T00:00:00+00:00",
            valid_from="2023-08-15T00:00:00+00:00", valid_until="2023-08-18T00:00:00+00:00",
            evidence="synthetic", source_url=source["url"]))
    return data, conditions


@lru_cache(maxsize=32)
def model_context(issue_date, target_year, versions):
    """Reuse actual models with their event meanings and supported locations."""
    import pandas as pd
    from . import forecast as ice_forecast
    from .ice import from_season_day, to_season_day
    issue = pd.Timestamp(issue_date)
    result = dict(point_id="yakutsk_crossing", name="Лена у Якутска / Нижнего Бестяха",
                  scope="reference_point_only", low_water=dict(status="unavailable"),
                  ice_model=dict(status="unavailable"), ice_calendar={})
    manifest = json.loads((ROOT / "data/navigation/model_coverage.json").read_text())
    try:
        history = ice_forecast.history("yakutsk_crossing")
        for field, event in [("freezeup_day", "freezeup"), ("close_day", "breakup")]:
            past = []
            for hy, row in history.iterrows():
                if pd.isna(row[field]):
                    continue
                observed = from_season_day(float(row[field]), int(hy))
                if observed.date() < issue.date() and observed.year < target_year:
                    past.append(observed)
            past = sorted(past)[-10:]
            if len(past) >= 5:
                dates = [pd.Timestamp(target_year, d.month, min(d.day, 28) if d.month == 2 else d.day) for d in past]
                values = pd.Series([(d - pd.Timestamp(target_year, 1, 1)).days for d in dates])
                out = {k: str((pd.Timestamp(target_year, 1, 1) + pd.Timedelta(days=float(values.quantile(q)))).date())
                       for k, q in [("early", .1), ("median", .5), ("late", .9)]}
                out.update(n=len(past), last_observation=str(past[-1].date()), method="past_10_seasons_quantiles",
                           source="https://doi.org/10.5281/zenodo.17054619",
                           notice="Диапазон спутниковых датировок, не вероятность прохода судна и не разрешение.")
                result["ice_calendar"][event] = out
    except (ValueError, OSError, KeyError) as exc:
        result["ice_calendar_error"] = str(exc)
    try:
        from .low_water import forecast
        frame, meta = forecast(issue_date)
        result["low_water"] = dict(status="available", meta=meta, rows=[dict(
            date=str(r.target_date.date()), predicted_cm=float(r.predicted_cm),
            lower_cm=float(r.lower_cm), upper_cm=float(r.upper_cm), low_level_probability=float(r.probability))
            for r in frame.itertuples()], notice="Уровень относительно нуля поста; порог q20 не равен глубине и не является допуском судна.")
    except (ValueError, OSError, KeyError, RuntimeError, ImportError) as exc:
        result["low_water"] = dict(status="unavailable", reason=str(exc))
    # The existing 'open' model targets an ice road carrying 20 t. Never use it
    # as a vessel opening model. 'close' at this satellite point is spring breakup.
    if issue.month not in manifest["supported_months"]:
        result["ice_model"] = dict(status="out_of_season", reason="М1 вскрытия применяется к весеннему периоду; осенний ледостав показан отдельным многолетним ориентиром.")
    elif issue.year <= manifest["ice_training_last_hydro_year"]:
        result["ice_model"] = dict(status="training_overlap", reason="Этот сезон входил в обучение сохранённой ледовой М1; независимый прогноз для него не показывается.")
    else:
        try:
            if any(hashlib.sha256((ROOT / path).read_bytes()).hexdigest() != digest
                   for path, digest in manifest["files"].items()):
                raise ValueError("Изменились веса или архив ледовой М1; нужна новая проверка покрытия")
            day = int(to_season_day(issue, issue.year))
            last = ice_forecast.last_weather_day("yakutsk_crossing", issue.year)
            if last is None or last < day:
                raise ValueError("Нет погодного входа ледовой М1 на дату оценки")
            prediction = ice_forecast.forecast("yakutsk_crossing", issue.year, day, "close")
            if prediction is None or prediction["issue_day"] != day:
                raise ValueError("Ледовая М1 не выпустила прогноз на выбранную дату")
            result["ice_model"] = dict(status="available", event="spring_ice_breakup",
                early=str(prediction["q10_date"]), median=str(prediction["q50_date"]), late=str(prediction["q90_date"]),
                model=prediction["prediction_model"], training_last_hydro_year=manifest["ice_training_last_hydro_year"],
                notice="Прогноз начала разрушения ледостава. Открытие навигации и очищение русла подтверждаются отдельно.")
        except (ValueError, OSError, KeyError, RuntimeError, ImportError) as exc:
            result["ice_model"] = dict(status="unavailable", reason=str(exc))
    return result


class NavigationService:
    def __init__(self, network_loader, *, catalogue_path=CATALOGUE, directory=RUNTIME,
                 clock=now_utc, refresh_function=None):
        self.network_loader = network_loader
        self.catalogue_path = Path(catalogue_path)
        self.directory = Path(directory)
        self.clock = clock
        self.refresh_function = refresh_function or flood_observations.refresh
        self.auto_refresh = False
        self._stop = threading.Event()
        self._guard = threading.Lock()
        self._worker = None
        self._scheduler = None

    def refresh(self, force=False):
        with update_lock(self.directory / "refresh.lock") as acquired:
            if not acquired:
                return {"state": "busy"}
            prior = read_json(self.directory / "refresh.json")
            now = self.clock()
            delay = 300 if force else 1800 if prior.get("state") == "error" else 21600
            if prior.get("attempted_at") and now - timestamp(prior["attempted_at"]) < timedelta(seconds=delay):
                return {"state": "cached"}
            status = dict(attempted_at=now.isoformat())
            try:
                value = self.refresh_function("lena_yakutsk", directory=self.directory / "levels")
                status.update(state="ok", result=value, finished_at=self.clock().isoformat())
            except (ValueError, RuntimeError, OSError) as exc:
                status.update(state="error", error=type(exc).__name__)
            atomic_json(self.directory / "refresh.json", status)
            return status

    def request_refresh(self, force=False):
        with self._guard:
            if self._worker and self._worker.is_alive():
                return False
            def work():
                try:
                    self.refresh(force=force)
                except Exception:
                    import logging
                    logging.getLogger(__name__).exception("Navigation observations refresh failed")
            self._worker = threading.Thread(target=work, daemon=True, name="navigation-refresh")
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
                self._stop.wait(60)
        self._scheduler = threading.Thread(target=loop, daemon=True, name="navigation-scheduler")
        self._scheduler.start()

    def stop(self):
        self._stop.set()
        self.auto_refresh = False
        if self._scheduler:
            self._scheduler.join(timeout=1)

    def _catalogue(self, demo=False):
        value = load_catalogue(self.catalogue_path)
        return demo_catalogue(value) if demo else (value, [])

    def check(self, request):
        if not isinstance(request, dict):
            raise ValueError("Ожидался JSON рейса")
        if "demo" in request and not isinstance(request["demo"], bool):
            raise ValueError("Поле demo должно быть true или false")
        if request.get("demo") and request.get("as_of") != "2023-08-15":
            raise ValueError("Подписанный пример относится только к 15.08.2023")
        catalogue, conditions = self._catalogue(bool(request.get("demo")))
        if conditions:
            request = {**request, "conditions": conditions + request.get("conditions", [])}
        return check_voyage(self.network_loader(), catalogue, request, now=self.clock())

    def snapshot(self, as_of=None, departure_at=None, demo=False):
        cutoff = decision_time(as_of, self.clock())
        if demo and as_of != "2023-08-15":
            raise ValueError("Демо относится только к 15.08.2023")
        catalogue, _ = self._catalogue(demo)
        network = self.network_loader()
        rows = [check_voyage(network, catalogue, dict(route_id=r["id"], as_of=as_of,
                    departure_at=departure_at, demo=demo), now=self.clock()) for r in network["routes"]]
        latest = None
        observations = flood_observations.observations("lena_yakutsk", directory=self.directory / "levels", now=cutoff)
        if observations:
            latest = max(observations, key=lambda r: r["observed_at"])
            latest = {**latest, "fresh": cutoff - timestamp(latest["observed_at"]) <= timedelta(days=1)}
        day = cutoff.astimezone(YAKUTSK).date()
        target_year = timestamp(departure_at).astimezone(YAKUTSK).year if departure_at else day.year
        paths = [ROOT / "data/navigation/model_coverage.json", ROOT / "data/processed/yakutsk_sat_seasons.csv",
                 ROOT / "data/flood/levels/lena_yakutsk.json.gz", ROOT / "models/m1_close.cbm",
                 ROOT / "data/processed/m1_dataset_close.csv"]
        paths += list((ROOT / "models/flood_m1_quantile").glob("lena_yakutsk*"))
        from .forecast import data_version
        versions = tuple(p.stat().st_mtime_ns for p in paths) + (data_version(),)
        return dict(as_of=cutoff.isoformat(), as_of_date=day.isoformat(), checked_at=self.clock().isoformat(),
                    is_live=day == self.clock().astimezone(YAKUTSK).date() and not demo,
                    demo=demo, catalogue_checked_at=catalogue["checked_at"],
                    counts={k: sum(r["status"] == k for r in rows) for k in LABELS},
                    routes=rows, models=model_context(day.isoformat(), target_year, versions),
                    gauge=latest, auto_refresh=self.auto_refresh, refresh_interval_hours=6,
                    refresh_status=read_json(self.directory / "refresh.json"),
                    notice="Плановые периоды и прогнозы не являются разрешением. Нужны независимые глубины всех участков, осадка, подтверждённый флот и действующие ограничения.")
