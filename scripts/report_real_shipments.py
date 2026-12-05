"""Rebuild mixed scenarios and an auditable report; no network or new model training."""
import json
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from okno import real_shipments as R
from okno.northern_supply import compare, engine_fingerprint
from okno.plan_digest import report_md


def main():
    out=R.DIRECTORY.parents[1]/'reports/real_shipments'
    out.mkdir(parents=True,exist_ok=True)
    results=[]
    for case in ('yana_2015','indigirka_2015'):
        for condition in R.CONDITIONS:
            s=R.mixed_scenario(case,condition);c=compare(s)
            if condition=='normal':
                (R.DIRECTORY/(s['id']+'.json')).write_text(json.dumps(s,ensure_ascii=False,indent=2)+'\n')
            results.append(dict(case=case,condition=condition,required_t=sum(o['quantity_t'] for o in s['orders']),
                                delivered_t=c['proposal']['delivered_t'],remaining_t=c['proposal']['remaining_t'],
                                cost_rub=c['proposal']['remaining_cost_rub'],savings_eligible=c['savings_eligible'],
                                savings_rub=c['savings_rub'],calculation_hash=c['calculation_hash']))
            (out/(s['id']+'.md')).write_text(report_md(s,c),encoding='utf-8')
    (out/'results.json').write_text(json.dumps(dict(engine_sha256=engine_fingerprint(),
        disclaimer='Реальные объёмы + синтетические условия; не доказанная историческая экономия.',
        results=results),ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(results,ensure_ascii=False,indent=2))


if __name__=='__main__':main()
