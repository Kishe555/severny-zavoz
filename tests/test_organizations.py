"""Energy-supply invariants: prices, stocks, import and auditable company context."""
from copy import deepcopy
import io
import json
from zipfile import ZipFile

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from test_northern_supply import tiny
from okno.northern_supply import compare,validate,route_prices,load_scenario
from okno import organizations as O, planner_io as PIO, planner_presentation as P
from okno.northern_supply_io import csv_bytes,parse_table
from okno.supply_economics import cost_audit,planned_budget


def priced(included):
    s=tiny()
    for n in s['nodes']:n.update(holding_rub_t_day=0,idle_rub_t_day=0)
    s['routes'][0].update(transport_rub_t=100,transfer_rub_t=30,handling_included=included)
    return s


@pytest.mark.parametrize('included,expected',[(True,200),(False,260)])
def test_packaged_price_is_charged_once_and_audit_agrees(included,expected):
    s=priced(included);c=compare(s);p=c['proposal']
    assert p['delivered_t']==pytest.approx(2,abs=1e-5)
    assert p['remaining_cost_rub']==pytest.approx(expected,abs=.001)
    assert sum(r['transport_rub']+r['transfer_rub'] for r in cost_audit(s,c)['proposal'])==pytest.approx(expected,abs=.001)
    assert planned_budget(s)['remaining_transport_handling_rub']==expected
    assert O.tariff_table(s).iloc[0]['Перевозка и обработка, руб./т']==expected/2


def test_handling_inclusion_does_not_remove_fixed_trip_cost():
    s=priced(True);r=s['routes'][0]
    r.update(trip_capacity_t=2,trip_fixed_rub=40,capacity_t_day=3)
    for row in s['calendar']:row['capacity_t']=3
    p=compare(s)['proposal']
    assert p['costs']['trip_fixed']==40
    assert p['remaining_cost_rub']==pytest.approx(240,abs=.001)


def test_json_price_flag_must_be_boolean_not_truthy_text():
    s=priced(True);s['routes'][0]['handling_included']='нет'
    with pytest.raises(ValueError,match='true/false'):validate(s)


def test_stock_risk_uses_decision_date_and_distinguishes_reserve():
    s=tiny();s['base_date']=s['as_of']
    s['inventory'][0].update(initial_t=4,daily_consumption_t=2,safety_stock_t=1)
    for r in s['calendar']:r['closed']=True
    row=O.supply_rows(s,compare(s))[0]
    assert row['stock_t']==4 and row['days_without_delivery']==2
    assert row['proposal_first_shortage']=='2023-08-18'
    assert row['proposal_first_below_reserve']=='2023-08-17'
    assert row['status']=='Расчётный дефицит'


def test_already_dispatched_arrival_delays_shortage_without_new_dispatch():
    s=tiny();s['base_date']=s['as_of'];s['routes'][0]['duration_days']=1
    s['inventory'][0].update(initial_t=0,daily_consumption_t=1,safety_stock_t=0)
    s['execution']=[dict(id='sent',order_id='A',route_id=s['routes'][0]['id'],quantity_t=2,
                         departed_on=s['as_of'],expected_arrival_on='2023-08-16',arrived_on=None,
                         reported_on=s['as_of'],cost_rub=0)]
    for r in s['calendar']:r['closed']=True
    c=compare(s)
    assert not c['proposal']['movements']
    assert O.supply_rows(s,c)[0]['proposal_first_shortage']=='2023-08-18'


def test_zero_consumption_is_not_an_invented_depletion_date():
    s=tiny();r=O.supply_rows(s,compare(s))[0]
    assert r['days_without_delivery'] is None
    assert r['proposal_first_shortage'] is None


def test_consumption_before_decision_is_backlog_not_negative_physical_stock():
    s=tiny();s['base_date']='2023-08-12'
    s['inventory'][0].update(initial_t=1,daily_consumption_t=2)
    for r in s['calendar']:r['closed']=True
    r=O.supply_rows(s,compare(s))[0]
    assert r['stock_t']==0 and r['days_without_delivery']==0
    assert r['opening_backlog_t']==5
    assert r['proposal_first_shortage']==s['as_of']


def test_xlsx_preserves_facility_and_tariff_contract_metadata():
    s=load_scenario(O.DEMO_PATH)
    book=pd.read_excel(io.BytesIO(PIO.template_xlsx(s)),sheet_name=None,dtype=str)
    restored,errors,_=PIO.build_scenario(s,book)
    assert not errors
    assert restored['inventory'][0]['facility_name']==s['inventory'][0]['facility_name']
    assert restored['inventory'][0]['receiver_organization']==s['inventory'][0]['receiver_organization']
    a=next(r for r in restored['routes'] if r['id']=='yana_upper')
    assert a['handling_included'] is True and a['contract_ref']
    assert route_prices(a)['transfer']==0


def test_legacy_csv_accepts_optional_energy_columns_and_rejects_unknown_ones():
    s=tiny();r=s['inventory'][0]
    r.update(facility_id='station-a',facility_name='ДЭС (демо)',receiver_organization='Получатель')
    raw=csv_bytes(s['inventory'])
    assert parse_table(raw,'inventory')==s['inventory']
    r['misspelled_facility']='unknown'
    with pytest.raises(ValueError):parse_table(csv_bytes(s['inventory']),'inventory')


def test_facility_id_cannot_describe_two_different_nodes():
    s=tiny();s['inventory'][0]['facility_id']='same'
    s['inventory'].append({**s['inventory'][0],'node':s['nodes'][0]['id']})
    with pytest.raises(ValueError,match='разным узлам'):validate(s)


def test_company_demo_delivers_with_stocks_and_exports_all_evidence():
    s=load_scenario(O.DEMO_PATH);c=compare(s)
    assert s['synthetic'] and all('UGMS' not in o['id'] for o in s['orders'])
    assert c['proposal']['delivered_t']==pytest.approx(9940,abs=.001)
    rows=O.supply_rows(s,c)
    batagay=next(r for r in rows if r['node']=='batagay')
    assert 'Белая Гора' not in batagay['cargo_name']
    coal=next(r for r in rows if r['cargo']=='coal')
    assert coal['baseline_first_shortage'] and coal['proposal_first_shortage'] is None
    with ZipFile(io.BytesIO(P.full_report(s,c))) as z:
        assert {'energy_supply.csv','tariffs.csv'}<=set(z.namelist())
        detail=json.loads(z.read('details.json'))
        assert detail['organization']['inn']=='1435176330'
        assert len(detail['supply_monitoring'])==4


def test_organization_page_opens_demo_with_its_dates_and_no_forecast_override():
    app=AppTest.from_string('from app.organization_view import render\nrender()').run()
    assert not app.exception
    app.button(key='ets_open_demo').click().run()
    assert not app.exception
    assert app.session_state['case_bundled']==O.DEMO_NAME
    assert str(app.session_state['case_as_of'])=='2026-08-31'
    assert app.session_state['case_model_forecast'] is False
