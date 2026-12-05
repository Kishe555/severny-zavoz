"""Прогноз навигации и ретро-проверка на экране логиста."""
from datetime import date

import pytest

from okno import navigation_view as V
from okno.northern_supply import ROOT, load_scenario

YANA = ROOT/'data/northern_supply/yana_2026.json'


@pytest.fixture
def yana():
    return load_scenario(YANA)


def test_issue_matches_calendar_and_is_causal(yana):
    yana['as_of'] = '2026-09-22'
    assert V.model_issue(yana, 'Яна') == date(2026, 9, 20)  # выпуск 25.09 ещё не известен
    yana['as_of'] = '2026-09-05'
    assert V.panel(yana, 'Яна') is None


def test_panel_uses_the_same_depth_as_m3(yana):
    p = V.panel(yana, 'Яна')
    calendar = {r['date']: r['depth_m'] for r in yana['calendar']
                if r['route_id'] == 'yana_river' and r['published_on'] == '2026-09-20'}
    for row in p['forecast'].itertuples():
        if row.date.isoformat() in calendar:
            assert calendar[row.date.isoformat()] == pytest.approx(row.depth_low, abs=.006)
    assert p['limits']['loaded'] == pytest.approx(3.1)
    assert p['known'].index.max().date() <= date(2026, 9, 20)


def test_summary_and_verdict(yana):
    p = V.panel(yana, 'Яна')
    text = ' '.join(p['summary'])
    assert 'с 25.09' in text and '3,10 м' in text and 'Нижнеянск' in text
    v = V.verdict(p)
    assert v['forecast'] == date(2026, 9, 25) and v['actual'] == date(2026, 9, 26)


def test_known_closure_appears_only_after_publication(yana):
    assert V.known_closure(yana, 'Яна') is None
    yana['as_of'] = '2026-10-06'
    assert V.known_closure(yana, 'Яна')[0] == date(2026, 10, 6)


def test_lena_demo_has_no_navigation_panel():
    s = load_scenario(ROOT/'data/northern_supply/lena_demo.json')
    assert not V.applies(s)


def test_retro_summary():
    r = V.retro()
    assert r['n'] == 21 and r['better_than_plan'] == 21
    assert r['cut_mean'][V.CHOSEN] == pytest.approx(.357, abs=.002)
    assert r['y2026']['plan']['critical_gap_t'] == pytest.approx(10525, abs=1)
