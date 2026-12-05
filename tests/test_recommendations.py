"""Карточки рекомендаций: числа совпадают с расчётом, причины опираются на известные данные."""
from collections import defaultdict
from pathlib import Path
import unittest

from okno import recommendations as R
from okno.northern_supply import compare, load_scenario

ROOT = Path(__file__).resolve().parents[1]


class YanaCardsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.s = load_scenario(ROOT/'data/northern_supply/yana_2026.json')
        cls.result = compare(cls.s)
        cls.cards = {c['order_id']: c for c in R.explain(cls.s, cls.result)}

    def test_every_order_has_a_card_with_numbers_from_the_result(self):
        self.assertEqual(set(self.cards), {o['id'] for o in self.s['orders']})
        for r in self.result['proposal']['orders']:
            self.assertAlmostEqual(self.cards[r['order_id']]['on_time_m3_t'], r['on_time_t'])
        for r in self.result['baseline']['orders']:
            self.assertAlmostEqual(self.cards[r['order_id']]['on_time_plan_t'], r['on_time_t'])

    def test_actions_add_up_to_proposed_movements(self):
        moved = defaultdict(float)
        for r in self.result['proposal']['movements']:
            moved[r['order_id']] += r['quantity_t']
        for oid, card in self.cards.items():
            listed = sum(float(a.split(': ')[-1].split(' т')[0].replace(' ', '')) for a in card['actions'])
            self.assertAlmostEqual(listed, moved[oid], delta=R.EPS*max(1, len(card['actions'])))

    def test_coal_card_names_shallows_ice_and_lighters(self):
        text = ' '.join(self.cards['YANA-COAL']['reasons'])
        self.assertIn('ниже 3,10 м', text)
        self.assertIn('прогноз от 20.09', text)
        self.assertIn('Ледовые явления у пункта Нижнеянск', text)
        self.assertIn('Лихтеры', text)
        self.assertIn('лихтерами', self.cards['YANA-COAL']['headline'])

    def test_reasons_use_only_what_was_published_by_decision_date(self):
        text = ' '.join(r for c in self.cards.values() for r in c['reasons'])
        self.assertNotIn('LORP', text)          # шуга 05.10 опубликована после 20.09
        self.assertNotIn('прогноз от 25.09', text)

    def test_second_category_card_explains_priority(self):
        card = self.cards['YANA-BUILD']
        self.assertTrue(card['changed'])
        self.assertIn('1-й категории', card['headline'])
        self.assertTrue(card['remainder'])

    def test_changed_cards_have_reasons(self):
        for card in self.cards.values():
            if card['changed']:
                self.assertTrue(card['reasons'], card['order_id'])


class LenaCardsTests(unittest.TestCase):
    def test_demo_cards_and_report(self):
        from okno.northern_supply_io import decision_report
        s = load_scenario(); result = compare(s)
        cards = R.explain(s, result)
        self.assertEqual(len(cards), len(s['orders']))
        self.assertIn('Рекомендации и почему они предложены', decision_report(s, result))


if __name__ == '__main__':
    unittest.main()
