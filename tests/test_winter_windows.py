"""Ice prediction and official admission are deliberately independent decisions."""
from datetime import datetime, timedelta, timezone
from copy import deepcopy
import json
import threading
from unittest.mock import Mock

from fastapi.testclient import TestClient
import pytest

from okno.route_atlas import load_atlas
from okno.winter_model import official_status, build_profile, profile_for_load
from okno.winter_refresh import WinterService, parse_roads
from okno.map_weather import atomic_json
from map_server import create_app

NOW=datetime(2026,12,5,12,tzinfo=timezone.utc)
CHECK={'roads':dict(status='ok',last_success_at=NOW.isoformat())}


def notice(status='open',load=5):
    return dict(crossing_id='crossing',status=status,load_limit_t=load,
        published_at=(NOW-timedelta(hours=10)).isoformat(),available_at=NOW.isoformat(),
        source_url='https://example.org/official')


@pytest.mark.parametrize('load,status,can_pass',[(3,'open',True),(5,'open',True),(20,'overweight',False)])
def test_official_load_limit_is_checked(load,status,can_pass):
    result=official_status('crossing',[notice()],CHECK,load,NOW)
    assert result['status']==status and result['can_pass'] is can_pass


@pytest.mark.parametrize('change',[
    lambda r,s:r.update(load_limit_t=None),
    lambda r,s:r.update(available_at=(NOW+timedelta(seconds=1)).isoformat()),
    lambda r,s:r.update(published_at=(NOW+timedelta(seconds=1)).isoformat()),
    lambda r,s:r.update(published_at=(NOW-timedelta(days=4)).isoformat()),
    lambda r,s:s['roads'].update(last_success_at=(NOW-timedelta(hours=27)).isoformat()),
    lambda r,s:s['roads'].update(last_success_at=(NOW+timedelta(seconds=1)).isoformat()),
    lambda r,s:s['roads'].update(status='error'),
    lambda r,s:r.update(crossing_id='another_crossing'),
])
def test_missing_stale_failed_or_unrelated_source_never_allows_traffic(change):
    row=notice();sources=deepcopy(CHECK);change(row,sources)
    result=official_status('crossing',[row],sources,3,NOW)
    assert result['status']=='unknown' and result['can_pass'] is None


def test_closure_overrides_an_older_opening_and_same_date_conflicts():
    opened=notice();closed=notice('closed',None)
    for rows in ([opened,closed],[closed,opened]):
        assert official_status('crossing',rows,CHECK,3,NOW)['status']=='closed'
    assert official_status('crossing',[],CHECK,3,NOW)['can_pass'] is None
    scheduled=notice('closed',None)
    scheduled['effective_at']=(NOW+timedelta(days=1)).isoformat()
    assert official_status('crossing',[opened,scheduled],CHECK,3,NOW)['status']=='open'
    assert official_status('crossing',[opened,scheduled],CHECK,3,NOW+timedelta(days=1))['status']=='closed'


def test_road_parser_requires_dated_named_notice_and_never_uses_other_road_text():
    c=[dict(id='crossing',aliases=['хатассы','нижнийбестях'])]
    html='''<div class="sppb-article-info-wrap"><h3>Открыт автозимник Хатассы — Нижний Бестях до 5 тонн</h3><span itemprop="datePublished">26 ноября 2026</span></div>
    <div class="sppb-article-info-wrap"><h3>Закрыт автозимник Хатассы — Нижний Бестях</h3><span itemprop="datePublished">05 декабря 2026</span><div class="sppb-article-introtext">Вода на льду</div></div>
    <div class="sppb-article-info-wrap"><h3>Открыта другая переправа до 40 тонн</h3><span itemprop="datePublished">05 декабря 2026</span></div>
    <div class="sppb-article-info-wrap"><h3>Хатассы — Нижний Бестях будет открыт до 30 тонн</h3><span itemprop="datePublished">05 декабря 2026</span></div>
    <div class="sppb-article-info-wrap"><h3>Открыт Хатассы — Нижний Бестях до 40 тонн</h3></div>'''
    rows=parse_roads(html,c,NOW)
    assert len(rows)==2
    assert rows[0]['load_limit_t']==5 and rows[1]['load_limit_t'] is None
    assert official_status('crossing',rows,CHECK,3,NOW)['status']=='closed'
    assert all(r['available_at']==NOW.isoformat() for r in rows)
    with pytest.raises(ValueError):parse_roads('<html>changed layout</html>',c,NOW)


@pytest.fixture(scope='module')
def tommot():
    gauge=next(g for g in load_atlas()['gauges'] if g['id']=='gauge-3219')
    days=[dict(date=(datetime(2026,11,21)+timedelta(days=i)).date().isoformat(),
               temperature_2m_mean=-25.,snowfall_sum=0.) for i in range(30)]
    weather=dict(lat=gauge['lat'],lon=gauge['lon'],fetched_at=NOW.isoformat(),
                 source_url='https://example.org/test-weather',utc_offset_seconds=9*3600,days=days)
    return gauge,weather


def test_reused_m1_predicts_opening_but_does_not_extrapolate_spring_ml_to_december(tommot):
    gauge,weather=tommot
    p=build_profile(gauge,weather,NOW)
    assert p['status']=='ready' and p['supports_admission'] is False
    assert p['open']['method']=='m1_open'
    assert p['close']['method']=='historical_quantiles'
    assert p['weather_observed_through']=='2026-12-04'
    assert p['target_close'].startswith('Начало таяния')
    assert p['estimated_ice_cm']>0
    for kind in ['open','close']:
        assert p[kind]['earliest']<=p[kind]['date']<=p[kind]['latest']
    light=profile_for_load(p,3,NOW);heavy=profile_for_load(p,40,NOW)
    assert light['research_threshold_cm']<heavy['research_threshold_cm']
    # If the slow-growth scenario never reaches the heavier threshold before
    # spring, the model must leave the opening unknown rather than invent a date.
    assert heavy['open'] is None or light['open']['date']<=heavy['open']['date']
    assert light['open']['method']=='stefan_sensitivity'
    assert 'thermal_curve' not in light
    assert profile_for_load(p,20,NOW+timedelta(days=2))['fresh'] is False
    # Even thick calculated ice does not create an official admission record.
    assert official_status('crossing',[],CHECK,3,NOW)['can_pass'] is None


@pytest.mark.parametrize('change',[
    lambda w:w.update(fetched_at=(NOW+timedelta(seconds=1)).isoformat()),
    lambda w:w.update(fetched_at=(NOW-timedelta(days=2)).isoformat()),
    lambda w:w.update(lat=w['lat']+1),
    lambda w:w.update(days=[d for d in w['days'] if d['date']!='2026-12-01']),
])
def test_forecast_requires_fresh_spatially_matched_complete_weather(tommot,change):
    gauge,source=tommot;weather=deepcopy(source);change(weather)
    assert build_profile(gauge,weather,NOW)['status']=='unavailable'


def test_daily_service_deduplicates_refresh_and_preserves_original_issue_time(tmp_path):
    started=threading.Event();release=threading.Event();calls=[]
    def collector(directory,now):
        calls.append(now);started.set();release.wait(3)
    service=WinterService(tmp_path,clock=lambda:NOW,collector=collector)
    try:
        assert service.request_refresh();assert started.wait(1)
        assert service.request_refresh() is False
    finally:release.set();service._worker.join(3)
    assert len(calls)==1
    atom=dict(schema_version=1,checked_at=NOW.isoformat(),sources={},observations=[],notices=[],profiles={})
    atomic_json(tmp_path/'snapshot.json',atom)
    assert service.snapshot()['interval_hours']==24
    assert service.due(dict(checked_at=(NOW-timedelta(days=1)).isoformat()))
    assert service.due(dict(checked_at=(NOW+timedelta(days=1)).isoformat()))
    assert not service.due(dict(checked_at=NOW.isoformat()))


def test_service_rejects_future_observations_and_reports_undated_ice_separately(tmp_path):
    row=dict(id='ice',point_id='gauge-3219',metric='ice_cm',value=80,
        quality='measured',scope='post',observed_at=(NOW+timedelta(days=1)).isoformat(),
        available_at=NOW.isoformat())
    undated={**row,'id':'undated','quality':'undated','observed_at':None}
    atomic_json(tmp_path/'snapshot.json',dict(checked_at=NOW.isoformat(),observations=[row,undated]))
    gauge=next(g for g in WinterService(tmp_path,clock=lambda:NOW).snapshot()['gauges'] if g['id']=='gauge-3219')
    assert not gauge['measurements'] and gauge['undated'][0]['value']==80


def test_api_is_available_without_background_network_and_checks_mass(tmp_path,monkeypatch):
    monkeypatch.setenv('OKNO_MAP_WEATHER_AUTO_REFRESH','0')
    monkeypatch.setenv('OKNO_NAV_AUTO_REFRESH','0')
    monkeypatch.setenv('OKNO_WINTER_AUTO_REFRESH','0')
    atomic_json(tmp_path/'snapshot.json',dict(checked_at=NOW.isoformat(),observations=[],profiles={}))
    service=WinterService(tmp_path,clock=lambda:NOW,collector=Mock())
    with TestClient(create_app(winter=service)) as client:
        result=client.get('/api/winter?load_t=20')
        assert result.status_code==200
        assert result.headers['cache-control']=='no-store'
        assert len(result.json()['gauges'])==26
        assert result.json()['crossings'][0]['assessment']['can_pass'] is None
        for value in ('0','-1','101','nan','inf'):
            assert client.get('/api/winter?load_t='+value).status_code==422
        assert client.get('/winter.js').status_code==200
        assert client.post('/api/winter/refresh').status_code==202
        service._worker.join(2)
        service.collector.assert_called_once()


def test_lifespan_starts_and_stops_daily_worker_only_when_enabled(monkeypatch):
    monkeypatch.setenv('OKNO_MAP_WEATHER_AUTO_REFRESH','0')
    monkeypatch.setenv('OKNO_NAV_AUTO_REFRESH','0')
    monkeypatch.setenv('OKNO_WINTER_AUTO_REFRESH','1')
    service=Mock()
    with TestClient(create_app(winter=service)):service.start.assert_called_once()
    service.stop.assert_called_once()
