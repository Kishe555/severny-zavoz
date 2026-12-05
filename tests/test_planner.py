"""Проверки планировщика: прогноз меняет задачу, закрытия соблюдаются, груз не теряется, дефицит виден."""
from collections import defaultdict
from copy import deepcopy
from datetime import date, timedelta
import io
import unittest

import pandas as pd

from okno import navigation_forecast as NF
from okno import planner_io as PIO
from okno import planner_weekly as W
from okno import river_view as RV
from okno.northern_supply import capacities, compare, load_scenario, optimize
from okno.paths import DATA

EXP = DATA / 'northern_supply/experiments'
CACHE = {}


def scenario(name):
    return load_scenario(EXP / f'{name}.json')


def run(name):
    if name not in CACHE:
        CACHE[name] = compare(scenario(name))
    return CACHE[name]


class ScenarioTests(unittest.TestCase):
    def test_same_orders_tariffs_stocks_network(self):
        a, b, c = (scenario(k) for k in ('good', 'restricted', 'critical'))
        for key in ('orders', 'routes', 'nodes', 'inventory', 'as_of', 'base_date', 'horizon_days'):
            self.assertEqual(a[key], b[key], key)
            self.assertEqual(a[key], c[key], key)
        self.assertTrue(a['synthetic'])

    def test_good_is_complete_without_air(self):
        r = run('good')['proposal']
        self.assertEqual(r['status'], 'optimal')
        self.assertAlmostEqual(r['due_gap_t'], 0, places=3)
        self.assertAlmostEqual(r['air_t'], 0, places=3)
        self.assertEqual(W.explain(scenario('good'), run('good')), [])

    def test_restricted_changes_route_and_meets_deadlines(self):
        c = run('restricted')
        coal = [m for m in c['proposal']['movements'] if m['order_id'] == 'ETS-COAL-KUYGA']
        self.assertTrue(any(m['route_id'] == 'yana_lighter' for m in coal), 'смена маршрута: лихтеровка')
        self.assertLess(c['proposal']['due_gap_t'], c['baseline']['due_gap_t'])
        self.assertAlmostEqual(c['proposal']['due_gap_t'], 0, places=3)

    def test_waiting_when_stock_allows(self):
        """Ожидание: при достаточном запасе топливо в основном ждёт подъёма воды, авиация не нужна."""
        c = run('restricted')
        dt = [m for m in c['proposal']['movements'] if m['order_id'] == 'ETS-DT-BATAGAY']
        after = sum(m['quantity_t'] for m in dt if m['departure'] >= '2026-09-14')
        self.assertGreaterEqual(after / sum(m['quantity_t'] for m in dt), 0.8)
        stock = [r for r in c['proposal']['inventory'] if r['node'] == 'batagay' and r['cargo'] == 'diesel']
        self.assertTrue(all(r['backlog_t'] < 1e-6 for r in stock))
        self.assertAlmostEqual(c['proposal']['air_t'], 0, places=3)

    def test_critical_shows_priority_partial_alternatives_and_deficit(self):
        s, c = scenario('critical'), run('critical')
        p = c['proposal']
        self.assertEqual(p['status'], 'optimal_with_unavoidable_shortfall')
        self.assertGreater(p['due_gap_t'], 0)
        self.assertLess(p['due_gap_t'], c['baseline']['due_gap_t'])
        self.assertTrue(any(m['route_id'] == 'yana_lighter' for m in p['movements']))
        sf = W.shortfall(s, c)
        self.assertTrue(sf['deficit'] and sf['blockers'] and sf['resources'])
        self.assertGreater(c['baseline']['shortage_ton_days'], p['shortage_ton_days'], 'корректировка снимает дефицит у получателей')

    def test_critical_changes_paths_not_only_dates(self):
        """В критической ситуации корректировка меняет пути: лихтеры на обеих реках и авиация вместо Лены и моря."""
        from okno import plan_digest as D
        s, c = scenario('critical'), run('critical')
        used = lambda oid: set(D.used_routes(c['proposal'], oid))
        self.assertIn('air_chokurdakh', used('UGMS-CONT-CHOK'))
        self.assertIn('indigirka_lighter', used('IND-DT-BG'))
        self.assertIn('yana_lighter', used('ETS-COAL-KUYGA'))
        self.assertTrue(D.routes_changed(c))
        self.assertFalse(D.routes_changed(run('good')))
        dt = [m['departure'] for m in c['proposal']['movements'] if m['order_id'] == 'ETS-DT-BATAGAY']
        self.assertLess(min(dt), '2026-09-03', 'топливо Батагая уходит раньше плана, пока верхняя Яна открыта')
        changes = D.order_changes(s, c)
        self.assertTrue(changes['Что сделали'].str.contains('авиация вместо судов').any())
        md = D.report_md(s, c)
        for part in ('Что изменилось в условиях', 'Объяснение каждого изменения', 'Недельный план'):
            self.assertIn(part, md)
        self.assertIsNone(c['savings_rub'], 'неполный план не называется экономией')


class ConstraintTests(unittest.TestCase):
    def test_closed_segments_are_not_used(self):
        for name in ('good', 'restricted', 'critical'):
            p = run(name)['proposal']
            cap = {(a['route_id'], a['date']): a['capacity_t'] for a in p['capacity']}
            for m in p['movements']:
                self.assertGreater(cap[(m['route_id'], m['departure'])], 0, (name, m))
            self.assertFalse(any(m['route_id'] == 'winter_kuyga_batagay' for m in p['movements']),
                             'зимник не используется без официального открытия')

    def test_forecast_does_not_cancel_official_closure(self):
        s = scenario('critical')
        for d in ('2026-09-10', '2026-09-11', '2026-09-12'):
            s['calendar'].append(dict(route_id='yana_river', date=d, published_on='2026-08-31', kind='forecast',
                                      confirmed=True, closed=False, capacity_t=1200, depth_m=4.0, delay_days=0,
                                      source='Модель навигации: улучшение (проверка)'))
        _, audit = capacities(s)
        row = next(a for a in audit if a['route_id'] == 'yana_river' and a['date'] == '2026-09-10')
        self.assertEqual(row['capacity_t'], 0)
        self.assertIn('официальное', row['reason'])

    def test_capacity_and_travel_time_respected(self):
        for name in ('good', 'restricted', 'critical'):
            p = run(name)['proposal']
            audit = {(a['route_id'], a['date']): a for a in p['capacity']}
            used = defaultdict(float)
            for m in p['movements']:
                used[(m['route_id'], m['departure'])] += m['quantity_t']
                a = audit[(m['route_id'], m['departure'])]
                self.assertEqual((date.fromisoformat(m['arrival']) - date.fromisoformat(m['departure'])).days,
                                 a['duration_days'])
            for k, q in used.items():
                self.assertLessEqual(q, audit[k]['capacity_t'] + 1e-4, k)

    def test_storm_delay_extends_travel_time(self):
        p = run('restricted')['proposal']
        a = next(a for a in p['capacity'] if a['route_id'] == 'sea_indigirka' and a['date'] == '2026-09-05')
        self.assertEqual(a['duration_days'], 4 + 2)

    def test_cargo_neither_appears_nor_disappears(self):
        for name in ('good', 'restricted', 'critical'):
            self.assertLess(run(name)['proposal']['mass_balance_error_t'], 1e-3)
            self.assertLess(run(name)['baseline']['mass_balance_error_t'], 1e-3)

    def test_whole_trips_bound_loads(self):
        p = run('good')['proposal']
        self.assertIn('MILP', p['formulation'])
        trips = {(t['route_id'], t['departure']): t['trips'] for t in p['trips']}
        load = defaultdict(float)
        for m in p['movements']:
            if m['route_id'] == 'yana_upper':
                load[m['departure']] += m['quantity_t']
        for d, q in load.items():
            self.assertLessEqual(q, 600 * trips[('yana_upper', d)] + 1e-4)

    def test_executed_part_is_kept(self):
        s = scenario('restricted')
        s['execution'] = [dict(id='E1', order_id='IND-DT-BG', route_id='sea_indigirka', quantity_t=500,
                               departed_on='2026-08-29', expected_arrival_on='2026-09-02', arrived_on=None,
                               reported_on='2026-08-31', cost_rub=4_500_000)]
        r = optimize(s)
        self.assertEqual(len(r['locked_movements']), 1)
        sent = sum(m['quantity_t'] for m in r['movements'] if m['order_id'] == 'IND-DT-BG' and m['route_id'] == 'sea_indigirka')
        self.assertAlmostEqual(sent, 1000, places=3)
        self.assertEqual(r['sunk_cost_rub'], 4_500_000)

    def test_reproducible(self):
        a, b = compare(scenario('restricted')), compare(scenario('restricted'))
        self.assertEqual(a['calculation_hash'], b['calculation_hash'])
        self.assertAlmostEqual(a['proposal']['remaining_cost_rub'], b['proposal']['remaining_cost_rub'], places=0)

    def test_information_published_after_decision_is_ignored(self):
        s = scenario('good')
        s['calendar'].append(dict(route_id='yana_river', date='2026-09-10', published_on='2026-09-05', kind='official',
                                  confirmed=True, closed=True, capacity_t=0, depth_m=None, delay_days=0, source='позже'))
        _, audit = capacities(s)
        self.assertGreater(next(a for a in audit if a['route_id'] == 'yana_river' and a['date'] == '2026-09-10')['capacity_t'], 0)


class ForecastLinkTests(unittest.TestCase):
    def test_forecast_changes_constraints_and_result(self):
        s = scenario('restricted')
        low = deepcopy(s)
        low['calendar'] = [r for r in low['calendar'] if not (r['route_id'] == 'yana_river' and r['published_on'] == '2026-08-31')]
        for d in range(1, 30):
            day_ = (date(2026, 8, 31) + timedelta(days=d)).isoformat()
            low['calendar'].append(dict(route_id='yana_river', date=day_, published_on='2026-08-31', kind='forecast',
                                        confirmed=True, closed=False, capacity_t=1200, depth_m=2.5, delay_days=0,
                                        source='Модель навигации: мелко (проверка)'))
        cap = lambda sc: sum(a['capacity_t'] for a in capacities(sc)[1] if a['route_id'] == 'yana_river')
        self.assertLess(cap(low), cap(s))
        self.assertNotEqual(compare(low)['proposal']['movements'], run('restricted')['proposal']['movements'])

    def test_model_forecast_rows_are_forecast_kind_and_seasonal_beyond_horizon(self):
        s = RV.apply_model_forecast(scenario('good'))
        rows = [r for r in s['calendar'] if r['route_id'] == 'yana_river' and r['published_on'] == '2026-08-31']
        self.assertTrue(rows and all(r['kind'] == 'forecast' for r in rows))
        self.assertTrue(any('СЕЗОННЫЙ СЦЕНАРИЙ' in r['source'] for r in rows))
        self.assertTrue(any('по 10 % прогноза' in r['source'] for r in rows))

    def test_preseason_ice_forecast_is_not_reached(self):
        e = NF.navigation_end('Яна', date(2026, 8, 31))
        self.assertFalse(e['reached'])
        self.assertEqual(e['fdd_so_far'], 0)


class InputTests(unittest.TestCase):
    def book(self, s):
        return pd.read_excel(io.BytesIO(PIO.template_xlsx(s)), sheet_name=None, dtype=str)

    def test_xlsx_round_trip(self):
        s = scenario('good')
        out, errors, _ = PIO.build_scenario(s, self.book(s))
        self.assertEqual(errors, [])
        self.assertEqual(len(out['orders']), len(s['orders']))

    def test_errors_are_listed_by_row(self):
        s = scenario('good')
        book = self.book(s)
        book['Поставки'].loc[0, 'Масса, т'] = 'много'
        book['Плечи'].loc[0, 'Перевозка, руб./т·км'] = '4'
        out, errors, _ = PIO.build_scenario(s, book)
        self.assertIsNone(out)
        self.assertTrue(any('строка 2' in e and 'Масса' in e for e in errors))
        self.assertTrue(any('дважды' in e for e in errors))

    def test_tkm_and_weekly_units(self):
        s = scenario('good')
        book = self.book(s)
        book['Плечи'].loc[0, 'Перевозка, руб./т'] = ''
        book['Плечи'].loc[0, 'Перевозка, руб./т·км'] = '4'
        book['Плечи'].loc[0, 'Расстояние, км'] = '1500'
        book['Получатели'].loc[0, 'Потребление, т/сут'] = ''
        book['Получатели'].loc[0, 'Потребление, т/нед'] = '70'
        out, errors, _ = PIO.build_scenario(s, book)
        self.assertEqual(errors, [])
        self.assertEqual(out['routes'][0]['transport_rub_t'], 6000)
        self.assertEqual(out['inventory'][0]['daily_consumption_t'], 10)

    def test_procurement_total_is_not_a_tariff(self):
        s = scenario('good')
        book = self.book(s)
        book['Цены'] = pd.DataFrame([{'Что': 'Контейнеры Якутск — Чокурдах, весь лот', 'Значение': '923000', 'Единица': 'руб.',
                                      'Маршрут': 'Якутск — Чокурдах', 'НДС': 'не раскрыт', 'Состав услуг': 'не раскрыт',
                                      'Тип (тариф/итог закупки)': 'итог закупки', 'Источник': 'B2B.house', 'Дата': '2026-08-13'}])
        out, errors, warnings = PIO.build_scenario(s, book)
        self.assertEqual(errors, [])
        self.assertTrue(any('не пересчитывается' in w for w in warnings))


if __name__ == '__main__':
    unittest.main()


class EconomicsTests(unittest.TestCase):
    def test_savings_with_completion_cost(self):
        from okno import planner_weekly as W
        res = {}
        for k in ('good', 'restricted', 'critical'):
            s = load_scenario(EXP / f'{k}.json')
            c = compare(s)
            e = W.economics(s, c)
            res[k] = e
            self.assertTrue(e['deadlines_kept'], k)
            self.assertGreaterEqual(e['saved_rub'], -1, k)
            self.assertAlmostEqual(e['saved_rub'], e['plan_full_rub'] - e['proposal_full_rub'], places=3)
        self.assertLess(abs(res['good']['saved_rub']), 1)
        self.assertGreater(res['restricted']['saved_rub'], 0)
        self.assertIn('Сэкономлено', W.verdict(load_scenario(EXP / 'restricted.json'), compare(load_scenario(EXP / 'restricted.json'))))
