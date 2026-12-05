"""Operator flow smoke checks with real Lena weights and synthetic logistics."""
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch
from streamlit.testing.v1 import AppTest


class NorthernSupplyUITests(unittest.TestCase):
    def app(self):
        return AppTest.from_file(str(Path(__file__).resolve().parents[1]/'app/northern_dashboard.py'),default_timeout=90).run()

    def lena(self):
        # Сценарий Лены скрыт в архив: включаем показ архива и выбираем его явно.
        app=self.app()
        app.checkbox(key='case_show_archive').check().run()
        app.selectbox(key='case_bundled').set_value('Лена: Жатай и Сангар (архив, демо 2023)').run()
        return app.button(key='case_run').click().run()

    def test_default_scenario_is_yana_and_lena_is_hidden(self):
        app=self.app()
        self.assertFalse(app.exception)
        options=app.selectbox(key='case_bundled').options
        self.assertEqual(options[0],'Яна: реальные объёмы 2015 + допущения')
        self.assertIn('Индигирка: реальные объёмы 2015 + допущения',options)
        self.assertFalse(any('Лена' in o for o in options))

    def test_initial_demo_runs_real_model_and_outputs_comparison(self):
        app=self.lena()
        self.assertFalse(app.exception)
        # Красная плашка о частичном покрытии 1-й категории — намеренный вывод, а не сбой (её показывают примеры).
        self.assertFalse([e for e in app.error if not e.value.startswith('Обязательная потребность 1-й категории')])
        self.assertIn('синтетические',app.warning[0].value.lower())
        result=app.session_state['case_result']
        self.assertTrue(result['same_service'])
        self.assertAlmostEqual(result['proposal']['delivered_t'],85,places=5)
        self.assertGreater(len(app.dataframe),8)

    def test_modified_input_hides_stale_result_and_recalculates(self):
        app=self.app()
        app.slider(key='case_horizon').set_value(6).run()
        self.assertFalse(app.exception)
        self.assertTrue(any('прежний результат скрыт' in row.value for row in app.info))
        app.button(key='case_run').click().run()
        self.assertFalse(app.exception)
        self.assertEqual(app.session_state['case_result']['proposal']['horizon_days'],6)
        self.assertIsNone(app.session_state['case_result']['savings_rub'])

    def test_caution_requires_basis_and_never_uses_level_as_depth(self):
        app=self.lena()
        app.checkbox(key='case_policy').check().run()
        self.assertFalse(app.exception)
        self.assertTrue(app.button(key='case_run').disabled)
        app.text_input(key='case_threshold_basis').set_value('Синтетическое допущение для сценария').run()
        app.button(key='case_run').click().run()
        self.assertFalse(app.exception)
        self.assertEqual(app.session_state['case_result']['conditions']['level_policy']['threshold_cm'],-30)

    def test_switch_to_yana_2026_resets_date_and_recalculates(self):
        app=self.app()
        app.selectbox(key='case_bundled').set_value('Яна и Индигирка: навигация 2026').run()
        self.assertFalse(app.exception)
        self.assertEqual(str(app.date_input(key='case_as_of').value),'2026-09-20')
        self.assertEqual(app.slider(key='case_horizon').value,21)
        app.button(key='case_run').click().run()
        self.assertFalse(app.exception)
        result=app.session_state['case_result']
        self.assertEqual(result['proposal']['as_of'],'2026-09-20')
        self.assertLess(result['proposal']['due_gap_t'],result['baseline']['due_gap_t'])

    def test_save_selected_variant_keeps_fact_unchanged(self):
        from okno import northern_supply_io as io
        with tempfile.TemporaryDirectory() as directory:
            real=io.save_decision
            with patch('app.northern_supply_view.save_decision',side_effect=lambda s,r,n:real(s,r,n,directory=directory)):
                app=self.app()
                before=app.session_state['case_result']['proposal']['locked_movements']
                app.button(key='case_save_decision').click().run()
                self.assertFalse(app.exception)
                self.assertTrue(any('Фактическое исполнение не изменено' in row.value for row in app.success))
                self.assertEqual(app.session_state['case_result']['proposal']['locked_movements'],before)


if __name__=='__main__':unittest.main()
