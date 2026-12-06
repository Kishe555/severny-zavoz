"""Week boundaries, transfers, committed cargo and order scope are business facts."""
from copy import deepcopy
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from test_northern_supply import tiny
from okno import plan_comparison as P, planner_weekly as W
from okno.northern_supply import compare


def chain():
    s=tiny();s['horizon_days']=14
    o=s['orders'][0]
    origin,destination=o['origin'],o['destination']
    s['nodes'].append(dict(s['nodes'][0],id='hub',name='Перевалка'))
    r=s['routes'][0]
    s['routes']=[dict(r,id='first',origin=origin,destination='hub'),
                  dict(r,id='last',origin='hub',destination=destination)]
    o.update(quantity_t=50,planned_route=['first','last'])
    return s


def test_transfers_do_not_double_sent_tonnes_or_count_as_final_arrivals():
    s=chain()
    result=dict(movements=[dict(order_id='A',route_id='first',quantity_t=50,departure='2023-08-16',arrival='2023-08-18'),
                           dict(order_id='A',route_id='last',quantity_t=50,departure='2023-08-22',arrival='2023-08-24')])
    rows=P.weekly_flows(s,result)
    assert rows['A',0]==dict(sent=50,arrived=0)
    assert rows['A',1]==dict(sent=0,arrived=50)
    assert sum(v['sent'] for v in rows.values())==50
    assert sum(v['arrived'] for v in rows.values())==50


def test_already_departed_cargo_contributes_arrival_and_not_another_departure():
    s=chain()
    result=dict(movements=[],locked_movements=[dict(order_id='A',route_id='last',quantity_t=30,
                departed_on='2023-08-15',expected_arrival_on='2023-08-17')])
    rows=P.weekly_flows(s,result)
    assert rows['A',0]==dict(sent=0,arrived=30)


def test_order_view_excludes_other_orders_without_mutating_the_joint_solution():
    s=tiny();s['orders'].append(dict(s['orders'][0],id='B'))
    c=compare(s);before=deepcopy(c)
    view,maps=P.map_scope(s,c,'B')
    assert [o['id'] for o in view['orders']]==['B']
    assert all(m['order_id']=='B' for m in maps['proposal']['movements'])
    grid=P.weekly_comparison(s,c,order_id='B')
    assert grid['ID заявки'].tolist()==['B']
    assert c==before


def test_only_attributable_movement_costs_are_shown_for_an_order():
    s=tiny();c=compare(s)
    c['proposal']['remaining_cost_rub']=1_000_000  # Shared costs cannot be allocated by this view.
    metrics=P.order_metrics(s,c,'A')
    assert metrics['cost_prop']==pytest.approx(sum(m['cost_rub'] for m in c['proposal']['movements']))
    assert metrics['cost_prop']!=1_000_000
    assert metrics['saved_rub'] is None


def test_identity_and_weekly_pair_identify_the_same_obligations():
    s=tiny();s['title']='Проверяемый план';c=compare(s)
    p=P.identity(s,'A')
    assert p['title']=='Проверяемый план' and p['order_ids']==['A']
    assert p['quantity_t']==2 and p['scope']=='Заявка A из общего плана'
    grid=P.weekly_comparison(s,c)
    assert len(grid)==1
    label=next(col for col in grid if col not in ('ID заявки','Груз → получатель'))
    assert grid.iloc[0][label]==f'{W.t(2)} → {W.t(2)}'
    with pytest.raises(ValueError):P.identity(s,'missing')


def test_main_order_picker_preserves_calculation_and_shows_named_scope():
    root=Path(__file__).resolve().parents[1]
    app=AppTest.from_file(str(root/'app/northern_dashboard.py'),default_timeout=120)
    app.session_state['planner_main_tab']='Недельный план и объяснения'
    app.run()
    assert not app.exception
    before=app.session_state['case_result']['calculation_hash']
    oid=app.session_state['case_result']['proposal']['orders'][0]['order_id']
    app.selectbox(key='main_order_scope').set_value(oid).run()
    assert not app.exception
    assert app.session_state['case_result']['calculation_hash']==before
    assert any(f'Заявка {oid} из общего плана' in item.value for item in app.markdown)


def test_per_delivery_map_and_legs_do_not_mix_other_orders_or_lose_locked_cargo():
    from app.lena_case_map import map_payload
    s=chain();s['orders'].append(dict(s['orders'][0],id='B'))
    empty=dict(movements=[],locked_movements=[])
    rows=dict(movements=[dict(order_id='B',route_id='first',quantity_t=5,departure='2023-08-16',arrival='2023-08-18')],
              locked_movements=[dict(order_id='A',route_id='last',quantity_t=30,departed_on='2023-08-15',expected_arrival_on='2023-08-17')])
    data=map_payload(s,empty,rows,'A')
    assert [m['order_id'] for m in data['proposal']]==['A']
    assert data['proposal'][0]['departure']=='2023-08-15'
    assert data['proposal'][0]['arrival']=='2023-08-17'
    legs=P.route_legs(s,rows,'A')
    assert legs['Объём на плече, т'].tolist()==[30]
    assert legs['Первая отправка'].tolist()==['2023-08-15']
    data=map_payload(s,empty,empty,'A')
    assert data['assigned'] and data['proposal']==[]
    assert len(data['routes'])==2
