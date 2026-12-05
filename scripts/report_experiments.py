"""Результаты трёх сценариев планировщика -> reports/planner/experiments.md (+ недельные CSV).

python scripts/build_experiments.py && python scripts/report_experiments.py
"""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from okno import planner_weekly as W  # noqa: E402
from okno.northern_supply import compare, load_scenario  # noqa: E402

OUT = ROOT / 'reports/planner'
CASES = {'good': 'Всё хорошо', 'restricted': 'Возникли ограничения', 'critical': 'Критическая ситуация'}


def md(df):
    cols = list(df.columns)
    lines = ['| ' + ' | '.join(cols) + ' |', '|' + '---|' * len(cols)]
    for r in df.itertuples(index=False):
        lines.append('| ' + ' | '.join('' if v is None else (f'{v:,.0f}'.replace(',', ' ') if isinstance(v, (int, float)) and abs(v) >= 1000
                                                               else str(v)) for v in r) + ' |')
    return '\n'.join(lines)


def main():
    from okno import planner_presentation as P
    from okno import plan_digest as D
    import pandas as pd
    OUT.mkdir(parents=True,exist_ok=True)
    (OUT/'examples').mkdir(exist_ok=True)
    sections=[];rows=[]
    for key,title in CASES.items():
        s=load_scenario(ROOT/f'data/northern_supply/experiments/{key}.json')
        c=compare(s);p=c['proposal']
        rows.append(P.scenario_row(title,s,c))
        sections += [f'## {title}', '', s['conditions_changed'], '', W.verdict(s,c), '',
                     md(P.orders_table(s,c)), '', md(P.costs_table(c)), '',
                     '### Изменения', '', md(P.actions_table(s,c)), '']
        W.weekly(s,p).to_csv(OUT/f'{key}_weekly.csv',index=False,sep=';',encoding='utf-8-sig')
        (OUT/'examples'/f'{key}.md').write_text(D.report_md(s,c,title),encoding='utf-8')
        print(key, 'cost',round(p['remaining_cost_rub']), 'delivered',round(p['delivered_t'],1),
              'on_time',round(sum(o['on_time_t'] for o in p['orders']),1),'remaining',round(p['remaining_t'],1),flush=True)
    text=['# Три сценария: выполнение поставок и расходы', '',
          'Одни заказы, тарифы, запасы и сеть; различаются только условия. Демонстрационные данные.', '',
          'Сначала сроки и снабжение получателей, затем довоз просроченного груза, затем минимальные расходы. '
          'Возможная будущая перевозка не считается исполненной и не добавляется по условному тарифу. '
          'Каждый сценарий рассматривается отдельно. Экономия допустима только при сопоставимом полном выполнении.', '',
          md(pd.DataFrame(rows)), '',*sections]
    (OUT/'experiments.md').write_text('\n'.join(text)+'\n',encoding='utf-8')


if __name__=='__main__':main()
