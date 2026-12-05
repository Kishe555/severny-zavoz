"""Extend the atlas using measured ice archives and verified Meteo-DV post metadata."""
import json
from pathlib import Path
import sys

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def build():
    path = ROOT / 'data/routes/atlas.json'
    data = json.loads(path.read_text())
    sources = {s['id'] for s in data['sources']}
    for source in [
        dict(id='ice-archive', title='Архив сроков и толщины речного льда, 1970–2012',
             url='https://doi.org/10.18739/A22Z12Q02', publisher='Arctic Data Center, Shiklomanov et al.',
             published_at=None, checked_at='2026-12-05', note='Архив измерений, не текущая толщина и не журнал открытия переправ.'),
        dict(id='pangaea-ice', title='Архив толщины льда и снега северо-востока России',
             url='https://doi.org/10.1594/PANGAEA.925460', publisher='PANGAEA, Makarieva et al.',
             published_at=None, checked_at='2026-12-05', note='CC BY 4.0. В выбранных рядах есть измерения до 2018 года.'),
        dict(id='meteo-dv', title='ГИС Метео-ДВ: гидрологические посты',
             url='https://meteo-dv.ru/hydro_dfo/', publisher='Росгидромет / Дальневосточное УГМС',
             published_at=None, checked_at='2026-12-05', note='Проверяется ежедневно. Дата проверки не заменяет дату измерения.'),
        dict(id='upravtodor', title='Оперативная информация об автозимниках и переправах',
             url='https://xn--14-6kcik3dbdjfsh.xn--p1ai/', publisher='ГКУ «Управтодор РС(Я)»',
             published_at=None, checked_at='2026-12-05', note='Официальный статус и допустимая полная масса конкретной переправы.'),
    ]:
        if source['id'] not in sources:
            data['sources'].append(source)
    points = pd.read_csv(ROOT / 'data/processed/gauges.csv').set_index('gauge_code')
    measurements = pd.read_csv(ROOT / 'data/processed/hydro_ice_thickness.csv')
    profiles = {
        3074: ('Кута', 'Ново-Ильинка', 'lena'), 3087: ('Киренга', 'Шорохово', 'lena'),
        3156: ('Нюя', 'Курум', 'lena'), 3157: ('Большой Патом', 'Патома', 'lena'),
        3198: ('Жуя', 'Светлый', 'lena'), 3202: ('Намана', 'Мекимдя', 'lena'),
        3210: ('Ботома', 'Бролог', 'lena'), 3219: ('Алдан', 'Томмот', 'lena'),
        3248: ('Тимптон', 'Усть-Тимптон', 'lena'), 3277: ('Аллах-Юнь', 'Аллах-Юнь', 'lena'),
        3414: ('Яна', 'Верхоянск', 'yana'), 1001: ('Колыма', 'Оротук', 'kolyma'),
        1010: ('Колыма', 'Усть-Среднекан', 'kolyma'), 1018: ('Колыма', 'Зырянка', 'kolyma'),
    }
    existing = {g['id'] for g in data['gauges']}
    for code, (river, site, basin) in profiles.items():
        if f'gauge-{code}' in existing:
            continue
        p = points.loc[code]
        rows = measurements[measurements.gauge_code.eq(code) & measurements.ice_cm.notna()].sort_values('date')
        last = rows.iloc[-1]
        source = 'pangaea-ice' if code in {1001, 1010, 1018} else 'ice-archive'
        data['gauges'].append(dict(id=f'gauge-{code}', name=site, river=river,
            station_code=str(code), basin_id=basin, lat=float(p.lat), lon=float(p.lon),
            coordinate_source=next(s['url'] for s in data['sources'] if s['id']==source),
            source_ids=[source, 'meteo-dv'], variable='ice_cm', units='см',
            first_date=rows.date.min(), last_date=str(last.date), last_value=float(last.ice_cm),
            last_flag='archive', version='local-verified-ice-archives', checked_at='2026-12-05',
            records=len(rows), missing_rows=int(measurements[measurements.gauge_code.eq(code)].ice_cm.isna().sum()),
            model_point_id=f'gauge_{code}',
            scope_note='Архив толщины льда на посту. Расчёт у поста не определяет состояние всей реки или допуск переправы.'))
    # Exact station metadata and last values returned by the public guest interface,
    # get_info.php, type=2, date_time_type=Last, date_loc=2026-12-05 00:00 (UTC).
    current = [
        (3027, 'Витим', 59.45, 112.58, '2026-12-03', 60),
        (3028, 'Пеледуй', 59.65, 112.8, '2026-12-03', 390),
        (3030, 'Ленск', 60.72, 114.88, '2026-12-01', 73),
        (3041, 'Покровск', 61.47, 129.17, '2026-12-02', 873),
        (3042, 'Табага', 61.83, 129.6, '2026-11-30', 190),
        (3045, 'Якутск', 62.03, 129.75, '2026-11-30', -130),
    ]
    for code, site, lat, lon, day, value in current:
        if f'gauge-{code}' in existing:
            continue
        data['gauges'].append(dict(id=f'gauge-{code}', name=site, river='Лена',
            station_code=str(code), basin_id='lena', lat=lat, lon=lon,
            coordinate_source='https://meteo-dv.ru/hydro_dfo/', source_ids=['meteo-dv'],
            variable='water_level_cm', units='см над нулём поста', first_date=day,
            last_date=day, last_value=value, last_flag='measured', version='meteo-dv-2026-12-05',
            checked_at='2026-12-05', records=1, missing_rows=0, model_point_id=None,
            scope_note='Уровень воды над местным нулём поста не является толщиной льда, глубиной или разрешением проезда.'))
    for g in data['gauges']:
        g.setdefault('model_point_id', f"gauge_{g['station_code']}" if int(g['station_code']) in points.index else None)
        code=int(g['station_code'])
        g['region']='irkutsk' if code in {3074,3087,3198} else 'magadan' if code in {1001,1010} else 'yakutia'
    if not any(p['id']=='khatassy' for p in data['points']):
        data['points'].append(dict(id='khatassy', name='Хатассы', lat=61.90638, lon=129.63303,
            role='Подход к ледовому автозимнику Хатассы — Нижний Бестях',
            coordinate_kind='settlement_center',
            coordinate_source='https://geocoding-api.open-meteo.com/v1/get?id=2022564&language=ru'))
    data['crossings'] = [dict(id='khatassy-bestyakh', name='Хатассы — Нижний Бестях',
        basin_id='lena', river='Лена', origin='khatassy', destination='nizhny_bestyakh',
        reference_gauge_ids=['gauge-3042', 'gauge-3045'],
        aliases=['хатассы', 'нижнийбестях'], source_ids=['upravtodor'],
        location_kind='settlement_reference',
        notice='Обзорная привязка к населённым пунктам; это не трасса переправы. Ближайшие гидропосты не заменяют измерений на её полосах.')]
    for route in data['journeys']:
        if route['id']=='rail-yakutsk-ice':
            route['legs'][1].update(via=['khatassy'], crossing_ids=['khatassy-bestyakh'])
            route['legs'][1]['source_ids'] = list(dict.fromkeys(route['legs'][1]['source_ids']+['upravtodor']))
            route['legs'][1]['note'] = 'Ледовый участок Хатассы — Нижний Бестях проверяется отдельно. Статус переправы не подтверждает проезд по всем подъездным дорогам.'
            route['source_ids'] = list(dict.fromkeys(route['source_ids']+['upravtodor']))
    data['checked_at'] = '2026-12-05'
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2)+'\n')
    print(f"{len(data['gauges'])} gauges, {len(data['points'])} points")


if __name__ == '__main__':
    build()
