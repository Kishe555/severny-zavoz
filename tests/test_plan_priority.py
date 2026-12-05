"""Выбор плана: 1-я категория → 2-я категория → стоимость; общая проверка любого варианта плана."""
from copy import deepcopy
import unittest

from okno import plan_priority as PP
from okno.northern_supply import compare, load_scenario
from okno.paths import DATA

EXP = DATA / 'northern_supply/experiments'
CACHE = {}


def case(name, **change):
    key = (name, tuple(sorted(change.items())))
    if key not in CACHE:
        s = load_scenario(EXP / f'{name}.json') if name in ('good', 'restricted', 'critical') else \
            load_scenario(DATA / f'northern_supply/{name}.json')
        s.update(change)
        CACHE[key] = s, compare(s)
    return CACHE[key]


def without(plan, order_ids):
    """Тот же план без рейсов указанных заявок; расходы на перевозку пересчитаны по тарифам."""
    out = deepcopy(plan)
    out['movements'] = [m for m in out['movements'] if m['order_id'] not in order_ids]
    return _recost(out, 0.)


def _recost(plan, extra_cost):
    s, _c = case('good')
    rates = {r['id']: r for r in s['routes']}
    plan['costs']['transport'] = sum(m['quantity_t'] * rates[m['route_id']]['transport_rub_t'] for m in plan['movements'])
    plan['costs']['transfer'] = sum(m['quantity_t'] * (0. if rates[m['route_id']].get('handling_included') else
                                                       rates[m['route_id']]['transfer_rub_t']) for m in plan['movements'])
    plan['costs']['storage'] = plan['costs'].get('storage', 0.) + extra_cost
    return plan


class PriorityTests(unittest.TestCase):
    def test_3_rub_plan_with_almost_no_delivery_loses(self):
        s, c = case('good')
        cheap = dict(movements=[], locked_movements=[], costs={'storage': 3.},
                     # источник плана заявляет «всё доставлено» — проверка не верит итогам, считает по рейсам
                     orders=[dict(o, delivered_t=o['quantity_t'], on_time_t=o['quantity_t']) for o in c['proposal']['orders']])
        e_cheap = PP.evaluate(s, cheap, 'План за 3 ₽')
        e_full = PP.evaluate(s, c['proposal'], 'Корректировка')
        self.assertEqual(e_cheap['cost']['rub'], 3.)
        self.assertLess(e_cheap['coverage']['1']['covered_t'], 100)          # почти ничего не доставлено
        self.assertTrue(e_full['coverage']['1']['closed'])
        best, why = PP.select([e_cheap, e_full])
        self.assertIs(best, e_full)
        self.assertIn('1-й категории', why)
        saving, note = PP.comparable_savings(e_full, e_cheap)
        self.assertIsNone(saving)                                            # 3 ₽ — не «экономия»
        self.assertIn('различается', note)

    def test_with_category_1_closed_better_category_2_wins(self):
        s, c = case('good')
        second = [o['id'] for o in s['orders'] if o['priority'] == 2]
        self.assertTrue(second)
        full = PP.evaluate(s, c['proposal'], 'полный')
        no_second = PP.evaluate(s, without(c['proposal'], set(second)), 'без 2-й категории')
        self.assertTrue(no_second['coverage']['1']['closed'])
        self.assertLess(no_second['cost']['rub'], full['cost']['rub'])     # дешевле, но хуже по 2-й категории
        best, why = PP.select([no_second, full])
        self.assertIs(best, full)
        self.assertIn('2-й категории', why)

    def test_equal_coverage_cheaper_wins(self):
        s, c = case('good')
        a = PP.evaluate(s, c['proposal'], 'дешёвый')
        b = PP.evaluate(s, _recost(deepcopy(c['proposal']), 1_000_000.), 'дорогой')
        best, why = PP.select([b, a])
        self.assertIs(best, a)
        self.assertIn('дешевле', why)
        saving, _ = PP.comparable_savings(b, a)
        self.assertAlmostEqual(saving, 1_000_000., delta=1.)

    def test_scarcity_shows_undelivered_category_1(self):
        s, c = case('critical')
        ev = c['evaluation']
        p1 = ev['proposal']['coverage']['1']
        self.assertFalse(p1['closed'])
        self.assertGreater(p1['missing_t'], 1000)
        self.assertEqual(c['proposal']['status'], 'optimal_with_unavoidable_shortfall')
        first = [x for x in ev['shortfalls'] if x['priority'] == 1]
        self.assertTrue(first)
        for x in first:                     # что, куда, сколько и почему
            self.assertTrue(x['cargo'] and x['destination'] and x['reason'])
            self.assertGreater(x['missing_t'], 0)
        self.assertAlmostEqual(sum(x['missing_t'] for x in first), p1['missing_t'], delta=1e-3)
        self.assertIsNone(c['savings_rub'])

    def test_optimizer_never_returns_idle_plan_when_delivery_possible(self):
        # Короткий горизонт: сроки позже горизонта. Раньше М3 ничего не возил и выглядел дешёвым.
        s, c = case('yana_2026', horizon_days=7)
        ev = c['evaluation']
        self.assertGreater(ev['proposal']['coverage']['1']['covered_t'], 1000)
        self.assertGreaterEqual(ev['proposal']['coverage']['1']['covered_t'], ev['baseline']['coverage']['1']['covered_t'])
        self.assertTrue(any('позже конца горизонта' in x['reason'] for x in ev['shortfalls']))

    def test_category_1_is_not_traded_for_category_2(self):
        s, c = case('yana_2026')
        ev = c['evaluation']
        self.assertGreater(ev['proposal']['coverage']['1']['covered_t'], ev['baseline']['coverage']['1']['covered_t'])
        self.assertEqual(ev['chosen'], 'Корректировка')

    def test_missing_tariff_makes_cost_unknown(self):
        s, c = case('good')
        s = deepcopy(s)
        used = c['proposal']['movements'][0]['route_id']
        for r in s['routes']:
            if r['id'] == used:
                r['transport_rub_t'] = None
        cost = PP.plan_cost(s, c['proposal'])
        self.assertIsNone(cost['rub'])
        self.assertTrue(cost['missing_tariffs'])

    def test_invalid_plan_is_rejected(self):
        s, c = case('good')
        bad = deepcopy(c['proposal'])
        bad['movements'][0]['quantity_t'] = 10 ** 7
        with self.assertRaises(PP.PlanError):
            PP.evaluate(s, bad, 'перегруз')
        bad = deepcopy(c['proposal'])
        bad['movements'][0]['route_id'] = 'nowhere'
        with self.assertRaises(PP.PlanError):
            PP.evaluate(s, bad, 'неизвестное плечо')

    def test_reported_costs_must_match_trips(self):
        s, c = case('good')
        bad = deepcopy(c['proposal'])
        bad['costs']['transport'] = 3.
        with self.assertRaises(PP.PlanError):
            PP.evaluate(s, bad, 'стоимость не по рейсам')


if __name__ == '__main__':
    unittest.main()
