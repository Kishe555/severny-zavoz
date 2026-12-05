"""Оценка эффекта: сценарии упорядочены и опираются на ретро-проверку."""
import importlib.util
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('effect_estimate', ROOT/'scripts/effect_estimate.py')
E = importlib.util.module_from_spec(spec); spec.loader.exec_module(E)


class EffectTests(unittest.TestCase):
    def test_cautious_is_below_base_and_positive(self):
        r = E.retro(); table, _ = E.scenarios(r)
        pilot = table[table['охват'].str.startswith('Яна')].set_index('сценарий')
        self.assertGreater(pilot.loc['осторожный', 'экономия_млн_руб'], 0)
        self.assertLess(pilot.loc['осторожный', 'довезено_рекой_т'], pilot.loc['базовый', 'довезено_рекой_т'])
        self.assertTrue((table['довезено_рекой_т'] <= table['недовоз_до_т']).all())

    def test_relative_effect_comes_from_past_seasons_only(self):
        r = E.retro()
        self.assertEqual(r['seasons'], 21)
        self.assertLessEqual(r['gap_cut_q25'], r['gap_cut_mean'])


if __name__ == '__main__':
    unittest.main()
