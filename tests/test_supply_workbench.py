"""Comparable service, explainable costs and the one-server upload contract."""
from copy import deepcopy
import os
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from map_server import create_app
from okno.northern_supply import compare
from okno.supply_economics import load_demo_case, planned_budget, cost_audit
from okno.supply_workbench import calculate


class EconomicsTests(unittest.TestCase):
    def test_routine_changes_conditions_not_tariffs_and_avoids_emergency_air(self):
        s=load_demo_case();stress=load_demo_case('stress')
        self.assertEqual(s['routes'],stress['routes'])
        self.assertEqual(s['nodes'],stress['nodes'])
        self.assertEqual(s['execution'],stress['execution'])
        result=compare(s)
        self.assertTrue(result['savings_eligible'])
        for key in ('baseline','proposal'):
            self.assertAlmostEqual(result[key]['delivered_t'],85,places=5)
            self.assertEqual(result[key]['air_t'],0)
            self.assertAlmostEqual(result[key]['mass_balance_error_t'],0,places=5)
        self.assertAlmostEqual(result['baseline']['remaining_cost_rub'],412566,places=2)
        self.assertAlmostEqual(result['proposal']['remaining_cost_rub'],403876,places=2)

    def test_nominal_budget_deducts_started_crossing_but_not_its_later_legs(self):
        # Manual budget: food30*(2350+4450), fuel50*2350,
        # medicine: remaining crossing3*3750 + road5*2250 + river5*4450.
        b=planned_budget(load_demo_case())
        self.assertEqual(b['remaining_transport_handling_rub'],366250)
        self.assertEqual(b['sunk_cost_rub'],7500)
        self.assertEqual(planned_budget(load_demo_case('stress'))['remaining_transport_handling_rub'],740250)

    def test_audit_reconciles_every_route_and_total_expenses(self):
        s=load_demo_case('stress');r=compare(s);audit=cost_audit(s,r)
        for key in ('baseline','proposal'):
            for name in ('transport','transfer'):
                self.assertAlmostEqual(sum(x[name+'_rub'] for x in audit[key]),r[key]['costs'][name],places=4)
            self.assertAlmostEqual(sum(r[key]['costs'].values()),r[key]['remaining_cost_rub'],places=4)
            self.assertAlmostEqual(r[key]['total_cost_rub'],r[key]['remaining_cost_rub']+7500,places=4)
        air=[x for x in audit['baseline'] if x['mode']=='air'][0]
        self.assertAlmostEqual(air['quantity_t'],35,places=5)
        self.assertAlmostEqual(air['transport_rub'],2_800_000,delta=.01)

    def test_stress_difference_is_sensitive_to_air_price(self):
        s=load_demo_case('stress');before=compare(s)
        s['routes'][-1]['transport_rub_t']=40_000
        after=compare(s)
        self.assertTrue(after['savings_eligible'])
        self.assertAlmostEqual(before['baseline']['remaining_cost_rub']-after['baseline']['remaining_cost_rub'],
                               before['baseline']['air_t']*40_000,places=2)
        self.assertAlmostEqual(before['proposal']['remaining_cost_rub'],after['proposal']['remaining_cost_rub'],places=2)

    def test_cheap_non_delivery_is_not_presented_as_savings(self):
        s=load_demo_case();s['calendar']=[]
        r=calculate({'scenario':s})
        self.assertIsNone(r['comparison']['savings_rub'])
        self.assertGreater(r['comparison']['proposal']['due_gap_t'],80)
        self.assertIn('не называется экономией',r['report'])


class WorkbenchAPITests(unittest.TestCase):
    def setUp(self):
        context=patch.dict(os.environ,OKNO_MAP_WEATHER_AUTO_REFRESH='0',OKNO_NAV_AUTO_REFRESH='0')
        context.start();self.addCleanup(context.stop)
        self.client=TestClient(create_app());self.client.__enter__();self.addCleanup(self.client.__exit__,None,None,None)

    def test_plan_and_map_are_on_one_server_and_upload_matches_python(self):
        self.assertEqual(self.client.get('/plan').status_code,200)
        self.assertIn('href="/plan"',self.client.get('/').text)
        cases=self.client.get('/api/planning/scenarios').json()['cases']
        self.assertEqual(cases[0]['id'],'routine')
        scenario=self.client.get('/api/planning/scenarios/routine').json()
        before=deepcopy(scenario)
        response=self.client.post('/api/planning/compare',json={'scenario':scenario})
        self.assertEqual(response.status_code,200,response.text)
        data=response.json()
        self.assertEqual(scenario,before)
        self.assertAlmostEqual(data['comparison']['proposal']['remaining_cost_rub'],403876,places=2)
        self.assertIn('Справочная смета',data['report'])
        self.assertIn('order_id',data['exports']['movements'])
        self.assertEqual(data['comparison']['conditions']['provenance']['weather'],'not_applied')

    def test_bad_upload_and_unexplained_m1_policy_are_rejected(self):
        for payload in (None,[],{'scenario':'text'},{'scenario':{}},
                        {'scenario':load_demo_case(),'use_m1':True,'threshold_cm':-30}):
            response=self.client.post('/api/planning/compare',json=payload)
            self.assertEqual(response.status_code,400,response.text)
        self.assertEqual(self.client.get('/api/planning/scenarios/unknown').status_code,404)
        response=self.client.post('/api/planning/compare',content=b' ' * 2_000_001)
        self.assertEqual(response.status_code,413)


if __name__=='__main__':unittest.main()
