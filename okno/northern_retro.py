"""Ретро-проверка навигации на Яне и Индигирке: «как было» и «как было бы».

Каждый день с даты решения логист заново планирует остаток (модель М3) по тому,
что известно в этот день. Отправки следующего дня исполняются против фактических
условий:
- глубина перекатов — из фактического расхода GloFAS (тот же пересчёт в глубину,
  что и в прогнозе; это реконструкция по допущению, а не замер);
- закрытие Яны — шуга у Нижнеянска 05.10.2026 (LORP); в прошлые годы и для
  Индигирки — реконструкция: день, когда фактическая сумма мороза достигла
  медианного порога (ERA5);
- бар — закрытие с 30.09 (S09; в прошлые годы та же плановая дата).
Если в день отправки фактическая мощность плеча меньше запланированной, остаток
не отправляется и остаётся в пункте (недогруз выявлен до выхода). Посадки на мель
не моделируются — это оптимистично для всех стратегий.

Для прошлых сезонов (2005–2025) берётся тот же синтетический набор заявок
сценария 2026 со сдвигом дат на нужный год. Так правило использования прогноза
выбирается на прошлых годах, а 2026 г. остаётся проверкой.

Стратегии:
- plan — исходный план и реактивная авиация (как было): плановые маршруты, отправки
  не раньше плановой даты, глубина — как в путевом бюллетене на день решения;
- no_forecast — корректировка М3 без прогноза: глубина на сегодня сохраняется
  на весь горизонт, закрытие — только по факту;
- forecast — корректировка М3 с прогнозом навигации (okno/navigation_forecast);
  rule задаёт квантиль глубины и даты ледовых явлений.
"""
from copy import deepcopy
from datetime import date, timedelta
import json
import re

import numpy as np
import pandas as pd

from . import navigation_forecast as NF
from .northern_supply import capacities, day, optimize

RIFTS = {'yana_river': 'Яна', 'yana_lighter': 'Яна', 'indigirka_river': 'Индигирка', 'indigirka_lighter': 'Индигирка'}
YEAR = 2026
LORP_2026 = (date(2026, 10, 6), date(2026, 10, 5))  # шуга 8 баллов с 05.10: плечи закрыты со следующего дня
POLICIES = {'plan': 'Исходный план + реактивная авиация (как было)',
            'no_forecast': 'Корректировка без прогноза (глубина на сегодня)',
            'forecast': 'Корректировка с прогнозом навигации (как было бы)'}
DEFAULT_RULE = dict(depth_q='depth_low', ice_q='q90')  # выбрано на 2005–2025, см. docs/RETRO_2026.md


def end_of(year):
    return date(year, 10, 15)


def ice_reconstruction(river, year):
    """День, когда фактическая сумма мороза в пункте достигла медианного порога прошлых лет."""
    thresholds = NF.ice_thresholds(NF.NAV_ICE_GAUGE[river], 'first_ice', year)
    t = NF.temperature(NF.ICE_POINT[river])
    s0 = NF.season_start(year)
    c = np.cumsum(np.clip(-t[s0:s0 + pd.Timedelta(days=150)].to_numpy(), 0, None))
    return (s0 + pd.Timedelta(days=int(np.searchsorted(c, np.median(thresholds))))).date()


def closures(year):
    """Фактические даты закрытия перекатов и даты, когда закрытие стало известно."""
    ind = ice_reconstruction('Индигирка', year)
    if year == YEAR:
        return {'Яна': LORP_2026, 'Индигирка': (ind, ind)}
    yana = ice_reconstruction('Яна', year)
    return {'Яна': (yana, yana), 'Индигирка': (ind, ind)}


def actual_depth(river, when):
    rating = NF.ratings()[river]
    return float(rating.depth(NF.discharge(rating.point)[pd.Timestamp(when)]))


def shift_year(s, year):
    """Тот же сценарий со сдвигом всех дат 2026 г. на year (синтетика для проверки правил)."""
    if year == YEAR:
        return deepcopy(s)
    text = re.sub(r'\b2026-(\d\d-\d\d)\b', lambda m: f'{year}-{m.group(1)}', json.dumps(s, ensure_ascii=False))
    return json.loads(text)


def _row(s, rid, d, published, depth, closed, source):
    r = next(x for x in s['routes'] if x['id'] == rid)
    return dict(route_id=rid, date=d.isoformat(), published_on=published.isoformat(), confirmed=True,
                closed=bool(closed), capacity_t=r['capacity_t_day'], depth_m=round(depth, 2) if depth is not None else None,
                source=source)


def _fixed_rows(s):
    """Бар, Лена и авиация — как в сценарии (план и опубликованные факты S09)."""
    return [r for r in s['calendar'] if r['route_id'] not in RIFTS]


def actual_scenario(s, year):
    """Сценарий с фактическими условиями: всё видно сразу, для расчёта фактической мощности."""
    a = deepcopy(s); rows = _fixed_rows(s); close = closures(year)
    d = day(s['base_date'])
    while d <= end_of(year):
        for rid, river in RIFTS.items():
            rows.append(_row(s, rid, d, date(year, 9, 1), actual_depth(river, d), d >= close[river][0],
                             'Факт-реконструкция: глубина по фактическому расходу GloFAS и допущению; закрытие — LORP / ERA5'))
        d += timedelta(days=1)
    a['calendar'] = rows
    return a


def decision_rows(s, policy, when, depth_q='depth_low', ice_q='q50'):
    """Строки перекатов, видимые логисту в день решения when.

    depth_q — квантиль прогноза глубины (depth_10/depth_50/depth_low); ice_q — квантиль даты
    ледовых явлений, с которой плечо считается закрытым (None — закрывать только по факту).
    """
    rows = []; close = closures(when.year)
    horizon = (end_of(when.year) - when).days
    for river in ('Яна', 'Индигирка'):
        fact_close, known = close[river]
        known_close = fact_close if known <= when else None
        if policy == 'forecast':
            depth = NF.depth_forecast(river, when).set_index('date')[depth_q]
            ice = NF.navigation_end(river, when)
            forecast_close = None if ice_q is None else (when + timedelta(days=1) if ice['reached'] else ice[ice_q])
            src = f'Прогноз навигации, выпуск {when:%d.%m}'
        else:
            today = actual_depth(river, when)
            depth = pd.Series({when + timedelta(days=k): today for k in range(1, 22)})
            forecast_close = None
            src = f'Путевой бюллетень {when:%d.%m}: глубина на сегодня без прогноза'
        for k in range(1, min(21, horizon) + 1):
            d = when + timedelta(days=k)
            closed = (known_close is not None and d >= known_close) or (forecast_close is not None and d >= forecast_close)
            for rid, r in RIFTS.items():
                if r == river:
                    rows.append(_row(s, rid, d, when, float(depth[d]), closed, src))
    return rows


def _execution_view(executed, as_of):
    rows = []
    for r in executed:
        r = dict(r)
        if r['id'].startswith('SIM-'):
            done = day(r['expected_arrival_on']) <= as_of
            r['arrived_on'] = r['expected_arrival_on'] if done else None
            r['reported_on'] = r['expected_arrival_on'] if done else r['departed_on']
        rows.append(r)
    return rows


def simulate(s, policy, year=YEAR, rule=None):
    """Ежедневное перепланирование 20.09–12.10 с исполнением против фактических условий."""
    rule = rule or DEFAULT_RULE
    s = shift_year(s, year)
    start, last, end = date(year, 9, 20), date(year, 10, 12), end_of(year)
    # Горизонт длиннее 21 сут допустим только здесь: это не решение, а таблица фактической мощности.
    actual_cap, _ = capacities({**actual_scenario(s, year), 'as_of': start.isoformat(), 'horizon_days': (end - start).days})
    executed = list(s['execution']); log = []
    when = start
    while when <= last:
        sc = deepcopy(s)
        sc['as_of'] = when.isoformat(); sc['horizon_days'] = min(21, (end - when).days)
        sc['calendar'] = _fixed_rows(s) + decision_rows(s, policy, when, **(rule if policy == 'forecast' else {}))
        sc['execution'] = _execution_view(executed, when)
        result = optimize(sc, baseline=(policy == 'plan'))
        tomorrow = (when + timedelta(days=1)).isoformat()
        moves = [m for m in result['movements'] if m['departure'] == tomorrow]
        planned = {}
        for m in moves:
            planned[m['route_id']] = planned.get(m['route_id'], 0.) + m['quantity_t']
        for m in moves:
            factor = min(1., actual_cap[(m['route_id'], day(tomorrow))] / planned[m['route_id']])
            q = m['quantity_t'] * factor
            log.append(dict(policy=policy, year=year, decided_on=when.isoformat(), order_id=m['order_id'],
                            route_id=m['route_id'], departure=m['departure'], planned_t=m['quantity_t'], executed_t=q))
            if q > 1e-6:
                executed.append(dict(id=f'SIM-{policy}-{len(executed)}', order_id=m['order_id'], route_id=m['route_id'],
                                     quantity_t=q, departed_on=m['departure'], expected_arrival_on=m['arrival'],
                                     arrived_on=None, reported_on=m['departure'], cost_rub=m['cost_rub'] * factor,
                                     basis=f'Ретро-симуляция: {POLICIES[policy]}'))
        when += timedelta(days=1)
    return outcome(s, policy, executed, year), pd.DataFrame(log)


def outcome(s, policy, executed, year=YEAR):
    """Итог к 15.10 по исполненным отправкам: в срок, всего, сколько застряло в пути."""
    routes = {r['id']: r for r in s['routes']}; end = end_of(year)
    rows = []
    for o in s['orders']:
        mine = [r for r in executed if r['order_id'] == o['id']]
        arrived = [r for r in mine if routes[r['route_id']]['destination'] == o['destination'] and day(r['expected_arrival_on']) <= end]
        on_time = sum(r['quantity_t'] for r in arrived if day(r['expected_arrival_on']) <= day(o['due_on']))
        total = sum(r['quantity_t'] for r in arrived)
        position = {}
        for r in mine:
            src, dst = routes[r['route_id']]['origin'], routes[r['route_id']]['destination']
            if day(r['expected_arrival_on']) <= end:
                position[dst] = position.get(dst, 0.) + r['quantity_t']
            position[src] = position.get(src, 0.) - r['quantity_t']
        stuck = sum(v for k, v in position.items() if k not in (o['origin'], o['destination']) and v > 1e-6)
        rows.append(dict(policy=policy, year=year, order_id=o['id'], cargo=o['cargo'], priority=o['priority'],
                         quantity_t=o['quantity_t'], on_time_t=on_time, delivered_t=total,
                         due_gap_t=max(0., o['quantity_t'] - on_time), stuck_midway_t=stuck))
    orders = pd.DataFrame(rows)
    sim = [r for r in executed if r['id'].startswith('SIM-')]
    return dict(policy=policy, year=year, name=POLICIES[policy], orders=orders,
                critical_gap_t=float(orders[orders.priority == 1].due_gap_t.sum()),
                other_gap_t=float(orders[orders.priority == 2].due_gap_t.sum()),
                delivered_t=float(orders.delivered_t.sum()),
                stuck_midway_t=float(orders.stuck_midway_t.sum()),
                air_t=sum(r['quantity_t'] for r in sim if routes[r['route_id']]['mode'] == 'air'),
                cost_rub=float(sum(r['cost_rub'] for r in sim)))
