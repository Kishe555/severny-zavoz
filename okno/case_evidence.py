"""Computed evidence and route illustrations; no UI or invented recovery costs."""
from collections import defaultdict
from html import escape

from . import planner_weekly as W
from .northern_supply import EPS, engine_fingerprint
from .plan_digest import transport


def aviation_evidence(scenario, comparison):
    b, p = comparison['baseline'], comparison['proposal']
    eligible = (comparison['savings_eligible'] and comparison['savings_rub'] > 1 and
                b['air_t'] > EPS and p['air_t'] <= EPS and p['remaining_t'] <= EPS)
    return dict(eligible=bool(eligible), baseline_air_t=b['air_t'], proposal_air_t=p['air_t'],
                delivered_t=p['delivered_t'], due_gap_t=p['due_gap_t'],
                baseline_cost_rub=b['remaining_cost_rub'], proposal_cost_rub=p['remaining_cost_rub'],
                savings_rub=comparison['savings_rub'], synthetic=scenario['synthetic'],
                as_of=scenario['as_of'], engine_sha256=engine_fingerprint(),
                calculation_hash=comparison['calculation_hash'])


def route_diagram_svg(scenario, comparison, order_id):
    """Two columns of actually computed transport legs, including split flows.

    This is a route scheme, not a geographical track or a vessel assignment.
    Planned legs with no dispatch are explicitly labelled as unexecuted.
    """
    order = next(o for o in scenario['orders'] if o['id'] == order_id)
    names = {n['id']: n['name'] for n in scenario['nodes']}
    routes = {r['id']: r for r in scenario['routes']}
    variants = []
    for key, title, color in (('baseline', 'Исходный план', '#475569'),
                              ('proposal', 'Корректировка', '#147d6c')):
        legs = defaultdict(list)
        for m in comparison[key]['movements']:
            if m['order_id'] == order_id and m['quantity_t'] > EPS:
                legs[m['route_id']].append(m)
        rows = []
        for rid, ms in sorted(legs.items(), key=lambda item: min(m['departure'] for m in item[1])):
            r = routes[rid]
            rows.append((f"{names[r['origin']]} → {names[r['destination']]}",
                         f"{transport(r)} · {W.t(sum(m['quantity_t'] for m in ms))}",
                         f"{min(m['departure'] for m in ms)} → {max(m['arrival'] for m in ms)}"))
        if not rows:
            rows = [('Новых отправок нет', 'Груз не считается доставленным', 'Проверить ограничения и остаток')]
        result = next(o for o in comparison[key]['orders'] if o['order_id'] == order_id)
        variants.append((title, color, rows, result))
    height = 145 + 92 * max(len(v[2]) for v in variants)
    svg = [f'<svg xmlns="http://www.w3.org/2000/svg" width="960" height="{height}" viewBox="0 0 960 {height}" role="img">',
           '<title>Исходный и предложенный путь поставки</title>',
           '<rect width="100%" height="100%" rx="12" fill="#f5f8fb"/>',
           f'<text x="24" y="28" font-family="Arial" font-size="17" fill="#21344c">{escape(order.get("cargo_name", order["cargo"]))}: {escape(names[order["origin"]])} → {escape(names[order["destination"]])}</text>']
    for i, (title, color, rows, result) in enumerate(variants):
        x = 24 + i * 476
        svg.append(f'<text x="{x}" y="60" font-family="Arial" font-size="16" font-weight="bold" fill="{color}">{title}</text>')
        for j, row in enumerate(rows):
            y = 78 + j * 92
            svg.append(f'<rect x="{x}" y="{y}" width="436" height="78" rx="8" fill="white" stroke="{color}"/>')
            for k, text in enumerate(row):
                svg.append(f'<text x="{x+12}" y="{y+22+k*21}" font-family="Arial" font-size="13" fill="#26394c">{escape(text)}</text>')
        text = f"В срок: {W.t(result['on_time_t'])} · Остаток: {W.t(result['remaining_t'])}"
        svg.append(f'<text x="{x}" y="{height-30}" font-family="Arial" font-size="13" fill="{color}">{escape(text)}</text>')
    svg.append(f'<text x="24" y="{height-9}" font-family="Arial" font-size="11" fill="#617084">Схема расчётных плеч, не фарватер. Тонны на разных плечах не суммируются как доставленный объём.</text></svg>')
    return ''.join(svg)
