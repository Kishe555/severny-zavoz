"""Ретро-проверка: причинность решений, исполнение не больше факта, баланс груза."""
from collections import defaultdict
from datetime import date
from pathlib import Path
import json
import re
import unittest

from okno import northern_retro as R
from okno.northern_supply import capacities, day, load_scenario

ROOT = Path(__file__).resolve().parents[1]
S = load_scenario(ROOT/'data/northern_supply/yana_2026.json')


class DecisionRowsTests(unittest.TestCase):
    def test_lorp_closure_unknown_before_publication(self):
        before = R.decision_rows(S, 'no_forecast', date(2026, 10, 4))
        after = R.decision_rows(S, 'no_forecast', date(2026, 10, 5))
        yana = lambda rows: [r for r in rows if r['route_id'] == 'yana_river' and r['date'] == '2026-10-07']
        self.assertFalse(yana(before)[0]['closed'])
        self.assertTrue(yana(after)[0]['closed'])

    def test_rows_are_published_on_decision_day_and_look_forward(self):
        when = date(2026, 9, 20)
        for policy in ('no_forecast', 'forecast'):
            rows = R.decision_rows(S, policy, when, **({} if policy == 'no_forecast' else R.DEFAULT_RULE))
            self.assertTrue(all(r['published_on'] == '2026-09-20' and day(r['date']) > when for r in rows))

    def test_no_forecast_keeps_todays_depth(self):
        rows = R.decision_rows(S, 'no_forecast', date(2026, 9, 20))
        today = round(R.actual_depth('Яна', date(2026, 9, 20)), 2)
        self.assertEqual({r['depth_m'] for r in rows if r['route_id'] == 'yana_river'}, {today})

    def test_shift_year_moves_every_date(self):
        shifted = json.dumps(R.shift_year(S, 2018), ensure_ascii=False)
        self.assertIsNone(re.search(r'\b2026-\d\d-\d\d\b', shifted))  # адреса источников не трогаем
        self.assertEqual(R.shift_year(S, 2018)['as_of'], '2018-09-20')

    def test_2026_uses_published_fact_for_yana(self):
        self.assertEqual(R.closures(2026)['Яна'], (date(2026, 10, 6), date(2026, 10, 5)))


class SimulationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.out, cls.log = R.simulate(S, 'forecast')

    def test_execution_never_exceeds_actual_capacity(self):
        actual, _ = capacities({**R.actual_scenario(S, 2026), 'as_of': '2026-09-20', 'horizon_days': 25})
        used = defaultdict(float)
        for r in self.log.itertuples():
            used[(r.route_id, r.departure)] += r.executed_t
            self.assertLessEqual(r.executed_t, r.planned_t + 1e-9)
        for (rid, dep), q in used.items():
            self.assertLessEqual(q, actual[(rid, day(dep))] + 1e-6, (rid, dep))

    def test_delivery_within_order_quantity(self):
        o = self.out['orders']
        self.assertTrue((o.on_time_t <= o.delivered_t + 1e-6).all())
        self.assertTrue((o.delivered_t <= o.quantity_t + 1e-3).all())

    def test_forecast_correction_beats_original_plan_in_2026(self):
        plan, _ = R.simulate(S, 'plan')
        self.assertLess(self.out['critical_gap_t'], plan['critical_gap_t'] - 1000)


if __name__ == '__main__':
    unittest.main()
