"""Operator input must carry its own dates, reject bad files and keep truthful service."""
from copy import deepcopy
import csv
import io
import json
from datetime import date
from pathlib import Path

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from app import planner_input_state as S
from app.lena_case_map import map_payload
from okno import northern_supply_io as legacy_io,planner_io as I,plan_comparison as PC
from okno.input_examples import CASES,example
from okno.northern_supply import load_scenario,compare


@pytest.mark.parametrize('key',list(CASES))
def test_examples_use_actual_xlsx_import_and_keep_the_same_result(key):
    s=example(key)
    tables,unknown=I.read_upload(I.template_xlsx(s),'example.xlsx')
    imported,errors,_=I.build_scenario(load_scenario(),tables)
    assert not unknown and not errors
    for part in ('id','title','as_of','base_date','horizon_days','synthetic'):
        assert imported[part]==s[part]
    result=compare(imported)
    p=result['proposal']
    assert abs(p['mass_balance_error_t'])<1e-4
    if key=='01_save_money':
        assert p['delivered_t']==pytest.approx(60,abs=1e-4)
        assert result['savings_eligible'] and result['savings_rub']>2_000_000
        assert {m['route_id'] for m in p['movements']}=={'lena','sea_yana','yana'}
    elif key=='02_low_water':
        assert p['due_gap_t']<1e-4 and result['baseline']['due_gap_t']>299
        assert not result['savings_eligible']
        assert all(m['route_id']=='yana_lighter' for m in p['movements'])
    elif key=='03_closed':
        assert p['delivered_t']==0 and p['remaining_t']==300
        assert not result['savings_eligible']
        assert map_payload(imported,result['baseline'],p)['assigned']
    else:
        rows={o['order_id']:o for o in p['orders']}
        assert rows['CRITICAL']['on_time_t']==pytest.approx(200,abs=1e-4)
        assert rows['OTHER']['on_time_t']==pytest.approx(50,abs=1e-4)
    flows=PC.weekly_flows(imported,p)
    assert sum(v['arrived'] for v in flows.values())==pytest.approx(p['delivered_t'],abs=1e-4)


def test_apply_twice_uses_the_original_anchor_and_reset_restores_dates():
    base=load_scenario();s=example('01_save_money')
    state={'case_result':{'old':1},'case_result_context':'old'}
    S.apply_plan(state,base['id'],s)
    assert state['planner_override']['base']==base['id']
    assert 'case_result' not in state
    S.consume_settings(state,base['id'])
    assert state['case_as_of']==date(2026,8,1) and state['case_horizon']==21
    changed=deepcopy(s);changed['orders'][0]['quantity_t']=80
    S.apply_plan(state,base['id'],changed)
    assert state['planner_override']['base']==base['id']
    assert state['planner_override']['scenario']['orders'][0]['quantity_t']==80
    S.reset_plan(state,base);S.consume_settings(state,base['id'])
    assert 'planner_override' not in state and state['planner_editor_seed']==3
    assert str(state['case_as_of'])==base['as_of'] and state['case_horizon']==base['horizon_days']


def test_partial_csv_changes_only_one_sheet_and_old_stock_heading_is_accepted():
    s=example('01_save_money');sheets=I.frames(s)
    sheets['Поставки']=sheets['Поставки'].astype(object)
    sheets['Поставки'].loc[0,'Масса, т']='80'
    raw=sheets['Поставки'].to_csv(index=False,sep=';').encode('utf-8-sig')
    tables,_=I.read_upload(raw,'supplies.csv','Поставки')
    out,errors,_=I.build_scenario(s,tables)
    assert not errors and out['orders'][0]['quantity_t']==80
    assert out['routes']==s['routes'] and out['calendar']==s['calendar']
    receivers=I.frames(s)['Получатели'].rename(columns={'Запас на начальную дату, т':'Текущий запас, т'})
    out,errors,_=I.build_scenario(s,{'Получатели':receivers})
    assert not errors and out['inventory'][0]['initial_t']==s['inventory'][0]['initial_t']


@pytest.mark.parametrize(('filename', 'air_t', 'cost'), [
    ('supplies_update_80t.csv', 0, 1_106_640),
    ('supplies_air_only.csv', 80, 4_846_800),
])
def test_downloadable_csv_changes_calculated_route_and_cost(filename, air_t, cost):
    base = example('01_save_money')
    raw = (Path(__file__).resolve().parents[1] / 'data/planner_input_examples' / filename).read_bytes()
    tables, _ = I.read_upload(raw, filename, 'Поставки')
    scenario, errors, _ = I.build_scenario(base, tables)
    assert not errors
    for field in ('routes', 'calendar', 'inventory', 'execution', 'as_of', 'horizon_days'):
        assert scenario[field] == base[field]
    plan = compare(scenario)['proposal']
    assert plan['delivered_t'] == pytest.approx(80)
    assert plan['due_gap_t'] == pytest.approx(0, abs=1e-4)
    assert plan['air_t'] == pytest.approx(air_t)
    assert round(plan['total_cost_rub']) == cost


@pytest.mark.parametrize('separator', [';', ','])
def test_csv_accepts_bom_and_quoted_delimiters_and_line_breaks(separator):
    frame = I.frames(example('01_save_money'))['Поставки']
    basis = 'Тест; число, и пояснение\nВторая строка'
    frame.loc[0, 'Основание'] = basis
    raw = frame.to_csv(index=False, sep=separator).encode('utf-8-sig')
    tables, _ = I.read_upload(raw, 'supplies.csv', 'Поставки')
    assert tables['Поставки'].loc[0, 'Основание'] == basis


@pytest.mark.parametrize('malformation', ['extra_first', 'extra_last', 'missing_last'])
def test_csv_rejects_mismatched_row_width(malformation):
    text = I.template_csv('Поставки', example('01_save_money')).decode('utf-8-sig')
    header, row = csv.reader(io.StringIO(text), delimiter=';')
    bad_row = {
        'extra_first': ['extra', *row],
        'extra_last': [*row, 'extra'],
        'missing_last': row[:-1],
    }[malformation]
    output = io.StringIO()
    csv.writer(output, delimiter=';').writerows([header, bad_row])
    with pytest.raises(ValueError, match='Строка 2: число полей'):
        I.read_upload(output.getvalue().encode('utf-8'), 'bad.csv', 'Поставки')


def test_downloadable_csv_rejects_text_in_mass_field():
    filename = 'invalid_supplies_mass.csv'
    raw = (Path(__file__).resolve().parents[1] / 'data/planner_input_examples' / filename).read_bytes()
    tables, _ = I.read_upload(raw, filename, 'Поставки')
    scenario, errors, _ = I.build_scenario(example('01_save_money'), tables)
    assert scenario is None
    assert any('Поставки, строка 2, «Масса, т»: нужно число' in error for error in errors)


def test_csv_size_limits_match_streamlit_upload_limits():
    base = example('01_save_money')
    raw = I.template_csv('Поставки', base)
    limit = I.MAX_UPLOAD_MB * 1024**2
    boundary = raw.ljust(limit, b'\n')
    tables, _ = I.read_upload(boundary, 'supplies.csv', 'Поставки')
    assert len(tables['Поставки']) == 1
    with pytest.raises(ValueError, match='Файл больше 5 МБ'):
        I.read_upload(boundary + b'\n', 'supplies.csv', 'Поставки')

    raw = legacy_io.csv_bytes(base['orders'], legacy_io.TABLE_FIELDS['orders'])
    limit = legacy_io.MAX_CSV_UPLOAD_MB * 1024**2
    boundary = raw.ljust(limit, b'\n')
    assert len(legacy_io.parse_table(boundary, 'orders')) == 1
    with pytest.raises(ValueError, match='Размер CSV ограничен 2 МБ'):
        legacy_io.parse_table(boundary + b'\n', 'orders')


@pytest.mark.parametrize('value',['inf','-inf','nan','1e309'])
def test_nonfinite_integer_is_a_row_error_not_a_page_crash(value):
    s=example('01_save_money');f=I.frames(s)
    f['План']=f['План'].astype(object);f['План'].loc[0,'Горизонт, сут']=value
    out,errors,_=I.build_scenario(s,f)
    assert out is None and errors and 'Горизонт' in ' '.join(errors)


def test_negative_rate_times_negative_distance_cannot_become_a_positive_tariff():
    s=example('01_save_money');f=I.frames(s)
    f['Плечи']=f['Плечи'].astype(object)
    f['Плечи'].loc[0,'Перевозка, руб./т']=None
    f['Плечи'].loc[0,'Перевозка, руб./т·км']=-2
    f['Плечи'].loc[0,'Расстояние, км']=-100
    out,errors,_=I.build_scenario(s,f)
    assert out is None and any('Расстояние' in e for e in errors)


def test_corrupt_workbook_becomes_readable_error():
    with pytest.raises(ValueError,match='Не удалось прочитать'):
        I.read_upload(b'PK\x03\x04broken','bad.xlsx')


def test_edit_then_apply_changes_the_full_page_result_and_can_be_applied_again():
    # Exercise the real editor, shared state and full dashboard, not only the parser.
    app=AppTest.from_file(str(Path(__file__).resolve().parents[1]/'app/northern_dashboard.py'),default_timeout=120)
    app.session_state['planner_main_tab']='Ввод данных'
    app.session_state['planner_override']={'base':'yana_indigirka_2026_v1','scenario':example('01_save_money')}
    app.session_state['planner_pending_settings']={'base':'yana_indigirka_2026_v1','as_of':'2026-08-01','horizon_days':21}
    app.run();assert not app.exception
    def edit_mass(value):
        keys=[df.key for df in app.dataframe if df.key and df.key.startswith('edit_Поставки_')]
        assert len(keys)==1
        app.session_state[keys[0]]={'edited_rows':{0:{'Масса, т':value}},'added_rows':[],'deleted_rows':[]}
        app.button(key='planner_apply').click().run()
        assert not app.exception
    edit_mass(80)
    assert app.session_state['planner_override']['base']=='yana_indigirka_2026_v1'
    assert app.session_state['case_result']['proposal']['delivered_t']==pytest.approx(80,abs=1e-4)
    edit_mass(40)
    assert app.session_state['case_result']['proposal']['delivered_t']==pytest.approx(40,abs=1e-4)
    keys=[df.key for df in app.dataframe if df.key and df.key.startswith('edit_Поставки_')]
    row=I.frames(app.session_state['planner_override']['scenario'])['Поставки'].iloc[0].to_dict()
    row.update({'Заказ':'ADDED','Масса, т':20})
    app.session_state[keys[0]]={'edited_rows':{},'added_rows':[row],'deleted_rows':[]}
    app.button(key='planner_apply').click().run()
    assert not app.exception
    assert len(app.session_state['planner_override']['scenario']['orders'])==2
    app.button(key='planner_apply').click().run()
    assert not app.exception
    assert len(app.session_state['planner_override']['scenario']['orders'])==2
    app.button(key='planner_reset').click().run()
    assert not app.exception
    assert str(app.date_input(key='case_as_of').value)=='2026-09-20'


def test_identical_partial_plans_are_not_described_as_different_fulfillment():
    from okno import planner_weekly as W
    s=example('04_priority');c=compare(s)
    assert c['same_service'] and not c['savings_eligible']
    verdict=W.verdict(s,c)
    assert 'не полностью' in verdict and 'различается' not in verdict
