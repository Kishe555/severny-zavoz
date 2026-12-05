"""Reproducible, explicitly synthetic energy-supply example; no real tariffs inferred."""
from copy import deepcopy
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from okno.northern_supply import load_scenario, validate
from okno.organizations import DEMO_PATH, ORG_ID, DEMO_NAME


def build():
    s=deepcopy(load_scenario(ROOT/'data/northern_supply/experiments/restricted.json'))
    s.update(id='energotranssnab_demo',organization_id=ORG_ID,title=DEMO_NAME,
             description='СИНТЕТИЧЕСКИЙ сценарий снабжения модельных энергообъектов. Из публикаций взяты предметы закупок; '
                         'массы, сроки, объекты, запасы, потребление, тарифы, ресурсы и условия — допущения примера.')
    s['orders']=[o for o in s['orders'] if o['id']!='FOOD-BATAGAY']
    for o in s['orders']:
        if o['id']=='UGMS-CONT-CHOK':
            o.update(id='ETS-TMC-CHOK',cargo_name='Запчасти энергообъекта · Чокурдах (демо)',
                     basis='СИНТЕТИЧЕСКАЯ заявка и цепочка Якутск → Чокурдах; предмет ТМЦ соответствует закупке 32615996402, '
                           'конкретные масса, маршрут, объекты и сроки из её ТЗ не получены.')
        elif o['id']=='ETS-COAL-KUYGA':
            o['basis']='СИНТЕТИЧЕСКАЯ заявка и получатель; уголь — профиль перевозок компании, а эта цепочка не подтверждена как её рейс.'
        o['contract_ref']='RH26082600055 (предмет запроса)' if o['id']=='ETS-DT-BATAGAY' else '32615996402 (предмет закупки, модельная заявка)'
    s['inventory']=[r for r in s['inventory'] if r['cargo']!='food']
    metadata={
      ('batagay','diesel'):('demo-des-batagay','ДЭС · Батагай (модельный объект)','diesel_station','АО «Сахаэнерго» (демо-получатель)'),
      ('ust_kuyga','coal'):('demo-boiler-kuyga','Котельная · Усть-Куйга (модельный объект)','boiler','АО «Теплоэнергосервис» (демо-получатель)'),
      ('belaya_gora','diesel'):('demo-des-belaya','ДЭС · Белая Гора (модельный объект)','diesel_station','АО «Сахаэнерго» (демо-получатель)'),
      ('chokurdakh','containers'):('demo-warehouse-chok','Склад запчастей · Чокурдах (модельный объект)','warehouse','АО «Сахаэнерго» (демо-получатель)')}
    for r in s['inventory']:
        values=metadata[(r['node'],r['cargo'])]
        r.update(zip(('facility_id','facility_name','facility_kind','receiver_organization'),values))
        r['basis']='СИНТЕТИЧЕСКОЕ: объект, получатель, запас, расход и страховой запас. Координата — центр посёлка, не точное положение объекта.'
        if r['cargo']=='coal':r['initial_t']=400
    for r in s['routes']:
        if r['mode']=='river':r['contract_ref']='32615996402 (предмет; не заключённый договор)'
        if r['id']=='yana_upper':
            r.update(transport_rub_t=8125,handling_included=True,contract_ref='RH26082600055 (предмет; ставка синтетическая)',
                     basis='СИНТЕТИЧЕСКИЙ комплексный тариф 8125 = 6500 + 1625 руб./т. Отдельная введённая обработка 1625 уже включена '
                           'и повторно не применяется. Фиксированный рейс — отдельное допущение; это не тариф заказчика.')
    for row in s['calendar']:
        row['kind']='synthetic';row['source']='СИНТЕТИЧЕСКИЕ условия примера: '+row['source']
    s['sources'].append(dict(id='ORG',title='АО «Энерготрансснаб»: запрос нефтепродуктов Усть-Куйга → Батагай',
                            kind='procurement',published_on='2026-08-26',url='https://zakupki.kontur.ru/IS71326003',
                            note='Подтверждён только предмет запроса. Результат и внутренние параметры — синтетические.'))
    return validate(s)


if __name__=='__main__':
    DEMO_PATH.write_text(json.dumps(build(),ensure_ascii=False,indent=2)+'\n')
    print(DEMO_PATH)
