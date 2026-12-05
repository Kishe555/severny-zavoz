"""Reproducible Lena case report: real archived M1, explicitly synthetic logistics."""
from copy import deepcopy
import json
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))

from okno.northern_supply import load_scenario,compare,ROOT
from okno.northern_supply_io import decision_report,csv_bytes
from okno.northern_conditions import model_forecast,caution_policy
from okno.supply_economics import load_demo_case


def main():
    s=load_scenario();forecast,meta=model_forecast(s['as_of'])
    original=compare(s)
    cases=[('Стресс-сценарий: закрытие участка и авиадовоз',original)]
    no_closure=deepcopy(s)
    for row in no_closure['calendar']:row['closed']=False
    cases.append(('Без демонстрационного закрытия',compare(no_closure)))
    limited_air=deepcopy(s)
    for row in limited_air['calendar']:
        if row['route_id']=='air_sangar':row['capacity_t']=10
    cases.append(('Ограниченный резерв авиации',compare(limited_air)))
    future=deepcopy(s);future['calendar'] += [{**row,'closed':True,'published_on':'2023-08-16'} for row in s['calendar']]
    cases.append(('Будущая ревизия не должна влиять',compare(future)))
    next_day=deepcopy(s);next_day['as_of']='2023-08-16'
    next_day['execution'][0].update(arrived_on='2023-08-16',reported_on='2023-08-16')
    cases.append(('Следующий день с подтверждённым фактом',compare(next_day)))
    cases.append(('М1: политика оператора −30 см',compare(s,level_policy=caution_policy(forecast,-30),
                  condition_provenance={'threshold_basis':'СИНТЕТИЧЕСКАЯ политика для демонстрации','model':meta})))
    cases.append(('Неизвестная погода: отправки запрещены',compare(s,weather_capacity={})))
    routine=load_demo_case();routine_result=compare(routine)
    cases.append(('Обычное перепланирование без авиации',routine_result))
    for name,result in cases:
        for variant in ('baseline','proposal'):
            assert result[variant]['mass_balance_error_t']<1e-5,(name,'mass')
        if not result['savings_eligible']:assert result['savings_rub'] is None
    assert abs(cases[3][1]['proposal']['remaining_cost_rub']-original['proposal']['remaining_cost_rub'])<1e-5
    assert cases[2][1]['savings_rub'] is None
    report=ROOT/'reports'
    (report/'lena_case_demo.md').write_text(decision_report(s,original,meta),encoding='utf-8')
    (report/'lena_routine_demo.md').write_text(decision_report(routine,routine_result,meta),encoding='utf-8')
    (report/'lena_case_demo.json').write_text(json.dumps(original,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf-8')
    forecast.to_csv(report/'lena_case_m1.csv',index=False)
    rows=[]
    for name,result in cases:
        a,b=result['baseline'],result['proposal']
        rows.append(dict(scenario=name,baseline_cost_rub=a['remaining_cost_rub'],proposal_cost_rub=b['remaining_cost_rub'],
                         baseline_due_gap_t=a['due_gap_t'],proposal_due_gap_t=b['due_gap_t'],
                         baseline_deficit_ton_days=a['shortage_ton_days'],proposal_deficit_ton_days=b['shortage_ton_days'],
                         savings_eligible=result['savings_eligible'],savings_rub=result['savings_rub']))
    (report/'lena_case_scenarios.csv').write_bytes(csv_bytes(rows))
    for row in rows:print(json.dumps(row,ensure_ascii=False))
    print('M1:',meta['version'],'train_until',meta['train_until'],'calibration',meta['calibration_year'])
    print('Saved reports/lena_case_demo.md, .json, lena_case_scenarios.csv, lena_case_m1.csv')


if __name__=='__main__':main()
