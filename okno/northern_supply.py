"""Lena supply case: causal plan/fact, inventory risk and shared-capacity M3.

The LP uses the existing EconomicPlanner service-first primitive. Quantities are
continuous tonnes, not whole vehicles. Operational data must be supplied by an
operator; the bundled scenario is entirely synthetic. Gauge levels never become
channel depths or navigation permissions here.
"""
from collections import defaultdict
from copy import deepcopy
from datetime import date, timedelta
import hashlib
import json
import math
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.optimize import Bounds, LinearConstraint, linprog, milp
from scipy.sparse import coo_matrix

from .economic_planner import solve_service_first

ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / 'data/northern_supply/lena_demo.json'
EPS = 1e-6
MAX_HORIZON = 70  # суток; результат выдаётся и по неделям (okno/planner_weekly.py)
CALENDAR_KINDS = ('official', 'forecast', 'observed', 'synthetic')


def row_kind(r):
    """Вид строки календаря. Строки модели навигации — прогноз; без явного вида прочие — опубликованные условия."""
    if r.get('kind'):
        return r['kind']
    return 'forecast' if str(r.get('source', '')).startswith('Модель') else 'official'


def engine_fingerprint():
    paths=[Path(__file__),Path(__file__).with_name('economic_planner.py'),Path(__file__).with_name('plan_priority.py')]
    return hashlib.sha256(b''.join(path.read_bytes() for path in paths)).hexdigest()


def day(value):
    return date.fromisoformat(str(value)[:10])


def finite(value, name, *, positive=False):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f'{name}: нужно конечное число')
    if value < 0 or (positive and value <= 0):
        raise ValueError(f'{name}: значение должно быть {"положительным" if positive else "неотрицательным"}')
    return float(value)


def route_prices(route):
    """The base rate may already include handling; never charge it twice."""
    return dict(transport=route['transport_rub_t'],
                transfer=0. if route.get('handling_included', False) else route['transfer_rub_t'])


def validate(scenario):
    s = deepcopy(scenario)
    if s.get('schema_version') != 1 or not isinstance(s.get('synthetic'), bool):
        raise ValueError('Нужны schema_version=1 и явный synthetic=true/false')
    for key in ('base_date', 'as_of'):
        day(s[key])
    if day(s['as_of']) < day(s['base_date']):
        raise ValueError('Решение предшествует начальному состоянию')
    h = s['horizon_days']
    if isinstance(h, bool) or not isinstance(h, int) or not 1 <= h <= MAX_HORIZON:
        raise ValueError(f'Горизонт должен быть целым числом от 1 до {MAX_HORIZON} суток')
    if not 1 <= len(s['orders']) <= 30 or not 1 <= len(s['nodes']) <= 30 or not 1 <= len(s['routes']) <= 40:
        raise ValueError('Размер пилота: 1–30 заявок, 1–30 узлов, 1–40 связей')
    for name in ('nodes', 'routes', 'orders', 'execution'):
        values = [r['id'] for r in s.get(name, [])]
        if len(values) != len(set(values)):
            raise ValueError(f'{name}: повторные идентификаторы')
    nodes = {n['id']: n for n in s['nodes']}
    routes = {r['id']: r for r in s['routes']}
    orders = {o['id']: o for o in s['orders']}
    for n in nodes.values():
        for k in ('storage_capacity_t', 'handling_capacity_t_day', 'holding_rub_t_day', 'idle_rub_t_day'):
            finite(n[k], k)
        if not -90 <= float(n['lat']) <= 90 or not -180 <= float(n['lon']) <= 180:
            raise ValueError('Некорректные координаты узла')
    for r in routes.values():
        if r['origin'] not in nodes or r['destination'] not in nodes or r['origin'] == r['destination']:
            raise ValueError('Неизвестный или совпадающий конец связи')
        if r['mode'] not in ('river', 'road_ferry', 'road', 'air', 'rail'):
            raise ValueError('Неизвестный вид транспорта')
        if type(r['duration_days']) is not int or not 1 <= r['duration_days'] <= 14:
            raise ValueError('Длительность плеча — целое число 1–14 суток')
        for k in ('capacity_t_day', 'transport_rub_t', 'transfer_rub_t'):
            finite(r[k], k)
        if 'handling_included' in r and type(r['handling_included']) is not bool:
            raise ValueError(f"{r['id']}: «Обработка включена в тариф» — true/false")
        if ('trip_capacity_t' in r) != ('trip_fixed_rub' in r):
            raise ValueError(f"{r['id']}: для целых рейсов нужны и вместимость рейса, и фиксированная стоимость рейса")
        if 'trip_capacity_t' in r:
            finite(r['trip_capacity_t'], 'Вместимость рейса, т', positive=True)
            finite(r['trip_fixed_rub'], 'Фиксированная стоимость рейса, руб./рейс')
        if r['mode'] == 'river':
            for k in ('empty_draft_m', 'loaded_draft_m', 'under_keel_m'):
                finite(r[k], k)
            if r['loaded_draft_m'] <= r['empty_draft_m']:
                raise ValueError('Осадка в грузу должна быть больше порожней')
    for o in orders.values():
        finite(o['quantity_t'], 'Объём', positive=True)
        finite(o['change_rub_t'], 'Стоимость изменения')
        if type(o['priority']) is not int or o['priority'] not in (1, 2):
            raise ValueError('Категория приоритета — 1 или 2')
        if o['origin'] not in nodes or o['destination'] not in nodes or o['origin'] == o['destination']:
            raise ValueError('Некорректные пункты заявки')
        if day(o['release_on']) > day(o['due_on']):
            raise ValueError('Груз готов позже срока доставки')
        if day(o['planned_departure']) < day(o['release_on']):
            raise ValueError('Отправка запланирована до готовности груза')
        cursor = o['origin']
        for rid in o['planned_route']:
            if rid not in routes or routes[rid]['origin'] != cursor:
                raise ValueError('Исходный маршрут должен быть связной цепочкой')
            if o['cargo'] not in routes[rid]['allowed_cargo']:
                raise ValueError('Груз несовместим с исходным видом транспорта')
            cursor = routes[rid]['destination']
        if not o['planned_route'] or cursor != o['destination']:
            raise ValueError('Исходный маршрут не заканчивается у получателя')
        modes = o.get('allowed_modes')
        if modes and any(routes[rid]['mode'] not in modes for rid in o['planned_route']):
            raise ValueError(f"{o['id']}: исходный маршрут использует недопустимый для груза вид транспорта")
        if not set(o.get('emergency_routes', [])) <= routes.keys():
            raise ValueError('Неизвестный резервный участок')
    inv_keys = []
    for r in s['inventory']:
        if r['node'] not in nodes or type(r['priority']) is not int or r['priority'] not in (1, 2):
            raise ValueError('Некорректный получатель или приоритет запасов')
        for k in ('initial_t', 'daily_consumption_t', 'safety_stock_t'):
            finite(r[k], k)
        inv_keys.append((r['node'], r['cargo']))
    if len(inv_keys) != len(set(inv_keys)):
        raise ValueError('Повторная строка запасов получателя')
    facility_nodes={}
    for r in s['inventory']:
        fid=r.get('facility_id')
        if fid is not None and not isinstance(fid,str):
            raise ValueError('facility_id: нужна строка')
        if fid:
            if fid in facility_nodes and facility_nodes[fid]!=r['node']:
                raise ValueError('Один энергообъект не может принадлежать разным узлам')
            facility_nodes[fid]=r['node']
        if r.get('facility_kind') and r['facility_kind'] not in ('diesel_station','boiler','warehouse','other'):
            raise ValueError('Тип объекта: diesel_station, boiler, warehouse или other')
    for part in ('orders','routes','inventory'):
        for r in s[part]:
            for key in ('facility_id','facility_name','facility_kind','receiver_organization','contract_ref','contractor'):
                if key in r and not isinstance(r[key],str):
                    raise ValueError(f'{key}: нужна строка')
    if not {(o['destination'], o['cargo']) for o in orders.values()} <= set(inv_keys):
        raise ValueError('Для каждого получателя и груза нужны запасы и потребление')
    if len(s['calendar']) > 2000:
        raise ValueError('Слишком большой календарь')
    seen = set()
    for r in s['calendar']:
        if r['route_id'] not in routes or type(r['confirmed']) is not bool or type(r['closed']) is not bool:
            raise ValueError('Некорректная строка календаря')
        key = (r['route_id'], day(r['date']), day(r['published_on']))
        if key in seen:
            raise ValueError('Повторная версия календаря')
        seen.add(key)
        finite(r['capacity_t'], 'Суточная мощность')
        if r.get('depth_m') is not None:
            finite(r['depth_m'], 'Глубина')
        if r.get('kind') is not None and r['kind'] not in CALENDAR_KINDS:
            raise ValueError(f"Вид строки календаря: {', '.join(CALENDAR_KINDS)}")
        delay = r.get('delay_days', 0)
        if type(delay) is not int or not 0 <= delay <= 14:
            raise ValueError('Задержка движения — целое число 0–14 суток')
        if r['confirmed'] and not str(r['source']).strip():
            raise ValueError('Для подтверждения нужно основание')
    for r in s.get('execution', []):
        if r['order_id'] not in orders or r['route_id'] not in routes:
            raise ValueError('Неизвестная заявка или плечо в факте')
        finite(r['quantity_t'], 'Факт, т', positive=True)
        finite(r['cost_rub'], 'Затраты исполненного плеча')
        depart = day(r['departed_on'])
        if day(r['reported_on']) < depart or day(r['expected_arrival_on']) <= depart:
            raise ValueError('Некорректная хронология факта')
        if r.get('arrived_on') and not depart < day(r['arrived_on']) <= day(r['reported_on']):
            raise ValueError('Факт прибытия должен быть уже известен, а не спрогнозирован')
        if orders[r['order_id']]['cargo'] not in routes[r['route_id']]['allowed_cargo']:
            raise ValueError('Несовместимый груз в факте')
    return s


def load_scenario(path=DEMO):
    return validate(json.loads(Path(path).read_text(encoding='utf-8-sig')))


def prepare_state(s):
    as_of = day(s['as_of']); base = day(s['base_date'])
    routes = {r['id']: r for r in s['routes']}
    orders = {o['id']: o for o in s['orders']}
    state = defaultdict(float); injections = defaultdict(float)
    delivered = defaultdict(float); delivered_since_base = defaultdict(float)
    on_time_delivered = defaultdict(float)
    eligible = [r for r in s.get('execution', []) if day(r['reported_on']) <= as_of]
    timeline = []
    for o in orders.values():
        if day(o['release_on']) <= as_of:
            timeline.append((day(o['release_on']), 0, o['id'], o['origin'], o['quantity_t']))
        else:
            injections[(o['id'], o['origin'], day(o['release_on']))] += o['quantity_t']
    locked = []; sunk = 0.
    for r in eligible:
        route = routes[r['route_id']]; oid = r['order_id']; q = r['quantity_t']
        timeline.append((day(r['departed_on']), 1, oid, route['origin'], -q))
        sunk += r['cost_rub']
        if r.get('arrived_on'):
            arrive = day(r['arrived_on'])
            timeline.append((arrive, 0, oid, route['destination'], q))
            if route['destination'] == orders[oid]['destination']:
                delivered[oid] += q
                if arrive <= day(orders[oid]['due_on']):
                    on_time_delivered[oid] += q
                if arrive > base:
                    delivered_since_base[(route['destination'], orders[oid]['cargo'])] += q
        else:
            eta = day(r['expected_arrival_on'])
            if eta <= as_of:
                raise ValueError(f"{r['id']}: срок прибытия прошёл. Подтвердите прибытие или обновите ETA.")
            injections[(oid, route['destination'], eta)] += q
            locked.append({**r, 'origin': route['origin'], 'destination': route['destination'], 'locked': True})
    for when, kind, oid, node, change in sorted(timeline):
        if when > as_of:
            raise ValueError('Будущее исполнение не может быть фактом')
        state[(oid, node)] += change
        if state[(oid, node)] < -EPS:
            raise ValueError(f'{oid}: списывается груз, которого нет в пункте {node}')
    for oid, order in orders.items():
        state[(oid, order['destination'])] = 0.  # already delivered is in recipient's stock
    stocks = {}
    for r in s['inventory']:
        key = (r['node'], r['cargo'])
        stocks[key] = (r['initial_t'] + delivered_since_base[key]
                       - (as_of-base).days*r['daily_consumption_t'])
    return dict(stock=stocks, freight=state, injections=injections, delivered=delivered,
                on_time_delivered=on_time_delivered,
                locked=locked, sunk_cost_rub=sunk, execution=eligible)


def capacities(s, *, level_policy=None, weather_capacity=None):
    """Independent dated depths/permits; optional M1 is a caution policy only."""
    as_of = day(s['as_of']); dates = [as_of+timedelta(days=i+1) for i in range(s['horizon_days'])]
    rows = {}; official = {}
    for r in sorted(s['calendar'], key=lambda r: r['published_on']):
        if day(r['published_on']) <= as_of:
            key = (r['route_id'], day(r['date']))
            rows[key] = r
            if row_kind(r) != 'forecast':
                official[key] = r
    result = {}; audit = []
    for route in s['routes']:
        for d in dates:
            cap = route['capacity_t_day']; reasons = []; evidence = []; published=[]
            first = rows.get((route['id'], d))
            delay = int(first.get('delay_days', 0)) if first else 0
            hard_first = official.get((route['id'], d))
            if hard_first is not None:
                delay = max(delay, int(hard_first.get('delay_days', 0)))
            duration = route['duration_days'] + delay
            if delay:
                reasons.append(f'Движение дольше на {delay} сут: {first["source"]}')
            for offset in range(duration):
                current = d+timedelta(days=offset); r = rows.get((route['id'], current))
                hard = official.get((route['id'], current))
                if hard is not None and hard['closed']:
                    # Официальное закрытие не отменяется прогнозом улучшения, опубликованным позже.
                    cap = 0.; evidence.append(hard['source']); published.append(hard['published_on'])
                    reasons.append('Закрытие участка: официальное, прогноз его не отменяет' if row_kind(hard) == 'official' else 'Закрытие участка по условиям сценария')
                    continue
                if hard is not None:
                    evidence.append(hard['source']); published.append(hard['published_on'])
                    if not hard['confirmed']:
                        cap = 0.; reasons.append('Нет подтверждённого допуска: прогноз его не заменяет'); continue
                    cap = min(cap, hard['capacity_t'])
                    if hard['capacity_t'] < route['capacity_t_day']:
                        reasons.append('Обязательное ограничение мощности: прогноз его не увеличивает')
                if r is None or not r['confirmed']:
                    cap = 0.; reasons.append('Нет известного подтверждения на весь период плеча'); continue
                evidence.append(r['source']);published.append(r['published_on'])
                if r['closed']:
                    cap = 0.; reasons.append('Закрытие по прогнозу' if row_kind(r) == 'forecast' else 'Закрытие / ограничение участка'); continue
                cap = min(cap, r['capacity_t'])
                if route['mode'] == 'river':
                    depth = r.get('depth_m')
                    if hard is not None and hard.get('depth_m') is not None:
                        depth = min(depth, hard['depth_m']) if depth is not None else hard['depth_m']
                    if depth is None:
                        cap = 0.; reasons.append('Нет глубины лимитирующего участка'); continue
                    factor = np.clip((depth-route['under_keel_m']-route['empty_draft_m']) /
                                     (route['loaded_draft_m']-route['empty_draft_m']), 0, 1)
                    cap = min(cap, route['capacity_t_day']*float(factor))
                    if factor < 1:
                        reasons.append('Уменьшение загрузки по глубине и осадке')
                    if level_policy is not None:
                        prediction = level_policy['lower_cm'].get(current.isoformat())
                        if prediction is None or prediction <= level_policy['threshold_cm']:
                            cap = 0.; reasons.append('Политика предосторожности М1 / нет прогноза')
            arrival = d+timedelta(days=duration)
            if arrival > dates[-1]:
                cap = 0.; reasons.append('Прибытие за горизонтом')
            if weather_capacity is not None:
                load = weather_capacity.get((route['origin'], d.isoformat()))
                unload = weather_capacity.get((route['destination'], arrival.isoformat()))
                if load is None or unload is None:
                    cap = 0.; reasons.append('Нет погодного окна погрузки / разгрузки')
                else:
                    cap = min(cap, load, unload)
                    if cap < route['capacity_t_day']:
                        reasons.append('Мощность грузовых операций по погоде')
            result[(route['id'], d)] = max(0., cap)
            audit.append(dict(route_id=route['id'], date=d.isoformat(), arrival=arrival.isoformat(),
                              duration_days=duration, capacity_t=max(0., cap), full_capacity_t=route['capacity_t_day'], reason='; '.join(dict.fromkeys(reasons)) or 'Введённые условия соблюдены',
                              source='; '.join(dict.fromkeys(evidence)),known_on=max(published,default=None)))
    return result, audit


class _LP:
    def __init__(self):
        self.cost=[]; self.upper=[]; self.eq=[]; self.rhs=[]; self.ub=[]; self.limits=[]; self.integer=[]
    def var(self, cost=0., upper=np.inf, integer=False):
        i=len(self.cost); self.cost.append(cost); self.upper.append(upper); self.integer.append(integer); return i
    def equality(self, row, rhs):
        self.eq.append(row); self.rhs.append(rhs)
    def inequality(self, row, bound):
        self.ub.append(row); self.limits.append(bound)
    def matrix(self, rows):
        rr=[]; cc=[]; vv=[]
        for i,row in enumerate(rows):
            for j,value in row.items():
                if value: rr.append(i); cc.append(j); vv.append(value)
        return coo_matrix((vv,(rr,cc)),shape=(len(rows),len(self.cost))).tocsr()
    def solve(self, objective, upper):
        if any(self.integer):
            # Целые рейсы с фиксированной стоимостью: та же постановка, MILP (HiGHS).
            cons=[LinearConstraint(self.matrix(self.eq),np.array(self.rhs),np.array(self.rhs))]
            if self.ub: cons.append(LinearConstraint(self.matrix(self.ub),-np.inf,np.array(self.limits)))
            return milp(objective,constraints=cons,integrality=np.array(self.integer,dtype=int),
                        bounds=Bounds(np.zeros(len(self.cost)),np.asarray(upper,dtype=float)),
                        options=dict(time_limit=60,mip_rel_gap=1e-6))
        return linprog(objective,A_eq=self.matrix(self.eq),b_eq=np.array(self.rhs),
                       A_ub=self.matrix(self.ub) if self.ub else None,
                       b_ub=np.array(self.limits) if self.ub else None,
                       bounds=list(zip(np.zeros(len(self.cost)),upper)),method='highs-ds')


def optimize(scenario, *, baseline=False, level_policy=None, weather_capacity=None):
    s=validate(scenario); state=prepare_state(s); as_of=day(s['as_of']); h=s['horizon_days']
    dates=[as_of+timedelta(days=i+1) for i in range(h)]
    nodes={n['id']:n for n in s['nodes']}; routes={r['id']:r for r in s['routes']}
    cap,audit=capacities(s,level_policy=level_policy,weather_capacity=weather_capacity)
    dur={(a['route_id'],day(a['date'])):a['duration_days'] for a in audit}
    lp=_LP(); x={}; inv={}; back={}; gap={}; parts={}; planned={}; xdur={}; planned_window={}
    for o in s['orders']:
        depart=day(o['planned_departure'])
        window=0
        for rid in o['planned_route']:
            planned[(o['id'],rid)]=depart; depart+=timedelta(days=routes[rid]['duration_days'])
            # Окно исполнения плана по мощности: дни отправки этого плеча и всех предыдущих плюс сутки запаса.
            window+=math.ceil(o['quantity_t']/max(routes[rid]['capacity_t_day'],EPS)-EPS)+1
            planned_window[(o['id'],rid)]=window
        for nid,n in nodes.items():
            for t in range(h):
                inv[(o['id'],nid,t)]=lp.var(n['holding_rub_t_day']+n['idle_rub_t_day'])
        for rid,r in routes.items():
            if o['cargo'] not in r['allowed_cargo'] or r['origin']==o['destination'] or r['destination']==o['origin']:
                continue
            if o.get('allowed_modes') and r['mode'] not in o['allowed_modes']:
                continue
            if baseline and rid not in set(o['planned_route']+o.get('emergency_routes',[])):
                continue
            for t,d in enumerate(dates):
                if t+dur[(rid,d)]>=h or cap[(rid,d)]<=EPS:
                    continue
                if baseline and r['origin']==o['origin'] and d < day(o['planned_departure']):
                    continue
                start = planned.get((o['id'],rid))
                if start is not None and s.get('plan_split_by_capacity'):
                    # Партия идёт несколько дней подряд по суточной мощности плеча — это исполнение плана, а не его изменение.
                    changed = not (start <= d < start+timedelta(days=planned_window[(o['id'],rid)]))
                else:
                    changed = start != d
                revision = o['change_rub_t'] if changed else 0.
                components=dict(**route_prices(r),revision=revision)
                idx=lp.var(sum(components.values()),cap[(rid,d)])
                x[(o['id'],rid,t)]=idx; parts[idx]=components; xdur[idx]=dur[(rid,d)]
    groups={1:[],2:[]}; deadline_groups={1:[],2:[]}
    for entry in s['inventory']:
        n,c=entry['node'],entry['cargo']; cfg=nodes[n]
        for t in range(h):
            idx=lp.var(cfg['holding_rub_t_day']+cfg['idle_rub_t_day'])
            back[(n,c,t)]=idx; groups[entry['priority']].append(idx)
    for o in s['orders']:
        deadline=min(h-1,max(0,(day(o['due_on'])-dates[0]).days))
        if day(o['due_on'])<=dates[-1]:
            idx=lp.var(); gap[o['id']]=idx; deadline_groups[o['priority']].append(idx)
            if day(o['due_on']) < dates[0]:
                lp.inequality({idx:-1},-(o['quantity_t']-state['on_time_delivered'][o['id']]))
            else:
                lp.inequality({inv[(o['id'],o['destination'],deadline)]:-1,idx:-1},
                              -(o['quantity_t']-state['delivered'][o['id']]))
    for o in s['orders']:
        oid=o['id']
        for nid in nodes:
            for t,d in enumerate(dates):
                row={inv[(oid,nid,t)]:1}
                if t: row[inv[(oid,nid,t-1)]]=-1
                for (other,rid,k),idx in x.items():
                    if other!=oid: continue
                    r=routes[rid]
                    if r['origin']==nid and k==t: row[idx]=row.get(idx,0)+1
                    if r['destination']==nid and k+xdur[idx]==t: row[idx]=row.get(idx,0)-1
                rhs=state['injections'][(oid,nid,d)]+(state['freight'][(oid,nid)] if t==0 else 0)
                lp.equality(row,rhs)
    trips={}
    for rid in routes:
        for t,d in enumerate(dates):
            row={idx:1 for (oid,r,k),idx in x.items() if r==rid and k==t}
            if row: lp.inequality(row,cap[(rid,d)])
            if row and 'trip_capacity_t' in routes[rid]:
                size=routes[rid]['trip_capacity_t']
                n=lp.var(routes[rid]['trip_fixed_rub'],math.ceil(cap[(rid,d)]/size-EPS),integer=True)
                trips[(rid,t)]=n
                lp.inequality({**row,n:-size},0)
    for nid,n in nodes.items():
        for t,d in enumerate(dates):
            storage={inv[(o['id'],nid,t)]:1 for o in s['orders']}; constant=0.
            for entry in s['inventory']:
                if entry['node']!=nid: continue
                c=entry['cargo']; starting=state['stock'][(nid,c)]
                required=entry['daily_consumption_t']*(t+1)
                own={inv[(o['id'],nid,t)]:-1 for o in s['orders'] if o['destination']==nid and o['cargo']==c}
                own[back[(nid,c,t)]]=-1
                lp.inequality(own,starting-required)
                storage[back[(nid,c,t)]]=1
                constant+=starting-required
            lp.inequality(storage,n['storage_capacity_t']-constant)
            handling=defaultdict(float)
            for (oid,rid,k),idx in x.items():
                r=routes[rid]
                if r['origin']==nid and k==t: handling[idx]+=1
                if r['destination']==nid and k+xdur[idx]==t: handling[idx]+=1
            fixed=sum(q for (oid,node,when),q in state['injections'].items() if node==nid and when==d)
            if handling or fixed:
                if fixed>n['handling_capacity_t_day']+EPS:
                    raise ValueError(f'{nid}: уже отправленный груз превышает введённую обработку')
                lp.inequality(dict(handling),n['handling_capacity_t_day']-fixed)
    # Strict priorities, applied one after another (see okno/plan_priority.py):
    # all of category 1 first, then category 2, money last. Within a category:
    #   1) uncovered tonnes — not delivered by the deadline; for a deadline after the
    #      horizon, not delivered within the horizon (the same metric the UI shows);
    #   2) consumer shortage, t*days;
    #   3) late delivery of what missed its deadline (still better than never).
    # Without step 1 for far deadlines, "ship nothing" was the cheapest plan.
    for o in s['orders']:
        if day(o['due_on'])>dates[-1]:
            idx=lp.var(); deadline_groups[o['priority']].append(idx)
            lp.inequality({inv[(o['id'],o['destination'],h-1)]:-1,idx:-1},
                          -(o['quantity_t']-state['delivered'][o['id']]))
    stages=[]
    for priority,prefix in ((1,'critical'),(2,'other')):
        late=[o for o in s['orders'] if o['priority']==priority and day(o['due_on'])<=dates[-1]]
        plan=[(f'{prefix}_due_gap_t',{i:-1 for i in deadline_groups[priority]},0.),
              (f'{prefix}_shortage_ton_days',{i:-1 for i in groups[priority]},0.)]
        if late:
            plan.append((f'remaining_due_priority_{priority}_t',{inv[(o['id'],o['destination'],h-1)]:1 for o in late},
                         sum(o['quantity_t']-state['delivered'][o['id']] for o in late)))
        for name,row,rhs in plan:
            aggregate=lp.var()
            lp.equality({aggregate:1,**row},rhs)
            stages.append((name,aggregate))
    upper=np.array(lp.upper,dtype=float); objective=np.array(lp.cost,dtype=float)
    service={}
    for name,idx in stages:
        result,shortfall=solve_service_first(lp.solve,objective,upper,idx)
        # A large unavoidable gap in one order must not let cost optimisation
        # leave small deliverable lots behind in another. Tonnes use an absolute
        # tolerance; cumulative t*days retain their relative scaling.
        tolerance=EPS/2 if name.endswith('_t') else 1e-7*max(1.,shortfall)
        upper[idx]=shortfall+tolerance
        service[name]=shortfall
    result=lp.solve(objective,upper)
    if not result.success: raise RuntimeError(f'М3: {result.message}')
    values=np.maximum(result.x,0); movements=[]; costs=dict(transport=0.,transfer=0.,storage=0.,idle=0.,revision=0.,trip_fixed=0.)
    trip_rows=[]
    for (rid,t),n in trips.items():
        count=int(round(values[n]))
        if count:
            costs['trip_fixed']+=count*routes[rid]['trip_fixed_rub']
            trip_rows.append(dict(route_id=rid,departure=dates[t].isoformat(),trips=count,
                                  fixed_rub=count*routes[rid]['trip_fixed_rub'],trip_capacity_t=routes[rid]['trip_capacity_t']))
    for (oid,rid,t),idx in x.items():
        q=float(values[idx])
        if q<=EPS: continue
        r=routes[rid]
        for name,price in parts[idx].items(): costs[name]+=q*price
        movements.append(dict(order_id=oid,route_id=rid,origin=r['origin'],destination=r['destination'],mode=r['mode'],
                              departure=dates[t].isoformat(),arrival=(dates[t]+timedelta(days=xdur[idx])).isoformat(),
                              quantity_t=q,cost_rub=q*sum(parts[idx].values()),locked=False,
                              changed=parts[idx]['revision']>0 or (oid,rid) not in planned))
    inventory=[]
    for nid,n in nodes.items():
        for t,d in enumerate(dates):
            gross=sum(values[inv[(o['id'],nid,t)]] for o in s['orders'])
            correction=0.
            for entry in s['inventory']:
                if entry['node']!=nid: continue
                c=entry['cargo']; b=float(values[back[(nid,c,t)]])
                delivered=sum(values[inv[(o['id'],nid,t)]] for o in s['orders'] if o['destination']==nid and o['cargo']==c)
                physical=max(0.,state['stock'][(nid,c)]+delivered-entry['daily_consumption_t']*(t+1)+b)
                correction+=state['stock'][(nid,c)]-entry['daily_consumption_t']*(t+1)+b
                inventory.append(dict(node=nid,cargo=c,date=d.isoformat(),stock_t=float(physical),backlog_t=b,
                                      safety_stock_t=entry['safety_stock_t'],below_reserve=bool(physical+EPS<entry['safety_stock_t'])))
            physical=max(0.,gross+correction)
            costs['storage']+=physical*n['holding_rub_t_day']; costs['idle']+=physical*n['idle_rub_t_day']
    summaries=[]; balance_errors=[]
    for o in s['orders']:
        oid=o['id']; dest=o['destination']
        arrival_by_day=[float(values[inv[(oid,dest,t)]])+state['delivered'][oid] for t in range(h)]
        delivered=arrival_by_day[-1]; due_idx=(day(o['due_on'])-dates[0]).days
        ontime=arrival_by_day[min(h-1,max(0,due_idx))] if due_idx>=0 else state['on_time_delivered'][oid]
        assessed=day(o['due_on'])<=dates[-1]
        first=next((dates[t].isoformat() for t in range(h) if arrival_by_day[t]>state['delivered'][oid]+EPS),None)
        complete=next((dates[t].isoformat() for t in range(h) if arrival_by_day[t]+EPS>=o['quantity_t']),None)
        summaries.append(dict(order_id=oid,cargo=o['cargo'],origin=o['origin'],destination=dest,quantity_t=o['quantity_t'],
                              already_delivered_t=state['delivered'][oid],delivered_t=delivered,on_time_t=ontime,
                              due_gap_t=max(0.,o['quantity_t']-ontime) if assessed else 0.,
                              deadline_assessed=assessed,remaining_t=max(0.,o['quantity_t']-delivered),
                              first_arrival=first,complete_on=complete,due_on=o['due_on'],priority=o['priority']))
        retained=sum(float(values[inv[(oid,n,h-1)]]) for n in nodes)
        outside=sum(q for (order,n,when),q in state['injections'].items() if order==oid and when>dates[-1])
        balance_errors.append(o['quantity_t']-state['delivered'][oid]-retained-outside)
    total=float(sum(costs.values())); deferred=sum(r['remaining_t'] for r in summaries)
    return dict(policy='baseline_reactive' if baseline else 'optimized',synthetic=s['synthetic'],as_of=s['as_of'],
                horizon_days=h,costs=costs,remaining_cost_rub=total,sunk_cost_rub=state['sunk_cost_rub'],
                total_cost_rub=total+state['sunk_cost_rub'],service=service,
                status=('optimal_with_unavoidable_shortfall' if sum(v for k,v in service.items() if not k.endswith('_due_gap_t'))
                        +sum(r['due_gap_t'] for r in summaries)>=EPS else
                        'partial_horizon' if deferred>=max(1e-5,sum(o['quantity_t'] for o in s['orders'])*1e-8) else 'optimal'),
                horizon_end=dates[-1].isoformat(),
                orders_outside_horizon=[o['id'] for o in s['orders'] if day(o['due_on'])>dates[-1]],
                movements=sorted(movements,key=lambda r:(r['departure'],r['order_id'],r['route_id'])),
                locked_movements=state['locked'],orders=summaries,trips=trip_rows,
                formulation='MILP: целые рейсы с фиксированной стоимостью' if trips else 'LP: делимые тонны, без фиксированной стоимости рейса',inventory=inventory,capacity=audit,
                delivered_t=sum(r['delivered_t'] for r in summaries),due_gap_t=sum(r['due_gap_t'] for r in summaries),
                shortage_ton_days=sum(r['backlog_t'] for r in inventory),
                air_t=sum(r['quantity_t'] for r in movements if r['mode']=='air'),
                remaining_t=deferred,mass_balance_error_t=max(map(abs,balance_errors),default=0.),
                input_hash=hashlib.sha256(json.dumps(s,sort_keys=True,ensure_ascii=False).encode()).hexdigest())


def compare(scenario, *, condition_provenance=None, **kwargs):
    baseline=optimize(scenario,baseline=True,**kwargs); proposal=optimize(scenario,**kwargs)
    same_service=all(abs(baseline['service'][key]-proposal['service'][key])<1e-5 for key in proposal['service'])
    same_service &= abs(baseline['delivered_t']-proposal['delivered_t'])<1e-5
    cost_tolerance=max(1.,1e-6*max(baseline['remaining_cost_rub'],proposal['remaining_cost_rub']))
    unchanged=bool(same_service and all(abs(a['delivered_t']-b['delivered_t'])<1e-5
                     and abs(a['on_time_t']-b['on_time_t'])<1e-5
                     for a,b in zip(baseline['orders'],proposal['orders']))
                   and abs(baseline['remaining_cost_rub']-proposal['remaining_cost_rub'])<=cost_tolerance)
    if unchanged:
        # Equally effective solutions with immaterial money differences are not
        # recommendations to reshuffle an agreed loading schedule.
        proposal=deepcopy(baseline)
        proposal['policy']='optimized'
    # Both variants pass the shared plan check (okno/plan_priority.py): coverage is
    # recounted from the planned trips, cost from route tariffs. The proposal is shown
    # only if it is not worse by the priorities 1st category → 2nd category → cost.
    from . import plan_priority as PP
    conditions_only={k:v for k,v in kwargs.items() if k in ('level_policy','weather_capacity')}
    ev_base=PP.evaluate(scenario,baseline,'Исходный план',**conditions_only)
    ev_prop=PP.evaluate(scenario,proposal,'Корректировка',**conditions_only)
    chosen,why=PP.select([ev_base,ev_prop])
    if chosen is ev_base and not unchanged:
        proposal=deepcopy(baseline); proposal['policy']='optimized'; unchanged=True
        ev_prop=dict(ev_base,name='Корректировка')
    saving,saving_note=PP.comparable_savings(ev_base,ev_prop)
    service_complete=(all(v<EPS for v in baseline['service'].values())
                      and all(v<EPS for v in proposal['service'].values())
                      and baseline['remaining_t']<EPS and proposal['remaining_t']<EPS)
    savings_eligible=saving is not None
    difference=baseline['remaining_cost_rub']-proposal['remaining_cost_rub']
    evaluation=dict(baseline=ev_base,proposal=ev_prop,chosen=chosen['name'],reason=why,saving_note=saving_note,
                    service_complete=service_complete,
                    shortfalls=PP.shortfalls(scenario,ev_prop,capacity_audit=proposal['capacity']))
    changes=[]
    caps={(r['route_id'],r['date']):r for r in proposal['capacity']}
    routes={r['id']:r for r in scenario['routes']}
    for o in scenario['orders']:
        schedule=day(o['planned_departure']); reasons=[]
        for rid in o['planned_route']:
            cap=caps.get((rid,schedule.isoformat()))
            if cap and cap['capacity_t']<o['quantity_t']-EPS:
                detail=cap['reason'] if cap['capacity_t']<=EPS else 'Нужна разбивка партии по суточной мощности; '+cap['reason']
                reasons.append(f"{routes[rid]['name']}: {detail}; мощность {cap['capacity_t']:g} т")
            schedule+=timedelta(days=routes[rid]['duration_days'])
        new=[r for r in proposal['movements'] if r['order_id']==o['id']]
        changed=any(r['changed'] for r in new)
        changes.append(dict(order_id=o['id'],changed=changed,reason='; '.join(reasons) or
                            ('Перенос для снижения полных расходов при сохранении сервиса' if changed else 'План допустим'),
                            requires_approval=changed))
    conditions=dict(engine_sha256=engine_fingerprint(),level_policy=kwargs.get('level_policy'),weather_enabled=kwargs.get('weather_capacity') is not None,
                    weather_capacity=[dict(node=n,date=d,capacity_t=v) for (n,d),v in sorted((kwargs.get('weather_capacity') or {}).items())],
                    provenance=condition_provenance or {})
    calculation_hash=hashlib.sha256(json.dumps(dict(scenario=scenario,conditions=conditions),sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    return dict(baseline=baseline,proposal=proposal,same_service=bool(same_service),
                kept_original_plan=unchanged,cost_tolerance_rub=cost_tolerance,evaluation=evaluation,
                savings_eligible=savings_eligible,
                conditions=conditions,calculation_hash=calculation_hash,
                cost_difference_rub=difference,savings_rub=saving,
                savings_percent=100*saving/baseline['remaining_cost_rub'] if savings_eligible and baseline['remaining_cost_rub'] else None,
                changes=changes,notice='Синтетический сценарий, не фактическая экономия' if scenario['synthetic'] else
                'Расчёт по данным оператора, не подтверждение фактического эффекта')
