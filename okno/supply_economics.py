"""Explain the supplied scenario's economics without changing the M3 objective."""
from collections import defaultdict
from .northern_supply import ROOT, load_scenario, prepare_state, validate

DEMO_CASES = {
    'routine': dict(title='Обычное перепланирование · 85 т', file='lena_routine.json',
        description='Речные участки открыты в горизонте. Исходная схема медицинских грузов: '
        'переправа → автомобиль → река. М3 проверяет, выгодно ли изменить ещё не начатые плечи '
        'и распределение общих мощностей. Авиация остаётся резервом.'),
    'stress': dict(title='Стресс-сценарий · закрытие участка и авиадовоз', file='lena_demo.json',
        description='Прежний пример: поздняя отправка продовольствия, закрытие речного участка '
        'с 21 августа и исходная авиация для медицинских грузов. Без раннего перепланирования '
        'модель выбирает дорогой резерв, чтобы сохранить сроки. Это отдельное испытание устойчивости.'),
}


def load_demo_case(key='routine'):
    if key not in DEMO_CASES:
        raise ValueError('Неизвестный демонстрационный сценарий')
    return load_scenario(ROOT / 'data/northern_supply' / DEMO_CASES[key]['file'])


def planned_budget(scenario):
    """Nominal remaining transport/handling only, not a feasible or full-cost plan.

    Keep the supplied itinerary and prices. Subtract known executed tonnes from
    those same legs once; do not treat in-transit cargo as delivered. Capacity,
    storage, delays and the cost of a new dispatch schedule are not estimated here.
    """
    s = validate(scenario)
    state = prepare_state(s)
    routes = {r['id']: r for r in s['routes']}
    executed = defaultdict(float)
    for row in state['execution']:
        executed[(row['order_id'], row['route_id'])] += row['quantity_t']
    rows = []
    for order in s['orders']:
        for rid in order['planned_route']:
            key = order['id'], rid
            deducted = min(order['quantity_t'], executed[key])
            executed[key] -= deducted
            quantity = order['quantity_t'] - deducted
            route = routes[rid]
            rows.append(dict(order_id=order['id'], route_id=rid, mode=route['mode'],
                quantity_t=quantity, transport_rub=quantity * route['transport_rub_t'],
                transfer_rub=quantity * route['transfer_rub_t']))
    transport = sum(r['transport_rub'] for r in rows)
    transfer = sum(r['transfer_rub'] for r in rows)
    return dict(transport_rub=transport, transfer_rub=transfer,
        remaining_transport_handling_rub=transport + transfer,
        sunk_cost_rub=state['sunk_cost_rub'], rows=rows,
        notice='Справочная смета только перевозки и перегрузки по записанным плечам. '
        'Без хранения, простоя, изменений и проверки выполнимости расписания. '
        'Она не используется для расчёта экономии.')


def cost_audit(scenario, comparison):
    """Multiplications behind every transport charge, including emergency air."""
    routes = {r['id']: r for r in scenario['routes']}
    result = {}
    for variant in ('baseline', 'proposal'):
        totals = defaultdict(float)
        for row in comparison[variant]['movements']:
            totals[row['route_id']] += row['quantity_t']
        result[variant] = [dict(route_id=rid, mode=routes[rid]['mode'], quantity_t=q,
            transport_rub_t=routes[rid]['transport_rub_t'],
            transfer_rub_t=routes[rid]['transfer_rub_t'],
            transport_rub=q * routes[rid]['transport_rub_t'],
            transfer_rub=q * routes[rid]['transfer_rub_t']) for rid, q in totals.items()]
    return result
