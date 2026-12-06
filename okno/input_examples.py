"""Small, reproducible operator-input trials. Every operational value is synthetic."""
from datetime import date, timedelta

from .northern_supply import validate

CASES = {
    '01_save_money':'Продовольствие: река вместо избыточно дорогой авиации',
    '02_low_water':'Топливо: лихтеровка вместо опоздания при маловодье',
    '03_closed':'Топливо: проход закрыт, выполнимого обхода нет',
    '04_priority':'Общая мощность: сначала груз первой необходимости',
}
BASIS='СИНТЕТИЧЕСКОЕ испытание ввода данных; не рейс или тариф организации'


def example(key):
    if key not in CASES:raise ValueError('Неизвестный пример')
    base=date(2026,8,1);horizon=21
    points=[('yakutsk','Якутск',62.031,129.723),('tiksi','Тикси',71.691,128.865),
            ('nizhneyansk','Нижнеянск',71.440,136.136),('ust_kuyga','Усть-Куйга',70.002,135.549)]
    nodes=[dict(id=i,name=n,lat=lat,lon=lon,storage_capacity_t=10000,handling_capacity_t_day=1000,
                holding_rub_t_day=2,idle_rub_t_day=1,basis=BASIS+'; координаты округлены до центра посёлка') for i,n,lat,lon in points]
    def route(rid,a,b,mode,duration,capacity,rate,loaded=2.9,empty=2.2):
        r=dict(id=rid,name=next(n['name'] for n in nodes if n['id']==a)+' → '+next(n['name'] for n in nodes if n['id']==b),
               origin=a,destination=b,mode=mode,duration_days=duration,capacity_t_day=capacity,
               transport_rub_t=rate,transfer_rub_t=500,allowed_cargo=['food','diesel','build'],basis=BASIS)
        if mode=='river':r.update(empty_draft_m=empty,loaded_draft_m=loaded,under_keel_m=.2)
        return r
    def order(oid,cargo,name,q,origin,destination,path,due,priority=1):
        return dict(id=oid,cargo=cargo,cargo_name=name,quantity_t=q,origin=origin,destination=destination,
                    release_on=base.isoformat(),due_on=(base+timedelta(days=due)).isoformat(),priority=priority,
                    planned_departure=(base+timedelta(days=1)).isoformat(),planned_route=path,emergency_routes=[],
                    change_rub_t=100,allowed_modes=['river','air'] if cargo=='food' else ['river'],basis=BASIS)
    if key=='01_save_money':
        routes=[route('air','yakutsk','ust_kuyga','air',1,60,60000),
                route('lena','yakutsk','tiksi','river',5,60,4000),
                route('sea_yana','tiksi','nizhneyansk','river',3,60,4000),
                route('yana','nizhneyansk','ust_kuyga','river',2,60,4000)]
        for r in routes:r['allowed_cargo']=['food']
        orders=[order('FOOD-INPUT','food','Продовольствие',60,'yakutsk','ust_kuyga',['air'],21)]
        inventory=[dict(node='ust_kuyga',cargo='food',initial_t=0,daily_consumption_t=0,safety_stock_t=0,priority=1)]
        purpose='Оба варианта должны доставить 60 т к одному сроку. Проверка экономии за счёт допустимой водной цепочки.'
    elif key in ('02_low_water','03_closed'):
        routes=[route('yana_main','nizhneyansk','ust_kuyga','river',2,150,4000),
                route('yana_lighter','nizhneyansk','ust_kuyga','river',3,50,9000,loaded=1.4,empty=.6)]
        for r in routes:r['allowed_cargo']=['diesel']
        orders=[order('FUEL-INPUT','diesel','Дизельное топливо',300,'nizhneyansk','ust_kuyga',['yana_main'],11)]
        inventory=[dict(node='ust_kuyga',cargo='diesel',initial_t=80,daily_consumption_t=10,safety_stock_t=20,priority=1)]
        purpose='Первая категория, запас на восемь суток. Лихтер дороже, но нужен для срока.' if key=='02_low_water' else 'Нулевая доставка обязана остаться недопоставкой; расходы хранения не являются ценой перевозки или экономией.'
    else:
        routes=[route('shared','nizhneyansk','ust_kuyga','river',2,50,4000,loaded=1.4,empty=.6)]
        routes[0]['allowed_cargo']=['diesel','build']
        orders=[order('CRITICAL','diesel','Топливо первой необходимости',200,'nizhneyansk','ust_kuyga',['shared'],7),
                order('OTHER','build','Некритичные стройматериалы',300,'nizhneyansk','ust_kuyga',['shared'],7,2)]
        inventory=[dict(node='ust_kuyga',cargo=o['cargo'],initial_t=0,daily_consumption_t=0,safety_stock_t=0,priority=o['priority']) for o in orders]
        purpose='На срок доступно только 250 т. Проверка общего ограничения и приоритета 200 т топлива перед материалами.'
    calendar=[]
    for r in routes:
        for d in range(1,horizon+1):
            closed=key=='03_closed' or (key=='04_priority' and d>=8)
            depth=2.0 if key=='02_low_water' and d<=13 else 3.5
            calendar.append(dict(route_id=r['id'],date=(base+timedelta(days=d)).isoformat(),published_on=base.isoformat(),
                                 kind='synthetic',confirmed=True,closed=closed,capacity_t=0 if closed else r['capacity_t_day'],
                                 depth_m=depth if r['mode']=='river' else None,delay_days=0,source=BASIS))
    used={r[k] for r in routes for k in ('origin','destination')}
    return validate(dict(schema_version=1,id='input_'+key,title=CASES[key],synthetic=True,base_date=base.isoformat(),
                         as_of=base.isoformat(),horizon_days=horizon,nodes=[n for n in nodes if n['id'] in used],
                         routes=routes,orders=orders,inventory=inventory,calendar=calendar,execution=[],price_sources=[],
                         sources=[dict(id='INPUT-SYN',kind='synthetic',title=BASIS)],
                         description=purpose+' '+BASIS+'. Стоимости в рублях, массы в тоннах; данные не являются рыночными средними.',
                         conditions_changed=purpose))
