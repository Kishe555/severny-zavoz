"""Presentation of one calculated scenario or order, without re-optimisation."""
from collections import defaultdict
from datetime import timedelta

import pandas as pd

from . import planner_weekly as W
from .northern_supply import day


def orders(scenario, order_id=None):
    selected = [o for o in scenario['orders'] if order_id is None or o['id'] == order_id]
    if order_id is not None and not selected:
        raise ValueError(f'В выбранном плане нет заявки {order_id}')
    return selected


def identity(scenario, order_id=None):
    selected = orders(scenario, order_id)
    start = day(scenario['as_of']) + timedelta(days=1)
    end = day(scenario['as_of']) + timedelta(days=scenario['horizon_days'])
    if scenario.get('data_mode')=='evidence_based_reconstruction':
        basis = 'Реальные накладные или агрегированные объёмы из опубликованного источника + явно указанные допущения. Корректировка — условная реконструкция, не подтверждённая историческая экономия.'
    elif not scenario['synthetic']:
        basis = 'План по введённым данным оператора.'
    elif scenario.get('organization_id') == 'energotranssnab':
        basis = 'Модельный пример снабжения АО «Энерготрансснаб»; заявки и параметры не являются утверждённым планом компании.'
    elif str(scenario.get('id','')).startswith('yana_indigirka_2026'):
        basis = 'Учебный ретросценарий Яны и Индигирки: синтетические заявки и реконструированные условия навигации 2026 года.'
    elif scenario['synthetic']:
        basis = 'Демонстрационный набор заявок проекта. Источники отдельных исходных данных указаны в полном отчёте.'
    return dict(title=scenario.get('title') or 'План оператора', id=scenario.get('id') or 'Без идентификатора',
                order_ids=[o['id'] for o in selected], quantity_t=sum(o['quantity_t'] for o in selected),
                as_of=scenario['as_of'], start=start, end=end, basis=basis,
                scope='Весь выбранный план' if order_id is None else f'Заявка {order_id} из общего плана')


def order_table(scenario, order_id=None):
    names = {n['id']: n['name'] for n in scenario['nodes']}
    return pd.DataFrame([{'ID заявки':o['id'], 'Груз':o.get('cargo_name',o['cargo']),
                          'Откуда → куда':f"{names[o['origin']]} → {names[o['destination']]}",
                          'Объём, т':o['quantity_t'], 'Категория':o['priority'],
                          'Исходная отправка':f"{day(o['planned_departure']):%d.%m.%Y}",
                          'Срок доставки':f"{day(o['due_on']):%d.%m.%Y}",
                          'Договор / закупка':o.get('contract_ref') or '—'} for o in orders(scenario,order_id)])


def weekly_flows(scenario, result, order_id=None):
    """Count first departures and final arrivals; transfers are not deliveries.

    Already departed cargo contributes its future arrival, with no second
    departure. The same committed movement is present in both comparisons.
    """
    selected = {o['id']:o for o in orders(scenario,order_id)}
    routes = {r['id']:r for r in scenario['routes']}
    weeks = W.weeks(scenario)
    out = defaultdict(lambda:dict(sent=0.,arrived=0.))
    for m in result['movements'] + result.get('locked_movements',[]):
        if m['order_id'] not in selected:
            continue
        o, r = selected[m['order_id']], routes[m['route_id']]
        departure = m.get('departed_on') or m.get('departure')
        arrival = m.get('expected_arrival_on') or m.get('arrival')
        for field, when, eligible in (('sent',departure,r['origin']==o['origin']),
                                       ('arrived',arrival,r['destination']==o['destination'])):
            if when and eligible:
                w = next((i for i,(a,b) in enumerate(weeks) if a<=day(when)<=b),None)
                if w is not None:
                    out[(o['id'],w)][field] += m['quantity_t']
    return out


def weekly_comparison(scenario, comparison, metric='arrived', order_id=None):
    if metric not in ('sent','arrived'):
        raise ValueError('Недельный показатель: sent или arrived')
    names = {n['id']:n['name'] for n in scenario['nodes']}
    a = weekly_flows(scenario,comparison['baseline'],order_id)
    b = weekly_flows(scenario,comparison['proposal'],order_id)
    rows=[]
    for o in orders(scenario,order_id):
        row={'ID заявки':o['id'],'Груз → получатель':f"{o.get('cargo_name',o['cargo'])} → {names[o['destination']]}"}
        for i,(start,end) in enumerate(W.weeks(scenario)):
            before, after = a[(o['id'],i)][metric], b[(o['id'],i)][metric]
            row[f'{start:%d.%m}–{end:%d.%m}'] = f'{W.t(before)} → {W.t(after)}'
        rows.append(row)
    return pd.DataFrame(rows)


def order_metrics(scenario, comparison, order_id):
    """An order has attributable movement costs, not allocated shared costs."""
    orders(scenario,order_id)
    a,b = (next(o for o in comparison[k]['orders'] if o['order_id']==order_id)
           for k in ('baseline','proposal'))
    cost = {k:sum(m['cost_rub'] for m in comparison[k]['movements'] if m['order_id']==order_id)
            for k in ('baseline','proposal')}
    return dict(cost_plan=cost['baseline'],cost_prop=cost['proposal'],saved_rub=None,saved_pct=None,
                on_time_plan=a['on_time_t'],on_time_prop=b['on_time_t'],gap_plan=a['due_gap_t'],gap_prop=b['due_gap_t'],
                delivered_prop=b['delivered_t'],remaining_prop=b['remaining_t'],
                has_movements=any(m['order_id']==order_id for m in comparison['proposal']['movements']),
                complete=b['due_gap_t']<1e-4 and b['remaining_t']<1e-4)


def map_scope(scenario, comparison, order_id=None):
    """Filter map inputs only; all economic results retain their original scope."""
    if order_id is None:
        return scenario, comparison
    selected = orders(scenario,order_id)
    view = dict(scenario,orders=selected)
    result = dict(comparison)
    for variant in ('baseline','proposal'):
        r = comparison[variant]
        result[variant] = dict(r,movements=[m for m in r['movements'] if m['order_id']==order_id],
                              locked_movements=[m for m in r.get('locked_movements',[]) if m['order_id']==order_id])
    return view,result


def route_legs(scenario, result, order_id):
    """Display one order's moved tonnes per leg; do not treat transfers as deliveries."""
    orders(scenario, order_id)
    from . import plan_digest as D
    names={n['id']:n['name'] for n in scenario['nodes']}
    routes={r['id']:r for r in scenario['routes']}
    by=defaultdict(list)
    for m in result['movements']+result.get('locked_movements',[]):
        if m['order_id']==order_id and m['quantity_t']>1e-6:
            by[m['route_id']].append(m)
    rows=[]
    for rid,moves in by.items():
        r=routes[rid]
        departures=[m.get('departure') or m.get('departed_on') for m in moves]
        arrivals=[m.get('arrival') or m.get('arrived_on') or m.get('expected_arrival_on') for m in moves]
        rows.append({'Участок':names[r['origin']]+' → '+names[r['destination']], 'Транспорт':D.transport(r),
                     'Объём на плече, т':sum(m['quantity_t'] for m in moves),
                     'Первая отправка':min(d for d in departures if d),
                     'Последнее прибытие':max((d for d in arrivals if d), default=None)})
    return pd.DataFrame(sorted(rows,key=lambda row:row['Первая отправка']),
                        columns=['Участок','Транспорт','Объём на плече, т','Первая отправка','Последнее прибытие'])
