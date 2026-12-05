"""Граф участков Яны и Индигирки: состояния рёбер на дату решения."""
import json
import unittest

from okno import river_graph as G
from okno.paths import DATA


def scenario(as_of):
    s = json.loads((DATA / 'northern_supply/yana_2026.json').read_text(encoding='utf-8'))
    s['as_of'] = as_of
    return s


class RiverGraphTests(unittest.TestCase):
    def states(self, as_of):
        return {e['id']: e['status'] for e in G.graph(scenario(as_of))['edges']}

    def test_all_edges_have_known_status_and_registry_sections(self):
        g = G.graph(scenario('2026-09-20'))
        self.assertEqual({e['id'] for e in g['edges']},
                         {'lena_down', 'sea_yana', 'yana_river', 'sea_indigirka', 'indigirka_river'})
        for e in g['edges']:
            self.assertIn(e['status'], G.STATUS)
            self.assertTrue(e['sections_named'])

    def test_bars_close_by_published_date_and_rivers_shoal(self):
        self.assertEqual(self.states('2026-09-20')['sea_yana'], 'проходимо')
        self.assertEqual(self.states('2026-09-25')['sea_yana'], 'закрывается')
        late = self.states('2026-10-01')
        self.assertEqual(late['sea_yana'], 'закрыто')
        self.assertEqual(late['sea_indigirka'], 'закрыто')
        self.assertIn(self.states('2026-09-20')['yana_river'], ('неполная загрузка', 'только лихтеры'))

    def test_lena_scenario_has_no_graph(self):
        s = json.loads((DATA / 'northern_supply/lena_demo.json').read_text(encoding='utf-8'))
        self.assertIsNone(G.graph(s))


if __name__ == '__main__':
    unittest.main()
