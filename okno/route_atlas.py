"""Reference delivery chains and offline river geography; no operational routing."""
from collections import defaultdict
from copy import deepcopy
from datetime import date
from functools import lru_cache
import heapq
import json
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CATALOGUE = ROOT / 'data/routes/atlas.json'
RIVERS = ROOT / 'web/assets/yakutia-rivers.geojson'
MODES = {'road', 'winter', 'road_ferry', 'rail', 'river', 'sea', 'river_sea', 'air'}
GEOMETRIES = {'river', 'river_pair', 'waypoints', 'sea', 'air'}


def distance(a, b):
    lon1, lat1, lon2, lat2 = map(math.radians, (*a, *b))
    x = math.sin((lat2-lat1)/2)**2 + math.cos(lat1)*math.cos(lat2)*math.sin((lon2-lon1)/2)**2
    return 6371 * 2 * math.asin(min(1, math.sqrt(x)))


@lru_cache(maxsize=12)
def river_graph(river_id):
    geography = json.loads(RIVERS.read_text(encoding='utf-8'))
    graph = defaultdict(dict)
    for f in geography['features']:
        if f['properties']['id'] != river_id:
            continue
        g = f['geometry']
        lines = g['coordinates'] if g['type'] == 'MultiLineString' else [g['coordinates']]
        for line in lines:
            for a, b in zip(line, line[1:]):
                a, b = tuple(a), tuple(b)
                if a != b:
                    graph[a][b] = graph[b][a] = distance(a, b)
    if not graph:
        raise ValueError('Не найдена география реки: ' + river_id)
    # Natural Earth splits rivers at lakes and tile seams. Join only short gaps
    # between disconnected parts; this remains cartography, not a fairway.
    while True:
        unseen = set(graph); parts = []
        while unseen:
            seen = set(); todo = [next(iter(unseen))]
            while todo:
                p = todo.pop()
                if p in seen:
                    continue
                seen.add(p); todo.extend(n for n in graph[p] if n not in seen)
            unseen -= seen; parts.append(seen)
        if len(parts) == 1:
            break
        pairs = ((distance(a,b),a,b) for i,part in enumerate(parts)
                 for other in parts[i+1:] for a in part for b in other)
        length, a, b = min(pairs)
        if length > 15:
            raise ValueError('Слишком большой разрыв картографической реки: ' + river_id)
        graph[a][b] = graph[b][a] = length
    return graph


def river_path(river_id, start, end):
    graph = river_graph(river_id)
    a = min(graph, key=lambda p:distance(p,start)); b = min(graph, key=lambda p:distance(p,end))
    queue = [(0., a)]; costs = {a:0.}; previous = {}
    while queue:
        cost, here = heapq.heappop(queue)
        if cost > costs[here]:
            continue
        if here == b:
            break
        for there, length in graph[here].items():
            new = cost + length
            if new < costs.get(there, math.inf):
                costs[there] = new; previous[there] = here
                heapq.heappush(queue, (new, there))
    if b not in costs:
        raise ValueError('Нет связной картографической линии реки')
    path = [b]
    while path[-1] != a:
        path.append(previous[path[-1]])
    return [list(start)] + [list(p) for p in reversed(path)] + [list(end)]


def coordinates(value):
    return [value['lon'], value['lat']]


def leg_geometry(leg, points):
    start = coordinates(points[leg['origin']]); end = coordinates(points[leg['destination']])
    spec = leg['geometry_spec']; kind = spec['kind']
    if kind == 'river':
        result = river_path(spec['river_id'], start, end)
        notice = 'Примерный ход вдоль картографической линии реки Natural Earth. Это не фарватер.'
    elif kind == 'river_pair':
        junction = spec['junction']
        result = river_path(spec['river_ids'][0],start,junction) + river_path(spec['river_ids'][1],junction,end)[1:]
        notice = 'Примерная цепочка двух рек по Natural Earth. Соединения у узлов схематичны.'
    else:
        via = [coordinates(points[p]) for p in leg.get('via', [])]
        result = [start] + spec.get('via_coordinates',via) + [end]
        notice = {'air':'Направление авиадоставки; линия не является полётным маршрутом.',
                  'sea':'Схема морского участка; не навигационная трасса.',
                  'waypoints':'Схема по указанным пунктам; точный трек дороги или железной дороги не загружен.'}[kind]
    return dict(type='LineString',coordinates=result), notice


def validate(value):
    data = deepcopy(value)
    if data.get('schema_version') != 1:
        raise ValueError('Неизвестная версия атласа')
    for name in ('points','sources','journeys','gauges','basins'):
        ids = [r['id'] for r in data[name]]
        if len(ids) != len(set(ids)):
            raise ValueError('Повторные идентификаторы: ' + name)
    points = {p['id']:p for p in data['points']}; sources = {s['id'] for s in data['sources']}
    basins = {b['id'] for b in data['basins']}
    river_ids = {r for b in data['basins'] for r in b['river_ids']}
    for source in data['sources']:
        if not source['url'].startswith(('https://', 'http://')):
            raise ValueError('Некорректная ссылка на источник')
    for p in data['points'] + data['gauges']:
        if not (-90 <= p['lat'] <= 90 and -180 <= p['lon'] <= 180):
            raise ValueError('Некорректные координаты')
        if not p.get('coordinate_source'):
            raise ValueError('Нет источника координат')
    for gauge in data['gauges']:
        if gauge['basin_id'] not in basins or gauge['variable'] not in {'discharge_m3s', 'ice_cm', 'water_level_cm'}:
            raise ValueError('Гидропост: неверный бассейн или показатель')
        if not (date.fromisoformat(gauge['first_date']) <= date.fromisoformat(gauge['last_date'])
                <= date.fromisoformat(gauge['checked_at'])):
            raise ValueError('Гидропост: неверный диапазон')
        if not gauge['source_ids'] or not set(gauge['source_ids']) <= sources:
            raise ValueError('Гидропост без источника')
        if gauge['last_flag'] not in {'P', 'A', 'archive', 'measured'} or not math.isfinite(gauge['last_value']):
            raise ValueError('Гидропост: неверное значение или флаг')
        if gauge['variable'] != 'water_level_cm' and gauge['last_value'] < 0:
            raise ValueError('Гидропост: отрицательная толщина или расход')
    for route in data['journeys']:
        if not route['legs'] or route['origin'] not in points or route['destination'] not in points:
            raise ValueError('Неизвестный конец маршрута')
        if not route['basin_ids'] or not set(route['basin_ids']) <= basins or not route['source_ids'] or not set(route['source_ids']) <= sources:
            raise ValueError('Нет бассейна или источника маршрута')
        if route['evidence'] not in {'documented', 'service', 'assembled'}:
            raise ValueError('Неизвестное основание цепочки')
        if route['ready_for_optimization'] or route['operational_status'] != 'reference_only':
            raise ValueError('Справочная цепочка не является оперативным планом')
        cursor = route['origin']
        for leg in route['legs']:
            if leg['origin'] != cursor or leg['destination'] not in points or leg['origin'] == leg['destination']:
                raise ValueError('Разрыв цепочки маршрута')
            if leg['mode'] not in MODES or not set(leg.get('via',[])) <= points.keys():
                raise ValueError('Неизвестный транспорт или промежуточный пункт')
            if not leg['source_ids'] or not set(leg['source_ids']) <= sources:
                raise ValueError('Участок без источника')
            if leg.get('duration_hours') is not None or leg.get('cost_rub') is not None:
                raise ValueError('В этой версии нет проверенных сроков и цен')
            spec = leg['geometry_spec']
            if spec['kind'] not in GEOMETRIES:
                raise ValueError('Неизвестная схема геометрии')
            ids = [spec['river_id']] if spec['kind'] == 'river' else spec.get('river_ids', [])
            if not set(ids) <= river_ids or (spec['kind'] == 'river_pair' and len(ids) != 2):
                raise ValueError('Неизвестная река геометрии')
            cursor = leg['destination']
        if cursor != route['destination']:
            raise ValueError('Маршрут не доходит до получателя')
        for t in route['transitions']:
            i = t['after_leg']
            if type(i) is not int or not 0 <= i < len(route['legs'])-1:
                raise ValueError('Неверное место перехода')
            if t['at'] != route['legs'][i]['destination'] or t['at'] != route['legs'][i+1]['origin']:
                raise ValueError('Переход не находится между участками')
            if type(t['cargo_transshipment']) is not bool or type(t['confirmed']) is not bool or not t['source_ids'] or not set(t['source_ids']) <= sources:
                raise ValueError('Неизвестное основание перегрузки')
    return data


def load_atlas(path=CATALOGUE):
    data = validate(json.loads(Path(path).read_text(encoding='utf-8')))
    points = {p['id']:p for p in data['points']}
    for journey in data['journeys']:
        for i, leg in enumerate(journey['legs']):
            leg['id'] = journey['id'] + '-' + str(i+1)
            leg['geometry'], leg['geometry_notice'] = leg_geometry(leg, points)
    return data


def journey_geojson(data, journey_id):
    route = next((r for r in data['journeys'] if r['id']==journey_id),None)
    if route is None:
        raise ValueError('Маршрут не найден')
    features = []
    for i, leg in enumerate(route['legs']):
        features.append(dict(type='Feature', geometry=leg['geometry'], properties={
            **{k:v for k,v in leg.items() if k not in ('geometry','geometry_spec')},
            'journey_id':journey_id,'step':i+1,'ready_for_optimization':False}))
    used = {route['origin'],route['destination']} | {p for leg in route['legs'] for p in (leg['origin'],leg['destination'],*leg.get('via',[]))}
    for p in data['points']:
        if p['id'] in used:
            features.append(dict(type='Feature',geometry=dict(type='Point',coordinates=coordinates(p)),
                properties={**p,'transitions':[t for t in route['transitions'] if t['at']==p['id']]}))
    source_ids = set(route['source_ids']) | {s for leg in route['legs'] for s in leg['source_ids']}
    source_ids |= {s for t in route['transitions'] for s in t['source_ids']}
    return dict(type='FeatureCollection',name=route['name'],features=features,
                properties=dict(source_ids=sorted(source_ids),
                    sources=[s for s in data['sources'] if s['id'] in source_ids],
                    checked_at=route['checked_at'], evidence=route['evidence'],
                    ready_for_optimization=False, operational_status='reference_only',
                    geometry_notice=data['geometry_notice']))
