"""Сценарий «Яна и Индигирка, навигация 2026» для модели корректировки (М3).

Реальные опоры (источники в поле sources): даты событий навигации 2026,
осадка основных судов 2,2 м порожнём / 2,9 м в грузу, авиатарифы, тарифы
хранения и перевалки, координаты пунктов, плановый конец баровой навигации.

Синтетика (помечена в каждой строке): объёмы и сроки заявок, запасы и
потребление получателей, выделенные мощности флота, речные тарифы, глубина бара.

Перекаты Яны и Индигирки — прогноз okno/navigation_forecast.py, выпускаемый
каждые 5 суток: глубина по нижней границе прогноза расхода GloFAS (пересчёт
расхода в глубину — явное допущение), закрытие — с 90 %-й даты начала
ледовых явлений. Опубликованные факты (S09, LORP) добавляются отдельными версиями.

Календарь хранится версиями по дате публикации: модель на дату решения видит
только версии, опубликованные не позже этой даты.

Запуск: python scripts/build_yana_2026.py  ->  data/northern_supply/yana_2026.json
"""
from datetime import date, timedelta
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from okno import navigation_forecast as NF  # noqa: E402

OUT = ROOT / 'data/northern_supply/yana_2026.json'
SYN = 'СИНТЕТИЧЕСКОЕ допущение'

SOURCES = [
    dict(id='S03', title='Администрация Ленского бассейна: итоги арктической навигации 2026, закрытие обстановки на Яне и Индигирке (19.10.2026)',
         url='https://www.albvvp.ru/press-center/news/novosti-organizatsii/itogi-arkticheskoy-navigatsii-2026-goda-zakrytie-sudokhodnoy-obstanovki-na-rekakh-yana-i-indigirka/',
         kind='event'),
    dict(id='S04', title='ЯСИА: итоги навигации 2026, авиадоставка 11 т продуктов в Усть-Куйгу 13 и 15 октября (24.10.2026)',
         url='https://ysia.ru/v-yakutii-podveli-itogi-navigatsii-2026-goda-i-opredelili-zadachi-po-zimnemu-zavozu-gruzov/', kind='event'),
    dict(id='S06', title='ЯСИА: суда «Сибирский» и «Ленанефть», осадка 2,2 м порожнём и до 2,9 м в грузу (19.10.2026)',
         url='https://ysia.ru/s-nachala-navigatsii-2026-dlya-nuzhd-yakutii-otgruzheno-bolee-964-tysyach-tonn-gruzov/', kind='fleet'),
    dict(id='S07', title='PortNews: последствия шторма, повреждение обстановки и замытие прорезей (10.09.2026)',
         url='https://portnews.ru/news/396783/', kind='signal'),
    dict(id='S08', title='PortNews: прогноз неблагоприятной погоды и снижения воды на ближайшую неделю (20.09.2026)',
         url='https://portnews.ru/news/397223/', kind='signal'),
    dict(id='S09', title='PortNews: календарь закрытия отдельных участков (22.09.2026)',
         url='https://portnews.ru/news/397328/', kind='signal'),
    dict(id='S11', title='«Полярные авиалинии»: грузовой тариф Якутск → Усть-Куйга 280 руб./кг с 24.09.2026',
         url='https://polar-aero.ru/passazhiru/aviabilety/tarify/', kind='tariff'),
    dict(id='LORP', title='ПАО «ЛОРП»: ранний ледостав и шуга 8 баллов у Нижнеянска с 5 октября 2026',
         url='https://lorp.ru/about/news/lorp-zavez-v-arktiku-svyshe-350-tysyach-tonn-gruza/', kind='event'),
    dict(id='T-PAL-2023', title='«Полярные авиалинии»: продукты Якутск → Белая Гора 198 руб./кг (тариф 2023)',
         url='https://polar-aero.ru/upload/iblock/aa4/1usqxkqbfj78dmsz7v88h6qunfb1za21.pdf', kind='tariff'),
    dict(id='T-PAL-2026', title='«Полярные авиалинии»: авиадоставка в арктические улусы 210–390 руб./кг (2026)',
         url='https://polar-aero.ru/uslugi/osnovnye/gruzoperevozki/', kind='tariff'),
    dict(id='P-PORT', title='Регулируемый тариф хранения грузов и угля в речных портах РС(Я): 522 руб./т·мес = 17,4 руб./т·сут (2024)',
         url='https://docs.cntd.ru/document/815008591', kind='price'),
    dict(id='P-YKT', title='Хранение на площадках Якутского речного порта: 28,1 руб./т·сут (2025)',
         url='https://starway-ykt.ru/wp-content/uploads/2020/12/Prikaz-ob-ustanovlenii-tarifov-1.pdf', kind='price'),
    dict(id='P-SNGS', title='АО «Саханефтегазсбыт»: приём-отпуск нефтепродуктов на нефтебазе от 1 625 руб./т (2024)',
         url='https://aosngs.ru/', kind='price'),
]

GEO = 'https://geocoding-api.open-meteo.com/v1/search?language=ru&name='


def node(id, name, lat, lon, storage, handling, holding, basis):
    return dict(id=id, name=name, lat=lat, lon=lon, storage_capacity_t=storage, handling_capacity_t_day=handling,
                holding_rub_t_day=holding, idle_rub_t_day=5, coordinate_source=GEO+name,
                coordinate_kind='settlement_reference_point',
                basis=f'координаты — центр населённого пункта; хранение — {basis}; склад, обработка и простой — {SYN}')


NODES = [
    node('yakutsk', 'Якутск', 62.03114, 129.72289, 50000, 5000, 28.1, 'P-YKT'),
    node('tiksi', 'Тикси', 71.69075, 128.86523, 50000, 3000, 17.4, 'P-PORT'),
    node('nizhneyansk', 'Нижнеянск', 71.4403, 136.13585, 25000, 2500, 17.4, 'P-PORT'),
    node('ust_kuyga', 'Усть-Куйга', 70.00208, 135.54877, 30000, 2000, 17.4, 'P-PORT'),
    node('chokurdakh', 'Чокурдах', 70.61828, 147.89693, 10000, 1500, 17.4, 'P-PORT'),
    node('belaya_gora', 'Белая Гора', 68.53823, 146.1852, 10000, 1000, 17.4, 'P-PORT'),
]

BIG = dict(empty_draft_m=2.2, loaded_draft_m=2.9, under_keel_m=0.2)    # S06; запас под килем — синтетика
LIGHT = dict(empty_draft_m=0.6, loaded_draft_m=1.4, under_keel_m=0.2)  # мелкосидящий флот / лихтеры — синтетика
BULK = ['coal', 'diesel', 'build', 'food']


def route(id, name, origin, destination, mode, days, cap, rub_t, transfer, cargo, basis, **draft):
    return dict(id=id, name=name, origin=origin, destination=destination, mode=mode, duration_days=days,
                capacity_t_day=cap, transport_rub_t=rub_t, transfer_rub_t=transfer, allowed_cargo=cargo,
                geometry_kind='schematic', basis=basis, **draft)


RIVER_BASIS = f'осадка — S06; длительность, мощность и тариф — {SYN}; перевалка — P-SNGS'
LIGHT_BASIS = f'лихтеровка мелкосидящим флотом: осадка, длительность, мощность и тариф — {SYN}; перевалка — P-SNGS'
ROUTES = [
    route('lena_down', 'Лена: Якутск — Тикси', 'yakutsk', 'tiksi', 'river', 6, 500, 5000, 1625, ['food'], RIVER_BASIS, **BIG),
    route('sea_yana', 'Море и бар Яны: Тикси — Нижнеянск', 'tiksi', 'nizhneyansk', 'river', 3, 1500, 7000, 1625, BULK, RIVER_BASIS, **BIG),
    route('yana_river', 'Яна (перекаты): Нижнеянск — Усть-Куйга', 'nizhneyansk', 'ust_kuyga', 'river', 2, 1200, 4000, 1625, BULK, RIVER_BASIS, **BIG),
    route('yana_lighter', 'Яна, лихтеровка: Нижнеянск — Усть-Куйга', 'nizhneyansk', 'ust_kuyga', 'river', 3, 400, 9000, 1625, BULK, LIGHT_BASIS, **LIGHT),
    route('sea_indigirka', 'Море и бар Индигирки: Тикси — Чокурдах', 'tiksi', 'chokurdakh', 'river', 4, 900, 9000, 1625, BULK, RIVER_BASIS, **BIG),
    route('indigirka_river', 'Индигирка (перекаты): Чокурдах — Белая Гора', 'chokurdakh', 'belaya_gora', 'river', 3, 600, 6000, 1625, BULK, RIVER_BASIS, **BIG),
    route('indigirka_lighter', 'Индигирка, лихтеровка: Чокурдах — Белая Гора', 'chokurdakh', 'belaya_gora', 'river', 4, 250, 11000, 1625, BULK, LIGHT_BASIS, **LIGHT),
    route('air_kuyga', 'Авиа: Якутск — Усть-Куйга', 'yakutsk', 'ust_kuyga', 'air', 1, 6, 280000, 0, ['food'],
          f'тариф — S11 (280 руб./кг); ёмкость 6 т/сут — {SYN}'),
    route('air_white', 'Авиа: Якутск — Белая Гора', 'yakutsk', 'belaya_gora', 'air', 1, 6, 198000, 0, ['food'],
          f'тариф — T-PAL-2023 (198 руб./кг, 2023); ёмкость — {SYN}'),
    route('air_chokurdakh', 'Авиа: Якутск — Чокурдах', 'yakutsk', 'chokurdakh', 'air', 1, 6, 300000, 0, ['food'],
          f'тариф — оценка внутри диапазона T-PAL-2026 (210–390 руб./кг); ёмкость — {SYN}'),
]


def order(id, cargo, name, qty, origin, dest, release, due, prio, depart, planned, emergency=()):
    return dict(id=id, cargo=cargo, cargo_name=name, quantity_t=qty, origin=origin, destination=dest,
                release_on=release, due_on=due, priority=prio, planned_departure=depart,
                planned_route=list(planned), emergency_routes=list(emergency), change_rub_t=300,
                basis=f'объём, сроки и плановая отправка — {SYN}; направление — диагностика (docs/02_yakutia_diagnosis.md)')


ORDERS = [
    order('YANA-COAL', 'coal', 'Уголь (Верхоянский район, далее зимником)', 9000, 'tiksi', 'ust_kuyga',
          '2026-09-15', '2026-10-05', 1, '2026-09-25', ['sea_yana', 'yana_river']),
    order('YANA-FUEL', 'diesel', 'Дизельное топливо', 4000, 'tiksi', 'ust_kuyga',
          '2026-09-18', '2026-10-05', 1, '2026-09-27', ['sea_yana', 'yana_river']),
    order('YANA-FOOD', 'food', 'Продовольствие', 250, 'yakutsk', 'ust_kuyga',
          '2026-09-19', '2026-10-08', 1, '2026-09-21', ['lena_down', 'sea_yana', 'yana_river'], ['air_kuyga']),
    order('YANA-BUILD', 'build', 'Стройматериалы', 3000, 'tiksi', 'ust_kuyga',
          '2026-09-15', '2026-10-05', 2, '2026-09-23', ['sea_yana', 'yana_river']),
    order('IND-FUEL-BG', 'diesel', 'Дизельное топливо', 3000, 'tiksi', 'belaya_gora',
          '2026-09-18', '2026-10-05', 1, '2026-09-24', ['sea_indigirka', 'indigirka_river']),
    order('IND-FUEL-CH', 'diesel', 'Дизельное топливо', 1500, 'tiksi', 'chokurdakh',
          '2026-09-18', '2026-10-05', 1, '2026-09-26', ['sea_indigirka']),
    order('IND-FOOD-BG', 'food', 'Продовольствие', 150, 'yakutsk', 'belaya_gora',
          '2026-09-19', '2026-10-08', 1, '2026-09-21', ['lena_down', 'sea_indigirka', 'indigirka_river'], ['air_white']),
    order('IND-FOOD-CH', 'food', 'Продовольствие', 120, 'yakutsk', 'chokurdakh',
          '2026-09-19', '2026-10-08', 1, '2026-09-22', ['lena_down', 'sea_indigirka'], ['air_chokurdakh']),
]


def stock(node, cargo, initial, consumption, prio, safety):
    return dict(node=node, cargo=cargo, initial_t=initial, daily_consumption_t=consumption, priority=prio,
                safety_stock_t=safety, basis=SYN)


INVENTORY = [
    stock('ust_kuyga', 'coal', 500, 15, 1, 150), stock('ust_kuyga', 'diesel', 300, 8, 1, 80),
    stock('ust_kuyga', 'food', 20, 1.0, 1, 8), stock('ust_kuyga', 'build', 0, 0, 2, 0),
    stock('belaya_gora', 'diesel', 250, 6, 1, 60), stock('belaya_gora', 'food', 25, 0.9, 1, 8),
    stock('chokurdakh', 'diesel', 200, 5, 1, 50), stock('chokurdakh', 'food', 18, 0.8, 1, 6),
]

# Уже исполненная часть плана на дату решения: первая партия угля прошла бар до снижения воды.
EXECUTION = [dict(id='EXEC-COAL-1', order_id='YANA-COAL', route_id='sea_yana', quantity_t=2000,
                  departed_on='2026-09-16', expected_arrival_on='2026-09-19', arrived_on='2026-09-19',
                  reported_on='2026-09-19', cost_rub=2000*(7000+1625), basis=SYN)]

START, END = date(2026, 9, 10), date(2026, 10, 15)
BAR = ('sea_yana', 'sea_indigirka')
RIFTS = {'yana_river': 'Яна', 'yana_lighter': 'Яна', 'indigirka_river': 'Индигирка', 'indigirka_lighter': 'Индигирка'}
# Даты выпуска прогноза перекатов и ледовых явлений (каждые 5 суток с начала периода).
ISSUES = [date(2026, 9, 10)+timedelta(days=5*i) for i in range(6)]


def days(a=START, b=END):
    d = a
    while d <= b:
        yield d; d += timedelta(days=1)


def row(rid, d, published, depth, closed, source, cap=None):
    r = next(x for x in ROUTES if x['id'] == rid)
    return dict(route_id=rid, date=d.isoformat(), published_on=published, confirmed=True, closed=closed,
                capacity_t=r['capacity_t_day'] if cap is None else cap, depth_m=depth if r['mode'] == 'river' else None,
                source=source)


def rift_rows(issue):
    """Перекаты по прогнозу, выпущенному в день issue: глубина по нижней границе (10 %)
    прогноза расхода, закрытие — с 90 %-й даты начала ледовых явлений (правило выбрано
    ретро-проверкой на сезонах 2005–2025, okno/northern_retro.py)."""
    rows = []
    for river in ('Яна', 'Индигирка'):
        depth = NF.depth_forecast(river, issue)
        ice = NF.navigation_end(river, issue)
        close = issue+timedelta(days=1) if ice['reached'] else ice['q90']
        rating = NF.ratings()[river]
        source = (f'Модель навигации, выпуск {issue:%d.%m}: глубина переката по 10 % прогноза расхода GloFAS '
                  f'(ячейка {NF.POINTS[rating.point]["name"]}); {rating.basis}. '
                  f'Начало ледовых явлений: 10/50/90 % — {ice["q10"]:%d.%m}/{ice["q50"]:%d.%m}/{ice["q90"]:%d.%m}, '
                  f'закрытие с 90 %, медиана — предупреждение; {NF.ICE_BASIS.format(gauge=ice["gauge"], point=NF.POINTS[ice["point"]]["name"])}')
        if issue == date(2026, 9, 20):
            source += '; качественно совпадает с S08 (прогноз снижения воды)'
        if issue == date(2026, 9, 25):
            source += '; в этот день введены ограничения по осадке (S03)'
        for f in depth.itertuples():
            if f.date > END:
                break
            for rid, r in RIFTS.items():
                if r == river:
                    rows.append(row(rid, f.date, issue.isoformat(), round(float(f.depth_low), 2), f.date >= close, source))
    return rows


def calendar():
    rows = []
    # V0, 10.09: исходный навигационный план. Плановый конец баровой навигации 30.09 — S03/S09.
    # Бар зависит от моря и нагона; прогноза для него нет — плановая глубина и опубликованные даты.
    v0 = f'{SYN}: плановая глубина бара; конец баровой навигации 30.09 — S03, S09'
    for d in days():
        for rid in BAR:
            rows.append(row(rid, d, '2026-09-10', 3.2, d > date(2026, 9, 30), v0))
        rows.append(row('lena_down', d, '2026-09-10', 4.0, False, f'{SYN}: глубина Лены вне рассмотрения'))
        for rid in ('air_kuyga', 'air_white', 'air_chokurdakh'):
            rows.append(row(rid, d, '2026-09-10', None, False, f'{SYN}: ёмкость рейсов'))
    # Перекаты Яны и Индигирки: версии прогноза 10.09, 15.09, ..., 05.10 (okno/navigation_forecast.py).
    for issue in ISSUES:
        rows += rift_rows(issue)
    # S09, 22.09: опубликован календарь закрытия: бар закрывается с 30.09.
    v2 = f'S09: закрытие баровых участков с 30.09; глубина — {SYN}'
    for d in days(date(2026, 9, 23)):
        for rid in BAR:
            rows.append(row(rid, d, '2026-09-22', 3.2, d >= date(2026, 9, 30), v2))
    # LORP, 05.10: ранний ледостав и шуга у Нижнеянска с 05.10: Яна закрыта (факт).
    v4 = 'LORP: ранний ледостав и шуга 8 баллов у Нижнеянска с 05.10'
    published = {(r['route_id'], r['date'], r['published_on']) for r in rows}
    for d in days(date(2026, 10, 6)):
        for rid in ('yana_river', 'yana_lighter'):
            if (rid, d.isoformat(), '2026-10-05') in published:  # заменяем строку модели того же дня
                rows = [r for r in rows if (r['route_id'], r['date'], r['published_on']) != (rid, d.isoformat(), '2026-10-05')]
            rows.append(row(rid, d, '2026-10-05', None, True, v4))
    return rows


def build():
    return dict(
        schema_version=1, id='yana_indigirka_2026_v1', title='Яна и Индигирка: навигация 2026',
        synthetic=True, base_date='2026-09-20', as_of='2026-09-20', horizon_days=21,
        description=('Ретроспективный сценарий по навигации 2026. Даты событий, осадка судов, авиатарифы, тарифы хранения '
                     'и перевалки — из открытых источников (sources). Объёмы заявок, запасы, мощности флота, речные тарифы '
                     'и глубины по дням синтетические. Это не план оператора и не фактические рейсы.'),
        nodes=NODES, routes=ROUTES, orders=ORDERS, inventory=INVENTORY, execution=EXECUTION,
        calendar=calendar(), sources=SOURCES)


if __name__ == '__main__':
    scenario = build()
    OUT.write_text(json.dumps(scenario, ensure_ascii=False, indent=1)+'\n', encoding='utf-8')
    print(f'{OUT.relative_to(ROOT)}: {len(scenario["orders"])} заявок, {len(scenario["routes"])} плеч, '
          f'{len(scenario["calendar"])} строк календаря')
