"""Загрузка открытых данных для прогнозов навигации на Яне и Индигирке.

1. Расход GloFAS v4 (Open-Meteo Flood API), 1984–2026, в речных ячейках у пунктов:
   data/navigation/glofas/<пункт>.json — неизменённый ответ, URL, время и SHA-256.
2. Архив прогнозов GFS (Open-Meteo Previous Runs API) на 6 суток вперёд,
   осень 2021–2026: data/navigation/gfs/<пункт>.csv — для каждой даты выпуска
   только прогнозы, выпущенные накануне (как в okno/weather_forecast.py).
3. Погода ERA5 в пунктах навигации — общим загрузчиком scripts/download_data.py.

python scripts/download_navigation_data.py            # всё
python scripts/download_navigation_data.py --only gfs
"""
import argparse
import datetime as dt
import hashlib
import json
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT/'scripts'))

import pandas as pd
import requests

from okno.navigation_forecast import GFS_DIR, GLOFAS_DIR, GLOFAS_SOURCE, POINTS
from okno.weather_forecast import API_URL, HORIZON, MODEL, from_hourly

FLOOD_API = 'https://flood-api.open-meteo.com/v1/flood'
# Ячейки выбраны поиском: наибольший средний расход за июль 2020 в окне ±0,2° / ±0,4°.
CELLS = {'ust_kuyga': (70.12501, 135.27502), 'nizhneyansk': (71.275, 135.92502),
         'belaya_gora': (68.525, 146.57501), 'chokurdakh': (70.62501, 148.32501),
         'verkhoyansk': (67.575005, 133.77502)}
GFS_POINTS = ('nizhneyansk', 'chokurdakh', 'gauge_3414', 'gauge_3489')


def get(url, params):
    for attempt in range(6):
        r = requests.get(url, params=params, timeout=300)
        if r.status_code == 429 or r.status_code >= 500:
            time.sleep(60*(attempt+1)); continue
        r.raise_for_status(); return r
    raise RuntimeError(f'Не удалось загрузить {url}')


def glofas():
    GLOFAS_DIR.mkdir(parents=True, exist_ok=True)
    for pid, (lat, lon) in CELLS.items():
        r = get(FLOOD_API, dict(latitude=lat, longitude=lon, daily='river_discharge', start_date='1984-01-01',
                                end_date='2026-11-30', models='seamless_v4'))
        payload = r.json(); raw = json.dumps(payload, ensure_ascii=True, separators=(',', ':'))
        env = dict(point_id=pid, payload=payload, sha256=hashlib.sha256(raw.encode()).hexdigest(), url=r.url,
                   fetched_at=dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds'), source=GLOFAS_SOURCE,
                   model='GloFAS v4 seamless (models=seamless_v4)',
                   cell_selection='ячейка с наибольшим средним расходом за июль 2020 в окне ±0,2° широты / ±0,4° долготы от посёлка')
        (GLOFAS_DIR/f'{pid}.json').write_text(json.dumps(env, ensure_ascii=False)+'\n', encoding='utf-8')
        print('GloFAS', pid, flush=True); time.sleep(20)


def coords(point):
    if point.startswith('gauge_'):
        from download_data import gauge_coordinates
        row = gauge_coordinates().loc[int(point.split('_')[1])]
        return float(row.Lat), float(row.Long)
    return POINTS[point]['lat'], POINTS[point]['lon']


def gfs(years=range(2021, 2027)):
    GFS_DIR.mkdir(parents=True, exist_ok=True)
    for point in GFS_POINTS:
        lat, lon = coords(point); frames = []
        for year in years:
            issues = list(pd.date_range(f'{year}-09-01', f'{year}-11-10'))
            params = dict(latitude=lat, longitude=lon, models=MODEL, timezone='GMT', temperature_unit='celsius',
                          hourly=','.join(f'temperature_2m_previous_day{i}' for i in range(2, 8)),
                          start_date=(issues[0]+pd.Timedelta(days=1)).date().isoformat(),
                          end_date=(issues[-1]+pd.Timedelta(days=HORIZON)).date().isoformat())
            frames.append(from_hourly(get(API_URL, params).json(), point, issues))
            print('GFS', point, year, len(frames[-1]), flush=True); time.sleep(5)
        frame = pd.concat(frames, ignore_index=True)
        frame.to_csv(GFS_DIR/f'{point}.csv', index=False, date_format='%Y-%m-%dT%H:%M:%S%z')


def era5():
    from download_data import update_point
    for pid in ('ust_kuyga', 'nizhneyansk', 'belaya_gora'):
        p = dict(id=pid, lat=POINTS[pid]['lat'], lon=POINTS[pid]['lon'])
        update_point(p, ROOT/f'data/weather/{pid}.csv', '1997-01-01', '2026-11-26')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--only', choices=['glofas', 'gfs', 'era5'])
    args = parser.parse_args()
    for name, fn in (('glofas', glofas), ('era5', era5), ('gfs', gfs)):
        if args.only in (None, name):
            fn()
