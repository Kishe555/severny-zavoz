"""Данные вкладок «Яна» и «Индигирка»: прогноз по участкам и датам, календарь условий, гидропосты, свежесть.

Отдельно показываются (1) подтверждённый на дату решения статус — опубликованные и наблюдённые сведения,
(2) прогноз модели — расход GloFAS (модельный, не замер) → индекс глубины перекатов и начало ледовых явлений,
(3) за горизонтом прогноза (21 сут) — сезонный сценарий: 10-й процентиль расхода этого дня за 1997–2025.

Уровень поста не равен глубине судового хода. Глубина перекатов — модельный индекс по допущению
«расход → глубина» (okno/navigation_forecast.py), проверенный по направлению изменений на бюллетенях АЛБ.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
import json
from functools import lru_cache

import pandas as pd

from . import navigation_forecast as NF
from . import navigation_view as nav
from .northern_supply import capacities, day, row_kind
from .paths import DATA

RIVER_OF_NODE = {'nizhneyansk': 'Яна', 'ust_kuyga': 'Яна', 'batagay': 'Яна', 'verkhoyansk': 'Яна',
                 'chokurdakh': 'Индигирка', 'belaya_gora': 'Индигирка', 'khonuu': 'Индигирка'}
# Плечи, которым прогноз перекатов меняет глубину (критическая точка — расход у перекатов).
RIFTS = {'Яна': ('yana_river', 'yana_lighter'), 'Индигирка': ('indigirka_river', 'indigirka_lighter')}
# Цвета состояний — те же, что в app/ui.py (STATUS_COLORS); на экране всегда с подписью.
STATUS = {'доступен': '#4f9a6c', 'доступен с ограничениями': '#e0a63a', 'закрыт': '#c0392b',
          'данных недостаточно': '#a7b0b8'}


def river_routes(scenario, river):
    """Плечи сценария, относящиеся к реке: заканчиваются в её пункте или начинаются в нём."""
    return [r for r in scenario['routes']
            if RIVER_OF_NODE.get(r['destination']) == river or RIVER_OF_NODE.get(r['origin']) == river]


def river_orders(scenario, river):
    return [o for o in scenario['orders'] if RIVER_OF_NODE.get(o['destination']) == river]


# ---------------------------------------------------------------- гидропосты и свежесть
@lru_cache(maxsize=1)
def _arcticgro():
    d = json.loads((DATA / 'routes/gauge-provenance.json').read_text(encoding='utf-8'))
    return d


@lru_cache(maxsize=1)
def _rarcticnet():
    path = DATA / 'raw/r_arcticnet/yana_indigirka_sites.txt'
    t = pd.read_csv(path, sep='\t', dtype=str)
    t.columns = [c.strip('"') for c in t.columns]
    return t


def gauges(river):
    """Гидропосты и точки данных: идентификатор, координаты, река, измерения, период, источник, статус."""
    rows = []
    sites = _rarcticnet()
    names = {'3414': ('Яна', 'Верхоянск'), '3483': ('Яна', 'Бытантай — Асар'),
             '3507': ('Индигирка', 'Алгы — Алгы'), '3518': ('Индигирка', 'Нера — Нерская Труда')}
    for r in sites.itertuples(index=False):
        code = str(r.Code).strip()
        if names.get(code, ('',))[0] != river:
            continue
        rows.append({'Идентификатор': code, 'Пост': names[code][1], 'Широта': float(r.Lat), 'Долгота': float(r.Long),
                     'Река / бассейн': river, 'Измерения': 'суточный расход, м³/с',
                     'Период': f'{int(float(r.MinOfYear))}–{int(float(r.MaxOfYear))}',
                     'Источник': 'R-ArcticNET v4.0 (UNH)', 'Время измерения': f'до {int(float(r.MaxOfYear))} г.',
                     'Загружено': 'data/raw/r_arcticnet (05.12.2026)', 'Статус': 'исторический: действующим не обозначается'})
    meta = _arcticgro()
    for st in meta['stations']:
        if st['river_ru'] != river:
            continue
        rows.append({'Идентификатор': st['station_code'], 'Пост': st['station_ru'], 'Широта': None, 'Долгота': None,
                     'Река / бассейн': river, 'Измерения': 'суточный расход, м³/с (Росгидромет)',
                     'Период': f"{st['first_date']} – {st['last_date']}", 'Источник': f"ArcticGRO {meta['version']}",
                     'Время измерения': f"последнее {st['last_date']} (флаг {st['last_flag']}), утверждено до {st['last_approved_date']}",
                     'Загружено': meta['retrieved_at_utc'][:10], 'Статус': 'архив расхода; не текущий уровень и не глубина'})
    for pid, p in NF.POINTS.items():
        if p['river'] != river:
            continue
        env = json.loads((NF.GLOFAS_DIR / f'{pid}.json').read_text(encoding='utf-8'))
        last = NF.discharge(pid).index.max()
        rows.append({'Идентификатор': f'GloFAS:{pid}', 'Пост': p['name'], 'Широта': p['lat'], 'Долгота': p['lon'],
                     'Река / бассейн': river, 'Измерения': 'расход, м³/с — МОДЕЛЬНЫЙ (GloFAS v4), не замер',
                     'Период': f"1997 – {last:%d.%m.%Y}", 'Источник': 'Open-Meteo Flood API',
                     'Время измерения': f'модельный ряд до {last:%d.%m.%Y}', 'Загружено': env['fetched_at'][:16].replace('T', ' '),
                     'Статус': 'модель; используется в прогнозе'})
    if river == 'Яна':
        b = nav.bulletins()
        rows.append({'Идентификатор': 'АЛБ:Усть-Куйга', 'Пост': 'Усть-Куйга (бюллетень АЛБ)', 'Широта': 70.002,
                     'Долгота': 135.549, 'Река / бассейн': river,
                     'Измерения': 'уровень поста, см; лимитирующие глубины участков, см',
                     'Период': f"{b.date.min():%d.%m.%Y} – {b.date.max():%d.%m.%Y}", 'Источник': 'Администрация Ленского бассейна',
                     'Время измерения': f"последний выпуск {b.date.max():%d.%m.%Y}", 'Загружено': 'data/navigation/yana_bulletins_2026.csv',
                     'Статус': 'наблюдения 2026; только проверка модели'})
    return pd.DataFrame(rows)


def freshness(river, as_of):
    """Качество и свежесть: что, по какую дату, когда загружено, устарело ли на дату решения."""
    as_of = day(as_of)
    out = []
    for pid, p in NF.POINTS.items():
        if p['river'] != river:
            continue
        env = json.loads((NF.GLOFAS_DIR / f'{pid}.json').read_text(encoding='utf-8'))
        last = NF.discharge(pid).index.max().date()
        out.append(dict(Данные=f'Расход GloFAS, {p["name"]}', Вид='модель', **{'По дату': f'{last:%d.%m.%Y}',
                        'Загружено': env['fetched_at'][:10], 'На дату решения': 'есть' if last >= as_of else 'НЕТ — устарело'}))
    t = NF.temperature(f"gauge_{NF.ICE_GAUGE[river]}")
    out.append(dict(Данные=f"Температура ERA5 у поста {NF.ICE_GAUGE[river]}", Вид='реанализ',
                    **{'По дату': f'{t.index.max():%d.%m.%Y}', 'Загружено': 'data/weather',
                       'На дату решения': 'есть' if t.index.max().date() >= as_of else 'НЕТ — устарело'}))
    h = NF.ice_history(NF.ICE_GAUGE[river])
    out.append(dict(Данные=f"Даты ледовых явлений, пост {NF.ICE_GAUGE[river]}", Вид='наблюдения (архив)',
                    **{'По дату': f'{int(h.year.max())} г.', 'Загружено': 'Shiklomanov et al.', 'На дату решения': 'архив для порогов'}))
    if river == 'Яна':
        b = nav.bulletins()
        known = b[b.date <= pd.Timestamp(as_of)]
        out.append(dict(Данные='Бюллетени АЛБ: уровень и глубины', Вид='наблюдения',
                        **{'По дату': f'{known.date.max():%d.%m.%Y}' if len(known) else '—', 'Загружено': 'albvvp.ru',
                           'На дату решения': 'есть' if len(known) and known.date.max().date() >= as_of - timedelta(days=3)
                           else 'старше 3 сут' if len(known) else 'нет выпусков'}))
    return pd.DataFrame(out)


# ---------------------------------------------------------------- суточный прогноз
def daily(river, as_of, days_before=30):
    """Ряд по дням: модельный расход и индекс глубины до даты решения; прогноз 1–21 сут; лёд."""
    as_of = day(as_of)
    rating = NF.ratings()[river]
    q = NF.discharge(rating.point)
    hist = q[(q.index > pd.Timestamp(as_of - timedelta(days=days_before))) & (q.index <= pd.Timestamp(as_of))]
    past = pd.DataFrame({'date': hist.index.date, 'q': hist.values, 'depth': rating.depth(hist.values)})
    fc = NF.depth_forecast(river, as_of)
    ice = NF.navigation_end(river, as_of)
    return dict(point=NF.POINTS[rating.point]['name'], past=past, forecast=fc, ice=ice, basis=rating.basis,
                ice_point=NF.POINTS[ice['point']]['name'])


@lru_cache(maxsize=4)
def seasonal(river):
    """Сезонный сценарий за горизонтом прогноза: 10-й процентиль расхода дня года за 1997–2025."""
    rating = NF.ratings()[river]
    q = NF.discharge(rating.point)
    q = q[(q.index.year >= 1997) & (q.index.year <= 2025)]
    p10 = q.groupby(q.index.day_of_year).quantile(0.1)
    return p10, rating


def apply_model_forecast(scenario, rivers=('Яна', 'Индигирка')):
    """Подставляет прогноз модели на дату решения в условия плеч перекатов (вид forecast, опубликовано as_of).

    1–21 сут — нижняя граница прогноза глубины; дальше — сезонный сценарий; закрытие — с 90 %-й даты
    начала ледовых явлений. Официальные закрытия сценария остаются в силе (их не отменяет прогноз).
    """
    s = deepcopy(scenario)
    as_of = day(s['as_of'])
    ids = {r['id']: r for r in s['routes']}
    end = as_of + timedelta(days=s['horizon_days'] + 15)
    new = []
    for river in rivers:
        rifts = [rid for rid in RIFTS[river] if rid in ids]
        if not rifts:
            continue
        fc = NF.depth_forecast(river, as_of)
        ice = NF.navigation_end(river, as_of)
        close = as_of + timedelta(days=1) if ice['reached'] else ice['q90']
        p10, rating = seasonal(river)
        depth = {d: float(v) for d, v in zip(fc.date, fc.depth_low)}
        d = as_of + timedelta(days=1)
        while d <= end:
            if d in depth:
                value, src = depth[d], (f'Модель навигации, выпуск {as_of:%d.%m}: глубина переката по 10 % прогноза '
                                        f'расхода GloFAS; {rating.basis}')
            else:
                value = float(rating.depth(p10.get(pd.Timestamp(d).day_of_year, p10.iloc[-1])))
                src = (f'Модель навигации, выпуск {as_of:%d.%m}: за горизонтом 21 сут — СЕЗОННЫЙ СЦЕНАРИЙ '
                       f'(10-й процентиль расхода дня, 1997–2025); {rating.basis}')
            src += f'; начало ледовых явлений {ice["q10"]:%d.%m}–{ice["q90"]:%d.%m}, закрытие с {close:%d.%m}'
            for rid in rifts:
                new.append(dict(route_id=rid, date=d.isoformat(), published_on=as_of.isoformat(), kind='forecast',
                                confirmed=True, closed=d >= close, capacity_t=ids[rid]['capacity_t_day'],
                                depth_m=round(value, 2), delay_days=0, source=src))
            d += timedelta(days=1)
    keys = {(r['route_id'], r['date'], r['published_on']) for r in new}
    # Replace forecasts only. A restriction published on the issue date remains
    # a separate mandatory layer, even when its route/date/publication coincide.
    s['calendar'] = [r for r in s['calendar'] if row_kind(r) != 'forecast' or
                     (r['route_id'], r['date'], r['published_on']) not in keys] + new
    return s


# ---------------------------------------------------------------- календарь условий
def conditions(scenario, river, audit=None):
    """Статус плеча по дням: доступен / с ограничениями / закрыт / данных недостаточно и основание (вид сведений)."""
    if audit is None:
        _, audit = capacities(scenario)
    ids = {r['id'] for r in river_routes(scenario, river)}
    as_of = scenario['as_of'][:10]
    kinds = {}
    for r in sorted(scenario['calendar'], key=lambda r: r['published_on']):
        if r['published_on'] <= as_of and r['route_id'] in ids:
            kinds[(r['route_id'], r['date'])] = row_kind(r)
    names = {r['id']: r['name'] for r in scenario['routes']}
    rows = []
    for a in audit:
        if a['route_id'] not in ids:
            continue
        reason = a['reason']
        if a['capacity_t'] <= 1e-6:
            if 'Нет известного' in reason or 'Нет глубины' in reason or 'нет прогноза' in reason.lower():
                status = 'данных недостаточно'
            elif 'горизонт' in reason and 'Закрытие' not in reason:
                status = 'данных недостаточно'
            else:
                status = 'закрыт'
        elif a['capacity_t'] < a.get('full_capacity_t', a['capacity_t']) - 1e-6 or a.get('duration_days', 0) > 0 and 'дольше' in reason:
            status = 'доступен с ограничениями'
        else:
            status = 'доступен'
        kind = kinds.get((a['route_id'], a['date']), '—')
        rows.append(dict(route_id=a['route_id'], Плечо=names[a['route_id']], date=a['date'], status=status,
                         kind={'official': 'подтверждено (официально)', 'observed': 'подтверждено (наблюдение)',
                               'forecast': 'прогноз', 'synthetic': 'сценарий (синтетика)'}.get(kind, kind),
                         capacity=a['capacity_t'], reason=reason))
    return pd.DataFrame(rows)


def official(scenario, river):
    """Официальные ограничения, известные на дату решения."""
    ids = {r['id']: r['name'] for r in river_routes(scenario, river)}
    as_of = scenario['as_of'][:10]
    rows = [r for r in scenario['calendar'] if r['route_id'] in ids and r['published_on'] <= as_of
            and row_kind(r) == 'official' and r['closed']]
    out = {}
    for r in sorted(rows, key=lambda r: r['date']):
        out.setdefault((r['route_id'], r['source']), [r['date'], r['date'], r['published_on']])[1] = r['date']
    return pd.DataFrame([{'Плечо': ids[rid], 'Закрыто с': f'{day(a):%d.%m}', 'по': f'{day(b):%d.%m}',
                          'Опубликовано': f'{day(p):%d.%m}', 'Основание': src} for (rid, src), (a, b, p) in out.items()])


def weather_limits(scenario, river):
    ids = {r['id']: r['name'] for r in river_routes(scenario, river)}
    as_of = scenario['as_of'][:10]
    rows = [r for r in scenario['calendar'] if r['route_id'] in ids and r['published_on'] <= as_of
            and (r.get('delay_days') or any(w in r['source'].lower() for w in ('прогноз погоды', 'шторм', 'нелётн', 'ветер ')))]
    out = {}
    for r in sorted(rows, key=lambda r: r['date']):
        out.setdefault((r['route_id'], r['source']), [r['date'], r['date']])[1] = r['date']
    return pd.DataFrame([{'Плечо': ids[rid], 'Период': f'{day(a):%d.%m}–{day(b):%d.%m}', 'Ограничение': src}
                         for (rid, src), (a, b) in out.items()])


def navigation_window(river, as_of):
    """Вероятное окно навигации: открыто по реестру; закрытие — 10/50/90 % начала ледовых явлений."""
    from . import river_graph
    sections = {'Яна': ['s1399', 's1400', 's1402'], 'Индигирка': ['s1405', 's1406', 's1407']}[river]
    opens, closes = river_graph.registry_window(sections)
    ice = NF.navigation_end(river, day(as_of))
    return dict(registry_open=opens, registry_close=closes, ice=ice)
