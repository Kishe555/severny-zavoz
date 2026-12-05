"""Select a bundled scenario from another page without modifying execution."""
import streamlit as st

from okno.northern_supply import day, load_scenario


def choose_example(name, path):
    scenario = load_scenario(path)
    st.session_state['case_upload_seed'] = st.session_state.get('case_upload_seed', 0) + 1
    st.session_state.update(case_use_demo=True, case_bundled=name,
                            case_as_of=day(scenario['as_of']), case_horizon=scenario['horizon_days'],
                            case_model_forecast=False, case_weather=False, case_policy=False,
                            planner_main_tab='Недельный план и объяснения')
    for key in ('case_result', 'case_context', 'planner_override'):
        st.session_state.pop(key, None)
