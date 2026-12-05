"""Facts cannot become invented dates, tariffs, deliveries or claimed savings."""
import csv
import io
from copy import deepcopy

import pytest
from streamlit.testing.v1 import AppTest

from okno import real_shipments as R
from okno import plan_comparison as P


def get_case(key):
    return next(c for c in R.catalog()['cases'] if c['id']==key)


def test_real_waybills_preserve_leading_zeroes_individual_weights_and_total():
    case=get_case('yana_2024_waybills');rows=case['manifest']
    assert len(rows)==len({r['waybill_id'] for r in rows})==28
    assert sum(r['quantity_t'] for r in rows)==pytest.approx(570.6)
    assert next(r for r in rows if r['waybill_id']=='004290')['quantity_t']==291
    csv_rows=list(csv.DictReader(io.StringIO((R.DIRECTORY/'yana_2024_waybills.csv').read_text(encoding='utf-8-sig')),delimiter=';'))
    assert csv_rows[0]['waybill_id']=='004275'
    assert all(r['departure_on'] is None and r['arrival_on'] is None for r in rows)


def test_overdelivery_to_batagay_does_not_close_the_other_settlements_gap():
    rows=R.volume_balance(get_case('yana_2015'))
    assert sum(r['overdelivery_t'] for r in rows)==18
    assert sum(r['uncovered_t'] for r in rows)==115


def test_arrival_and_announced_tanker_are_not_counted_as_completed_delivery():
    case=get_case('indigirka_2015')
    assert case['facts'][0]['arrived_t']==2200 and case['facts'][0]['delivered_t'] is None
    assert sum(r['delivered_t'] or 0 for r in case['facts'])==5100
    assert not any(r['delivered_t']==2300 for r in case['facts'])
    assert get_case('indigirka_2020')['facts'][0]['delivered_t'] is None


def test_blueprint_does_not_fill_unknowns_with_synthetic_rates_or_permissions():
    s=R.blueprint(get_case('yana_2024_waybills'))
    assert s['as_of'] is None and s['calendar']==[] and s['execution']==[]
    assert all(r['transport_rub_t'] is None and r['duration_days'] is None for r in s['routes'])
    assert all(o['release_on'] is None and o['due_on'] is None and o['priority'] is None for o in s['orders'])
    with pytest.raises(ValueError,match='parameter_provenance'):R.bind_scenario(get_case('yana_2024_waybills'),s)


def test_changed_mass_unknown_waybill_and_double_count_are_rejected():
    case=get_case('yana_2024_waybills');s=R.blueprint(case)
    s['orders'][0]['quantity_t']+=1
    with pytest.raises(ValueError,match='масса'):R.bind_scenario(case,s)
    s=R.blueprint(case);s['orders'][0]['evidence_waybill_id']='999999'
    with pytest.raises(ValueError,match='отсутствует'):R.bind_scenario(case,s)
    s=R.blueprint(case);s['orders'].append(deepcopy(s['orders'][0]))
    with pytest.raises(ValueError,match='дважды'):R.bind_scenario(case,s)


def test_documented_data_label_does_not_call_verified_masses_synthetic():
    s=R.blueprint(get_case('yana_2024_waybills'))
    s.update(as_of='2024-08-20',horizon_days=20)
    assert 'Реальные накладные' in P.identity(s)['basis']


def test_real_registry_renders_offline_and_switches_rivers():
    app=AppTest.from_string('from app.real_shipments_view import render\nrender()',default_timeout=30).run()
    assert not app.exception
    case=get_case('indigirka_2015')
    app.selectbox(key='real_case').set_value(case).run()
    assert not app.exception
    assert any('Индигирка' in x.value for x in app.markdown)


def test_mixed_cases_preserve_source_volumes_and_allocate_fleet_once():
    from okno.northern_supply import load_scenario
    for name,total in [('yana_2015',12250),('indigirka_2015',5100)]:
        s=R.mixed_scenario(name)
        assert sum(o['quantity_t'] for o in s['orders'])==total
        assert s['synthetic'] and s['data_mode']=='evidence_based_reconstruction'
        assert s['parameter_provenance']
        assert s==load_scenario(R.DIRECTORY/(s['id']+'.json'))
        assert all(r['kind']=='synthetic' for r in s['calendar'])
        assert all(not x.get('available_at') for x in s['calendar'])
    yana=R.mixed_scenario('yana_2015')
    assert sum(r['capacity_t_day'] for r in yana['routes'])==360 # six 600 t ships / ten days, not 3600 t/day
    assert {o['destination']:o['quantity_t'] for o in yana['orders']}=={'batagay':11050,'verkhoyansk':1200}


def test_mixed_capacity_depth_and_closure_change_actual_optimization():
    from okno.northern_supply import compare
    for name,total in [('yana_2015',12250),('indigirka_2015',5100)]:
        normal=compare(R.mixed_scenario(name))
        low=compare(R.mixed_scenario(name,'low_water'))
        closed=compare(R.mixed_scenario(name,'closed'))
        assert normal['proposal']['delivered_t']==pytest.approx(total,abs=1e-4)
        assert normal['kept_original_plan']
        assert normal['savings_rub']==pytest.approx(0,abs=1e-4)
        assert 0<low['proposal']['delivered_t']<total
        assert not low['savings_eligible']
        assert closed['proposal']['delivered_t']==0
        assert closed['proposal']['remaining_t']==pytest.approx(total)
        assert not closed['savings_eligible']


def test_assumed_turnaround_and_prices_are_not_cosmetic():
    from okno.northern_supply import compare
    fast=compare(R.mixed_scenario('indigirka_2015','low_water',cycle_days=8))
    slow=compare(R.mixed_scenario('indigirka_2015','low_water',cycle_days=14))
    expensive=compare(R.mixed_scenario('indigirka_2015','low_water',cycle_days=8,rate_factor=2))
    assert fast['proposal']['delivered_t']>slow['proposal']['delivered_t']
    assert expensive['proposal']['delivered_t']==pytest.approx(fast['proposal']['delivered_t'],abs=1e-4)
    assert expensive['proposal']['remaining_cost_rub']>fast['proposal']['remaining_cost_rub']


def test_mixed_view_calculates_and_keeps_provenance_in_report():
    from okno import plan_digest
    from okno.northern_supply import compare
    s=R.mixed_scenario('yana_2015')
    report=plan_digest.report_md(s,compare(s))
    assert 'Происхождение данных и допущения' in report
    assert '1,55 м' in report and 'СИНТЕТИЧЕСКОЕ' in report
    app=AppTest.from_string('from app.real_shipments_view import render\nrender()',default_timeout=45).run()
    app.button(key='mixed_run').click().run()
    assert not app.exception
    assert any('Чувствительность к состоянию' in x.value for x in app.markdown)
