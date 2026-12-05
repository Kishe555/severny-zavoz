"""Documented shipment facts and explicit handoff to the existing M3 model."""
from copy import deepcopy
import json

import pandas as pd

from .northern_supply import ROOT, validate

DIRECTORY=ROOT/'data/real_shipments'


def catalog():
    return json.loads((DIRECTORY/'catalog.json').read_text(encoding='utf-8'))


def fact_table(case):
    return pd.DataFrame([{'Груз':r['cargo'],'Откуда':r['origin'] or 'Не раскрыто','Куда':r['destination'],
                          'План, т':r.get('planned_t'),'Доставлено, т':r.get('delivered_t'),
                          'Прибыло к причалу, т':r.get('arrived_t'),
                          'Сообщено об отгрузке, т':r.get('reported_shipped_t')} for r in case['facts']])


def volume_balance(case):
    """A snapshot balance, not a reconstruction of individual voyage deadlines."""
    rows=[]
    for r in case['facts']:
        need,got=r.get('planned_t'),r.get('delivered_t')
        if need is not None and got is not None:
            rows.append(dict(destination=r['destination'],planned_t=need,delivered_t=got,
                             uncovered_t=max(0.,need-got),overdelivery_t=max(0.,got-need)))
    return rows


def blueprint(case):
    if not case.get('manifest'):
        raise ValueError('В этом источнике нет полного реестра заявок; исходные пункты/рейсы не восстанавливаются догадкой.')
    ns=[('yakutsk','Якутск (Даркылах)'),('nizhneyansk','Нижнеянск'),('ust_kuyga','Усть-Куйга')]
    nodes=[dict(id=i,name=n,lat=None,lon=None,storage_capacity_t=None,handling_capacity_t_day=None,
                holding_rub_t_day=None,idle_rub_t_day=None,basis='Заполнить по данным оператора') for i,n in ns]
    routes=[]
    for rid,name,a,b in [('yakutsk_nizhneyansk','Якутск → Нижнеянск: составная водная цепочка','yakutsk','nizhneyansk'),
                          ('nizhneyansk_kuyga','Нижнеянск → Усть-Куйга','nizhneyansk','ust_kuyga')]:
        routes.append(dict(id=rid,name=name,origin=a,destination=b,mode='river',duration_days=None,
                           capacity_t_day=None,transport_rub_t=None,transfer_rub_t=None,
                           empty_draft_m=None,loaded_draft_m=None,under_keel_m=None,allowed_cargo=['tmc'],
                           basis='Направление из судебного акта; длительность, тариф, флот и допуск требуется подтвердить'))
    orders=[dict(id='WB-'+r['waybill_id'],evidence_waybill_id=r['waybill_id'],cargo='tmc',cargo_name=r['cargo_name'],
                 quantity_t=r['quantity_t'],origin='yakutsk',destination='ust_kuyga',release_on=None,due_on=None,
                 priority=None,planned_departure=None,planned_route=[x['id'] for x in routes],emergency_routes=[],
                 change_rub_t=None,contract_ref=case['contract'],basis='Реальная масса и накладная; даты и приоритет заполнить отдельно') for r in case['manifest']]
    return dict(schema_version=1,id='documented_yana_2024',title='Яна 2024: реальные накладные + условия оператора',
                synthetic=True,data_mode='evidence_based_reconstruction',evidence_case_id=case['id'],
                base_date=None,as_of=None,horizon_days=None,nodes=nodes,routes=routes,orders=orders,
                inventory=[dict(node='ust_kuyga',cargo='tmc',initial_t=None,daily_consumption_t=None,
                                priority=None,safety_stock_t=None)],calendar=[],execution=[],price_sources=[],
                parameter_provenance={},sources=[dict(id=case['source_id'],title=case['title'],
                    url=next(s['url'] for s in catalog()['sources'] if s['id']==case['source_id']),kind='documented_case')],
                description='Заготовка НЕ готова к расчёту. Null — неизвестное значение, не ноль. '
                'Массы, накладные, первоначальные пункты известны. Даты рейсов, запасы, ставки, мощности и '
                'альтернативы требуют данных оператора. Граница навигации не подставлена как договорный срок. '
                'Для среза после отгрузки нужно заполнить исполнение и текущую позицию, а не заново отправлять груз из Якутска.')


def bind_scenario(case, scenario):
    """Permit a conditional calculation only after operational inputs are filled.

    Verified manifest fields cannot be silently changed; added operational
    assumptions remain labelled even when the operator sets synthetic=false.
    """
    if not case.get('manifest'):
        raise ValueError('Нет индивидуальных накладных для привязки расчёта.')
    s=deepcopy(scenario)
    known={r['waybill_id']:r for r in case['manifest']}
    used=[]
    for o in s.get('orders',[]):
        wid=o.get('evidence_waybill_id') or str(o.get('id','')).removeprefix('WB-')
        if wid not in known:
            raise ValueError(f'Заявка {o.get("id")}: накладная отсутствует в источнике')
        r=known[wid]
        if not isinstance(o.get('quantity_t'),(int,float)) or abs(o['quantity_t']-r['quantity_t'])>1e-6:
            raise ValueError(f'Накладная {wid}: масса не совпадает с опубликованной')
        if o.get('origin')!=r['origin'] or o.get('destination')!=r['destination']:
            raise ValueError(f'Накладная {wid}: исходные пункты не совпадают; текущую позицию задайте через исполнение')
        used.append(wid)
    if not used or len(set(used))!=len(used):
        raise ValueError('Нужны уникальные реальные накладные; одну массу нельзя засчитать дважды')
    if not s.get('parameter_provenance'):
        raise ValueError('Заполните parameter_provenance: источники дат, тарифов, мощностей, запасов и ограничений; допущения назовите явно')
    s.update(synthetic=True,data_mode='evidence_based_reconstruction',evidence_case_id=case['id'],
             verified_waybills=used,title='Яна 2024: реальные накладные + условия оператора')
    try:
        return validate(s)
    except (ValueError,TypeError,KeyError) as exc:
        raise ValueError(f'Расчёт пока невозможен: заполните неизвестные обязательные поля. {exc}') from exc


ANALOG_URL = 'https://ase-yakutiya.ru/pdf/7_Almazova_Organizaciya_dostavki_materialov_i_oborudovaniya_dlya_nuzhd_sooruzheniya_ASMM_YAkutiya.pdf#page=14'
CONDITIONS = {'normal': ('Нормальные условия', 2.0),
              'low_water': ('Маловодье', 1.4), 'closed': ('Проход закрыт', 0.0)}


def mixed_scenario(case_id, condition='normal', *, cycle_days=10, rate_factor=1.0):
    """Published aggregate volumes + declared assumptions, never an actual 2015 plan.

    Average daily capacities allocate separate vessels to branches; they do not
    give each route the whole fleet. This is a continuous-tonnage demonstration,
    not a dispatch schedule or an admission to sail.
    """
    from datetime import date, timedelta
    if case_id not in ('yana_2015', 'indigirka_2015'):
        raise ValueError('Готовые смешанные примеры: Яна 2015 и Индигирка 2015')
    if condition not in CONDITIONS or not 8 <= cycle_days <= 14 or not .5 <= rate_factor <= 2:
        raise ValueError('Неизвестный сценарий или параметры вне диапазона чувствительности')
    data=catalog();case=next(c for c in data['cases'] if c['id']==case_id)
    source=next(c for c in data['sources'] if c['id']==case['source_id'])
    yana=case_id=='yana_2015'
    base=date(2015,5,25) if yana else date(2015,7,17)
    horizon=42 if yana else 28
    end=base+timedelta(days=horizon)
    defs=([('ust_kuyga','Усть-Куйга',70.002,135.549),('batagay','Батагай',67.655,134.638),
           ('verkhoyansk','Верхоянск',67.55,133.39)] if yana else
          [('belaya_gora','Белая Гора',68.54,146.19),('khonuu','Хонуу',66.46,143.22)])
    nodes=[dict(id=i,name=n,lat=lat,lon=lon,storage_capacity_t=20000,handling_capacity_t_day=1000,
                holding_rub_t_day=2,idle_rub_t_day=5,coordinate_kind='approximate_settlement_centre',
                basis='СИНТЕТИЧЕСКОЕ: склад и обработка; координаты округлены, это не причал') for i,n,lat,lon in defs]
    branches=([('batagay',5,5,6500),('verkhoyansk',1,6,7500)] if yana else [('khonuu',5,6,7500)])
    routes=[dict(id='mixed_'+dest,name=defs[0][1]+' → '+next(n['name'] for n in nodes if n['id']==dest),
                 origin=defs[0][0],destination=dest,mode='river',duration_days=duration,
                 capacity_t_day=ships*600/cycle_days,transport_rub_t=rate*rate_factor,transfer_rub_t=1000*rate_factor,
                 empty_draft_m=.8,loaded_draft_m=1.55,under_keel_m=.2,
                 allowed_cargo=['diesel','boiler_fuel','condensate','light_oil'],geometry_kind='schematic',
                 basis='600 т и 1,55 м — аналог СПН; флот/оборот/тариф/порожняя осадка/запас под килем — допущения')
            for dest,ships,duration,rate in branches]
    cargo_rows=([('diesel','Дизельное топливо',11050,'batagay'),('diesel','Дизельное топливо',1200,'verkhoyansk')] if yana else
                [('boiler_fuel','Нефтяное котельное топливо',2200,'khonuu'),('condensate','Газоконденсат',600,'khonuu'),
                 ('light_oil','Светлые нефтепродукты',300,'khonuu'),('diesel','Дизельное топливо',2000,'khonuu')])
    orders=[dict(id=f'MIX-{j+1}',cargo=c,cargo_name=name,quantity_t=q,origin=defs[0][0],destination=dest,
                 release_on=base.isoformat(),due_on=end.isoformat(),priority=1,
                 planned_departure=(base+timedelta(days=1)).isoformat(),planned_route=['mixed_'+dest],
                 emergency_routes=[],allowed_modes=['river'],change_rub_t=300,
                 basis='Опубликованный объём; даты, приоритет и исходное расписание СИНТЕТИЧЕСКИЕ')
            for j,(c,name,q,dest) in enumerate(cargo_rows)]
    inventory=[dict(node=dest,cargo=c,initial_t=0,daily_consumption_t=0,safety_stock_t=0,priority=1)
               for c,name,q,dest in cargo_rows]
    depth=CONDITIONS[condition][1]
    calendar=[dict(route_id=r['id'],date=(base+timedelta(days=d)).isoformat(),published_on=base.isoformat(),
                   kind='synthetic',confirmed=True,closed=condition=='closed',capacity_t=r['capacity_t_day'],
                   depth_m=depth,delay_days=0,source='СИНТЕТИЧЕСКОЕ: '+CONDITIONS[condition][0]+
                   '; не замер 2015 года, не официальное разрешение') for r in routes for d in range(1,horizon+1)]
    provenance=[
        dict(parameter='Объём',value='12 250 т (план)' if yana else '5 100 т (опубликованный факт)',kind='Факт источника',
             basis='Батагай 11 050; Верхоянск 1 200' if yana else '2 200 + 600 + 300 + 2 000; превращены в заявки для проверки модели',source=source['url']),
        dict(parameter='Флот',value='6 × 600 т; по направлениям 5 + 1' if yana else '5 × 600 т',
             kind='Факт + допущение' if yana else 'Аналог + допущение',basis='На Яне опубликованы 6 СПН по 600 т; распределение 5+1 придумано. Для Индигирки число 5 тоже придумано.',source=next(x['url'] for x in data['sources'] if x['id']=='ets_2015')),
        dict(parameter='Осадка СПН в грузу',value='1,55 м',kind='Аналог',basis='Презентация по логистике АСММ Якутии, слайд 14; текст проверен в индексе поиска 06.12.2026. Дата документа не подтверждена; это не паспорт судов рейсов 2015.',source=ANALOG_URL),
        dict(parameter='Оборот и суточная мощность',value=f'{cycle_days} суток; '+', '.join(f"{r["capacity_t_day"]:.1f} т/сут" for r in routes),kind='Расчёт из допущений',basis='Выделенные суда × 600 / оборот. Оборот включает путь назад и обработку, не измерен. При маловодье М3 уменьшает эту мощность по допустимой загрузке.',source=''),
        dict(parameter='Длительность плеча',value='5 / 6 суток' if yana else '6 суток',kind='СИНТЕТИЧЕСКОЕ',basis='Проверять отдельно; оборот 8–14 суток — упрощённая оценка средней мощности, не детальный график флота.',source=''),
        dict(parameter='Глубина и допуск',value=f'{depth:.2f} м; '+CONDITIONS[condition][0],kind='СИНТЕТИЧЕСКОЕ',basis='2,0 м / 1,4 м / закрытие — стресс-проверки. Порожняя осадка 0,8 м; запас 0,2 м — допущения, не нормы. confirmed=true только внутри учебного календаря.',source=''),
        dict(parameter='Перевозка и перегрузка',value=', '.join(f"{r["transport_rub_t"]:.0f} + {r["transfer_rub_t"]:.0f} руб./т" for r in routes),kind='СИНТЕТИЧЕСКОЕ',basis='Ставки для указанных плеч, разгрузка отдельно. Условные полные рубли без отдельного расчёта НДС; не коммерческое предложение и не историческая цена. Коэффициент чувствительности '+str(rate_factor),source=''),
        dict(parameter='Склад / простой / изменение',value='2 / 5 руб./(т·сут); 300 руб./т изменения',kind='СИНТЕТИЧЕСКОЕ',basis='Склад 20 000 т, обработка 1 000 т/сут в каждом пункте; не сведения о реальных терминалах.',source=''),
        dict(parameter='Даты и исходный план',value=base.isoformat()+' → '+end.isoformat(),kind='СИНТЕТИЧЕСКОЕ',basis='Вся партия уже на складе в дату решения; со следующего дня сразу подаётся на отправку. Нет искусственной задержки ради экономии. Конец окна привязан к дате отчёта, но не является договорным сроком.',source=''),
        dict(parameter='Точка отправления',value=defs[0][1],kind='СИНТЕТИЧЕСКОЕ',basis='Яна: вся партия условно сосредоточена в Усть-Куйге, доли двух реальных нефтебаз не раскрыты. Индигирка: Белая Гора принята как база для Хонуу, источник этого не доказывает.',source=''),
        dict(parameter='Запасы и потребление',value='0; отдельная проверка поставок',kind='Граница модели',basis='Начальный запас, расход и страховой запас условно нулевые. Модель проверяет доставку тонн к сроку, не доказывает достаточность топлива для населения.',source=''),
        dict(parameter='Обходной путь',value='Не задан',kind='Граница модели',basis='Подтверждённой альтернативы и её мощности нет; авиация для наливного топлива не придумана. При закрытии модель обязана показать недопоставку.',source='')]
    return validate(dict(schema_version=1,id=case_id+'_mixed_'+condition,title=case['river']+' 2015: реальные объёмы + допущения · '+CONDITIONS[condition][0],
                synthetic=True,data_mode='evidence_based_reconstruction',evidence_case_id=case_id,
                base_date=base.isoformat(),as_of=base.isoformat(),horizon_days=horizon,nodes=nodes,routes=routes,
                orders=orders,inventory=inventory,calendar=calendar,execution=[],sources=[source],price_sources=[],
                parameter_provenance=provenance,conditions_changed='Смешанная реконструкция: '+CONDITIONS[condition][0]+'. '+
                'Фактические итоги из публикации не подменяют исходный план и не подаются в оптимизатор как будущие знания.',
                description='Реальные агрегированные объёмы; сценарные даты, пункты отправления и условия. '+
                'Факт и оба модельных плана — три разных объекта. Выигрыш модели не равен доказанной экономии 2015 года.'))


def provenance_table(scenario):
    rows=scenario.get('parameter_provenance',[])
    if isinstance(rows,dict):
        rows=[dict(parameter=k,basis=str(v)) for k,v in rows.items()]
    return pd.DataFrame(rows).rename(columns=dict(parameter='Параметр',value='Значение',kind='Происхождение',basis='Объяснение',source='Источник'))
