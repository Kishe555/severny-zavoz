"""One-host browser workflow around the existing M3, not another optimizer."""
import math
from .northern_supply import validate, compare
from .northern_supply_io import decision_report, csv_bytes
from .supply_economics import planned_budget, cost_audit


def calculate(payload):
    if not isinstance(payload, dict) or not isinstance(payload.get('scenario'), dict):
        raise ValueError('Нужен объект scenario с полным планом')
    scenario = validate(payload['scenario'])
    use_m1 = payload.get('use_m1', False)
    if type(use_m1) is not bool:
        raise ValueError('use_m1 должен быть true/false')
    policy = model = None
    basis = payload.get('threshold_basis', '')
    if use_m1:
        threshold = payload.get('threshold_cm')
        if (isinstance(threshold, bool) or not isinstance(threshold, (float, int))
                or not math.isfinite(threshold) or not isinstance(basis, str) or not basis.strip()):
            raise ValueError('Для М1 нужны конечный порог уровня и основание политики оператора')
        from .northern_conditions import model_forecast, caution_policy
        frame, model = model_forecast(scenario['as_of'])
        policy = caution_policy(frame, threshold)
    provenance = dict(interface='unified-workbench-v1', threshold_basis=basis if use_m1 else None,
                      model=model, weather='not_applied', navigation='uploaded_scenario_calendar')
    comparison = compare(scenario, level_policy=policy, condition_provenance=provenance)
    budget = planned_budget(scenario)
    report = decision_report(scenario, comparison, model)
    return dict(scenario=scenario, comparison=comparison, budget=budget,
        audit=cost_audit(scenario, comparison), report=report,
        exports={kind:csv_bytes(comparison['proposal'][kind]).decode('utf-8-sig')
                 for kind in ('movements', 'orders', 'inventory')},
        applied_conditions=dict(navigation='Календарь, глубины и мощности загруженного сценария',
            m1='Дополнительная политика оператора' if use_m1 else 'Не ограничивает М3: политика не включена',
            weather='Текущая погода с обзорной карты в этот расчёт не подставляется'))
