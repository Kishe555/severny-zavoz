"""Organization evidence and supply/tariff monitoring, independent of Streamlit."""
import json

import pandas as pd

from .northern_supply import ROOT, EPS, prepare_state, route_prices

ORG_ID='energotranssnab'
DEMO_NAME='Энерготрансснаб: снабжение энергообъектов (демо)'
DEMO_PATH=ROOT/'data/northern_supply/energotranssnab_demo.json'
KINDS={'diesel_station':'ДЭС','boiler':'Котельная','warehouse':'Склад','other':'Другой объект'}


def profile():
    return json.loads((ROOT/'data/organizations/energotranssnab.json').read_text())


def supply_rows(scenario,comparison):
    """Projected shortage is conditional on the plan; it is never a measured outage."""
    state=prepare_state(scenario)
    names={n['id']:n['name'] for n in scenario['nodes']}
    cargo_names={(o['destination'],o['cargo']):o.get('cargo_name',o['cargo']) for o in scenario['orders']}
    rows=[]
    for entry in scenario['inventory']:
        node,cargo=entry['node'],entry['cargo']
        net=state['stock'][(node,cargo)]
        stock=max(0.,net);rate=entry['daily_consumption_t']
        item=dict(node=node,cargo=cargo,facility_id=entry.get('facility_id'),
                  facility=entry.get('facility_name') or names[node],
                  kind=KINDS.get(entry.get('facility_kind'),'Не задан'),
                  receiver=entry.get('receiver_organization') or 'Не задана',
                  cargo_name=cargo_names.get((node,cargo),cargo),stock_t=stock,opening_backlog_t=max(0.,-net),
                  daily_consumption_t=rate,safety_stock_t=entry['safety_stock_t'],
                  days_without_delivery=None if rate<=EPS else stock/rate,
                  basis=entry.get('basis','Основание не указано'))
        for key in ('baseline','proposal'):
            daily=sorted([r for r in comparison[key]['inventory'] if r['node']==node and r['cargo']==cargo],key=lambda r:r['date'])
            item[key+'_first_shortage']=(scenario['as_of'] if net < -EPS else
                                        next((r['date'] for r in daily if r['backlog_t']>EPS),None))
            item[key+'_first_below_reserve']=next((r['date'] for r in daily if r['stock_t']+EPS<entry['safety_stock_t']),None)
            item[key+'_min_stock_t']=min((r['stock_t'] for r in daily),default=None)
        item['status']=('Расчётный дефицит' if item['proposal_first_shortage'] else
                        'Ниже страхового запаса' if item['proposal_first_below_reserve'] else
                        'Введённый запас выдержан в горизонте')
        rows.append(item)
    return rows


def supply_table(scenario,comparison):
    rows=supply_rows(scenario,comparison)
    return pd.DataFrame([{'Объект':r['facility'],'Получатель':r['receiver'],'Груз':r['cargo_name'],
                          'Запас на дату решения, т':round(r['stock_t'],3),
                          'Без новых поставок, сут':None if r['days_without_delivery'] is None else round(r['days_without_delivery'],1),
                          'Дефицит: исходный план':r['baseline_first_shortage'] or 'Не возник в горизонте',
                          'Дефицит: корректировка':r['proposal_first_shortage'] or 'Не возник в горизонте',
                          'Состояние':r['status']} for r in rows])


def tariff_table(scenario):
    return pd.DataFrame([{'Плечо':r['name'],'Договор / закупка':r.get('contract_ref') or 'Не задан',
                          'Исполнитель':r.get('contractor') or 'Не задан',
                          'Базовый тариф, руб./т':r['transport_rub_t'],
                          'Обработка в тарифе':bool(r.get('handling_included',False)),
                          'Доп. обработка к оплате, руб./т':route_prices(r)['transfer'],
                          'Перевозка и обработка, руб./т':sum(route_prices(r).values()),
                          'Основание':r.get('basis','Не указано')} for r in scenario['routes']])
