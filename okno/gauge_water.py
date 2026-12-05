"""Dated GloFAS water-abundance signals at map posts, never fairway depths.

Q20/Q35 refer to the same grid cell, season and previous years. They are
statistical reference bands, not navigation limits or calibrated probabilities.
Operational responses stay in runtime and never enter model training archives.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import logging
import math
from pathlib import Path
import threading

import numpy as np
import requests

from .map_weather import atomic_json
from .official_hydro import stamp
from .route_atlas import CATALOGUE, distance
from .winter_refresh import load_json

API = 'https://flood-api.open-meteo.com/v1/flood'
SOURCE = 'https://open-meteo.com/en/docs/flood-api'
DIRECTORY = Path(__file__).resolve().parents[1] / 'data/northern_supply/runtime/gauge_water'
MAX_AGE = timedelta(hours=26)
log = logging.getLogger(__name__)


def series(envelope, gauge):
    """Reject wrong posts, cells, units, malformed dates and corrupt responses."""
    if envelope.get('gauge_id') != gauge['id'] or envelope.get('model') != 'seamless_v4':
        raise ValueError('Ответ относится к другому посту или модели')
    if any(abs(float(envelope[k])-gauge[k]) > .0001 for k in ('lat', 'lon')):
        raise ValueError('Изменились координаты поста')
    payload = envelope['payload']
    raw = json.dumps(payload, sort_keys=True, separators=(',', ':')).encode()
    if hashlib.sha256(raw).hexdigest() != envelope['sha256']:
        raise ValueError('Повреждён исходный ответ')
    if distance([gauge['lon'], gauge['lat']], [payload['longitude'], payload['latitude']]) > 15:
        raise ValueError('Ячейка GloFAS слишком далеко от поста')
    if envelope.get('river_match_verified'):
        cell = gauge.get('verified_water_cell') or {}
        if not isinstance(cell, dict):
            raise ValueError('Некорректная запись привязки ячейки')
        if (not str(cell.get('source_url') or '').startswith('https://') or cell.get('river') != gauge.get('river')
                or not cell.get('verified_at') or date.fromisoformat(cell['verified_at']) > stamp(envelope['fetched_at']).date()
                or distance([cell['lon'], cell['lat']], [payload['longitude'], payload['latitude']]) > 1):
            raise ValueError('Нет подтверждения привязки ячейки к реке')
    if payload['daily_units'].get('river_discharge') != 'm³/s':
        raise ValueError('Не подтверждены единицы расхода')
    daily = payload['daily']
    if len(daily['time']) != len(daily['river_discharge']):
        raise ValueError('Неполный ряд расхода')
    rows = {}
    previous = None
    for day, value in zip(daily['time'], daily['river_discharge']):
        day = date.fromisoformat(day)
        if previous is not None and day <= previous:
            raise ValueError('Даты расхода повторяются или не упорядочены')
        previous = day
        if value is not None:
            value = float(value)
            if not math.isfinite(value) or value < 0:
                raise ValueError('Некорректный расход')
            rows[day] = value
    return rows


def fetch(gauge, now, *, historical=False):
    cell = gauge.get('verified_water_cell')
    selected = cell if cell else gauge
    params = dict(latitude=selected['lat'], longitude=selected['lon'],
                  daily='river_discharge', models='seamless_v4')
    if historical:
        params.update(start_date=f'{now.year-10}-01-01', end_date=f'{now.year-1}-12-31')
    else:
        params.update(past_days=1, forecast_days=31)
    response = requests.get(API, params=params, timeout=(6, 25))
    response.raise_for_status()
    payload = response.json()
    envelope = dict(gauge_id=gauge['id'], lat=gauge['lat'], lon=gauge['lon'],
                    model='seamless_v4', source_url=response.url, fetched_at=now.isoformat(),
                    river_match_verified=bool(cell),
                    payload=payload, training_until=f'{now.year-1}-12-31' if historical else None,
                    sha256=hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(',', ':')).encode()).hexdigest())
    series(envelope, gauge)
    return envelope


def seasonal_bands(history, target, issue_year):
    values, years = [], set()
    for day, q in history.items():
        if day.year >= issue_year:
            continue
        # A leap reference year preserves Feb 29 without shifting other months.
        delta = abs((day.replace(year=2000)-target.replace(year=2000)).days)
        if min(delta, 366-delta) <= 15:
            values.append(q)
            years.add(day.year)
    if len(years) < 8 or len(values) < 8*20:
        raise ValueError('Для сезонного порога нужны восемь прошлых лет наблюдений модели')
    return tuple(float(q) for q in np.quantile(values, [.2, .35]))


def assess(gauge, row, history, now, days):
    target = (now+timedelta(days=days)).date()
    base = dict(status='unknown', label='Нет оценки маловодья', target_date=target.isoformat(),
                days=days, can_pass=None, supports_navigation=False,
                source_url=SOURCE, source_kind='modelled_discharge', units='м³/с',
                scope='reference_grid_cell', river_match_verified=False,
                reason='Нет свежего прогнозного расхода для этого поста.', curve=[])
    try:
        env = row.get('forecast')
        if not env:
            return {**base, 'reason': row.get('error', base['reason'])}
        base.update(fetched_at=env['fetched_at'], source_url=env['source_url'])
        age = now-stamp(env['fetched_at'])
        if row.get('status') != 'ok' or not timedelta(0) <= age <= MAX_AGE:
            return {**base, 'reason': 'Нет свежего успешного выпуска; последний ответ сохранён с прежней датой.'}
        forecast = series(env, gauge)
        base['curve'] = [dict(date=day.isoformat(), discharge_m3s=forecast.get(day))
                         for day in (now.date()+timedelta(days=k) for k in range(1, days+1))]
        base['discharge_m3s'] = forecast.get(target)
        if target not in forecast:
            return {**base, 'reason': 'Выбранная дата не покрыта прогнозом источника.'}
        if target.month not in (6, 7, 8, 9):
            return {**base, 'status': 'not_applicable', 'label': 'Вне летнего периода',
                    'reason': 'Сигнал летнего маловодья оценивается в июне–сентябре. Зимой отдельно смотрите ледовое окно.'}
        if not history:
            return {**base, 'reason': 'Сезонный архив для сравнения ещё не загружен.'}
        if stamp(history['fetched_at']) > now:
            return {**base, 'reason': 'Архив ещё не был доступен на дату оценки.'}
        if distance([history['payload']['longitude'], history['payload']['latitude']],
                    [env['payload']['longitude'], env['payload']['latitude']]) > 1:
            return {**base, 'reason': 'Ячейки сезонного архива и прогноза различаются.'}
        archive = series(history, gauge)
        q20, q35 = seasonal_bands(archive, target, now.year)
        q = forecast[target]
        state = 'high' if q <= q20 else 'watch' if q <= q35 else 'low'
        labels = dict(high='Высокий сигнал маловодья', watch='Пониженная водность', low='Сигнал маловодья не выявлен')
        verified = bool(env.get('river_match_verified') and history.get('river_match_verified'))
        if not verified:
            return {**base, 'label': 'Привязка ячейки не проверена',
                    'threshold_q20_m3s': round(q20, 2), 'threshold_q35_m3s': round(q35, 2),
                    'reason': 'Доступен справочный расход ячейки, но её принадлежность нужному руслу не подтверждена. Сигнал реки не классифицируется.'}
        return {**base, 'status': state, 'label': labels[state],
                'river_match_verified': True,
                'threshold_q20_m3s': round(q20, 2), 'threshold_q35_m3s': round(q35, 2),
                'reason': 'Сравнение прогнозного расхода с сезонными Q20/Q35 за предыдущие годы в проверенной ячейке. Глубина и допуск судна не определяются.'}
    except (ValueError, KeyError, TypeError, OverflowError) as exc:
        return {**base, 'status': 'unknown', 'label': 'Нет оценки маловодья', 'reason': str(exc)}


def update(directory=DIRECTORY, *, now=None, catalogue=None, fetcher=fetch):
    directory = Path(directory)
    now = now or datetime.now(timezone.utc)
    catalogue = catalogue or load_json(CATALOGUE)
    old = load_json(directory/'snapshot.json')
    rows = dict(old.get('gauges', {}))
    def collect(gauge):
        row = dict(rows.get(gauge['id'], {}))
        try:
            forecast = fetcher(gauge, now)
            series(forecast, gauge)
            row.update(status='ok', forecast=forecast)
            row.pop('error', None)
            # Winter discharge is shown, but not classified as summer low water.
            # Cache past years separately; never append forecasts to this history.
            if any(d.month in (6, 7, 8, 9) for d in series(forecast, gauge)):
                path = directory/'history'/(gauge['id']+'.json')
                history = load_json(path)
                try:
                    series(history, gauge)
                    same_cell = (bool(history.get('river_match_verified')) == bool(forecast.get('river_match_verified'))
                                 and distance([history['payload']['longitude'], history['payload']['latitude']],
                                              [forecast['payload']['longitude'], forecast['payload']['latitude']]) <= 1)
                except (KeyError, ValueError, TypeError):
                    same_cell = False
                if history.get('training_until') != f'{now.year-1}-12-31' or not same_cell:
                    history = fetcher(gauge, now, historical=True)
                    series(history, gauge)
                    atomic_json(path, history)
        except Exception as exc:
            row.update(status='error', error=str(exc)[:180])
        row['checked_at'] = now.isoformat()
        return gauge['id'], row
    with ThreadPoolExecutor(max_workers=2) as pool:
        rows.update(pool.map(collect, catalogue['gauges']))
    atomic_json(directory/'snapshot.json', dict(checked_at=now.isoformat(), gauges=rows))
    return dict(gauges=len(rows), errors=sum(r.get('status') != 'ok' for r in rows.values()))


class WaterService:
    def __init__(self, directory=DIRECTORY, interval_seconds=86400, clock=None, collector=update):
        self.directory = Path(directory)
        self.interval_seconds = max(60, float(interval_seconds))
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.collector = collector
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._worker = self._scheduler = None

    @property
    def auto_refresh(self):
        return self._scheduler is not None and self._scheduler.is_alive()

    def snapshot(self, days=14):
        if not isinstance(days, int) or not 1 <= days <= 30:
            raise ValueError('Горизонт должен быть от 1 до 30 дней')
        now = self.clock()
        data = load_json(self.directory/'snapshot.json')
        rows = data.get('gauges', {})
        gauges = [dict(id=g['id'], assessment=assess(g, rows.get(g['id'], {}),
                  load_json(self.directory/'history'/(g['id']+'.json')), now, days))
                  for g in load_json(CATALOGUE)['gauges']]
        return dict(as_of=now.isoformat(), days=days, checked_at=data.get('checked_at'),
                    target_date=(now+timedelta(days=days)).date().isoformat(), gauges=gauges,
                    auto_refresh=self.auto_refresh, interval_hours=self.interval_seconds/3600,
                    updating=self._worker is not None and self._worker.is_alive())

    def request_refresh(self):
        with self._lock:
            if self._worker and self._worker.is_alive():
                return False
            def work():
                try:
                    self.collector(self.directory, now=self.clock())
                except Exception:
                    log.exception('Water refresh failed; retaining last snapshot')
            self._worker = threading.Thread(target=work, daemon=True, name='gauge-water-update')
            self._worker.start()
            return True

    def start(self):
        if self.auto_refresh:
            return
        self._stop.clear()
        def loop():
            while not self._stop.is_set():
                data = load_json(self.directory/'snapshot.json')
                try:
                    age = self.clock()-stamp(data['checked_at'])
                    due = age < timedelta(0) or age >= timedelta(seconds=self.interval_seconds)
                except (KeyError, ValueError, TypeError):
                    due = True
                if due:
                    self.request_refresh()
                self._stop.wait(60)
        self._scheduler = threading.Thread(target=loop, daemon=True, name='gauge-water-scheduler')
        self._scheduler.start()

    def stop(self):
        self._stop.set()
        if self._scheduler:
            self._scheduler.join(timeout=2)
