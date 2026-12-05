"""Regressions for mandatory limits, delivery priority and customer evidence."""
from copy import deepcopy
from pathlib import Path
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch
from xml.etree import ElementTree

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from test_northern_supply import tiny
from okno import river_view as RV, organizations as O, plan_digest as D
from okno.case_evidence import aviation_evidence, route_diagram_svg
from okno.northern_supply import capacities, compare, day, load_scenario, optimize


def test_expired_cargo_is_delivered_even_if_doing_nothing_is_free():
    s = tiny()
    s['orders'][0]['due_on'] = s['as_of']
    for node in s['nodes']:
        node.update(holding_rub_t_day=0, idle_rub_t_day=0)
    p = optimize(s)
    assert p['delivered_t'] == pytest.approx(2, abs=1e-5)
    assert p['remaining_cost_rub'] > 1
    assert p['due_gap_t'] == pytest.approx(2)  # The missed deadline is not erased.


@pytest.mark.parametrize('restriction', ['zero_capacity', 'no_permission', 'delay', 'depth'])
def test_forecast_does_not_relax_mandatory_limits(restriction):
    s = tiny()
    for row in s['calendar']:
        row.update(kind='official')
        if restriction == 'zero_capacity':
            row['capacity_t'] = 0
        elif restriction == 'no_permission':
            row['confirmed'] = False
        elif restriction == 'delay':
            row['delay_days'] = 1
        else:
            row.update(depth_m=1.25, capacity_t=10)
    if restriction == 'depth':
        s['routes'][0].update(mode='river', empty_draft_m=.7, loaded_draft_m=1.4,
                              under_keel_m=.2, capacity_t_day=10)
    key = (s['routes'][0]['id'], day('2023-08-16'))
    before, audit = capacities(s)
    delay_before = audit[0]['duration_days']
    s['calendar'] += [{**row, 'kind':'forecast', 'confirmed':True, 'closed':False,
                      'capacity_t':100, 'depth_m':10., 'delay_days':0,
                      'published_on':s['as_of'], 'source':'improving forecast'} for row in deepcopy(s['calendar'])]
    after, audit = capacities(s)
    assert after[key] <= before[key] + 1e-8
    assert audit[0]['duration_days'] >= delay_before


def test_applying_forecast_keeps_official_closure_published_on_same_day():
    s = tiny()
    rid = RV.RIFTS['Яна'][0]
    s['routes'][0]['id'] = rid
    s['orders'][0]['planned_route'] = [rid]
    for row in s['calendar']:
        row.update(route_id=rid, kind='official', closed=True, capacity_t=0, published_on=s['as_of'])
    target = day('2023-08-16')
    fc = pd.DataFrame({'date':[target+timedelta(days=i) for i in range(20)], 'depth_low':[10.]*20})
    ice = dict(reached=False, q10=day('2023-11-01'), q90=day('2023-11-20'))
    rating = SimpleNamespace(basis='test model', depth=lambda _:10.)
    with patch.object(RV.NF, 'depth_forecast', return_value=fc), \
         patch.object(RV.NF, 'navigation_end', return_value=ice), \
         patch.object(RV, 'seasonal', return_value=(pd.Series({1:1.}), rating)):
        changed = RV.apply_model_forecast(s, rivers=('Яна',))
    assert len([r for r in changed['calendar'] if r['kind']=='official']) == 3
    assert capacities(changed)[0][rid, target] == 0


def test_no_air_claim_requires_full_comparable_delivery():
    s = load_scenario()
    c = compare(s)
    assert aviation_evidence(s, c)['eligible']
    incomplete = deepcopy(c)
    incomplete.update(savings_eligible=False, savings_rub=None)
    assert not aviation_evidence(s, incomplete)['eligible']


def test_digest_does_not_reintroduce_savings_for_three_rubles_of_storage():
    s = tiny()
    s['orders'][0]['quantity_t'] = 1
    s['nodes'][0]['holding_rub_t_day'] = 1
    for row in s['calendar']:
        row['closed'] = True
    c = compare(s)
    h = D.headline(s, c)
    assert h['cost_prop'] == pytest.approx(3)
    assert h['saved_rub'] is None and not h['complete'] and not h['has_movements']
    assert h['remaining_prop'] == pytest.approx(1)


def test_route_image_uses_computed_legs_and_escapes_labels():
    s = tiny()
    s['nodes'][0]['name'] = '<script>& unsafe'
    c = compare(s)
    svg = route_diagram_svg(s, c, 'A')
    ElementTree.fromstring(svg)
    assert '<script>' not in svg and '&lt;script&gt;' in svg
    assert 'Корректировка' in svg and 'Остаток' in svg


@pytest.mark.parametrize('module', ['organization_view', 'company_shipments', 'retrospective_view'])
def test_customer_pages_render_without_exceptions(module):
    app = AppTest.from_string(f'from app.{module} import render\nrender()', default_timeout=120).run()
    assert not app.exception
    if module == 'organization_view':
        app.button(key='ets_open_demo').click().run()
        assert app.session_state['case_bundled'] == O.DEMO_NAME
    elif module == 'company_shipments':
        assert 'СИНТЕТИЧЕСКИЙ' in app.warning[0].value
        assert app.selectbox(key='ets_route_order').value
    else:
        assert any('Модельная экономия' in v.value for v in app.success)


def test_company_example_works_in_main_planner_including_source_report():
    app = AppTest.from_file(str(Path(__file__).resolve().parents[1]/'app/northern_dashboard.py'), default_timeout=120)
    app.session_state['case_bundled'] = O.DEMO_NAME
    app.session_state['planner_main_tab'] = 'Недельный план и объяснения'
    app.run()
    assert not app.exception
    result = app.session_state['case_result']
    assert result['proposal']['delivered_t'] == pytest.approx(9940, abs=1e-4)
    assert result['proposal']['due_gap_t'] < 1e-4
    assert result['savings_rub'] is None  # Better service costs more in this example.
