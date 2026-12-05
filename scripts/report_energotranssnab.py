"""Refresh the reproducible energy-supply report; no company effect is inferred."""
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from okno.northern_supply import load_scenario,compare
from okno import organizations as O, planner_presentation as P, planner_weekly as W
from scripts.report_experiments import md
from okno.case_evidence import route_diagram_svg, aviation_evidence
import json


def main():
    s=load_scenario(O.DEMO_PATH);c=compare(s);p=c['proposal']
    images=ROOT/'reports/organization_routes';images.mkdir(exist_ok=True)
    for order in s['orders']:
        (images/f"{order['id']}.svg").write_text(route_diagram_svg(s,c,order['id']),encoding='utf-8')
    lines=['# «Энерготрансснаб»: контроль снабжения в демонстрационном сценарии','',
           'Объекты, получатели, запасы, расход, массы, сроки, тарифы, мощности и условия — синтетические. '
           'Это не утверждённый план компании и не подтверждённый эффект внедрения. Координаты — центры посёлков.','',
           f"Дата решения {s['as_of']}; горизонт {s['horizon_days']} суток. Требуется {W.t(sum(o['quantity_t'] for o in s['orders']))}.",
           '',W.verdict(s,c),'',md(P.orders_table(s,c)),'',
           '## Запасы и расчётная нехватка','',md(O.supply_table(s,c).fillna('Не применяется')),'',
           'Дни без новых поставок — условный срок по постоянному введённому расходу. '
           'Дата нехватки учитывает прибытия по соответствующему плану. '
           'Страховой запас контролируется в отчёте; его поддержание не гарантируется целевой функцией.','',
           '## Состав расходов','',md(P.costs_table(c)),'',
           '## Тариф с включённой обработкой','',
           md(O.tariff_table(s)[lambda d:d['Обработка в тарифе']]),'',
           'На верхней Яне пакетная ставка 8 125 руб./т синтетическая. '
           'Введённые отдельно 1 625 руб./т обработки уже входят в пакет и повторно не начисляются. '
           'Фиксированная стоимость рейса задаётся отдельно. Начальная цена всего реального лота в эту ставку не превращалась.','',
           '## Схемы исходных и предложенных плеч','',
           *[f"![{order['id']}](organization_routes/{order['id']}.svg)" for order in s['orders']], '',
           'Источники и рабочий процесс: [профиль организации](../docs/CUSTOMER_ENERGOTRANSSNAB.md). '
           'Полный сценарий: [energotranssnab_demo.json](../data/northern_supply/energotranssnab_demo.json).','']
    path=ROOT/'reports/energotranssnab_demo.md';path.write_text('\n'.join(lines))
    print(path, 'delivered',p['delivered_t'],'cost',p['remaining_cost_rub'])
    lena=load_scenario();result=compare(lena)
    (ROOT/'reports/lena_no_air_evidence.json').write_text(
        json.dumps(aviation_evidence(lena,result),ensure_ascii=False,indent=2)+'\n',encoding='utf-8')


if __name__=='__main__':main()
