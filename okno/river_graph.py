"""Граф участков Яны и Индигирки: узлы — пункты, рёбра — плечи пути судна.

Параметры даются не каждому ребру, а типу участка через его критическую точку:
глубина — по расходу в точке, где лимитируют перекаты; лёд — по погоде пункта и порогам гидропоста.
Бар прогнозом не покрыт: состояние по опубликованным датам. Лена — транзит по реестру навигации.

Состояние ребра на дату решения D считается на горизонт HORIZON суток (рабочий горизонт прогноза):
  проходимо            — нижняя граница глубины не ниже порога судна в грузу, льда и закрытий нет;
  неполная загрузка    — ниже порога в грузу, но порожние суда проходят;
  только лихтеры       — ниже порога порожнего судна, лихтеры проходят;
  закрыто              — ниже порога лихтера, закрыто по факту или по реестру;
  риск льда            — 10 %-я дата начала ледовых явлений в пределах горизонта;
  закрывается          — бар или транзит закрываются в пределах горизонта по опубликованной дате.
"""
from __future__ import annotations

from datetime import date, timedelta
import json
from functools import lru_cache

import pandas as pd

from . import navigation_view as nav
from .paths import DATA

HORIZON = 7
CATALOGUE = DATA / 'navigation' / 'catalogue.json'

STATUS = {  # уровень → цвет состояния (good / warning / serious / critical); на карте всегда с подписью
    'проходимо': '#4f9a6c',
    'риск льда': '#e0a63a',
    'закрывается': '#e0a63a',
    'неполная загрузка': '#e0a63a',
    'только лихтеры': '#d9822b',
    'закрыто': '#c0392b',
    'нет прогноза': '#a7b0b8',
}
LEVELS = [('проходимо', '#4f9a6c'), ('предупреждение: лёд, неполная загрузка, закрытие ≤ 7 сут', '#e0a63a'),
          ('только лихтеры', '#d9822b'), ('закрыто', '#c0392b'), ('нет прогноза', '#a7b0b8')]

# Критические точки — координаты постов и пунктов (центры населённых пунктов и гидропостов).
CRITICAL = {
    'ust_kuyga': ('Усть-Куйга: перекаты Яны (расход GloFAS)', 70.002, 135.549, 'глубина'),
    'belaya_gora': ('Белая Гора: перекаты Индигирки (расход GloFAS)', 68.538, 146.185, 'глубина'),
    'gauge_3414': ('Верхоянск, пост 3414: пороги льда Яны', 67.34, 133.38, 'лёд'),
    'gauge_3489': ('Индигирский, пост 3489: пороги льда Индигирки', 64.53, 143.12, 'лёд'),
}

# Рёбра = плечи сценария; via — промежуточные точки схемы в море (не фарватер).
EDGES = [
    dict(id='lena_down', name='Лена: Якутск — Тикси', kind='transit', river='Лена',
         sections=['s1371', 's1372', 's1373', 's1374', 's1375'], via=[],
         depth_type='—', ice_type='—', basis='транзит: окно навигации по реестру Росморречфлота (АТ-442-р)'),
    dict(id='sea_yana', name='Море и бар Яны: Тикси — Нижнеянск', kind='bar', river='Яна',
         sections=['s1402'], via=[(72.3, 132.5)],
         depth_type='бар (прогноза нет)', ice_type='—', basis='опубликованная дата закрытия обстановки (S03, S09)'),
    dict(id='yana_river', name='Яна, перекаты: Нижнеянск — Усть-Куйга', kind='river', river='Яна',
         sections=['s1400', 's1399'], via=[],
         depth_type='Яна, перекаты: критическая точка Усть-Куйга',
         ice_type='Яна: пороги поста 3414, погода пункта',
         basis='прогноз глубины (расход GloFAS → глубина) и начала льда; проверка — бюллетени АЛБ'),
    dict(id='sea_indigirka', name='Море и бар Индигирки: Тикси — Чокурдах', kind='bar', river='Индигирка',
         sections=['s1407'], via=[(73.2, 138.0), (72.4, 150.0)],
         depth_type='бар (прогноза нет)', ice_type='—', basis='опубликованная дата закрытия обстановки (S03, S09)'),
    dict(id='indigirka_river', name='Индигирка, перекаты: Чокурдах — Белая Гора', kind='river', river='Индигирка',
         sections=['s1406', 's1405'], via=[],
         depth_type='Индигирка, перекаты: критическая точка Белая Гора',
         ice_type='Индигирка: пороги поста 3489, погода пункта',
         basis='прогноз глубины и начала льда; шкала глубины перенесена с Яны (замеров нет)'),
]


@lru_cache(maxsize=1)
def catalogue():
    c = json.loads(CATALOGUE.read_text(encoding='utf-8'))
    return {s['id']: s for s in c['sections']}


def registry_window(sections):
    """Окно навигации ребра по реестру: позднее открытие и раннее закрытие среди его участков."""
    cal = [catalogue()[s]['calendar'][0] for s in sections if s in catalogue()]
    if not cal:
        return None, None
    return max(date.fromisoformat(c['opens']) for c in cal), min(date.fromisoformat(c['closes']) for c in cal)


def _first_closed(scenario, route_id, as_of):
    rows = [r for r in scenario['calendar'] if r['route_id'] == route_id and r['closed']
            and r['published_on'] <= as_of.isoformat()]
    return min((date.fromisoformat(r['date']) for r in rows), default=None)


def river_status(scenario, edge, as_of):
    p = nav.panel(scenario, edge['river'])
    if p is None:
        return dict(status='нет прогноза', lines=['выпуска прогноза к дате решения нет'])
    end = as_of + timedelta(days=HORIZON)
    lim, f, ice = p['limits'], p['forecast'], p['ice']
    window = f[(f.date > as_of) & (f.date <= end)]
    low = float(window.depth_low.min()) if len(window) else float('nan')
    lines = [f"глубина (нижняя граница) за {HORIZON} сут: не ниже {nav.m(low)} м; пороги: в грузу {nav.m(lim['loaded'])}, "
             f"порожнее {nav.m(lim['empty'])}, лихтер {nav.m(lim['lighter'])} м (шкала индекса)"]
    status = 'проходимо'
    if low < lim['lighter']:
        status = 'закрыто'
    elif low < lim['empty']:
        status = 'только лихтеры'
    elif low < lim['loaded']:
        first = window[window.depth_low < lim['loaded']].date.iloc[0]
        status = 'неполная загрузка'
        lines.append(f"ниже порога судна в грузу с {first:%d.%m}")
    if ice['reached']:
        status = 'закрыто'
        lines.append(f"ледовые явления у пункта {p['ice_point']} уже начались")
    else:
        lines.append(f"начало льда у пункта {p['ice_point']}: {ice['q10']:%d.%m}–{ice['q90']:%d.%m}")
        if ice['q10'] <= end and status == 'проходимо':
            status = 'риск льда'
    if p['closure'] and p['closure'][0] <= end:
        status = 'закрыто'
        lines.append(f"закрыто по факту с {p['closure'][0]:%d.%m} ({p['closure'][1][:40]})")
    lines.append(f"выпуск прогноза {p['issue']:%d.%m}")
    return dict(status=status, lines=lines)


def bar_status(scenario, edge, as_of):
    end = as_of + timedelta(days=HORIZON)
    closed = _first_closed(scenario, edge['id'], as_of)
    _, reg_close = registry_window(edge['sections'])
    lines = []
    if reg_close:
        lines.append(f"по реестру обстановка до {reg_close:%d.%m}")
    if closed:
        lines.append(f"закрытие, известное на дату решения: с {closed:%d.%m}")
    shut = closed or (reg_close + timedelta(days=1) if reg_close else None)
    if shut and shut <= as_of:
        return dict(status='закрыто', lines=lines)
    if shut and shut <= end:
        return dict(status='закрывается', lines=lines + [f"закрыто с {shut:%d.%m} — в пределах {HORIZON} сут"])
    note = ['прогноза глубины бара нет'] if edge['kind'] == 'bar' else []
    return dict(status='проходимо', lines=lines + note)


def status(scenario, edge, as_of=None):
    as_of = as_of or date.fromisoformat(scenario['as_of'][:10])
    if edge['kind'] == 'river':
        return river_status(scenario, edge, as_of)
    return bar_status(scenario, edge, as_of)


def graph(scenario):
    """Узлы, рёбра с геометрией и состоянием на дату решения; None, если сценарий не про Яну и Индигирку."""
    if not nav.applies(scenario):
        return None
    nodes = {n['id']: n for n in scenario['nodes']}
    routes = {r['id']: r for r in scenario['routes']}
    as_of = date.fromisoformat(scenario['as_of'][:10])
    out = []
    for e in EDGES:
        r = routes.get(e['id'])
        if r is None:
            continue
        a, b = nodes[r['origin']], nodes[r['destination']]
        path = [(a['lat'], a['lon']), *e['via'], (b['lat'], b['lon'])]
        s = status(scenario, e, as_of)
        opens, closes = registry_window(e['sections'])
        out.append({**e, 'path': path, 'origin': a['name'], 'destination': b['name'], **s,
                    'registry': f"{opens:%d.%m}–{closes:%d.%m}" if opens else '—',
                    'sections_named': ', '.join(catalogue()[x]['name'] for x in e['sections'] if x in catalogue())})
    return dict(as_of=as_of, nodes=list(nodes.values()), edges=out, critical=CRITICAL)


def table(g):
    return pd.DataFrame([dict(**{'Ребро': e['name'], 'Участки реестра': e['sections_named'],
                                 'Тип по глубине': e['depth_type'], 'Тип по льду': e['ice_type'],
                                 f"Состояние на {g['as_of']:%d.%m} (+{HORIZON} сут)": e['status'],
                                 'Почему': '; '.join(e['lines']), 'На чём держится': e['basis']})
                         for e in g['edges']])
