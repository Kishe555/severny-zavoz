import copy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from map_server import create_app, load_network
from okno import navigation as N
from okno.flood_store import atomic_json

NOW = datetime(2026, 12, 5, 6, tzinfo=timezone.utc)
NETWORK = dict(points=[], routes=[dict(id="ab", mode="water"), dict(id="air", mode="air")])


def catalogue():
    return dict(checked_at=NOW.isoformat(), sources=[dict(id="plan", title="Fixture plan", kind="test",
        url="https://example.org/plan", available_at="2026-01-01T00:00:00+00:00")],
        sections=[dict(id=key, name=key, river="Fixture river", calendar=[dict(
            year=2026, opens="2026-06-01", closes="2026-10-01", reference_depth_m=9., source_id="plan")])
                  for key in ("s1", "s2")],
        route_bindings=dict(ab=dict(section_ids=["s1", "s2"], coverage="reference_only")), notices=[])


def condition(key="s1", depth=2., **kwargs):
    return dict(section_id=key, depth_m=depth, observed_at="2026-07-01T00:00:00+00:00",
        available_at="2026-07-01T01:00:00+00:00", valid_from="2026-07-02T00:00:00+00:00",
        valid_until="2026-07-05T00:00:00+00:00", evidence="operator", source_url="https://example.org/depth", **kwargs)


def request(**changes):
    value=dict(route_id="ab", as_of="2026-07-01", departure_at="2026-07-02T09:00:00+09:00",
               travel_hours=24, draft_m=1.3, ukc_m=.2, conditions=[condition(), condition("s2")])
    value.update(changes)
    return value


class PassageTests(unittest.TestCase):
    def check(self, value=None, cat=None):
        return N.check_voyage(NETWORK, cat or catalogue(), value or request(), now=NOW)

    def test_reference_network_never_claims_full_permission_even_with_depths(self):
        r=self.check()
        self.assertEqual(r["status"], "in_plan")
        self.assertEqual(r["risk"], "unknown")
        self.assertFalse(r["permit_confirmed"])
        self.assertTrue(all(s["sufficient"] for s in r["sections"]))

    def test_planned_gabarit_cannot_replace_channel_depth(self):
        r=self.check(request(conditions=[]))
        self.assertEqual(r["sections"][0]["calendar"]["reference_depth_m"], 9.)
        self.assertIsNone(r["sections"][0]["depth"]["depth_m"])
        self.assertEqual(r["risk"], "unknown")

    def test_loaded_draft_plus_reserve_is_checked_on_every_section(self):
        r=self.check(request(conditions=[condition(),condition("s2", 1.4)]))
        self.assertEqual(r["status"], "shallow")
        self.assertAlmostEqual(r["required_depth_m"], 1.5)
        self.assertEqual(r["risk"], "high")

    def test_unknown_depth_on_one_section_is_not_an_unlimited_passage(self):
        r=self.check(request(conditions=[condition()]))
        self.assertFalse(r["sections"][1]["depth"]["known"])
        self.assertEqual(r["risk"], "unknown")

    def test_equal_depth_is_not_rejected_due_to_binary_float_rounding(self):
        r=self.check(request(draft_m=.1,ukc_m=.2,conditions=[condition(depth=.3),condition('s2',.3)]))
        self.assertTrue(all(s['sufficient'] for s in r['sections']))

    def test_future_revision_does_not_change_a_previous_decision(self):
        future=condition("s2", .2);future["available_at"]="2026-07-03T00:00:00+00:00"
        base=self.check()
        r=self.check(request(conditions=request()["conditions"]+[future]))
        self.assertEqual(r["status"], base["status"])
        self.assertEqual(r["sections"][1]["depth"],base["sections"][1]["depth"])

    def test_depths_must_cover_the_return_as_well_as_delivery(self):
        r=self.check(request(return_hours=72))
        self.assertFalse(r["sections"][0]["depth"]["known"])
        self.assertEqual(r["sections"][0]["depth"]["coverage"], "short")

    def test_gap_between_depth_windows_is_explicit(self):
        first=condition();first["valid_until"]="2026-07-02T12:00:00+00:00"
        second=condition();second["valid_from"]="2026-07-02T13:00:00+00:00"
        r=self.check(request(conditions=[first,second,condition("s2")]))
        self.assertEqual(r["sections"][0]["depth"]["coverage"], "gap")

    def test_conflicting_overlapping_depths_use_the_conservative_minimum(self):
        r=self.check(request(conditions=[condition(),condition(depth=1.),condition("s2")]))
        self.assertEqual(r["sections"][0]["depth"]["depth_m"],1.)
        self.assertEqual(r["status"],"shallow")

    def test_entire_voyage_must_finish_before_the_closing_date(self):
        r=self.check(request(departure_at="2026-09-30T12:00:00+09:00",travel_hours=24,conditions=[]))
        self.assertEqual(r["status"], "outside_plan")
        self.assertEqual(r["planned_window"]["closes"], "2026-10-01")
        self.assertIsNotNone(r["latest_departure_at"])

    def test_a_2026_calendar_does_not_open_navigation_in_2027(self):
        r=self.check(request(departure_at="2027-07-02T09:00:00+09:00",conditions=[]))
        self.assertIsNone(r["planned_window"])
        self.assertEqual(r["status"], "unknown")

    def test_a_plan_unavailable_at_the_decision_is_excluded(self):
        c=catalogue();c["sources"][0]["available_at"]="2026-07-03T00:00:00+00:00"
        self.assertIsNone(self.check(cat=c)["planned_window"])

    def test_late_publication_is_not_a_September_warning(self):
        c=catalogue()
        c["sources"].append(dict(id="news", title="late notice",url="https://example.org/notice",available_at="2026-10-19T00:00:00+00:00"))
        c["notices"]=[dict(id="closed",section_ids=["s1"],starts="2026-07-01",ends="2026-12-31",kind="navigation_aids_closed",source_id="news",text="aids removed")]
        self.assertEqual(self.check(cat=c)["notices"],[])
        value=request(as_of="2026-11-01")
        self.assertEqual(self.check(value,c)["status"],"aids_closed")

    def test_numeric_unknown_draft_restriction_is_never_an_open_permit(self):
        c=catalogue();c["notices"]=[dict(id="limit",section_ids=["s1"],starts="2026-07-01",ends="2026-08-01",kind="draft_restriction",max_draft_m=None,source_id="plan",text="limit unknown")]
        r=self.check(cat=c)
        self.assertEqual(r["status"],"restricted")
        self.assertEqual(r["risk"],"watch")

    def test_deadline_and_potential_tonnage_do_not_become_a_fact_of_shortage(self):
        r=self.check(request(deadline_at="2026-07-02T18:00:00+09:00",tonnes=30))
        self.assertEqual(r["late_by_hours"],15)
        self.assertEqual(r["status"],"late")
        self.assertEqual(r["passage_status"],"in_plan")
        self.assertEqual(r["potential_affected_t"],30)
        self.assertIn("не факт недопоставки",r["risk_notice"])

    def test_without_travel_time_there_is_no_eta(self):
        r=self.check(request(travel_hours=None))
        self.assertIsNone(r["arrival_at"])
        self.assertEqual(r["risk"],"unknown")

    def test_bad_units_dates_and_numbers_are_rejected(self):
        for changes in [dict(draft_m=0),dict(ukc_m=-1),dict(travel_hours=float('nan')),
                        dict(tonnes=-3),dict(as_of=42),dict(departure_at="2026-07-01T10:00"),
                        dict(conditions=[condition("unknown")]),dict(return_hours=3,travel_hours=None)]:
            with self.subTest(changes=changes),self.assertRaises(ValueError):
                self.check(request(**changes))


class IntegrationAndModelTests(unittest.TestCase):
    def test_demo_is_labeled_and_shows_both_shallow_and_feasible_conditions(self):
        s=N.NavigationService(load_network,clock=lambda:NOW)
        args=dict(as_of="2023-08-15",demo=True,departure_at="2023-08-16T09:00:00+09:00",travel_hours=24,draft_m=1.3,ukc_m=.2)
        r=s.check(dict(route_id="lena-zhatay-sangar",**args))
        self.assertEqual(r["status"],"shallow")
        self.assertEqual(r["scenario"],"synthetic_demo")
        r=s.check(dict(route_id="lena-yakutsk-zhatay",**args))
        self.assertEqual(r["status"],"conditional")
        self.assertFalse(r["permit_confirmed"])

    def test_synthetic_conditions_cannot_silently_enter_live_mode(self):
        value=request();value["conditions"][0]["evidence"]="synthetic"
        with self.assertRaises(ValueError):N.check_voyage(NETWORK,catalogue(),value,now=NOW)
        s=N.NavigationService(load_network,clock=lambda:NOW)
        with self.assertRaises(ValueError):s.check(dict(route_id="lena-yakutsk-zhatay",demo=True,as_of="2026-07-01"))
        with self.assertRaises(ValueError):s.check(dict(route_id="lena-yakutsk-zhatay",demo="false"))

    def test_real_archived_low_water_model_is_reused_and_ice_training_year_is_guarded(self):
        context=N.model_context("2023-08-15",2023,("test-summer",))
        self.assertEqual(context["low_water"]["status"],"available")
        self.assertEqual(len(context["low_water"]["rows"]),7)
        self.assertEqual(context["low_water"]["meta"]["gauge_code"],"3045")
        context=N.model_context("2023-04-15",2023,("test-training",))
        self.assertEqual(context["ice_model"]["status"],"training_overlap")

    def test_spring_ice_model_is_not_called_a_vessel_opening_date(self):
        context=N.model_context("2026-04-15",2026,("test-spring",))
        r=context["ice_model"]
        self.assertEqual(r["status"],"available")
        self.assertEqual(r["event"],"spring_ice_breakup")
        self.assertLessEqual(r["early"],r["median"])
        self.assertLessEqual(r["median"],r["late"])
        self.assertLess(r["training_last_hydro_year"],2026)
        self.assertIn("подтверждаются отдельно",r["notice"])

    def test_ice_calendar_does_not_use_later_seasons(self):
        c=N.model_context("2023-08-15",2023,("test-calendar",))
        for r in c["ice_calendar"].values():
            self.assertLess(r["last_observation"],"2023-01-01")
            self.assertEqual(r["n"],10)

    def test_api_handles_missing_data_and_rejects_bad_requests(self):
        with tempfile.TemporaryDirectory() as d,patch.dict("os.environ",{"OKNO_MAP_WEATHER_AUTO_REFRESH":"0","OKNO_NAV_AUTO_REFRESH":"0"}):
            nav=N.NavigationService(load_network,directory=d,clock=lambda:NOW)
            with TestClient(create_app(navigation=nav)) as client:
                r=client.get('/api/navigation');self.assertEqual(r.status_code,200)
                self.assertEqual(len(r.json()['routes']),33)
                self.assertEqual(client.post('/api/navigation/check',json={"route_id":"missing"}).status_code,400)
                self.assertEqual(client.get('/api/navigation?as_of=2030-01-01').status_code,400)
                args=dict(route_id='lena-zhatay-sangar',as_of='2023-08-15',demo=True,
                          departure_at='2023-08-16T09:00:00+09:00',travel_hours=24,draft_m=1.3,ukc_m=.2)
                self.assertEqual(client.post('/api/navigation/check',json=args).json()['status'],'shallow')

    def test_refresh_failure_preserves_previous_observations_and_backs_off(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'levels/lena_yakutsk.json';atomic_json(path,{'records':[{'id':'kept'}]})
            before=path.read_bytes();calls=[]
            def failing(*args,**kwargs):calls.append(1);raise RuntimeError('offline')
            s=N.NavigationService(load_network,directory=d,clock=lambda:NOW,refresh_function=failing)
            self.assertEqual(s.refresh()['state'],'error')
            self.assertEqual(s.refresh()['state'],'cached')
            self.assertEqual(len(calls),1)
            self.assertEqual(path.read_bytes(),before)

    def test_start_is_idempotent_and_stop_releases_scheduler(self):
        with tempfile.TemporaryDirectory() as d:
            s=N.NavigationService(load_network,directory=d,clock=lambda:NOW)
            entered=threading.Event()
            s.request_refresh=lambda *args,**kwargs:entered.set()
            s.start();first=s._scheduler;s.start()
            self.assertTrue(entered.wait(2))
            self.assertIs(s._scheduler,first)
            s.stop();self.assertFalse(first.is_alive())


if __name__ == '__main__':unittest.main()
