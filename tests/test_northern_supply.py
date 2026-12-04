"""Business invariants: mass, shared capacities, priorities, causality and audit."""
from copy import deepcopy
from datetime import timedelta
import json
from pathlib import Path
import tempfile
import unittest

from okno.northern_supply import load_scenario,compare,optimize,capacities,prepare_state,day,validate
from okno.northern_supply_io import csv_bytes,parse_table,TABLE_FIELDS,merge_tables,save_decision


def tiny():
    s=load_scenario();s['nodes']=deepcopy(s['nodes'][:2]);s['routes']=[deepcopy(s['routes'][2])]
    for n in s['nodes']:
        n.update(storage_capacity_t=1000,handling_capacity_t_day=1000,holding_rub_t_day=1,idle_rub_t_day=0)
    s['nodes'][0]['holding_rub_t_day']=2
    r=s['routes'][0];r.update(capacity_t_day=1,transport_rub_t=1,transfer_rub_t=0,mode='road')
    s['orders']=[dict(id='A',cargo='food',cargo_name='Груз',quantity_t=2,origin=r['origin'],destination=r['destination'],
                     release_on=s['base_date'],due_on='2023-08-18',priority=1,planned_departure='2023-08-16',
                     planned_route=[r['id']],emergency_routes=[],change_rub_t=0)]
    s['inventory']=[dict(node=r['destination'],cargo='food',initial_t=0,daily_consumption_t=0,priority=1,safety_stock_t=0)]
    s['horizon_days']=3;s['execution']=[]
    s['calendar']=[dict(route_id=r['id'],date=f'2023-08-{d}',published_on=s['base_date'],confirmed=True,closed=False,
                        capacity_t=1,depth_m=None,source='synthetic') for d in (16,17,18)]
    return s


class NorthernSupplyTests(unittest.TestCase):
    def test_tiny_independent_cost_and_mass(self):
        p=optimize(tiny())
        self.assertAlmostEqual(p['delivered_t'],2,places=5)
        # Two one-ton trips (2), one upstream ton-day (2), three destination ton-days (3).
        self.assertAlmostEqual(p['remaining_cost_rub'],7,places=4)
        self.assertAlmostEqual(p['mass_balance_error_t'],0,places=6)

    def test_shared_capacity_and_strict_critical_priority(self):
        s=tiny();s['orders'][0]['quantity_t']=3
        second={**s['orders'][0],'id':'B','quantity_t':3,'priority':2}
        s['orders'].append(second)
        p=optimize(s);a,b=p['orders']
        self.assertAlmostEqual(a['delivered_t'],2,places=5)
        self.assertAlmostEqual(b['delivered_t'],0,places=5)
        self.assertAlmostEqual(sum(x['quantity_t'] for x in p['movements']),2,places=5)
        self.assertEqual(p['status'],'optimal_with_unavoidable_shortfall')

    def test_incomplete_service_is_not_savings(self):
        s=tiny();s['orders'][0]['quantity_t']=10
        result=compare(s)
        self.assertIsNone(result['savings_rub'])
        self.assertFalse(result['savings_eligible'])
        self.assertAlmostEqual(result['proposal']['due_gap_t'],8,places=5)

    def test_analysis_hash_distinguishes_disabled_weather_from_unknown_weather(self):
        s=tiny()
        self.assertNotEqual(compare(s)['calculation_hash'],compare(s,weather_capacity={})['calculation_hash'])

    def test_deficit_does_not_disappear_when_horizon_ends(self):
        s=tiny();s['orders'][0]['quantity_t']=1
        s['inventory'][0]['daily_consumption_t']=2
        for row in s['calendar']:row['closed']=True
        p=optimize(s)
        self.assertAlmostEqual(p['inventory'][-1]['backlog_t'],6,places=5)
        self.assertAlmostEqual(p['shortage_ton_days'],12,places=5)

    def test_unknown_calendar_is_not_permission(self):
        s=tiny();s['calendar']=[]
        self.assertAlmostEqual(optimize(s)['delivered_t'],0,places=5)

    def test_depth_caps_partial_loading_independently_of_gauge(self):
        s=tiny();r=s['routes'][0]
        r.update(mode='river',empty_draft_m=.7,loaded_draft_m=1.4,under_keel_m=.2,capacity_t_day=10)
        for row in s['calendar']:row.update(depth_m=1.25,capacity_t=10)
        cap,_=capacities(s)
        self.assertAlmostEqual(cap[(r['id'],day('2023-08-16'))],5)
        for row in s['calendar']:row['depth_m']=None
        self.assertAlmostEqual(optimize(s)['delivered_t'],0,places=5)

    def test_forecast_does_not_create_permits_or_extend_its_horizon(self):
        s=tiny();s['routes'][0].update(mode='river',empty_draft_m=.7,loaded_draft_m=1.4,under_keel_m=.2)
        for row in s['calendar']:row.update(depth_m=2)
        policy=dict(threshold_cm=-30,lower_cm={})
        self.assertAlmostEqual(optimize(s,level_policy=policy)['delivered_t'],0,places=5)
        s['calendar']=[];policy['lower_cm']={'2023-08-16':100}
        self.assertAlmostEqual(optimize(s,level_policy=policy)['delivered_t'],0,places=5)

    def test_future_calendar_revision_cannot_change_earlier_decision(self):
        s=tiny();before=optimize(s)
        future=[{**r,'published_on':'2023-08-16','closed':True} for r in s['calendar']]
        s['calendar']+=future;after=optimize(s)
        self.assertAlmostEqual(before['remaining_cost_rub'],after['remaining_cost_rub'])
        self.assertEqual(before['movements'],after['movements'])

    def test_departed_cargo_is_locked_and_sunk_cost_is_preserved(self):
        s=load_scenario();p=optimize(s)
        self.assertEqual(p['locked_movements'][0]['quantity_t'],2)
        self.assertEqual(p['sunk_cost_rub'],7500)
        self.assertTrue(all(x['departure']>s['as_of'] for x in p['movements']))
        self.assertAlmostEqual(p['mass_balance_error_t'],0,places=6)
        self.assertAlmostEqual(p['delivered_t'],85,places=5)

    def test_replanning_requires_actual_arrival_or_updated_eta(self):
        s=load_scenario();s['as_of']='2023-08-16'
        with self.assertRaisesRegex(ValueError,'Подтвердите прибытие'):prepare_state(s)
        s['execution'][0].update(arrived_on='2023-08-16',reported_on='2023-08-16')
        state=prepare_state(s)
        self.assertAlmostEqual(state['freight'][('MED-01','yakutsk')],2)
        self.assertEqual(state['locked'],[])
        self.assertAlmostEqual(optimize(s)['mass_balance_error_t'],0,places=5)

    def test_historical_late_delivery_does_not_become_on_time(self):
        s=tiny();s['orders'][0]['due_on']='2023-08-14';s['orders'][0]['release_on']='2023-08-12'
        s['execution']=[dict(id='E',order_id='A',route_id='crossing',quantity_t=1,departed_on='2023-08-13',
                            expected_arrival_on='2023-08-15',arrived_on='2023-08-15',reported_on='2023-08-15',cost_rub=1)]
        p=optimize(s)
        self.assertEqual(p['orders'][0]['on_time_t'],0)
        self.assertAlmostEqual(p['orders'][0]['due_gap_t'],2,places=5)

    def test_expensive_revision_keeps_feasible_agreed_date(self):
        s=tiny();o=s['orders'][0];o.update(quantity_t=1,planned_departure='2023-08-17',change_rub_t=10000)
        p=optimize(s)
        self.assertEqual(p['movements'][0]['departure'],'2023-08-17')
        self.assertAlmostEqual(p['costs']['revision'],0)

    def test_rejects_nonfinite_negative_or_disconnected_input(self):
        for value in (float('nan'),float('inf'),-1,True):
            s=tiny();s['orders'][0]['quantity_t']=value
            with self.assertRaises(ValueError):validate(s)
        s=tiny();s['orders'][0]['planned_route']=['missing']
        with self.assertRaises(ValueError):validate(s)

    def test_csv_roundtrip_and_bad_boolean(self):
        s=load_scenario()
        for kind in TABLE_FIELDS:
            raw=csv_bytes(s[kind],TABLE_FIELDS[kind])
            self.assertEqual(parse_table(raw,kind),s[kind])
        raw=csv_bytes(s['calendar'],TABLE_FIELDS['calendar']).replace(b'True',b'unknown',1)
        with self.assertRaises(ValueError):parse_table(raw,'calendar')

    def test_saving_decision_does_not_turn_proposal_into_fact(self):
        s=tiny();original=deepcopy(s['execution']);r=compare(s)
        with tempfile.TemporaryDirectory() as directory:
            identifier=save_decision(s,r,'test',directory=directory)
            saved=json.loads((Path(directory)/f'{identifier}.json').read_text())
            self.assertEqual(saved['status'],'selected_for_coordination')
            self.assertEqual(s['execution'],original)
            self.assertEqual(saved['result']['calculation_hash'],r['calculation_hash'])
            s['orders'][0]['quantity_t']=3
            with self.assertRaisesRegex(ValueError,'Данные изменились'):save_decision(s,r,'',directory=directory)


if __name__=='__main__':unittest.main()
