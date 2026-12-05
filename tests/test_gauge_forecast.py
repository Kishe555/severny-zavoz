"""Chosen-date forecasts, fail-closed data quality and independent admission."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import hashlib
import json

from fastapi.testclient import TestClient
import pytest

from okno.gauge_water import WaterService, assess, seasonal_bands, series, update
from okno.map_weather import atomic_json
from okno.winter_model import window_at
from okno.winter_refresh import WinterService, load_json
from map_server import create_app

NOW = datetime(2026, 8, 1, 12, tzinfo=timezone.utc)
GAUGE = dict(id='gauge-3219', lat=60.30, lon=134.42, river='Алдан',
             verified_water_cell=dict(lat=60.30, lon=134.42, river='Алдан',
                                      source_url='https://example.org/test-cell-proof', verified_at='2025-01-01'))


def envelope(rows, now=NOW):
    payload = dict(latitude=60.30, longitude=134.42,
                   daily_units=dict(river_discharge='m³/s'),
                   daily=dict(time=[d for d, _ in rows], river_discharge=[v for _, v in rows]))
    return signed(dict(gauge_id=GAUGE['id'], lat=60.30, lon=134.42, model='seamless_v4',
                       source_url='https://example.org/forecast', fetched_at=now.isoformat(),
                       river_match_verified=True, payload=payload))


def signed(env):
    env['sha256'] = hashlib.sha256(json.dumps(env['payload'], sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    return env


def water(q=20):
    future = envelope([((NOW+timedelta(days=k)).date().isoformat(), q) for k in range(32)])
    history = envelope([(f'{y}-08-{d:02d}', d) for y in range(2018, 2026) for d in range(1, 32)])
    history['training_until'] = '2025-12-31'
    return dict(status='ok', forecast=future), history


@pytest.mark.parametrize('q,state', [(5, 'high'), (10, 'watch'), (20, 'low')])
def test_same_cell_seasonal_bands_classify_water_not_navigation(q, state):
    row, history = water(q)
    a = assess(GAUGE, row, history, NOW, 14)
    assert a['status'] == state
    assert a['target_date'] == '2026-08-15'
    # Aug 15 ±15 days includes Aug 1..30 in this deliberately partial archive.
    assert a['threshold_q20_m3s'] == 6.8
    assert a['can_pass'] is None and not a['supports_navigation']
    assert len(a['curve']) == 14


def test_future_years_never_change_seasonal_bands():
    _, history = water()
    past = series(history, GAUGE)
    limit = seasonal_bands(past, (NOW+timedelta(days=14)).date(), NOW.year)
    past.update({datetime(2026, 8, d).date(): 100000 for d in range(1, 32)})
    assert seasonal_bands(past, (NOW+timedelta(days=14)).date(), NOW.year) == limit


def test_nearest_cell_alone_cannot_classify_a_river():
    row, history = water(20)
    row['forecast']['river_match_verified'] = False
    a = assess(GAUGE, row, history, NOW, 14)
    assert a['status'] == 'unknown' and a['discharge_m3s'] == 20
    assert not a['river_match_verified']
    row['forecast']['river_match_verified'] = True
    for cell in ({}, {**GAUGE['verified_water_cell'], 'river': 'другая река'},
                 {**GAUGE['verified_water_cell'], 'verified_at': '2027-01-01'},
                 {**GAUGE['verified_water_cell'], 'source_url': None}, 'broken'):
        gauge = {**GAUGE, 'verified_water_cell': cell}
        assert assess(gauge, row, history, NOW, 14)['status'] == 'unknown'


@pytest.mark.parametrize('change', [
    lambda r, h: r.update(status='error'),
    lambda r, h: r['forecast'].update(fetched_at=(NOW-timedelta(days=2)).isoformat()),
    lambda r, h: r['forecast'].update(fetched_at=(NOW+timedelta(seconds=1)).isoformat()),
    lambda r, h: r['forecast'].update(gauge_id='another-post'),
    lambda r, h: r['forecast'].update(sha256='corrupt'),
    lambda r, h: signed(r['forecast']).update(model='other-model'),
    lambda r, h: h.update(fetched_at=(NOW+timedelta(seconds=1)).isoformat()),
])
def test_expired_failed_future_or_unrelated_source_cannot_be_favorable(change):
    row, history = water(20)
    change(row, history)
    assert assess(GAUGE, row, history, NOW, 14)['status'] == 'unknown'


@pytest.mark.parametrize('change', [
    lambda p: p.update(longitude=140),
    lambda p: p['daily_units'].update(river_discharge='cm'),
    lambda p: p['daily']['river_discharge'].__setitem__(14, -1),
    lambda p: p['daily']['river_discharge'].__setitem__(14, float('nan')),
    lambda p: p['daily']['time'].__setitem__(14, p['daily']['time'][13]),
])
def test_invalid_grid_units_values_and_dates_are_rejected(change):
    row, history = water()
    change(row['forecast']['payload'])
    signed(row['forecast'])
    assert assess(GAUGE, row, history, NOW, 14)['status'] == 'unknown'


def test_missing_target_is_not_filled_and_winter_is_not_summer_low_water():
    row, history = water()
    row['forecast']['payload']['daily']['river_discharge'][14] = None
    signed(row['forecast'])
    assert assess(GAUGE, row, history, NOW, 14)['status'] == 'unknown'
    winter = datetime(2026, 12, 5, tzinfo=timezone.utc)
    env = envelope([('2026-12-19', 0)], winter)
    a = assess(GAUGE, dict(status='ok', forecast=env), {}, winter, 14)
    assert a['status'] == 'not_applicable' and a['discharge_m3s'] == 0


def test_daily_collection_retains_failed_response_and_reuses_history(tmp_path):
    row, history = water()
    calls = []
    def fetcher(gauge, now, historical=False):
        calls.append(historical)
        return deepcopy(history if historical else row['forecast'])
    catalogue = dict(gauges=[GAUGE])
    update(tmp_path, now=NOW, catalogue=catalogue, fetcher=fetcher)
    update(tmp_path, now=NOW, catalogue=catalogue, fetcher=fetcher)
    assert calls == [False, True, False]
    def failing(*args, **kwargs):
        raise ValueError('provider failed')
    update(tmp_path, now=NOW+timedelta(days=1), catalogue=catalogue, fetcher=failing)
    cached = load_json(tmp_path/'snapshot.json')['gauges'][GAUGE['id']]
    assert cached['forecast']['fetched_at'] == NOW.isoformat()
    assert cached['status'] == 'error'
    assert assess(GAUGE, cached, history, NOW+timedelta(days=1), 14)['status'] == 'unknown'


def profile(now):
    return dict(status='ready', issued_at=now.isoformat(), hydro_year=2027, window_complete=True,
                climatology_after='2026-12-20',
                open=dict(earliest='2026-12-08', date='2026-12-10', latest='2026-12-12'),
                close=dict(earliest='2027-05-25', date='2027-05-27', latest='2027-05-30'))


def test_chosen_horizon_changes_window_and_exposes_weather_vs_climatology():
    now = datetime(2026, 12, 5, tzinfo=timezone.utc)
    p = profile(now)
    assert window_at(p, 1, now)['status'] == 'closed'
    assert window_at(p, 5, now)['status'] == 'uncertain'
    a = window_at(p, 14, now)
    assert a['status'] == 'favorable' and a['basis'] == 'weather_forecast'
    assert a['can_pass'] is None
    assert window_at(p, 30, now)['basis'] == 'climatology_tail'
    assert window_at(p, 30, now)['status'] == 'uncertain'
    assert window_at(p, 14, now+timedelta(days=2))['status'] == 'unknown'
    p['issued_at'] = (now+timedelta(seconds=1)).isoformat()
    assert window_at(p, 14, now)['status'] == 'unknown'


def test_too_late_and_incomplete_ice_windows():
    now = datetime(2027, 5, 20, tzinfo=timezone.utc)
    p = profile(now)
    assert window_at(p, 14, now)['status'] == 'closed'
    p['close'] = None
    assert window_at(p, 14, now)['status'] == 'unknown'


def test_both_apis_validate_horizon_and_keep_all_posts(tmp_path, monkeypatch):
    monkeypatch.setenv('OKNO_MAP_WEATHER_AUTO_REFRESH', '0')
    winter = WinterService(tmp_path/'ice', clock=lambda: NOW)
    water_service = WaterService(tmp_path/'water', clock=lambda: NOW)
    with TestClient(create_app(winter=winter, water=water_service)) as client:
        for endpoint in ('/api/winter', '/api/gauge-water'):
            a = client.get(endpoint+'?days=21')
            assert a.status_code == 200 and a.json()['days'] == 21
            assert a.json()['target_date'] == '2026-08-22'
            assert len(a.json()['gauges']) == 26
            for value in ('0', '31', '-1', '1.5', 'nan'):
                assert client.get(endpoint+'?days='+value).status_code == 422
        assert client.get('/gauge-forecast.js').status_code == 200
