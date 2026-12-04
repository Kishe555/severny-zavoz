"""Прогнозы навигации Яны и Индигирки: причинность, квантили, допущения."""
from datetime import date
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

from okno import navigation_forecast as N

ISSUE = pd.Timestamp('2026-09-20')


class DischargeTests(unittest.TestCase):
    def test_future_discharge_does_not_change_forecast(self):
        before = N.discharge_forecast('ust_kuyga', ISSUE)
        real = N.discharge('ust_kuyga')
        spoiled = real.copy(); spoiled[spoiled.index > ISSUE] *= 10
        N._fit.cache_clear()
        try:
            with patch.object(N, 'discharge', lambda point: spoiled if point == 'ust_kuyga' else real):
                after = N.discharge_forecast('ust_kuyga', ISSUE)
        finally:
            N._fit.cache_clear()
        pd.testing.assert_frame_equal(before, after)

    def test_training_years_must_precede_issue_season(self):
        with self.assertRaises(ValueError):
            N.discharge_forecast('ust_kuyga', ISSUE, years=tuple(range(1997, 2027)))

    def test_quantiles_are_ordered_and_cover_horizon(self):
        f = N.discharge_forecast('belaya_gora', ISSUE)
        self.assertEqual(list(f.lead), list(range(1, 22)))
        self.assertTrue((f.q10 <= f.q50).all() and (f.q50 <= f.q90).all())
        self.assertEqual(f.date.iloc[0], date(2026, 9, 21))

    def test_envelope_checksum_is_verified(self):
        src = N.GLOFAS_DIR/'ust_kuyga.json'
        envelope = json.loads(src.read_text(encoding='utf-8'))
        envelope['payload']['daily']['river_discharge'][-1] = 1e6
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/'ust_kuyga.json'; path.write_text(json.dumps(envelope), encoding='utf-8')
            with self.assertRaises(ValueError):
                N.read_envelope(path)


class DepthTests(unittest.TestCase):
    def test_yana_anchor_and_independent_check(self):
        r = N.ratings()['Яна']
        q = N.discharge('ust_kuyga')
        self.assertAlmostEqual(float(r.depth(q['2018-08-13'])), 3.1, places=6)  # опора
        self.assertAlmostEqual(float(r.depth(q['2026-09-25'])), 3.1, delta=0.1)  # S03, вне калибровки

    def test_depth_grows_with_discharge_and_is_labelled(self):
        for river, r in N.ratings().items():
            self.assertTrue(np.all(np.diff(r.depth([100, 300, 1000, 3000])) > 0))
            self.assertIn('ДОПУЩЕНИЕ', r.basis)

    def test_planning_depth_is_lower_bound(self):
        f = N.depth_forecast('Яна', ISSUE)
        self.assertTrue((f.depth_low <= f.depth_50).all())


class IceTests(unittest.TestCase):
    def test_future_weather_does_not_change_forecast(self):
        before = N.navigation_end('Яна', ISSUE)
        real = N.temperature
        def spoiled(point):
            t = real(point).copy(); t[t.index > ISSUE] = -40.0
            return t
        with patch.object(N, 'temperature', spoiled):
            after = N.navigation_end('Яна', ISSUE)
        self.assertEqual(before, after)

    def test_quantiles_ordered_and_after_issue(self):
        f = N.navigation_end('Индигирка', ISSUE)
        self.assertFalse(f['reached'])
        self.assertLess(ISSUE.date(), f['q10'])
        self.assertLessEqual(f['q10'], f['q50']); self.assertLessEqual(f['q50'], f['q90'])

    def test_calibration_uses_only_past_seasons(self):
        h = N.ice_history(3414)
        n_all = len(h[h.event == 'first_ice'])
        self.assertLessEqual(len(N.ice_thresholds(3414, 'first_ice', 2000)), len(h[(h.event == 'first_ice') & (h.year < 2000)]))
        self.assertLess(len(N.ice_thresholds(3414, 'first_ice', 2000)), n_all)

    def test_gfs_bias_needs_past_autumns(self):
        self.assertIsNone(N.gfs_bias('nizhneyansk', 2021))
        self.assertLess(N.gfs_bias('nizhneyansk', 2026), 0)  # GFS холоднее ERA5 на побережье

    def test_lorp_shuga_inside_interval(self):
        # Шуга 8 баллов у Нижнеянска с 05.10.2026 (LORP): начало ледовых явлений — не позже.
        f = N.navigation_end('Яна', ISSUE)
        self.assertLessEqual(f['q10'], date(2026, 10, 5))
        self.assertGreaterEqual(f['q90'], date(2026, 10, 5))


if __name__ == '__main__':
    unittest.main()
