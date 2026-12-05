"""Regressions for cheap non-delivery, late cargo, honest savings and map data."""
from copy import deepcopy
from datetime import timedelta
import io
import json
from unittest.mock import patch
from zipfile import ZipFile

import pytest

from test_northern_supply import tiny
from okno.northern_supply import compare, optimize, day
from okno import planner_weekly as W, planner_presentation as P
from app.lena_case_map import map_payload, html


def test_three_rubles_of_storage_is_not_a_successful_shipment():
    s=tiny();s['orders'][0]['quantity_t']=1
    s['nodes'][0]['holding_rub_t_day']=1
    for row in s['calendar']:row['closed']=True
    cmp=compare(s);p=cmp['proposal']
    assert p['remaining_cost_rub']==pytest.approx(3)
    assert p['delivered_t']==0 and not p['movements']
    assert p['costs']['transport']==0 and p['costs']['storage']==pytest.approx(3)
    assert p['status']!='optimal'
    assert W.economics(s,cmp)['saved_rub'] is None
    assert 'Перевозок' in W.verdict(s,cmp)
    assert 'не экономия' in W.verdict(s,cmp)


def test_short_horizon_is_not_called_fulfilled():
    s=tiny();s['horizon_days']=1
    s['orders'][0]['due_on']='2023-08-25'
    p=optimize(s)
    assert p['status']=='partial_horizon' and p['remaining_t']>0
    assert p['orders_outside_horizon']==['A']
    assert P.orders_table(s,compare(s)).iloc[0]['Результат']=='Срок вне горизонта'


def test_expired_deadline_does_not_make_remaining_cargo_worthless():
    s=tiny();s['orders'][0]['due_on']=s['as_of']
    p=optimize(s)
    assert p['delivered_t']==pytest.approx(2,abs=1e-5)
    assert p['remaining_t']==pytest.approx(0,abs=1e-5)
    assert p['due_gap_t']==pytest.approx(2)
    assert p['movements']


def test_ruble_noise_does_not_reshuffle_a_multimillion_plan():
    s=tiny();s['routes'][0]['transport_rub_t']=2_000_000
    original=optimize(s,baseline=True)
    noisy=deepcopy(original);noisy['remaining_cost_rub']-=3;noisy['costs']['storage']-=3
    with patch('okno.northern_supply.optimize',side_effect=[original,noisy]):cmp=compare(s)
    assert cmp['kept_original_plan']
    assert cmp['savings_rub']==0
    assert cmp['proposal']['remaining_cost_rub']==original['remaining_cost_rub']
    assert P.actions_table(s,cmp).empty


def test_no_automatic_winter_tariff_or_savings_for_undelivered_cargo():
    s=tiny();s['orders'][0]['quantity_t']=20
    cmp=compare(s);e=W.economics(s,cmp)
    assert e['saved_rub'] is None
    assert e['plan_completion_rub'] is None
    assert e['plan_full_rub'] is None


def test_large_blocked_order_does_not_create_a_tiny_shortfall_in_another():
    s=tiny();s['orders'][0]['quantity_t']=150
    for n in s['nodes']:n.update(storage_capacity_t=10000,holding_rub_t_day=0)
    road=s['routes'][0]
    road.update(capacity_t_day=200,transport_rub_t=100000,allowed_cargo=['food'])
    blocked={**road,'id':'blocked','allowed_cargo':['diesel']}
    s['routes'].append(blocked)
    s['orders'].append({**s['orders'][0],'id':'B','cargo':'diesel','quantity_t':2400,'planned_route':['blocked']})
    s['inventory'].append({**s['inventory'][0],'cargo':'diesel'})
    for row in s['calendar']:row['capacity_t']=200
    s['calendar'] += [{**row,'route_id':'blocked','closed':True} for row in s['calendar']]
    p=optimize(s)
    assert p['orders'][0]['remaining_t']<1e-5
    assert p['orders'][1]['remaining_t']==pytest.approx(2400)


def test_cheaper_alternative_is_selected_when_both_plans_fulfill_the_order():
    s=tiny();road=s['routes'][0];road['capacity_t_day']=10
    expensive={**road,'id':'expensive','transport_rub_t':1000}
    s['routes'].append(expensive)
    s['orders'][0]['planned_route']=['expensive']
    s['calendar'] += [{**row,'route_id':'expensive','capacity_t':10} for row in s['calendar']]
    c=compare(s)
    assert c['savings_eligible'] and c['savings_rub']>1000
    assert all(m['route_id']==road['id'] for m in c['proposal']['movements'])
    assert c['proposal']['due_gap_t']<1e-4


def test_small_real_cargo_is_not_rounded_away_as_numerical_noise():
    s=tiny();s['orders'][0]['quantity_t']=.005
    c=compare(s)
    assert P.orders_table(s,c).iloc[0]['Нужно, т']==.005
    assert map_payload(s,c['baseline'],c['proposal'])['proposal']
    assert '0,005' in W.t(.005)
    weekly=P.weekly_compact(s,c['proposal'])
    assert weekly['Отправлено со склада отправителя, т'].sum()==pytest.approx(.005)
    assert weekly['Прибыло получателям, т'].sum()==pytest.approx(.005)
    changed=deepcopy(c)
    changed['proposal']['movements'][0]['quantity_t']=.003
    assert not P.actions_table(s,changed).empty


def test_readable_order_status_matches_the_displayed_remaining_volume():
    s=tiny();c=compare(s)
    o=c['proposal']['orders'][0]
    o.update(quantity_t=6000,remaining_t=.0005,delivered_t=5999.9995,due_gap_t=2800)
    row=P.orders_table(s,c).iloc[0]
    assert row['Осталось, т']==0
    assert row['Результат']=='Доставлен с опозданием'


def test_weekly_arrivals_include_the_already_dispatched_cargo():
    s=tiny();c=compare(s)
    p=deepcopy(c['proposal']);rid=s['routes'][0]['id']
    p['movements']=[]
    p['locked_movements']=[dict(order_id='A',route_id=rid,departed_on='2023-08-15',
                                expected_arrival_on='2023-08-16',quantity_t=2)]
    frame=P.weekly_compact(s,p)
    assert frame['Прибыло получателям, т'].sum()==2
    assert frame['Отправлено со склада отправителя, т'].sum()==0


def test_report_contains_complete_inputs_and_outputs_not_only_visible_tables():
    s=tiny();cmp=compare(s)
    blob=P.full_report(s,cmp,{'technical_detail':'kept'})
    with ZipFile(io.BytesIO(blob)) as z:
        assert z.testzip() is None
        assert json.loads(z.read('scenario.json'))==s
        assert json.loads(z.read('result.json'))==cmp
        assert json.loads(z.read('details.json'))['technical_detail']=='kept'
        assert 'report.html' in z.namelist() and 'weekly_proposal.csv' in z.namelist()


def test_map_preserves_original_intent_without_a_shipment_and_reveals_load_changes():
    s=tiny();p=optimize(s)
    empty={**p,'movements':[]}
    data=map_payload(s,empty,p,'A')
    assert not data['baseline'] and data['assigned']
    assert sum(m['quantity_t'] for m in data['proposal'])==pytest.approx(2,abs=1e-5)
    changed=deepcopy(p);changed['movements'][0]['quantity_t']=.5
    assert map_payload(s,p,changed)['baseline']!=map_payload(s,p,changed)['proposal']
    page=html(s,empty,p)
    assert 'plan-week' in page and 'Изменение загрузки' in page


def test_map_escapes_user_data_and_does_not_replace_template_markers_inside_it():
    s=tiny();s['nodes'][0]['name']='__LAND__</script><img src=x>'
    p=optimize(s)
    page=html(s,p,p)
    assert '__LAND__\\u003c/script' in page
    assert '</script><img src=x>' not in page
