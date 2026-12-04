from datetime import datetime,timezone
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from okno.northern_conditions import satellite,operation_capacities,refresh
from okno.northern_supply import load_scenario
from okno import flood_m2


class NorthernConditionsTests(unittest.TestCase):
    def test_future_processing_is_not_a_known_historical_m2_result(self):
        meta=dict(acquired_at='2023-05-16T00:00:00Z',product_generated_at='2023-05-16T01:00:00Z',
                  processed_at='2026-11-10T00:00:00Z')
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'manifest.json';path.write_text(json.dumps(meta))
            with patch.object(flood_m2,'available_runs',return_value=[path]),patch.object(flood_m2,'load_run',return_value=meta) as read:
                self.assertIsNone(satellite('2023-08-15'))
                read.assert_not_called()
                self.assertEqual(satellite('2026-12-04')[1],meta)

    def test_weather_from_a_different_terminal_is_rejected(self):
        with self.assertRaisesRegex(ValueError,'не соответствуют'):
            operation_capacities(load_scenario(),{},dict(nizhny_bestyakh=dict(latitude=0,longitude=0)))

    def test_missing_weather_never_manufactures_capacity(self):
        self.assertEqual(operation_capacities(load_scenario(),{},{}),{})

    def test_refresh_failure_preserves_last_good_weather(self):
        from okno import northern_conditions as C
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'weather_yakutsk.json';path.write_text('{"last_good":true}')
            with patch.object(C.observations,'refresh',side_effect=RuntimeError('offline')),patch.object(C.handling_wind,'fetch',side_effect=C.handling_wind.requests.Timeout):
                result=refresh(directory=directory)
            self.assertEqual(result['state'],'partial_or_unavailable')
            self.assertEqual(json.loads(path.read_text()),{'last_good':True})
            self.assertTrue(all(row['state']=='error' for row in result['sources']))


if __name__=='__main__':unittest.main()
