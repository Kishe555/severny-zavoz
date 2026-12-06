"""Короткий наглядный разбор сравнения «исходный план / корректировка» для экрана и файла примера.

Только сводит уже посчитанный результат М3 (okno/northern_supply.py) и объяснения
(okno/planner_weekly.py) в компактные таблицы, данные для диаграмм и полный отчёт в Markdown.
Новых чисел здесь не появляется.
"""
from __future__ import annotations

from collections import defaultdict

import pandas as pd

from . import planner_weekly as W
from .northern_supply import EPS, day, row_kind

SHORT_CARGO = {'coal': 'Уголь', 'diesel': 'Дизтопливо', 'food': 'Продовольствие', 'containers': 'Контейнеры',
               'build': 'Стройматериалы', 'medicine': 'Медицина', 'boiler_fuel': 'Котельное топливо',
               'condensate': 'Газоконденсат', 'light_oil': 'Светлые нефтепродукты'}
GEN = {'суда': 'судов', 'лихтеры': 'лихтеров', 'авиация': 'авиации', 'зимник': 'зимника', 'автомобиль': 'автомобиля'}
MODE_ICON = {'river': '🚢', 'road': '🚚', 'road_ferry': '🚚', 'air': '✈️', 'rail': '🚆'}


def _names(s):
    return {n['id']: n['name'] for n in s['nodes']}, {r['id']: r for r in s['routes']}


def label(s, o):
    names, _ = _names(s)
    return f"{SHORT_CARGO.get(o['cargo'], o['cargo'])} → {names[o['destination']]}"


def is_lighter(r):
    return 'lighter' in r['id'] or 'лихтер' in r['name'].lower()


def transport(r):
    if r['mode'] == 'rail':
        return 'железная дорога'
    if r['mode'] == 'air':
        return 'авиация'
    if r['mode'] in ('road', 'road_ferry'):
        return 'зимник' if 'winter' in r['id'] else 'автомобиль'
    return 'лихтеры' if is_lighter(r) else 'суда'


def used_routes(result, oid=None):
    """Тонны по плечам (весь план или один заказ)."""
    out = defaultdict(float)
    for m in result['movements']:
        if oid is None or m['order_id'] == oid:
            out[m['route_id']] += m['quantity_t']
    return {k: v for k, v in out.items() if v > EPS}


def routes_changed(cmp):
    """Изменился ли набор используемых путей (а не только даты и объёмы)."""
    return set(used_routes(cmp['baseline'])) != set(used_routes(cmp['proposal']))


def planned(s, o):
    """Плечи исходного плана заказа — то, что логист собирался сделать."""
    return {rid: o['quantity_t'] for rid in o.get('planned_route', [])}


def chain(s, result, oid):
    """Путь заказа строкой: «Тикси 🚢 суда → Нижнеянск 🚢 лихтеры → Усть-Куйга»."""
    names, routes = _names(s)
    o = next(x for x in s['orders'] if x['id'] == oid)
    tons = used_routes(result, oid)
    blocked = not tons
    if blocked:
        tons = planned(s, o)
        if not tons:
            return 'не отправляется'
    legs = sorted(tons, key=lambda rid: (routes[rid]['origin'] != o['origin'], routes[rid]['origin']))
    # Порядок по цепочке: от пункта отправления заказа к получателю.
    ordered, at, left = [], o['origin'], list(legs)
    while left:
        nxt = [rid for rid in left if routes[rid]['origin'] == at]
        if not nxt:
            ordered += left
            break
        ordered += nxt
        left = [rid for rid in left if rid not in nxt]
        at = routes[nxt[0]]['destination']
    parts = [names[routes[ordered[0]]['origin']]]
    for rid in ordered:
        r = routes[rid]
        parts.append(f"{MODE_ICON.get(r['mode'], '')} {transport(r)} → {names[r['destination']]}")
    return ' '.join(parts) + (' — ✖ не прошёл' if blocked else '')


def _first_departure(result, oid):
    d = [m['departure'] for m in result['movements'] if m['order_id'] == oid]
    return min(d) if d else None


def action(s, cmp, o):
    """Что сделала корректировка по заказу — коротко, по фактам расчёта."""
    _, routes = _names(s)
    b, p = cmp['baseline'], cmp['proposal']
    rb, rp = used_routes(b, o['id']) or planned(s, o), used_routes(p, o['id'])
    ob = next(x for x in b['orders'] if x['order_id'] == o['id'])
    op = next(x for x in p['orders'] if x['order_id'] == o['id'])
    out = []
    new = [routes[r] for r in rp if r not in rb]
    gone = [routes[r] for r in rb if r not in rp]
    for r in new:
        instead = next((g for g in gone if g['destination'] == r['destination'] or g['origin'] == r['origin']), None)
        if instead and transport(instead) != transport(r):
            out.append(f'{transport(r)} вместо {GEN.get(transport(instead), transport(instead))}')
        elif r['mode'] == 'air' and not any(x['mode'] == 'air' for x in gone):
            out.append('новый путь: авиация')
        elif not instead:
            out.append(f'новый путь: {transport(r)}')
    fb, fp = _first_departure(b, o['id']), _first_departure(p, o['id'])
    if fb and fp and fp != fb:
        shift = (day(fp) - day(fb)).days
        out.append(f"отправка {'раньше' if shift < 0 else 'позже'}: {day(fb):%d.%m} → {day(fp):%d.%m}")
    elif fp and not fb:
        out.append(f'отправка {day(fp):%d.%m}')
    if not out:
        out.append('без изменений' if abs(op['on_time_t'] - ob['on_time_t']) < 0.5 else 'изменены объёмы партий')
    if op['due_gap_t'] > 0.5:
        out.append(f"не успевает {W.t(op['due_gap_t'])}")
    return '; '.join(out)


def order_changes(s, cmp):
    """Одна строка на заказ: было → стало и результат."""
    rows = []
    b = {x['order_id']: x for x in cmp['baseline']['orders']}
    p = {x['order_id']: x for x in cmp['proposal']['orders']}
    cards = {c['order_id']: c for c in W.explain(s, cmp)}
    for o in s['orders']:
        card = cards.get(o['id'])
        reason = '; '.join(card['lines'].get('Участок, период и ограничение', [])) if card else 'Исходный план сохранён: улучшение не требуется.'
        rows.append({'ID заявки':o['id'], 'Заказ': label(s, o), 'Тонн': o['quantity_t'], 'Кат.': o['priority'], 'Срок': f"{day(o['due_on']):%d.%m}",
                     'Было: путь': chain(s, cmp['baseline'], o['id']), 'Стало: путь': chain(s, cmp['proposal'], o['id']),
                     'В срок: было, т': round(b[o['id']]['on_time_t']), 'В срок: стало, т': round(p[o['id']]['on_time_t']),
                     'Что сделали': action(s, cmp, o), 'Почему': reason})
    return pd.DataFrame(rows)


def conditions(s):
    """Что изменилось в условиях к дате решения: участок, период, что случилось."""
    _, routes = _names(s)
    by = defaultdict(list)
    for c in s['calendar']:
        # Только новые сведения, опубликованные в дату решения (у сценариев без даты публикации таблица пуста).
        if c.get('published_on') == s['as_of'] and c.get('route_id') in routes:
            by[(c['route_id'], c.get('source', ''))].append(c)
    rows = []
    for (rid, source), cs in by.items():
        ds = sorted(day(c['date']) for c in cs)
        what = source.split(':', 1)[-1].split('(сценарий)')[0].strip(' —')
        closed = all(c.get('closed') for c in cs)
        rows.append({'Участок': routes[rid]['name'], 'Период': f'{ds[0]:%d.%m}–{ds[-1]:%d.%m}',
                     'Состояние': ('сценарное закрытие' if closed else 'сценарные условия') if s.get('data_mode')=='evidence_based_reconstruction' else ('закрыт' if closed else 'ограничен'),
                     'Основание': {'official':'официально','observed':'наблюдение','forecast':'прогноз',
                                   'synthetic':'СИНТЕТИЧЕСКОЕ'}.get(row_kind(cs[0]), 'неизвестно'),
                     'Что случилось': what})
    return pd.DataFrame(rows).sort_values('Период') if rows else pd.DataFrame()


def timeline(s, cmp):
    """Строки для диаграммы: по заявке и варианту — от первой отправки до последнего прибытия к получателю."""
    names, routes = _names(s)
    rows = []
    for variant, title in (('baseline', 'план'), ('proposal', 'корр.')):
        res = {x['order_id']: x for x in cmp[variant]['orders']}
        for o in s['orders']:
            ms = [m for m in cmp[variant]['movements'] if m['order_id'] == o['id'] and m['quantity_t'] > EPS]
            if not ms:
                continue
            final = [m for m in ms if routes[m['route_id']]['destination'] == o['destination']]
            kinds = []
            for rid in used_routes(cmp[variant], o['id']):
                k = transport(routes[rid])
                if k not in kinds:
                    kinds.append(k)
            main = next((k for k in ('авиация', 'зимник', 'лихтеры') if k in kinds), 'суда')
            on_time = res[o['id']]['on_time_t']
            rows.append(dict(order=o['id'], row=f"{label(s, o)} · {title}", variant=title, main=main,
                             start=min(m['departure'] for m in ms),
                             end=max(m['arrival'] for m in (final or ms)), how=' + '.join(kinds),
                             text=f"{' + '.join(kinds)} · {t_short(on_time)} из {t_short(o['quantity_t'])} в срок",
                             due=o['due_on']))
    return pd.DataFrame(rows)


def t_short(x):
    return f'{x:,.0f}'.replace(',', ' ') + ' т'


def headline(s, cmp):
    e = W.economics(s, cmp)
    b, p = cmp['baseline'], cmp['proposal']
    return dict(saved_rub=e['saved_rub'], saved_pct=e['saved_pct'], plan_full=e['plan_full_rub'], prop_full=e['proposal_full_rub'],
                gap_plan=b['due_gap_t'], gap_prop=p['due_gap_t'],
                on_time_plan=sum(o['on_time_t'] for o in b['orders']), on_time_prop=sum(o['on_time_t'] for o in p['orders']),
                deficit_plan=b['shortage_ton_days'], deficit_prop=p['shortage_ton_days'],
                cost_plan=b['remaining_cost_rub'], cost_prop=p['remaining_cost_rub'],
                remaining_prop=p['remaining_t'], delivered_prop=p['delivered_t'],
                has_movements=bool(p['movements']),
                complete=p['status'] == 'optimal', routes_changed=routes_changed(cmp))


def _md_table(df):
    if df is None or not len(df):
        return '_нет строк_'
    cols = list(df.columns)
    out = ['| ' + ' | '.join(cols) + ' |', '|' + '---|' * len(cols)]
    for r in df.itertuples(index=False):
        out.append('| ' + ' | '.join('' if v is None else (f'{v:,.0f}'.replace(',', ' ') if isinstance(v, (int, float)) and abs(v) >= 1000
                                                           else str(v)).replace('|', '/') for v in r) + ' |')
    return '\n'.join(out)


def report_md(s, cmp, title=None):
    """Полный разбор примера: всё, что не нужно на экране сразу."""
    h = headline(s, cmp)
    L = [f"# {title or s.get('title', 'Сценарий')}: полный разбор", '',
         f"Дата решения {day(s['as_of']):%d.%m.%Y}, горизонт {s['horizon_days']} сут. "
         + ('Реальные опубликованные объёмы; дополнительные параметры — явно указанные допущения. Это условная реконструкция.' if s.get('data_mode')=='evidence_based_reconstruction' else
            'Заявки и расчётные параметры синтетические; проверяйте происхождение каждой ставки в источниках сценария.' if s.get('synthetic') else ''), '',
         f"**Итог:** {W.verdict(s, cmp)}", '',
         '## Что изменилось в условиях', '', s.get('conditions_changed', ''), '', _md_table(conditions(s)), '',
         '## Что поменяли по каждой заявке', '', _md_table(order_changes(s, cmp)), '',
         '## Стоимость и сервис', '', _md_table(W.compare_table(cmp, s)), '']
    if s.get('parameter_provenance'):
        from .real_shipments import provenance_table
        L += ['## Происхождение данных и допущения', '', _md_table(provenance_table(s)), '']
    sf = W.shortfall(s, cmp)
    if sf:
        L += ['## Чего выполнить нельзя', '', sf['status'] + '. ' + sf['delivered'] + '.', '']
        for t, k in (('Остающийся дефицит', 'deficit'), ('Где и когда кончатся запасы', 'depletion'),
                     ('Что мешает', 'blockers'), ('Что помогло бы', 'resources')):
            if sf[k]:
                L += [f'**{t}**', ''] + [f'- {x}' for x in sf[k]] + ['']
    L += ['## Объяснение каждого изменения', '']
    cards = W.explain(s, cmp)
    if not cards:
        L += ['Изменений нет: исходный план выполним.', '']
    for card in cards:
        L += [f"### {card['title']}", '']
        for k, v in card['lines'].items():
            L += [f'**{k}**', ''] + [f'- {x}' for x in v] + ['']
    for variant, name in (('proposal', 'корректировка'), ('baseline', 'исходный план')):
        L += [f'## Недельный план: {name}', '', _md_table(W.weekly(s, cmp[variant])), '']
    L += ['## Таблица изменений по партиям', '', _md_table(W.plan_diff(cmp['baseline'], cmp['proposal'])), '']
    return '\n'.join(L) + '\n'


def weekly_grid(s, result):
    """Недельная сетка: строка — заказ, столбец — неделя, в клетке сколько тонн и чем отправлено."""
    _, routes = _names(s)
    ws = W.weeks(s)
    cols = [f'{a:%d.%m}–{b:%d.%m}' for a, b in ws]
    first = {}
    for o in s['orders']:
        o_routes = {r: routes[r] for r in used_routes(result, o['id'])}
        # первая нога заказа — отправка из пункта отправления: так тонны не считаются дважды на каждой перевалке
        starts = {rid for rid, r in o_routes.items() if r['origin'] == o['origin']}
        first[o['id']] = starts
    grid = {o['id']: defaultdict(lambda: defaultdict(float)) for o in s['orders']}
    for m in result['movements']:
        if m['quantity_t'] <= EPS or m['route_id'] not in first.get(m['order_id'], ()):
            continue
        d = day(m['departure'])
        i = next((k for k, (a, b) in enumerate(ws) if a <= d <= b), None)
        if i is not None:
            grid[m['order_id']][i][transport(routes[m['route_id']])] += m['quantity_t']
    res = {x['order_id']: x for x in result['orders']}
    rows = []
    for o in s['orders']:
        row = {'Заказ': label(s, o), 'Срок': f"{day(o['due_on']):%d.%m}"}
        for i, c in enumerate(cols):
            cell = grid[o['id']].get(i, {})
            row[c] = ' + '.join(f"{W.t(q)} {MODE_ICON.get('air' if k == 'авиация' else 'road' if k in ('зимник', 'автомобиль') else 'river')}"
                                for k, q in cell.items() if q > 0.5)
        r = res[o['id']]
        row['Вовремя'] = f"{W.t(r['on_time_t'])} из {W.t(o['quantity_t'])}"
        rows.append(row)
    return pd.DataFrame(rows)
