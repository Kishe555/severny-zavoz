"""Apply imported settings before sidebar widgets exist, preserving the selected base."""
from copy import deepcopy
from datetime import date


def apply_plan(state, base_id, scenario):
    state['planner_override']=dict(base=base_id,scenario=deepcopy(scenario))
    state['planner_pending_settings']=dict(base=base_id,as_of=scenario['as_of'],horizon_days=scenario['horizon_days'])
    _clear(state)
    state['planner_input_notice']='Применён план «'+scenario['title']+'». Откройте «Недельный план и объяснения» для результата.'


def reset_plan(state, base):
    state.pop('planner_override',None)
    state['planner_pending_settings']=dict(base=base.get('id'),as_of=base['as_of'],horizon_days=base['horizon_days'])
    _clear(state)
    state['planner_input_notice']='Восстановлены исходные таблицы, дата и горизонт выбранного сценария.'


def _clear(state):
    state.pop('case_result',None)
    state.pop('case_result_context',None)
    state['planner_editor_seed']=state.get('planner_editor_seed',0)+1
    state['case_csv_epoch']=state.get('case_csv_epoch',0)+1


def consume_settings(state, base_id):
    pending=state.pop('planner_pending_settings',None)
    if pending and pending['base']==base_id:
        state['case_as_of']=date.fromisoformat(pending['as_of'])
        state['case_horizon']=pending['horizon_days']
