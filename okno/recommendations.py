"""Объяснение рекомендаций М3 человеческим языком.

Каждая карточка собирается только из фактов расчёта: какие отправки предложены,
какие ограничения были известны на дату решения (глубина, закрытия, прогноз льда),
что получилось у исходного плана и у корректировки. Ничего не генерируется
свободным текстом: каждое число в карточке можно найти в таблицах расчёта.
"""
from collections import defaultdict
from datetime import timedelta
import re

from .northern_supply import day

CARGO = {'food': 'Продовольствие', 'diesel': 'Дизельное топливо', 'medicine': 'Медицинские грузы',
         'coal': 'Уголь', 'build': 'Стройматериалы', 'fuel': 'Топливо'}
EPS = 0.5  # т: меньше — шум решателя, в карточку не выводим
REASONS = {'Закрытие / ограничение участка': 'участок закрыт',
           'Уменьшение загрузки по глубине и осадке': 'мелководье, суда идут с неполной загрузкой',
           'Нет глубины лимитирующего участка': 'нет данных о глубине',
           'Нет известного подтверждения на весь период плеча': 'нет подтверждённого окна на весь переход',
           'Прибытие за горизонтом': 'прибытие позже горизонта планирования',
           'Политика предосторожности М1 / нет прогноза': 'прогноз уровня ниже порога (М1)',
           'Нет погодного окна погрузки / разгрузки': 'нет погодного окна погрузки или выгрузки',
           'Мощность грузовых операций по погоде': 'погода ограничивает погрузку'}
ICE = re.compile(r'Начало ледовых явлений: 10/50/90 % — (\d\d\.\d\d)/(\d\d\.\d\d)/(\d\d\.\d\d)')
ISSUE = re.compile(r'выпуск (\d\d\.\d\d)')
PLACE = re.compile(r'погода в пункте ([А-ЯЁ][а-яё-]+)')


def t(x):
    return f'{x:,.0f}'.replace(',', ' ')


def dm(value):
    return day(value).strftime('%d.%m')


def mln(x):
    return f'{x/1e6:.1f}'.replace('.', ',')


def m(x):
    return f'{x:.2f}'.replace('.', ',')


def known_calendar(s):
    """Последняя опубликованная к дате решения версия каждой строки календаря."""
    as_of = day(s['as_of']); rows = {}
    for r in sorted(s['calendar'], key=lambda r: r['published_on']):
        if day(r['published_on']) <= as_of:
            rows[(r['route_id'], day(r['date']))] = r
    return rows


def source_label(source):
    """Короткая ссылка на основание: выпуск прогноза или опубликованное событие."""
    if source.startswith('Модель навигации'):
        issue = ISSUE.search(source)
        return f"прогноз от {issue.group(1)}" if issue else 'прогноз'
    parts = [p.strip() for p in source.split(';')]
    for p in parts:
        if re.search(r'закры|конец|шуга|лёд|ледостав', p, re.I):
            return p
    return parts[0]


def _window(s, order):
    as_of = day(s['as_of']); end = as_of + timedelta(days=s['horizon_days'])
    return as_of + timedelta(days=1), min(end, day(order['due_on']))


def route_facts(s, route, start, end, known):
    """Глубина, закрытие и прогноз льда на плече в окне [start, end]."""
    facts = []
    rows = [(d, known.get((route['id'], d))) for d in (start + timedelta(days=i) for i in range((end-start).days + 1))]
    rows = [(d, r) for d, r in rows if r is not None]
    closed = [(d, r) for d, r in rows if r['closed']]
    if route['mode'] == 'river' and route.get('loaded_draft_m'):
        need = route['loaded_draft_m'] + route['under_keel_m']; empty = route['empty_draft_m'] + route['under_keel_m']
        shallow = [(d, r) for d, r in rows if not r['closed'] and r.get('depth_m') is not None and r['depth_m'] < need - 1e-9]
        if shallow:
            low_day, low = min(shallow, key=lambda x: x[1]['depth_m'])
            load = max(0., min(1., (low['depth_m'] - empty)/(route['loaded_draft_m'] - route['empty_draft_m'])))
            tail = ('даже порожние суда не проходят' if low['depth_m'] < empty else
                    f'суда в грузу не проходят, загрузка не больше {100*load:.0f} %')
            facts.append(dict(kind='depth', date=shallow[0][0],
                              text=f"«{route['name']}»: глубина с {shallow[0][0]:%d.%m} ниже {m(need)} м, нужных судну в грузу "
                                   f"(осадка {m(route['loaded_draft_m'])} м + запас {m(route['under_keel_m'])} м); минимум {m(low['depth_m'])} м "
                                   f"{low_day:%d.%m} — {tail} ({source_label(low['source'])}, нижняя граница)"
                                   if low['source'].startswith('Модель навигации') else
                                   f"«{route['name']}»: глубина с {shallow[0][0]:%d.%m} ниже {m(need)} м; минимум {m(low['depth_m'])} м — {tail} "
                                   f"({source_label(low['source'])})"))
    if closed and not closed[0][1]['source'].startswith('Модель навигации'):  # закрытие по прогнозу льда — в строке про лёд
        d, r = closed[0]
        facts.append(dict(kind='closure', date=d, text=f"«{route['name']}» закрыт с {d:%d.%m}: {source_label(r['source'])}"))
    for d, r in reversed(rows):
        ice = ICE.search(r['source'])
        if ice:
            place = PLACE.search(r['source'])
            where = f" у пункта {place.group(1)}" if place else ''
            facts.append(dict(kind='ice', date=d, text=f"Ледовые явления{where}, {source_label(r['source'])}: между {ice.group(1)} (10 %) "
                                                         f"и {ice.group(3)} (90 %), медиана {ice.group(2)}. Плечо закрыто в модели "
                                                         f"с {ice.group(3)}, медиана — предупреждение"))
            break
    return facts


def _legs(movements, routes, planned):
    legs = defaultdict(lambda: dict(t=0., dep=[], arr=[], cost=0.))
    for r in movements:
        leg = legs[r['route_id']]; leg['t'] += r['quantity_t']; leg['dep'].append(r['departure']); leg['arr'].append(r['arrival'])
        leg['cost'] += r['cost_rub']
    out = []
    for rid, leg in sorted(legs.items(), key=lambda x: min(x[1]['dep'])):
        if leg['t'] < EPS: continue
        route = routes[rid]; tags = []
        if route['mode'] == 'air': tags.append('самолёт')
        elif 'lighter' in rid or 'лихтер' in route['name'].lower(): tags.append('лихтеры')
        if rid not in planned: tags.append('новое плечо')
        d1, d2 = min(leg['dep']), max(leg['dep'])
        when = f"отправка {dm(d1)}" if d1 == d2 else f"отправки {dm(d1)}–{dm(d2)}"
        out.append(dict(route_id=rid, t=leg['t'], first=d1, cost=leg['cost'],
                        text=f"{route['name']}: {t(leg['t'])} т, {when}, прибытие до {dm(max(leg['arr']))}"
                             + (f" ({', '.join(tags)})" if tags else '')))
    return out


def _deficit_start(result, node, cargo):
    for r in sorted((r for r in result['inventory'] if r['node'] == node and r['cargo'] == cargo), key=lambda r: r['date']):
        if r['backlog_t'] > EPS:
            return r['date']
    return None


def _plan_problem(order, routes, caps):
    schedule = day(order['planned_departure']); problems = []
    for rid in order['planned_route']:
        cap = caps.get((rid, schedule.isoformat()))
        if cap and cap['capacity_t'] < order['quantity_t'] - 1e-6:
            why = '; '.join(REASONS[x] for x in cap['reason'].split('; ') if x in REASONS)
            if cap['capacity_t'] <= 1e-6:
                problems.append(f"«{routes[rid]['name']}» {schedule:%d.%m}: {why or 'нет мощности'}")
            else:
                problems.append(f"«{routes[rid]['name']}» {schedule:%d.%m}: пропускает {t(cap['capacity_t'])} т/сут при партии "
                                f"{t(order['quantity_t'])} т" + (f" — {why}" if why else ''))
        schedule += timedelta(days=routes[rid]['duration_days'])
    return problems


def explain(scenario, comparison):
    """Карточки рекомендаций по каждой заявке: что сделать, почему, что это даёт."""
    s = scenario; a, b = comparison['baseline'], comparison['proposal']
    routes = {r['id']: r for r in s['routes']}; nodes = {n['id']: n for n in s['nodes']}
    known = known_calendar(s); caps = {(r['route_id'], r['date']): r for r in b['capacity']}
    before = {r['order_id']: r for r in a['orders']}; after = {r['order_id']: r for r in b['orders']}
    changed = {r['order_id']: r['changed'] for r in comparison['changes']}
    cards = []
    for o in s['orders']:
        oid = o['id']; x, y = before[oid], after[oid]
        mine = [r for r in b['movements'] if r['order_id'] == oid]
        base = [r for r in a['movements'] if r['order_id'] == oid]
        legs = _legs(mine, routes, o['planned_route'])
        path = list(dict.fromkeys(o['planned_route'] + [leg['route_id'] for leg in legs]))
        start, end = _window(s, o)
        reasons = _plan_problem(o, routes, caps)
        reasons = [f"Исходный план (старт {dm(o['planned_departure'])}) не проходит: " + '; '.join(reasons)] if reasons else []
        seen = set()
        for rid in path:
            for f in route_facts(s, routes[rid], start, end, known):
                if f['text'] not in seen:
                    seen.add(f['text']); reasons.append(f['text'])
        lighters = [routes[leg['route_id']] for leg in legs if 'лихтеры' in leg['text']]
        if lighters:
            r0 = lighters[0]
            reasons.append(f"Лихтеры (осадка {m(r0['loaded_draft_m'])} м в грузу) проходят при глубине от "
                           f"{m(r0['loaded_draft_m'] + r0['under_keel_m'])} м: дороже за тонну, но успевают до льда")
        if o['priority'] == 2 and y['due_gap_t'] > EPS:
            reasons.append('Груз 2-й категории: общая мощность плеч сначала отдана грузам 1-й категории '
                           '(приоритет по 411-ФЗ заложен в цель модели первым)')
        air_b = sum(r['quantity_t'] for r in base if r['mode'] == 'air')
        air_m = sum(r['quantity_t'] for r in mine if r['mode'] == 'air')
        if air_b > EPS and air_m < air_b - EPS:
            reasons.append(f"Исходный план довозит {t(air_b)} т самолётом, корректировка — {t(air_m)} т: "
                           'груз успевает рекой, пока плечи открыты')
        cost_b = sum(r['cost_rub'] for r in base); cost_m = sum(r['cost_rub'] for r in mine)
        if cost_m < cost_b - 1e4 and y['on_time_t'] >= x['on_time_t'] - EPS:
            reasons.append(f"При том же или лучшем сроке перевозка дешевле: {mln(cost_b)} → {mln(cost_m)} млн ₽")
        if legs:
            first = min(leg['first'] for leg in legs if leg['route_id'] == path[0]) if any(leg['route_id'] == path[0] for leg in legs) else None
            shift = (day(first) - day(o['planned_departure'])).days if first else 0
            when = (f"на {abs(shift)} сут раньше плана" if shift < 0 else f"на {shift} сут позже плана" if shift > 0 else 'в плановую дату')
            tags = []
            light = sum(leg['t'] for leg in legs if 'лихтеры' in leg['text'])
            used = {leg['route_id'] for leg in legs if 'лихтеры' not in leg['text']}
            shallow = [rid for rid in o['planned_route'] if rid.endswith('_river')]
            if light > EPS:
                tags.append(f"{t(light)} т — лихтерами" if any(rid in used for rid in shallow) else 'на перекатах — лихтерами')
            if any('самолёт' in leg['text'] for leg in legs): tags.append('часть — самолётом')
            headline = f"Довезти к сроку {t(y['on_time_t'])} т: старт {when}" + (f", {', '.join(tags)}" if tags else '')
        elif o['priority'] == 2:
            headline = 'Не отправлять: до закрытия навигации мощность нужна грузам 1-й категории'
        else:
            headline = 'Не отправлять в горизонте: ни одно плечо не успевает к сроку'
        if abs(x['on_time_t'] - y['on_time_t']) > EPS or abs(air_b - air_m) > EPS:
            changed[oid] = True
        if not changed.get(oid):
            headline = 'Оставить исходный план'
        dest, cargo = o['destination'], o['cargo']
        deficit = (_deficit_start(a, dest, cargo), _deficit_start(b, dest, cargo))
        remainder = None
        if y['due_gap_t'] > EPS:
            options = {'food': 'авиация', 'medicine': 'авиация'}.get(cargo, 'зимник после открытия (в сценарии не задан)')
            remainder = f"Не успевает к сроку {t(y['due_gap_t'])} т — следующий вариант: {options}"
        cards.append(dict(
            order_id=oid, priority=o['priority'], changed=bool(changed.get(oid)), requires_approval=bool(changed.get(oid)),
            title=f"{o.get('cargo_name') or CARGO.get(cargo, cargo)} → {nodes[dest]['name']}: {t(o['quantity_t'])} т, "
                  f"{o['priority']}-я категория, срок {dm(o['due_on'])}",
            headline=headline, actions=[leg['text'] for leg in legs], reasons=reasons,
            on_time_plan_t=x['on_time_t'], on_time_m3_t=y['on_time_t'], gap_plan_t=x['due_gap_t'], gap_m3_t=y['due_gap_t'],
            air_plan_t=air_b, air_m3_t=air_m, cost_plan_rub=sum(r['cost_rub'] for r in base), cost_m3_rub=sum(r['cost_rub'] for r in mine),
            deficit_plan_from=deficit[0], deficit_m3_from=deficit[1], remainder=remainder,
            effect=f"В срок: {t(x['on_time_t'])} т по исходному плану → {t(y['on_time_t'])} т с корректировкой"
                   + (f"; самолётом {t(air_b)} → {t(air_m)} т" if air_b > EPS or air_m > EPS else '')
                   + f"; перевозка {mln(sum(r['cost_rub'] for r in base))} → {mln(sum(r['cost_rub'] for r in mine))} млн ₽"
                   + (f"; дефицит у получателя с {dm(deficit[0])} → " + (f"с {dm(deficit[1])}" if deficit[1] else 'нет')
                      if deficit[0] and deficit[0] != deficit[1] else '')))
    return sorted(cards, key=lambda c: (not c['changed'], c['priority'], -(c['gap_plan_t'] - c['gap_m3_t'])))


def markdown(cards):
    lines = []
    for c in cards:
        lines += [f"### {c['order_id']}. {c['title']}", '', f"**{c['headline']}.** {c['effect']}.", '']
        lines += [f"- Сделать: {a}" for a in c['actions']]
        lines += [f"- Почему: {r}" for r in c['reasons']]
        if c['remainder']: lines.append(f"- Остаток: {c['remainder']}")
        lines += [f"- Согласование: {'нужно' if c['requires_approval'] else 'не требуется'}", '']
    return '\n'.join(lines)
