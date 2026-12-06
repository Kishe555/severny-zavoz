"""Dates, source failures and image quality must not become navigation permission."""
from datetime import datetime,timedelta,timezone
import io
import json
from pathlib import Path
import threading
from unittest.mock import patch

import pytest
from PIL import Image

from okno import river_satellite as S

NOW=datetime(2026,12,6,9,tzinfo=timezone.utc)
PID='yana_kuyga'


class Provider:
    def __init__(self):self.searches=0;self.reads=0;self.fail=False
    def search(self,source,point,now):
        self.searches+=1
        if self.fail:raise OSError('source unavailable')
        return [dict(item_id=source+'-example',acquired_at='2026-12-02T09:00:00Z',platform='Sentinel test',source_url='https://example.org/source')]
    def read(self,source,item,point):
        self.reads+=1
        image=Image.new('RGB',(20,20),(50,80,100));out=io.BytesIO();image.save(out,format='PNG')
        return out.getvalue(),dict(scope='test',cloud_fraction=.1,coverage_fraction=1,image_kind='СИНТЕТИЧЕСКАЯ картинка теста',ml_ready=False)


def collector(tmp_path):
    p=Provider();clock=[NOW]
    service=S.SatelliteService(tmp_path,p,lambda:clock[0],bootstrap=None)
    return service,p,clock


def test_daily_check_is_not_a_new_acquisition_or_a_new_download(tmp_path):
    s,p,clock=collector(tmp_path)
    s.refresh(point_ids=[PID]);assert (p.searches,p.reads)==(2,2)
    first=s.observations(PID,'optical')[0]
    clock[0]+=timedelta(hours=23)
    s.refresh(point_ids=[PID]);assert (p.searches,p.reads)==(2,2)
    clock[0]+=timedelta(hours=1)
    s.refresh(point_ids=[PID]);assert (p.searches,p.reads)==(4,2)
    last=s.observations(PID,'optical')[0]
    for key in ['acquired_at','first_seen_at','processed_at','preview_sha256']:assert first[key]==last[key]
    assert s.state()['checks'][PID+'/optical']['checked_at']!=first['processed_at']
    assert last['ice_classification'] is None and not last['ml_ready']


def test_error_keeps_last_image_and_does_not_make_it_current(tmp_path):
    s,p,clock=collector(tmp_path);s.refresh(point_ids=[PID])
    old=s.observations(PID)[0]
    p.fail=True;clock[0]+=timedelta(days=10);s.refresh(point_ids=[PID])
    assert s.state()['checks'][PID+'/optical']['state']=='error'
    assert s.observations(PID)[0]['preview_sha256']==old['preview_sha256']
    assert S.assessment(s.observations(PID)[0],clock[0])['level']=='stale'


def test_invalid_or_future_check_time_does_not_block_daily_collector(tmp_path):
    s,p,clock=collector(tmp_path);s.refresh(point_ids=[PID])
    state=s.state()
    state['checks'][PID+'/optical']['checked_at']='broken date'
    state['checks'][PID+'/radar']['checked_at']=(NOW+timedelta(days=1)).isoformat()
    S.atomic_json(tmp_path/'state.json',state)
    assert s.due([PID])
    s.refresh(point_ids=[PID]);assert p.searches==4
    assert not s.due([PID])


def test_time_cutoff_requires_acquisition_and_first_seen_and_processing(tmp_path):
    s,p,clock=collector(tmp_path);s.refresh(point_ids=[PID])
    assert not s.observations(PID,cutoff=NOW-timedelta(days=1))  # acquired earlier, learned today
    assert len(s.observations(PID,cutoff=NOW))==2
    row=s.observations(PID)[0]
    for key in ['acquired_at','first_seen_at','processed_at']:
        modified=dict(row,**{key:(NOW+timedelta(days=1)).isoformat()})
        assert S.assessment(modified,NOW)['level']=='unknown'


def test_hash_corruption_is_not_displayed(tmp_path):
    s,p,_=collector(tmp_path);s.refresh(point_ids=[PID])
    obs=s.observations(PID,'optical')[0]
    Path(obs['preview_path']).write_bytes(b'bad image')
    assert not s.observations(PID,'optical')
    s.refresh(force=True,point_ids=[PID]);assert s.observations(PID,'optical')


def test_bootstrap_has_the_same_provenance_and_hash_checks(tmp_path):
    s,p,_=collector(tmp_path);s.refresh(point_ids=[PID])
    fresh=S.SatelliteService(tmp_path/'new',p,lambda:NOW,bootstrap=tmp_path)
    assert len(fresh.observations(PID))==2
    fresh.refresh(point_ids=[PID]);assert p.reads==2
    assert not fresh.observations(PID,cutoff=NOW-timedelta(seconds=1))


def test_multiple_process_collectors_do_not_overlap(tmp_path):
    import fcntl
    s,p,_=collector(tmp_path)
    with (tmp_path/'refresh.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        s.refresh(point_ids=[PID]);assert p.searches==0


def test_async_refresh_rejects_duplicate_job(tmp_path):
    s,p,_=collector(tmp_path);entered=threading.Event();release=threading.Event()
    def work(*args,**kwargs):entered.set();assert release.wait(5)
    with patch.object(s,'refresh',side_effect=work):
        assert s.request_refresh(force=True,point_ids=[PID]);assert entered.wait(2)
        assert not s.request_refresh(force=True,point_ids=[PID])
        release.set();s._worker.join(timeout=3)


def test_optical_search_keeps_a_clearer_older_image(tmp_path):
    s,p,_=collector(tmp_path)
    p.search=lambda *args:[dict(item_id=str(i),acquired_at=f'2026-12-0{5-i}T09:00:00Z',platform='test',source_url='https://example.org') for i in range(3)]
    orig=p.read
    def read(source,item,point):
        png,q=orig(source,item,point);q['cloud_fraction']=1 if item['item_id'] in ['0','1'] else .1
        return png,q
    p.read=read
    s.refresh_one(PID,'optical');assert len(s.observations(PID,'optical'))==3


def test_future_acquisition_rejected_before_fetch(tmp_path):
    s,p,_=collector(tmp_path)
    with pytest.raises(ValueError,match='Будущая'):
        s._save(PID,'radar',dict(item_id='future',acquired_at=(NOW+timedelta(days=1)).isoformat()))
    assert p.reads==0


def test_quality_and_missing_dates_never_claim_ice_or_permission():
    base=dict(acquired_at=NOW.isoformat(),first_seen_at=NOW.isoformat(),processed_at=NOW.isoformat())
    assert S.assessment(dict(base,cloud_fraction=.9),NOW)['level']=='obscured'
    assert S.assessment(dict(base,coverage_fraction=.7),NOW)['level']=='partial'
    assert S.assessment({},NOW)['level']=='unknown'
    assert 'лёд' not in S.assessment(base,NOW)['title'].lower()


def test_panel_keeps_observations_separate_from_historical_plan(tmp_path,monkeypatch):
    from streamlit.testing.v1 import AppTest
    s,p,_=collector(tmp_path);s.refresh(point_ids=[PID])
    monkeypatch.setenv('OKNO_RIVER_SATELLITE_AUTO_REFRESH','0')
    with patch('okno.river_satellite.service',return_value=s):
        app=AppTest.from_string('from datetime import date\nfrom app.river_satellite_view import render\nrender("Яна",date(2026,9,20))').run()
        assert not app.exception
        # длинное пояснение раскрывается по кнопке «Подробнее» (ui.caption) — ищем и в подписях, и в тексте кнопки
        assert any('20.09.2026' in c.value and 'не подставляются' in c.value for c in [*app.caption, *app.markdown])
        assert len(app.radio)==1 and app.radio[0].value=='optical'
        assert not any('всей радарной сцены' in c.value for c in app.info)  # снимок скрыт, пока не нажата кнопка
        app.radio[0].set_value('radar').run();assert not app.exception
        app.button(key='sat_toggle_Яна').click().run();assert not app.exception
        assert app.button(key='sat_toggle_Яна').label=='Скрыть снимок'
        assert any('всей радарной сцены' in c.value for c in app.info)
        app.selectbox(key='sat_point_Яна').set_value('yana_batagay').run();assert not app.exception
        assert any('пока не загружено' in c.value for c in app.info)
    assert p.searches==2
