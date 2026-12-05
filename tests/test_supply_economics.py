"""Цена резерва и справочная смета (okno/supply_economics.py)."""
import pytest

from okno.northern_supply import ROOT, compare, load_scenario
from okno.supply_economics import cost_audit, planned_budget


@pytest.fixture(scope='module')
def lena():
    s = load_scenario(ROOT/'data/northern_supply/lena_demo.json')
    return s, compare(s)


def test_cost_audit_matches_movements(lena):
    s, result = lena
    audit = cost_audit(s, result)
    for variant in ('baseline', 'proposal'):
        moved = sum(r['quantity_t'] for r in result[variant]['movements'])
        assert sum(r['quantity_t'] for r in audit[variant]) == pytest.approx(moved)
        for r in audit[variant]:
            assert r['transport_rub'] == pytest.approx(r['quantity_t']*r['transport_rub_t'])


def test_planned_budget_is_nonnegative(lena):
    s, _ = lena
    b = planned_budget(s)
    assert b['remaining_transport_handling_rub'] == pytest.approx(b['transport_rub'] + b['transfer_rub'])
    assert all(r['quantity_t'] >= 0 for r in b['rows'])
