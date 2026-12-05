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
        assert '/route-map.js' in client.get('/').text
        assert '/navigation.js' in client.get('/conditions.html').text
