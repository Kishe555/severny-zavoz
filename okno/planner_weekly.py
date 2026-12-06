"""Недельный вид плана М3, объяснения изменений, разбор дефицита и сравнение версий.

Расчёт М3 остаётся суточным (okno/northern_supply.py): короткое окно прохода внутри недели
не превращается в доступность всей недели. Здесь результат только сворачивается по неделям
и объясняется. Все числа берутся из входных данных, календаря, известного на дату решения,
и результата расчёта.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta

import pandas as pd

from .northern_supply import EPS, day, row_kind, route_prices

MODES = {'river': 'река', 'road': 'автомобиль', 'road_ferry': 'автомобиль и паром', 'air': 'авиация', 'rail': 'железная дорога'}
COSTS = {'transport': 'перевозка', 'transfer': 'погрузка, выгрузка и перевалка', 'storage': 'хранение',
         'idle': 'простой', 'revision': 'изменение согласованного плана', 'trip_fixed': 'фиксированная стоимость рейсов'}


def rub(x):
    return f'{x:,.0f}'.replace(',', ' ') + ' ₽'


def mm(x):
    return f'{x:.2f}'.replace('.', ',')


def parts_word(n):
    return 'партии' if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14) else 'партий'


def t(x):
    if abs(x)<1e-6:x=0.
    digits=6 if 0<abs(x)<.01 else 3 if abs(x)<1 else 1
    value=f'{x:,.{digits}f}'.replace(',', ' ').rstrip('0').rstrip('.') if digits else str(x)
    return value.replace('.',',')+' т'


def weeks(s):
    start = day(s['as_of']) + timedelta(days=1)
    n = -(-s['horizon_days'] // 7)
    return [(start + timedelta(days=7 * i), min(start + timedelta(days=7 * i + 6),
                                                   start + timedelta(days=s['horizon_days'] - 1))) for i in range(n)]


def _week_of(s, when):
    for i, (a, b) in enumerate(weeks(s)):
        if a <= when <= b:
            return i
    return None


def _names(s):
    return {n['id']: n['name'] for n in s['nodes']}, {r['id']: r for r in s['routes']}, {o['id']: o for o in s['orders']}


WEEK_COLUMNS = ['Неделя', 'Заказ', 'Груз', 'Отправление', 'Назначение', 'Транспорт', 'Плечо', 'Отправлено, т', 'Прибыло, т',
                'Срок прибытия', 'Запас получателя на конец недели, т', 'Дефицит на конец недели, т', 'Расходы, ₽',
                'Причина изменения']


def weekly(s, result, reasons=None):
    """Недельная таблица: даты недели, заказ, плечо, транспорт, отправлено и прибыло, запас, дефицит, расходы, причина."""
    nodes, routes, orders = _names(s)
    reasons = reasons or {}
    inv = {(r['node'], r['cargo'], r['date']): r for r in result['inventory']}
    acc = defaultdict(lambda: dict(sent=0., arrived=0., cost=0.))
    for m in result['movements'] + [dict(r, cost_rub=0.) for r in result.get('locked_movements', [])]:
        dep, arr = day(m['departed_on'] if 'departed_on' in m else m['departure']), day(
            m.get('expected_arrival_on') or m.get('arrival'))
        w = _week_of(s, dep)
        if w is not None:
            acc[(w, m['order_id'], m['route_id'])]['sent'] += m['quantity_t']
            acc[(w, m['order_id'], m['route_id'])]['cost'] += m['cost_rub']
        w2 = _week_of(s, arr)
        if w2 is not None:
            acc[(w2, m['order_id'], m['route_id'])]['arrived'] += m['quantity_t']
    rows = []
    span = weeks(s)
    for (w, oid, rid), v in sorted(acc.items()):
        o, r = orders[oid], routes[rid]
        a, b = span[w]
        stock = inv.get((o['destination'], o['cargo'], b.isoformat()))
        rows.append({'Неделя': f'{a:%d.%m}–{b:%d.%m}', 'Заказ': oid, 'Груз': o.get('cargo_name', o['cargo']),
                     'Отправление': nodes[r['origin']], 'Назначение': nodes[r['destination']],
                     'Транспорт': MODES.get(r['mode'], r['mode']), 'Плечо': r['name'],
                     'Отправлено, т': round(v['sent'], 1), 'Прибыло, т': round(v['arrived'], 1),
                     'Срок прибытия': f"{day(o['due_on']):%d.%m}",
                     'Запас получателя на конец недели, т': None if stock is None else round(stock['stock_t'], 1),
                     'Дефицит на конец недели, т': None if stock is None else round(stock['backlog_t'], 1),
                     'Расходы, ₽': round(v['cost']), 'Причина изменения': reasons.get(oid, '')})
    return pd.DataFrame(rows, columns=WEEK_COLUMNS)


def completion_rate(s, o):
    """Only an explicitly supplied recovery rate can price future delivery."""
    rate = o.get('completion_rub_t')
    if rate is None or not o.get('completion_basis'):
        return None, 'Стоимость будущего довоза не задана'
    rate = float(rate)
    if not pd.notna(rate) or rate < 0 or rate == float('inf'):
        return None, 'Некорректная стоимость довоза'
    return rate, str(o['completion_basis'])


def completion(s, result):
    orders = {o['id']: o for o in s['orders']}
    out = {}
    for r in result['orders']:
        rate, basis = completion_rate(s, orders[r['order_id']])
        left = r['remaining_t']
        out[r['order_id']] = dict(t=left, rub=0. if left < 1e-4 else None if rate is None else left*rate,
                                  rate=rate, basis=basis)
    return out


def economics(s, cmp):
    """Compare actual modeled costs; do not turn unplanned recovery into savings."""
    b, p = cmp['baseline'], cmp['proposal']
    cb, cp = completion(s, b), completion(s, p)
    def future(rows):
        return None if any(v['rub'] is None for v in rows.values()) else sum(v['rub'] for v in rows.values())
    fb, fp = future(cb), future(cp)
    saved = cmp['savings_rub'] if cmp['savings_eligible'] else None
    if saved is not None and abs(saved) <= cmp.get('cost_tolerance_rub', 1.):
        saved = 0.
    return dict(plan_rub=b['remaining_cost_rub'], proposal_rub=p['remaining_cost_rub'],
                plan_completion_rub=fb, proposal_completion_rub=fp,
                plan_full_rub=None if fb is None else b['remaining_cost_rub']+fb,
                proposal_full_rub=None if fp is None else p['remaining_cost_rub']+fp,
                saved_rub=saved, saved_pct=None if saved is None else 100*saved/max(b['remaining_cost_rub'],1.),
                deadlines_kept=p['due_gap_t'] <= b['due_gap_t']+1e-4,
                due_gap_plan_t=b['due_gap_t'], due_gap_proposal_t=p['due_gap_t'],
                by_order={oid:dict(plan_rub=sum(m['cost_rub'] for m in b['movements'] if m['order_id']==oid),
                                  proposal_rub=sum(m['cost_rub'] for m in p['movements'] if m['order_id']==oid),
                                  plan_left_t=cb[oid]['t'],proposal_left_t=cp[oid]['t'],basis=cb[oid]['basis']) for oid in cb})


def _late_days(o):
    if o['remaining_t'] > EPS or not o['complete_on']:
        return None
    return max(0, (day(o['complete_on']) - day(o['due_on'])).days)


def summary(result):
    late = [_late_days(o) for o in result['orders']]
    return {
        'Полные расходы, ₽': round(result['remaining_cost_rub']),
        **{f'— {COSTS[k]}, ₽': round(v) for k, v in result['costs'].items()},
        'Доставлено вовремя, т': round(sum(o['on_time_t'] for o in result['orders'])),
        'Недовоз к сроку, т': round(result['due_gap_t']),
        'Заказов с опозданием': sum(1 for x in late if x),
        'Не доставлено в горизонте, т': round(result['remaining_t']),
        'Дефицит у получателей, т·сут': round(result['shortage_ton_days']),
        'Экстренная авиация, т': round(result['air_t'], 1),
    }


def compare_table(cmp, s=None):
    a, b = summary(cmp['baseline']), summary(cmp['proposal'])
    rows = [{'Показатель': k, 'Исходный план': a[k], 'Корректировка': b[k]} for k in a]
    if s is not None and all(economics(s, cmp)[k] is not None for k in ('plan_full_rub','proposal_full_rub')):
        e = economics(s, cmp)
        rows += [{'Показатель': 'Довоз недовезённого (зимник / авиация), ₽', 'Исходный план': round(e['plan_completion_rub']),
                  'Корректировка': round(e['proposal_completion_rub'])},
                 {'Показатель': 'ПОЛНАЯ СТОИМОСТЬ С ДОВОЗОМ, ₽', 'Исходный план': round(e['plan_full_rub']),
                  'Корректировка': round(e['proposal_full_rub'])}]
    return pd.DataFrame(rows)


def verdict(s, cmp):
    e = economics(s, cmp)
    b, p = cmp['baseline'], cmp['proposal']
    new = p['delivered_t']-sum(o['already_delivered_t'] for o in p['orders'])
    if not p['movements'] and new < 1e-4 and p['remaining_t'] > 1e-4:
        return f"Перевозок в выбранном периоде нет. Осталось {t(p['remaining_t'])}. Расходы относятся к запасам и ожиданию; это не выполнение плана и не экономия."
    if p.get('orders_outside_horizon') and p['remaining_t'] > 1e-4:
        return 'Горизонт не покрывает все сроки. Полное выполнение пока не оценено; увеличьте период планирования.'
    if e['saved_rub'] is not None:
        if e['saved_rub'] == 0:
            return 'План выполнен. Существенной разницы расходов нет; базовый вариант сохранён.'
        return f"План выполнен. Расчётная экономия {rub(e['saved_rub'])} при одинаковых объёмах и сроках."
    return (f"В срок: {t(sum(o['on_time_t'] for o in b['orders']))} → {t(sum(o['on_time_t'] for o in p['orders']))}; "
            f"осталось доставить {t(p['remaining_t'])}. Расходы {rub(b['remaining_cost_rub'])} → {rub(p['remaining_cost_rub'])}. "
            + ('Оба варианта выполняют обязательства не полностью; экономия не заявляется.' if cmp.get('same_service') else
             'Выполнение вариантов различается; разница расходов не называется экономией.'))


def _legs(result, oid):
    return [m for m in result['movements'] if m['order_id'] == oid]


def _caps(result):
    return {(c['route_id'], c['date']): c for c in result['capacity']}


def _used(result):
    used = defaultdict(float)
    for m in result['movements']:
        used[(m['route_id'], m['departure'])] += m['quantity_t']
    return used


def _known_rows(s, rid, first, last):
    as_of = s['as_of'][:10]
    rows = [r for r in s['calendar'] if r['route_id'] == rid and r['published_on'] <= as_of
            and first <= r['date'] <= last]
    latest = {}
    for r in sorted(rows, key=lambda r: r['published_on']):
        latest[r['date']] = r
    return [latest[d] for d in sorted(latest)]


def _condition_text(s, rid, first, last, route):
    rows = _known_rows(s, rid, first, last)
    if not rows:
        return None
    closed = [r for r in rows if r['closed']]
    depth = [r for r in rows if r.get('depth_m') is not None]
    delay = [r for r in rows if r.get('delay_days')]
    parts = []
    if closed:
        kinds = {row_kind(r) for r in closed}
        parts.append(f"закрыт с {day(closed[0]['date']):%d.%m}"
                     + (' (официально)' if 'official' in kinds else ' (по прогнозу)' if kinds == {'forecast'} else ''))
    if depth and route['mode'] == 'river':
        need = route['loaded_draft_m'] + route['under_keel_m']
        low = min(depth, key=lambda r: r['depth_m'])
        if low['depth_m'] < need:
            parts.append(f"глубина до {mm(low['depth_m'])} м ({day(low['date']):%d.%m}) при нужных "
                         f"{mm(need)} м для осадки {mm(route['loaded_draft_m'])} м в грузу")
    if delay:
        parts.append(f"движение дольше на {max(r['delay_days'] for r in delay)} сут "
                     f"({day(delay[0]['date']):%d.%m}–{day(delay[-1]['date']):%d.%m})")
    if not parts:
        return None
    src = rows[-1]['source']
    return '; '.join(parts) + f". Основание: {src[:140]}"


def explain(s, cmp):
    """Объяснение каждой изменённой или недовыполненной заявки: что, почему, чем хуже альтернативы."""
    nodes, routes, orders = _names(s)
    base, prop = cmp['baseline'], cmp['proposal']
    caps, used = _caps(prop), _used(prop)
    by_b = {o['order_id']: o for o in base['orders']}
    by_p = {o['order_id']: o for o in prop['orders']}
    out = []
    horizon_end = (day(s['as_of']) + timedelta(days=s['horizon_days'])).isoformat()
    for o in s['orders']:
        oid = o['id']
        lb, lp = _legs(base, oid), _legs(prop, oid)
        sig = lambda legs: sorted((m['route_id'], m['departure'], round(m['quantity_t'], 1)) for m in legs)
        ob, op = by_b[oid], by_p[oid]
        if sig(lb) == sig(lp) and op['due_gap_t'] < 0.5 and op['remaining_t'] < 0.5:
            continue
        per_route = lambda legs: {rid: round(sum(m['quantity_t'] for m in legs if m['route_id'] == rid))
                                  for rid in {m['route_id'] for m in legs}}
        if (per_route(lb) == per_route(lp) and abs(sum(m['cost_rub'] for m in lb) - sum(m['cost_rub'] for m in lp)) < 1
                and abs(ob['on_time_t'] - op['on_time_t']) < 0.5 and op['remaining_t'] < 0.5):
            continue  # отличается только разбивка по дням внутри той же мощности
        lines = {}
        # Участок и период, что изменилось в данных и какое ограничение возникло.
        affected = []
        first = o['planned_departure']
        cursor = day(o['planned_departure'])
        for rid in o['planned_route']:
            r = routes[rid]
            text = _condition_text(s, rid, s['as_of'][:10], max(o['due_on'], horizon_end), r)
            cap = caps.get((rid, cursor.isoformat()))
            if text or (cap and cap['capacity_t'] < o['quantity_t'] - EPS):
                note = text or ''
                if not note and cap and cap['capacity_t'] >= r['capacity_t_day'] - EPS:
                    note = f"суточная мощность {cap['capacity_t']:.0f} т меньше партии {o['quantity_t']:.0f} т — партия идёт несколько дней"
                if cap and cap['capacity_t'] < r['capacity_t_day'] - EPS:
                    note += (' — ' if note else '') + (f"в плановую дату {cursor:%d.%m} мощность {cap['capacity_t']:.0f} из "
                                                       f"{r['capacity_t_day']:.0f} т/сут: {cap['reason']}")
                affected.append(f"{r['name']}: {note}")
            cursor += timedelta(days=r['duration_days'])
        lines['Участок, период и ограничение'] = affected or ['ограничений на исходном маршруте нет; изменение снижает расходы']
        # Что изменилось в плане.
        route_b = sorted({routes[m['route_id']]['name'] for m in lb})
        route_p = sorted({routes[m['route_id']]['name'] for m in lp})
        dep_b = min((m['departure'] for m in lb if m['origin'] == o['origin']), default=None)
        dep_p = min((m['departure'] for m in lp if m['origin'] == o['origin']), default=None)
        change = []
        if dep_b != dep_p:
            if dep_b and dep_p:
                shift = (day(dep_p) - day(dep_b)).days
                change.append(f"отправление {day(dep_b):%d.%m} → {day(dep_p):%d.%m} "
                              f"({'раньше' if shift < 0 else 'позже'} на {abs(shift)} сут)")
            elif dep_p:
                change.append(f"отправление {day(dep_p):%d.%m} (в исходном плане отправить не удаётся)")
            else:
                change.append('в корректировке груз не отправляется в горизонте')
        if set(route_b) != set(route_p):
            change.append(f"маршрут: {', '.join(route_b) or '—'} → {', '.join(route_p) or '—'}")
        first_legs = [m for m in lp if m['origin'] == o['origin']]
        if len(first_legs) > 1:
            change.append(f"груз разделён на {len(first_legs)} {parts_word(len(first_legs))}: " + ', '.join(
                f"{day(m['departure']):%d.%m} — {t(m['quantity_t'])}" for m in sorted(first_legs, key=lambda m: m['departure'])))
        for m in lp:
            c = caps.get((m['route_id'], m['departure']))
            if c and c['capacity_t'] < c.get('full_capacity_t', c['capacity_t']) - EPS and routes[m['route_id']]['mode'] == 'river':
                change.append(f"{routes[m['route_id']]['name']} {day(m['departure']):%d.%m}: загрузка снижена до "
                              f"{c['capacity_t']:.0f} из {c['full_capacity_t']:.0f} т/сут ({c['reason']})")
                break
        air = sum(m['quantity_t'] for m in lp if m['mode'] == 'air')
        if air > EPS:
            change.append(f"авиацией — {t(air)} (подходящая часть груза)")
        if not change:
            if not lb and not lp:
                change.append('изменить нечего: все пути к получателю на срок недоступны (см. «Альтернативы»)')
            else:
                mid_b = {(m['route_id'], m['departure']) for m in lb if m['origin'] != o['origin']}
                mid_p = {(m['route_id'], m['departure']) for m in lp if m['origin'] != o['origin']}
                moved = sorted(mid_p - mid_b)
                change.append('отправление и маршрут прежние; изменены даты следующих плеч: ' + ', '.join(
                    f"{routes[r]['name']} {day(d):%d.%m}" for r, d in moved[:4]) if moved else 'без изменения маршрута и дат')
        lines['Что изменилось в плане'] = change
        # Расходы, прибытие, запас.
        cost_b, cost_p = sum(m['cost_rub'] for m in lb), sum(m['cost_rub'] for m in lp)
        eff = [f"расходы по заявке: {rub(cost_b)} → {rub(cost_p)}",
               f"вовремя: {t(ob['on_time_t'])} → {t(op['on_time_t'])} из {t(o['quantity_t'])}",
               f"полное прибытие: {_arr(ob)} → {_arr(op)} (срок {day(o['due_on']):%d.%m})"]
        stock_b = _min_stock(base, o)
        stock_p = _min_stock(prop, o)
        if stock_b and stock_p:
            st = lambda x: (f"{t(x[0])} ({x[1]:%d.%m})" if x[0] >= 0 else f"запас исчерпан, дефицит {t(-x[0])} к {x[1]:%d.%m}")
            eff.append(f"минимальный запас у получателя: {st(stock_b)} → {st(stock_p)}")
        econ = economics(s, cmp)['by_order'][oid]
        if econ['plan_left_t'] > 0.5 or econ['proposal_left_t'] > 0.5:
            eff.append(f"с довозом недовезённого ({econ['basis']}): {rub(econ['plan_rub'])} → {rub(econ['proposal_rub'])}, "
                       f"{'экономия' if econ['plan_rub'] >= econ['proposal_rub'] else 'дороже на'} "
                       f"{rub(abs(econ['plan_rub'] - econ['proposal_rub']))}")
        lines['Как изменились расходы, прибытие и запас'] = eff
        # Почему выбран этот вариант и чем хуже альтернативы.
        why = []
        if o['priority'] == 1:
            why.append('груз 1-й категории: сначала обеспечиваются его объём и срок, потом стоимость')
        if op['on_time_t'] > ob['on_time_t'] + EPS:
            why.append(f"вовремя доставляется на {t(op['on_time_t'] - ob['on_time_t'])} больше")
        elif cost_p < cost_b - 1:
            why.append(f"при том же сервисе расходы ниже на {rub(cost_b - cost_p)}")
        lines['Почему выбран этот вариант'] = why or ['это наименее затратный допустимый вариант при тех же сроках']
        lines['Альтернативы'] = alternatives(s, prop, o, lp, caps, used)
        if op['remaining_t'] > 0.5 or op['due_gap_t'] > 0.5:
            lines['Чего не удаётся'] = [f"к сроку недовоз {t(op['due_gap_t'])}; в горизонте не доставлено {t(op['remaining_t'])}"]
        out.append(dict(order_id=oid, title=f"{oid}: {o.get('cargo_name', o['cargo'])}, {nodes[o['origin']]} → "
                                             f"{nodes[o['destination']]}, {t(o['quantity_t'])}, {o['priority']}-я категория",
                        lines=lines))
    return out


def _arr(o):
    if o['remaining_t'] > EPS:
        return 'не полностью в горизонте'
    return f"{day(o['complete_on']):%d.%m}" if o['complete_on'] else 'уже доставлено'


def _min_stock(result, o):
    rows = [r for r in result['inventory'] if r['node'] == o['destination'] and r['cargo'] == o['cargo']]
    if not rows:
        return None
    low = min(rows, key=lambda r: r['stock_t'] - r['backlog_t'])
    return low['stock_t'] - low['backlog_t'], day(low['date'])


def alternatives(s, result, o, legs, caps, used):
    """Почему не другие плечи: недоступны (с причиной), заняты или дороже."""
    nodes, routes, _ = _names(s)
    pairs = {(routes[r]['origin'], routes[r]['destination']) for r in o['planned_route']}
    pairs |= {(m['origin'], m['destination']) for m in legs}
    chosen = {m['route_id'] for m in legs}
    chosen_price = {}
    for rid in chosen | set(o['planned_route']):
        r = routes[rid]
        chosen_price[(r['origin'], r['destination'])] = min(
            chosen_price.get((r['origin'], r['destination']), 1e18), sum(route_prices(r).values()))
    out = []
    dates = sorted({c['date'] for c in result['capacity']})
    for r in s['routes']:
        if r['id'] in chosen:
            continue
        if o['cargo'] not in r['allowed_cargo']:
            if r['destination'] == o['destination'] and r['mode'] == 'air':
                out.append(f"{r['name']}: груз «{o.get('cargo_name', o['cargo'])}» для этого вида транспорта не допускается")
            continue
        pair = (r['origin'], r['destination'])
        direct = r['destination'] == o['destination'] and r['mode'] == 'air'
        if pair not in pairs and not direct and r['id'] not in o['planned_route']:
            continue
        rows = [caps[(r['id'], d)] for d in dates if (r['id'], d) in caps and d <= o['due_on']]
        open_rows = [c for c in rows if c['capacity_t'] > EPS]
        price = sum(route_prices(r).values())
        if not open_rows:
            reason = pd.Series([c['reason'] for c in rows]).mode()
            out.append(f"{r['name']}: недопустимо до срока — {reason.iloc[0] if len(reason) else 'нет данных'}")
            continue
        full = [c for c in open_rows if used[(r['id'], c['date'])] >= c['capacity_t'] - EPS]
        if len(full) == len(open_rows):
            out.append(f"{r['name']}: вся доступная мощность до срока уже занята другими партиями")
            continue
        ref = chosen_price.get(pair)
        if ref is not None and price > ref:
            out.append(f"{r['name']}: дороже на {rub(price - ref)}/т ({rub(price)}/т против {rub(ref)}/т)")
        elif r['id'] in o['planned_route']:
            out.append(f"{r['name']}: исходное плечо; в нужные даты доступно {sum(c['capacity_t'] for c in open_rows):.0f} т "
                       f"за {len(open_rows)} сут, но выбранный вариант доставляет раньше или дешевле")
        else:
            out.append(f"{r['name']}: {rub(price)}/т; не понадобилось при выбранном варианте")
    if not out:
        return ['все подтверждённые плечи для этого груза в графе уже задействованы в плане'] if len(chosen) > 1 else \
            ['других подтверждённых плеч для этого груза в графе нет']
    return out


def shortfall(s, cmp):
    """Если выполнить всё невозможно: что доставлено, какой дефицит, где и когда кончится запас, что мешает и что помогло бы."""
    nodes, routes, orders = _names(s)
    p = cmp['proposal']
    if p['due_gap_t'] < EPS and p['shortage_ton_days'] < EPS and p['remaining_t'] < EPS:
        return None
    caps, used = _caps(p), _used(p)
    out = dict(status='Неполный план: выполнить всё в горизонте невозможно',
               delivered=f"доставлено в горизонте {t(p['delivered_t'])}, вовремя "
                         f"{t(sum(o['on_time_t'] for o in p['orders']))}",
               deficit=[], depletion=[], blockers=[], resources=[])
    for o in p['orders']:
        if o['due_gap_t'] > 0.5 or o['remaining_t'] > 0.5:
            out['deficit'].append(f"{o['order_id']} ({o['priority']}-я кат.): к сроку {day(o['due_on']):%d.%m} не хватает "
                                  f"{t(o['due_gap_t'])}, в горизонте не доставлено {t(o['remaining_t'])}")
    for (node, cargo), g in pd.DataFrame(p['inventory']).groupby(['node', 'cargo']):
        empty = g[g.backlog_t > EPS]
        reserve = g[g.below_reserve]
        if len(empty):
            out['depletion'].append(f"{nodes[node]}, {cargo}: запас кончается {day(empty.date.iloc[0]):%d.%m}, "
                                    f"дефицит к концу горизонта {t(empty.backlog_t.iloc[-1])}")
        elif len(reserve):
            out['depletion'].append(f"{nodes[node]}, {cargo}: ниже страхового запаса с {day(reserve.date.iloc[0]):%d.%m}")
    seen = set()
    for o in s['orders']:
        po = next(x for x in p['orders'] if x['order_id'] == o['id'])
        if po['due_gap_t'] < 0.5 and po['remaining_t'] < 0.5:
            continue
        for rid in set(o['planned_route']) | {r['id'] for r in s['routes'] if r['destination'] == o['destination']
                                               and o['cargo'] in r['allowed_cargo']}:
            if rid in seen:
                continue
            seen.add(rid)
            r = routes[rid]
            rows = [c for (x, d), c in caps.items() if x == rid and d <= o['due_on']]
            zero = [c for c in rows if c['capacity_t'] <= EPS]
            full = [c for c in rows if c['capacity_t'] > EPS and used[(rid, c['date'])] >= c['capacity_t'] - EPS]
            if zero and len(zero) == len(rows):
                why = pd.Series([c['reason'] for c in zero]).mode().iloc[0]
                out['blockers'].append(f"{r['name']}: недоступно все {len(zero)} сут до срока — {why}")
            elif len(full) >= 2:
                out['blockers'].append(f"{r['name']}: мощность выбрана полностью в {len(full)} из {len(rows)} сут")
                out['resources'].append(f"{r['name']}: дополнительная мощность сверх {r['capacity_t_day']:.0f} т/сут "
                                        f"({MODES.get(r['mode'], r['mode'])}) сократила бы недовоз")
    if not out['resources']:
        out['resources'].append('свободной мощности на доступных плечах нет: помогут только новые подтверждённые плечи '
                                '(например, зимник после официального открытия) или перенос срока')
    return out


def plan_diff(old, new):
    """Что изменилось между двумя версиями плана (по партиям: заказ, плечо, дата)."""
    key = lambda m: (m['order_id'], m['route_id'], m['departure'])
    a = {key(m): m['quantity_t'] for m in old['movements']}
    b = {key(m): m['quantity_t'] for m in new['movements']}
    rows = []
    for k in sorted(set(a) | set(b)):
        qa, qb = a.get(k, 0.), b.get(k, 0.)
        if abs(qa - qb) > 0.5:
            rows.append({'Заказ': k[0], 'Плечо': k[1], 'Отправление': k[2], 'Было, т': round(qa, 1), 'Стало, т': round(qb, 1),
                         'Изменение': 'добавлено' if not qa else 'отменено' if not qb else 'изменён объём'})
    return pd.DataFrame(rows)
