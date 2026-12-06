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
    # Refreshed reports use the delivery-first M3, including overdue cargo.
    assert r['cut_mean'][V.CHOSEN] == pytest.approx(.370, abs=.002)
    assert r['y2026']['plan']['critical_gap_t'] == pytest.approx(10722.9, abs=1)
    assert r['y2026'][V.CHOSEN]['air_t'] == pytest.approx(187.7143, abs=.1)


def test_bulletins_are_causal_and_sourced():
    b = V.bulletins()
    assert len(b) == 108 and b.source_url.str.startswith('https://www.albvvp.ru/').all()
    on = V.bulletin_on('2026-09-20')
    assert on['date'] == date(2026, 9, 20) and on['depths']['Усть-Куйга — Северный'] == (1.6, False)
    assert V.bulletin_on('2026-06-14') is None
    assert V.bulletin_on('2026-10-06')['date'] == date(2026, 9, 30)  # позже выпусков нет


def test_bulletin_line_in_yana_summary(yana):
    p = V.panel(yana, 'Яна')
    assert any(line.startswith('бюллетень АЛБ от 20.09') and '1,60 м' in line for line in p['summary'])
    assert not any('бюллетень' in line for line in V.panel(yana, 'Индигирка')['summary'])


def test_bulletin_check_matches_restriction_date():
    c = V.bulletin_check(date(2026, 9, 20), 3.1)
    assert c['forecast_cross'] == date(2026, 9, 25) == c['drop_date']
    assert (c['drop_from'], c['drop_to']) == (1.35, 1.05)
    assert .8 < c['corr'] < 1 and .3 < c['ratio'] < .6


def test_early_warning_2026_is_honest():
    import importlib.util
    spec = importlib.util.spec_from_file_location('ew', ROOT/'scripts/check_early_warning.py')
    ew = importlib.util.module_from_spec(spec); spec.loader.exec_module(ew)
    import pandas as pd
    d = pd.DataFrame(ew.season(2026))
    first = d[d.alarm_low].issue.min()
    assert first == date(2026, 8, 27)
    assert int((d.alarm_low & ~d.event).sum()) == 9               # ложные тревоги 27.08–04.09
    row = d.set_index('issue').loc[date(2026, 9, 20)]
    assert row.cross_low == date(2026, 9, 25) and row.cross_climate == date(2026, 10, 4)
