"""Delivery chains remain sourced reference geography, never operational input."""
from copy import deepcopy
import json

from fastapi.testclient import TestClient
import pytest

from map_server import create_app, load_network
from okno.route_atlas import CATALOGUE, RIVERS, load_atlas, validate, journey_geojson


@pytest.fixture(scope='module')
def atlas():
    return load_atlas()


def test_every_chain_has_continuous_lon_lat_geometry_and_sourced_legs(atlas):
    points = {p['id']: p for p in atlas['points']}
    for route in atlas['journeys']:
        cursor = route['origin']
        for leg in route['legs']:
            assert leg['origin'] == cursor
            coords = leg['geometry']['coordinates']
            for name, actual in [(leg['origin'], coords[0]), (leg['destination'], coords[-1])]:
                assert actual == [points[name]['lon'], points[name]['lat']]
            assert len(coords) >= 2
            assert leg['geometry_notice'] and leg['source_ids']
            assert leg['cost_rub'] is None and leg['duration_hours'] is None
            cursor = leg['destination']
        assert cursor == route['destination']
        assert route['ready_for_optimization'] is False


def test_river_paths_follow_offline_rivers_instead_of_one_straight_segment(atlas):
    geography = json.loads(RIVERS.read_text())
    assert {f['properties']['id'] for f in geography['features']} == {
        'lena', 'aldan', 'vilyuy', 'yana', 'indigirka', 'kolyma', 'olenek'}
    for route in atlas['journeys']:
        for leg in route['legs']:
            if leg['geometry_spec']['kind'] in {'river', 'river_pair'}:
                assert len(leg['geometry']['coordinates']) > 10


def test_transfer_is_not_inferred_from_geographical_waterway_change(atlas):
    coal = next(r for r in atlas['journeys'] if r['id'] == 'yana-water-winter')
    assert [l['mode'] for l in coal['legs']] == ['river', 'sea', 'river', 'winter']
    assert [(t['at'], t['cargo_transshipment'], t['confirmed']) for t in coal['transitions']] == [
        ('lena_mouth', False, True), ('nizhneyansk', True, True), ('ust_kuyga', True, True)]
    rail = next(r for r in atlas['journeys'] if r['id'] == 'rail-yakutsk')
    assert rail['transitions'][0]['cargo_transshipment'] is True
    assert rail['legs'][-1]['mode'] == 'road_ferry'
    assembled = next(r for r in atlas['journeys'] if r['id'] == 'rail-tiksi')
    assert assembled['evidence'] == 'assembled'
    assert assembled['transitions'][0]['confirmed'] is False


def test_gauge_locations_and_archive_age_are_not_confused_with_depth(atlas):
    gauges = {g['station_code']: g for g in atlas['gauges']}
    original = {'3821', '3861', '3489', '3811', '1801', '1802'}
    assert original <= gauges.keys()
    assert (gauges['3489']['lat'], gauges['3489']['lon']) == (64.53, 143.12)
    assert gauges['3489']['name'] == 'Индигирский'  # not the downstream Vorontsovo post
    assert gauges['1801']['last_date'] == '2021-12-31'
    for code, g in gauges.items():
        if code in original:
            assert g['variable'] == 'discharge_m3s' and g['units'] == 'м³/с'
        assert g['last_date'] < g['checked_at']
        assert g['coordinate_source'] and g['source_ids']


@pytest.mark.parametrize('mutate', [
    lambda d: d['journeys'][0]['legs'][1].update(origin='berkakit'),
    lambda d: d['journeys'][0]['legs'][0].update(source_ids=[]),
    lambda d: d['journeys'][0]['legs'][0].update(cost_rub=0),
    lambda d: d['journeys'][0]['legs'][0].update(duration_hours=1),
    lambda d: d['journeys'][0].update(ready_for_optimization=True),
    lambda d: d['journeys'][0].update(operational_status='open'),
    lambda d: d['journeys'][0]['transitions'][0].update(at='yakutsk'),
    lambda d: d['journeys'][0]['transitions'][0].update(confirmed='yes'),
    lambda d: d['gauges'][0].update(variable='depth_m'),
    lambda d: d['gauges'][0].update(last_date='2027-01-01'),
    lambda d: d['gauges'][0].update(source_ids=['unknown']),
    lambda d: d['points'][0].update(lat=float('nan')),
])
def test_invalid_or_invented_operational_data_is_rejected(mutate):
    data = json.loads(CATALOGUE.read_text())
    mutate(data)
    with pytest.raises(ValueError):
        validate(data)


def test_export_preserves_uncertainty_transitions_and_resolvable_sources(atlas):
    result = journey_geojson(atlas, 'yana-water-winter')
    assert result['type'] == 'FeatureCollection'
    legs = [f for f in result['features'] if f['geometry']['type'] == 'LineString']
    assert len(legs) == 4
    assert all(f['properties']['ready_for_optimization'] is False for f in legs)
    assert result['properties']['operational_status'] == 'reference_only'
    refs = {s['id'] for s in result['properties']['sources']}
    assert all(set(f['properties']['source_ids']) <= refs for f in legs)
    transfer = next(f for f in result['features'] if f['properties'].get('id') == 'ust_kuyga')
    assert transfer['properties']['transitions'][0]['cargo_transshipment'] is True
    with pytest.raises(ValueError, match='не найден'):
        journey_geojson(atlas, 'unknown')


def test_atlas_api_and_legacy_map_remain_available(monkeypatch, atlas):
    monkeypatch.setenv('OKNO_MAP_WEATHER_AUTO_REFRESH', '0')
    monkeypatch.setenv('OKNO_NAV_AUTO_REFRESH', '0')
    original = deepcopy(load_network())
    with TestClient(create_app()) as client:
        response = client.get('/api/atlas')
        assert response.status_code == 200 and response.headers['cache-control'] == 'no-store'
        assert len(response.json()['journeys']) == len(atlas['journeys'])
        export = client.get('/api/atlas/journeys/rail-yakutsk.geojson')
        assert export.status_code == 200
        assert export.headers['content-type'].startswith('application/geo+json')
        assert 'attachment' in export.headers['content-disposition']
        assert client.get('/api/atlas/journeys/unknown.geojson').status_code == 404
        assert client.get('/api/network').json() == original
        for url in ('/', '/route-map.js', '/route-map.css', '/assets/yakutia-rivers.geojson',
                    '/conditions.html', '/app.js', '/weather.js', '/navigation.js'):
            assert client.get(url).status_code == 200
        atlas_html = client.get('/').text
        assert '/route-map.js' in atlas_html and 'id="layer-boundary"' in atlas_html
        boundary = client.get('/assets/yakutia-boundary.geojson')
        assert boundary.status_code == 200
        region = boundary.json()
        assert region['properties']['shapeISO'] == 'RU-SA'
        assert region['geometry']['type'] == 'MultiPolygon'
        polygons = region['geometry']['coordinates']
        assert len(polygons) > 1
        assert all(ring[0] == ring[-1] for polygon in polygons for ring in polygon)
        assert '/navigation.js' in client.get('/conditions.html').text


def test_path_search_reuses_known_chains_and_marks_assembled_links(atlas):
    from okno.route_atlas import find_paths
    known = find_paths(atlas, 'berkakit', 'yakutsk')
    assert [p['known_journey_id'] for p in known['paths']] == ['rail-yakutsk', 'rail-yakutsk-ice']
    found = find_paths(atlas, 'berkakit', 'olenek')
    assert found['total'] == len(found['paths']) > 0
    for path in found['paths']:
        assert path['evidence'] == 'assembled' and path['known_journey_id'] is None
        assert path['origin'] == path['legs'][0]['origin'] and path['destination'] == path['legs'][-1]['destination']
        for a, b in zip(path['legs'], path['legs'][1:]):
            assert a['destination'] == b['origin'] and len(a['geometry']['coordinates']) >= 2
        stops = [path['origin'], *[l['destination'] for l in path['legs']]]
        assert len(stops) == len(set(stops))
        # Rail → car transfer at Nizhny Bestyakh is published; the link at Yakutsk is assembled, not confirmed.
        at = {t['at']: t for t in path['transitions']}
        assert at['nizhny_bestyakh']['confirmed'] and not at['yakutsk']['confirmed']
        assert all(l['cost_rub'] is None and l['duration_hours'] is None for l in path['legs'])
    lengths = [len(p['legs']) for p in found['paths']]
    assert lengths == sorted(lengths)


def test_path_search_respects_transport_and_direction(atlas):
    from okno.route_atlas import find_paths
    no_air = find_paths(atlas, 'berkakit', 'olenek', ['rail', 'road'])
    assert no_air['paths'] and all(l['mode'] != 'air' for p in no_air['paths'] for l in p['legs'])
    assert find_paths(atlas, 'berkakit', 'olenek', ['road', 'air'])['paths'] == []
    assert find_paths(atlas, 'yakutsk', 'berkakit')['paths'] == []   # legs keep the published direction
    assert find_paths(atlas, 'yakutsk', 'yakutsk')['paths'] == []
    with pytest.raises(ValueError):
        find_paths(atlas, 'nowhere', 'yakutsk')
    with pytest.raises(ValueError):
        find_paths(atlas, 'berkakit', 'yakutsk', ['teleport'])


def test_path_search_api(monkeypatch):
    monkeypatch.setenv('OKNO_MAP_WEATHER_AUTO_REFRESH', '0')
    monkeypatch.setenv('OKNO_NAV_AUTO_REFRESH', '0')
    with TestClient(create_app()) as client:
        r = client.get('/api/atlas/paths', params=[('origin', 'berkakit'), ('destination', 'olenek'),
                                                   ('mode', 'rail'), ('mode', 'road')])
        assert r.status_code == 200 and r.headers['cache-control'] == 'no-store'
        assert r.json()['groups'] == ['rail', 'road'] and r.json()['paths']
        assert client.get('/api/atlas/paths', params={'origin': 'x', 'destination': 'olenek'}).status_code == 400
        assert client.get('/api/atlas/paths', params={'origin': 'berkakit'}).status_code == 422


def test_path_search_only_between_settlements_on_the_map(atlas):
    from okno.route_atlas import find_paths, search_points
    ids = {p['id'] for p in search_points(atlas)}
    assert 'lena_mouth' not in ids and {'berkakit', 'olenek', 'batagay', 'yakutsk'} <= ids
    assert all(p['coordinate_kind'] == 'settlement_center' for p in search_points(atlas))
    with pytest.raises(ValueError):
        find_paths(atlas, 'dzhebariki_khaya', 'lena_mouth')
    # The delta stays a waypoint of the published sea chain but is never a transfer point.
    coal = find_paths(atlas, 'dzhebariki_khaya', 'batagay')
    assert [p['known_journey_id'] for p in coal['paths']] == ['winter-yana-coal', 'yana-water-winter']
    for o in ids:
        for d in ids - {o}:
            for p in find_paths(atlas, o, d)['paths']:
                assert all(t['confirmed'] for t in p['transitions'] if t['at'] == 'lena_mouth')


def test_reach_lists_exactly_the_pairs_search_can_answer(atlas, monkeypatch):
    from okno.route_atlas import find_paths, reach
    for groups in (None, ['rail', 'road'], ['air']):
        r = reach(atlas, groups)
        for o in r['points']:
            for d in r['points']:
                if o != d:
                    assert r['reach'][o].get(d, 0) == find_paths(atlas, o, d, groups)['total']
    assert 'tiksi' in reach(atlas)['points'] and not reach(atlas)['reach']['tiksi']   # no outgoing legs
    monkeypatch.setenv('OKNO_MAP_WEATHER_AUTO_REFRESH', '0')
    monkeypatch.setenv('OKNO_NAV_AUTO_REFRESH', '0')
    with TestClient(create_app()) as client:
        assert client.get('/api/atlas/reach', params=[('mode', 'air')]).json()['reach']['yakutsk']
        assert client.get('/api/atlas/reach', params=[('mode', 'boat')]).status_code == 400
