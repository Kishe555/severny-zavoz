"""Сценарий «Яна и Индигирка 2026»: воспроизводимость, причинность, приоритеты."""
from copy import deepcopy
from datetime import date
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'scripts'))

import build_yana_2026 as builder
from okno.northern_supply import capacities, compare, load_scenario, validate

PATH = ROOT/'data/northern_supply/yana_2026.json'


def cap(scenario, route_id, when):
    result, _ = capacities(scenario)
    return result[(route_id, date.fromisoformat(when))]


class Yana2026Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.s = load_scenario(PATH)
        cls.result = compare(cls.s)

    def test_saved_file_matches_builder(self):
        self.assertEqual(json.loads(PATH.read_text(encoding='utf-8')), builder.build())

    def test_synthetic_parts_are_marked_and_sources_resolve(self):
        self.assertTrue(self.s['synthetic'])
        ids = {s['id'] for s in self.s['sources']}
        for row in self.s['calendar']:
            self.assertTrue(row['source'].strip())
            ok = ('СИНТЕТИЧЕСКОЕ' in row['source'] or row['source'].startswith('Модель навигации')
                  or any(i in row['source'] for i in ids))
            self.assertTrue(ok, row['source'])
        for item in self.s['orders']+self.s['inventory']:
            self.assertIn('СИНТЕТИЧЕСКОЕ', item['basis'])

    def test_rift_depths_come_from_forecast_and_state_assumption(self):
        rows = [r for r in self.s['calendar'] if r['route_id'] == 'yana_river' and r['published_on'] == '2026-09-20']
        self.assertEqual(len(rows), 21)
        for r in rows:
            self.assertIn('ДОПУЩЕНИЕ', r['source'])
            self.assertIn('GloFAS', r['source'])
        depths = [r['depth_m'] for r in rows]
        self.assertGreater(depths[0], 3.1)   # 21.09 большие суда ещё идут в полную загрузку
        self.assertLess(depths[7], 3.1)      # к 28.09 прогноз уводит перекат ниже осадки 2,9 + 0,2 м

    def test_real_fleet_draft_and_air_tariff(self):
        routes = {r['id']: r for r in self.s['routes']}
        for rid in ('sea_yana', 'yana_river', 'sea_indigirka', 'indigirka_river'):
            self.assertEqual((routes[rid]['empty_draft_m'], routes[rid]['loaded_draft_m']), (2.2, 2.9))
        self.assertEqual(routes['air_kuyga']['transport_rub_t'], 280000)

    def test_later_publications_do_not_change_decision(self):
        early = deepcopy(self.s)
        early['calendar'] = [r for r in early['calendar'] if r['published_on'] <= early['as_of']]
        same = compare(validate(early))
        for variant in ('baseline', 'proposal'):
            self.assertAlmostEqual(same[variant]['remaining_cost_rub'], self.result[variant]['remaining_cost_rub'], places=3)
            self.assertAlmostEqual(same[variant]['due_gap_t'], self.result[variant]['due_gap_t'], places=5)

    def test_published_events_change_capacity_only_after_publication(self):
        # S09 (22.09): бар Яны закрывается с 30.09, а не с 01.10. Отправка 28.09 идёт через 30.09.
        def reason(scenario):
            _, audit = capacities(scenario)
            return next(r['reason'] for r in audit if r['route_id'] == 'sea_yana' and r['date'] == '2026-09-28')
        self.assertNotIn('Закрытие', reason(self.s))
        later = deepcopy(self.s); later['as_of'] = '2026-09-22'
        self.assertIn('Закрытие', reason(later))
        # LORP (05.10): шуга у Нижнеянска закрывает Яну; на 20.09 это ещё не опубликовано.
        def lorp(scenario):
            _, audit = capacities(scenario)
            return [r for r in audit if r['route_id'] == 'yana_lighter' and 'LORP' in r['source']]
        self.assertEqual(lorp(self.s), [])
        frozen = deepcopy(self.s); frozen['as_of'] = '2026-10-05'; frozen['horizon_days'] = 10
        self.assertTrue(lorp(frozen))
        self.assertEqual(cap(frozen, 'yana_lighter', '2026-10-06'), 0)

    def test_newer_forecast_replaces_older_one(self):
        def depth(scenario, when):
            as_of = scenario['as_of']
            rows = [r for r in scenario['calendar'] if r['route_id'] == 'yana_river' and r['date'] == when
                    and r['published_on'] <= as_of]
            return max(rows, key=lambda r: r['published_on'])
        later = deepcopy(self.s); later['as_of'] = '2026-09-25'
        self.assertEqual(depth(self.s, '2026-09-30')['published_on'], '2026-09-20')
        self.assertEqual(depth(later, '2026-09-30')['published_on'], '2026-09-25')

    def test_shallow_water_cuts_big_ships_but_not_lighters(self):
        # 26.09: плечо 2 суток, прогноз глубины ниже 3,1 м — большие суда идут с недогрузом.
        self.assertLess(cap(self.s, 'yana_river', '2026-09-26'), 0.5*1200)
        self.assertEqual(cap(self.s, 'yana_lighter', '2026-09-26'), 400)

    def test_correction_delivers_more_critical_cargo_and_keeps_balance(self):
        base, prop = self.result['baseline'], self.result['proposal']
        for variant in (base, prop):
            self.assertLess(variant['mass_balance_error_t'], 1e-5)
        self.assertLess(prop['service']['critical_due_gap_t'], base['service']['critical_due_gap_t']-1000)
        self.assertIsNone(self.result['savings_rub'])  # сервис разный: экономию не показываем

    def test_category_two_never_takes_capacity_from_category_one(self):
        prop = {o['order_id']: o for o in self.result['proposal']['orders']}
        self.assertLess(prop['YANA-BUILD']['on_time_t'], 1)  # погрешность LP, не тонны
        self.assertGreater(prop['YANA-FUEL']['on_time_t'], 0)


if __name__ == '__main__':
    unittest.main()
