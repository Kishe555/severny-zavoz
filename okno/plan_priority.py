"""Общая проверка и сравнение планов завоза: сначала 1-я категория, затем 2-я, затем стоимость.

Любой вариант плана (исходный план, корректировка М3, вариант от эвристики или языковой модели)
перед сравнением и показом проходит через ``evaluate``:

1. ``validate_plan`` — рейсы ссылаются на известные заявки и плечи, груз допущен на плечо,
   тонны конечные и неотрицательные, суточная мощность плеча не превышена, прибытие не раньше отправки.
2. Покрытие считается заново по фактически запланированным перевозкам, а не по итогам,
   которые вернул источник плана.
3. Стоимость пересчитывается по тарифам плеч. Если тарифа нет — стоимость неизвестна (None),
   а не ноль и не условный минимум.

Метрика покрытия категории (единица — тонны; все объёмы заявок в проекте заданы в тоннах):

    покрытие_k = Σ засчитанные тонны по заявкам категории k / Σ требуемые тонны этих заявок

Засчитываются тонны, прибывшие в пункт назначения заявки не позже её срока. Если срок позже
конца горизонта, засчитывается прибывшее в горизонте: опоздания ещё нет, но и выполнение не
подтверждено. Перевыполнение одной заявки не закрывает недопоставку другой (min по заявке).

Порядок выбора (лексикографический, без весов — экономия не может перевесить недопоставку):
    1) больше засчитанных тонн 1-й категории;
    2) при равенстве — больше засчитанных тонн 2-й категории;
    3) при равенстве — меньше стоимость; известная стоимость лучше неизвестной.
"""
from __future__ import annotations

import math
from collections import defaultdict
from datetime import timedelta

from .northern_supply import EPS, capacities, day, prepare_state, route_prices, validate

COVER_TOL_T = 1e-3      # тонны: различия меньше этого считаются равенством покрытия
CATEGORIES = (1, 2)


class PlanError(ValueError):
    """План не прошёл общую проверку и не может участвовать в сравнении."""


def _tol(q):
    return max(1e-6, abs(q) * 1e-7)


def _horizon_end(s):
    return day(s['as_of']) + timedelta(days=int(s['horizon_days']))


def _number(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def validate_plan(s, plan, *, check_capacity=True, **conditions):
    """Список ошибок плана; пустой список — план допустим для сравнения."""
    errors = []
    routes = {r['id']: r for r in s['routes']}
    orders = {o['id']: o for o in s['orders']}
    load = defaultdict(float)
    for i, m in enumerate(plan.get('movements', []), 1):
        where = f"рейс {i} ({m.get('order_id')}, {m.get('route_id')})"
        o, r = orders.get(m.get('order_id')), routes.get(m.get('route_id'))
        if o is None:
            errors.append(f'{where}: нет такой заявки'); continue
        if r is None:
            errors.append(f'{where}: нет такого плеча'); continue
        q = m.get('quantity_t')
        if not _number(q) or q < 0:
            errors.append(f'{where}: объём должен быть числом в тоннах ≥ 0'); continue
        if o['cargo'] not in r['allowed_cargo']:
            errors.append(f'{where}: груз «{o["cargo"]}» не допущен на плечо')
        if o.get('allowed_modes') and r['mode'] not in o['allowed_modes']:
            errors.append(f'{where}: вид транспорта «{r["mode"]}» не разрешён для заявки')
        try:
            dep, arr = day(m['departure']), day(m['arrival'])
        except (KeyError, TypeError, ValueError):
            errors.append(f'{where}: нужны даты отправки и прибытия'); continue
        if arr < dep + timedelta(days=r['duration_days']):
            errors.append(f'{where}: прибытие {arr:%d.%m} раньше, чем позволяет плечо ({r["duration_days"]} сут)')
        if dep <= day(s['as_of']):
            errors.append(f'{where}: отправка {dep:%d.%m} не позже даты решения — это уже исполнение, а не план')
        load[(r['id'], dep)] += q
    if check_capacity and load:
        cap, _ = capacities(validate(s), **conditions)
        for (rid, dep), q in load.items():
            limit = cap.get((rid, dep), 0.)
            if q > limit + _tol(limit) + 1e-6:
                errors.append(f'{routes[rid]["name"]}, {dep:%d.%m}: запланировано {_t(q)} при мощности {_t(limit)}')
    return errors


def _arrivals(s, plan):
    """Тонны, прибывшие в пункт назначения заявки: (заявка) -> список (дата прибытия, т)."""
    orders = {o['id']: o for o in s['orders']}
    routes = {r['id']: r for r in s['routes']}
    out = defaultdict(list)
    for m in plan.get('movements', []):
        o = orders[m['order_id']]
        if routes[m['route_id']]['destination'] == o['destination']:
            out[o['id']].append((day(m['arrival']), float(m['quantity_t'])))
    for m in plan.get('locked_movements', []):  # уже отправлено, прибудет в горизонте
        o = orders[m['order_id']]
        if m['destination'] == o['destination']:
            out[o['id']].append((day(m.get('expected_arrival_on') or m['arrival']), float(m['quantity_t'])))
    return out


def order_coverage(s, plan):
    """По каждой заявке: требуется, засчитано (по рейсам), не хватает. Только из рейсов и фактов исполнения."""
    s = validate(s)
    state = prepare_state(s)
    end = _horizon_end(s)
    arrivals = _arrivals(s, plan)
    names = {n['id']: n['name'] for n in s['nodes']}
    rows = []
    for o in s['orders']:
        due = day(o['due_on'])
        in_horizon = due <= end
        limit = due if in_horizon else end
        delivered = state['delivered'][o['id']] + sum(q for when, q in arrivals[o['id']] if when <= end)
        on_time = state['on_time_delivered'][o['id']] + sum(q for when, q in arrivals[o['id']] if when <= limit)
        counted = min(o['quantity_t'], on_time)
        delivered, on_time, counted = float(delivered), float(on_time), float(counted)
        rows.append(dict(order_id=o['id'], priority=o['priority'], cargo=o['cargo'],
                         cargo_name=o.get('cargo_name', o['cargo']), destination=o['destination'],
                         destination_name=names[o['destination']], due_on=o['due_on'], due_in_horizon=in_horizon,
                         required_t=o['quantity_t'], delivered_t=min(o['quantity_t'], delivered), counted_t=counted,
                         missing_t=max(0., o['quantity_t'] - counted)))
    return rows


def coverage(rows):
    """Покрытие по категориям из строк ``order_coverage``; ключи "1" и "2" (строки — переживают JSON)."""
    out = {}
    for k in CATEGORIES:
        own = [r for r in rows if r['priority'] == k]
        need = sum(r['required_t'] for r in own)
        got = sum(r['counted_t'] for r in own)
        out[str(k)] = dict(required_t=need, covered_t=got, missing_t=max(0., need - got),
                      share=None if need <= EPS else got / need,
                      closed=need <= EPS or need - got <= max(COVER_TOL_T, _tol(need)),
                      due_outside_horizon_t=sum(r['required_t'] for r in own if not r['due_in_horizon']))
    return out


def plan_cost(s, plan):
    """Стоимость по фактически запланированным рейсам и тарифам плеч; None — если тарифа нет.

    Перевозка и обработка пересчитываются по тарифам. Хранение, простой, изменение согласованного
    плана и фиксированные рейсы берутся из расчёта оптимизатора (они зависят от его баланса запасов);
    у плана без этих статей они не оцениваются и об этом сообщается.
    """
    routes = {r['id']: r for r in s['routes']}
    missing = []
    movement_rub = 0.
    for m in plan.get('movements', []):
        r = routes[m['route_id']]
        rates = [r.get('transport_rub_t'), r.get('transfer_rub_t')]
        if not all(_number(x) and x >= 0 for x in rates):
            missing.append(r['name']); continue
        movement_rub += m['quantity_t'] * sum(route_prices(r).values())
    costs = plan.get('costs') or {}
    reported = costs.get('transport', 0.) + costs.get('transfer', 0.)
    other = {k: v for k, v in costs.items() if k not in ('transport', 'transfer')}
    notes = []
    if missing:
        notes.append('нет тарифа: ' + ', '.join(dict.fromkeys(missing)))
    if not costs:
        notes.append('хранение и простой не оценены')
    elif not missing and abs(reported - movement_rub) > max(1., 1e-6 * movement_rub):
        raise PlanError(f'Расходы на перевозку не сходятся с рейсами: в итоге {_rub(reported)}, '
                        f'по тарифам {_rub(movement_rub)}')
    other_rub = float(sum(other.values()))
    movement_rub = float(movement_rub)
    total = None if missing else movement_rub + other_rub
    return dict(rub=total, movement_rub=None if missing else movement_rub, other_rub=other_rub,
                missing_tariffs=list(dict.fromkeys(missing)), notes=notes)


def evaluate(s, plan, name='план', **conditions):
    """Проверить план и посчитать три показателя: покрытие 1-й и 2-й категории, стоимость."""
    errors = validate_plan(s, plan, **conditions)
    if errors:
        raise PlanError(f'{name}: план отклонён — ' + '; '.join(errors[:5]) + ('…' if len(errors) > 5 else ''))
    rows = order_coverage(s, plan)
    return dict(name=name, orders=rows, coverage=coverage(rows), cost=plan_cost(s, plan))


def _key(e):
    c = e['coverage']
    cost = e['cost']['rub']
    return (c['1']['covered_t'], c['2']['covered_t'], -(cost if cost is not None else math.inf))


def better(a, b):
    """Сравнение двух оценок по приоритетам. Возвращает (победитель, почему)."""
    for k in CATEGORIES:
        x, y = a['coverage'][str(k)]['covered_t'], b['coverage'][str(k)]['covered_t']
        if abs(x - y) > COVER_TOL_T:
            win, lose = (a, b) if x > y else (b, a)
            return win, (f"больше покрытие {k}-й категории: {_t(win['coverage'][str(k)]['covered_t'])} против "
                         f"{_t(lose['coverage'][str(k)]['covered_t'])} из {_t(win['coverage'][str(k)]['required_t'])}")
    ca, cb = a['cost']['rub'], b['cost']['rub']
    if ca is None and cb is None:
        return a, 'покрытие одинаковое; стоимость обоих вариантов неизвестна (нет тарифа)'
    if ca is None or cb is None:
        win = a if cb is None else b
        return win, 'покрытие одинаковое; стоимость другого варианта неизвестна (нет тарифа)'
    if abs(ca - cb) <= max(1., 1e-6 * max(ca, cb)):
        return a, 'покрытие и стоимость одинаковые'
    win, lose = (a, b) if ca < cb else (b, a)
    return win, f"покрытие одинаковое; дешевле: {_rub(win['cost']['rub'])} против {_rub(lose['cost']['rub'])}"


def select(evaluations):
    """Лучший из проверенных вариантов и причина выбора. Порядок вариантов важен только при полном равенстве."""
    if not evaluations:
        raise PlanError('Нет допустимых вариантов плана')
    best, why = evaluations[0], 'единственный допустимый вариант'
    for other in evaluations[1:]:
        best, why = better(best, other)
    return best, why


def comparable_savings(base, other):
    """Экономия — только против того же объёма и состава поставки и только когда потребность закрыта.

    Сопоставимо: по каждой заявке те же засчитанные и доставленные тонны. Если хоть одна категория
    закрыта не полностью, разница расходов не называется экономией: при недопоставке «дешевле»
    обычно значит «меньше отвезли» (план за 3 ₽ без единого рейса).
    """
    if base['cost']['rub'] is None or other['cost']['rub'] is None:
        return None, 'стоимость неизвестна: нет тарифа'
    for a, b in zip(base['orders'], other['orders']):
        if abs(a['counted_t'] - b['counted_t']) > COVER_TOL_T or abs(a['delivered_t'] - b['delivered_t']) > COVER_TOL_T:
            return None, 'объём или состав поставки различается — разница расходов не экономия'
    if not all(e['coverage'][str(k)]['closed'] for e in (base, other) for k in CATEGORIES):
        return None, 'потребность закрыта не полностью — разница расходов не экономия'
    return base['cost']['rub'] - other['cost']['rub'], f"относительно варианта «{base['name']}» с той же поставкой"


def shortfalls(s, evaluation, capacity_audit=None, **conditions):
    """Что не доставлено к сроку: груз, куда, сколько и какое ограничение помешало."""
    s = validate(s)
    routes = {r['id']: r for r in s['routes']}
    orders = {o['id']: o for o in s['orders']}
    if capacity_audit is None:
        capacity_audit = capacities(s, **conditions)[1]
    audit = defaultdict(list)
    for c in capacity_audit:
        audit[c['route_id']].append(c)
    as_of, end = day(s['as_of']), _horizon_end(s)
    out = []
    for r in evaluation['orders']:
        if r['missing_t'] <= max(COVER_TOL_T, _tol(r['required_t'])):
            continue
        o = orders[r['order_id']]
        due = day(o['due_on'])
        last = due if r['due_in_horizon'] else end
        reasons = []
        if not r['due_in_horizon']:
            reasons.append(f"срок {due:%d.%m} позже конца горизонта {end:%d.%m}: увеличьте горизонт, чтобы оценить заявку")
        final = [x for x in routes.values() if x['destination'] == o['destination'] and o['cargo'] in x['allowed_cargo']
                 and (not o.get('allowed_modes') or x['mode'] in o['allowed_modes'])]
        if not final:
            reasons.append('в сети нет плеча, по которому этот груз приходит в пункт назначения')
        for x in final:
            rows = [c for c in audit[x['id']] if as_of < day(c['date']) and day(c['arrival']) <= last]
            open_rows = [c for c in rows if c['capacity_t'] > EPS]
            if not rows:
                reasons.append(f"{x['name']}: рейс не успевает прийти к {last:%d.%m} (в пути {x['duration_days']} сут)")
            elif not open_rows:
                why = max(set(c['reason'] for c in rows), key=[c['reason'] for c in rows].count)
                reasons.append(f"{x['name']}: закрыто все {len(rows)} сут до срока — {why}")
            else:
                reasons.append(f"{x['name']}: открыто {len(open_rows)} из {len(rows)} сут, мощность до "
                               f"{_t(max(c['capacity_t'] for c in open_rows))}/сут — не хватило мощности, "
                               'места на складе или груза на подходе')
        out.append(dict(order_id=r['order_id'], priority=r['priority'], cargo=r['cargo_name'],
                        destination=r['destination_name'], due_on=r['due_on'], required_t=r['required_t'],
                        delivered_t=float(r['counted_t']), missing_t=float(r['missing_t']), reason='; '.join(dict.fromkeys(reasons))))
    return sorted(out, key=lambda x: (x['priority'], -x['missing_t']))


def _t(x):
    return f'{x:,.0f}'.replace(',', ' ') + ' т'


def _rub(x):
    return f'{x:,.0f}'.replace(',', ' ') + ' ₽'


def share_text(c):
    if c['share'] is None:
        return 'нет заявок'
    return f"{100 * c['share']:.0f} % · {_t(c['covered_t'])} из {_t(c['required_t'])}"
