"""Три воспроизводимых сценария планировщика: «Всё хорошо», «Возникли ограничения», «Критическая ситуация».

python scripts/build_experiments.py  ->  data/northern_supply/experiments/{good,restricted,critical}.json

Одинаковые заказы, тарифы, начальные запасы и сеть (Яна и Индигирка); меняются только условия перевозки.
Исходный план составлен по сведениям на 27.08.2026 (base_date), решение принимается 31.08.2026 (as_of),
когда опубликованы новые условия. Объёмы, запасы, мощности и тарифы — СИНТЕТИЧЕСКИЕ; у каждого параметра
есть поле basis. Направления перевозок взяты из открытых закупок (docs/CUSTOMER_ENERGOTRANSSNAB.md):
дизельное топливо Усть-Куйга → Батагай (АО «Энерготрансснаб» для АО «Сахаэнерго») и контейнеры
Якутск → Чокурдах (ФГБУ «Якутское УГМС»). Объёмы этих закупок не раскрыты — массы условные.
"""
from copy import deepcopy
from datetime import date, timedelta
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASE = json.loads((ROOT / 'data/northern_supply/yana_2026.json').read_text(encoding='utf-8'))
OUT = ROOT / 'data/northern_supply/experiments'
SYN = 'СИНТЕТИЧЕСКОЕ допущение'
BASE_DATE, AS_OF, HORIZON = date(2026, 8, 27), date(2026, 8, 31), 42
DAYS = [AS_OF + timedelta(days=i) for i in range(1, HORIZON + 15)]
BAR_CLOSE = date(2026, 10, 1)    # S09: баровые участки закрыты с 30.09 (последний день — 30.09)
LENA_CLOSE = date(2026, 10, 11)  # реестр навигации: Жиганск — Быков Мыс до 10.10

CARGO_ALL = ['coal', 'diesel', 'build', 'food', 'containers']


def nodes():
    out = [deepcopy(n) for n in BASE['nodes']]
    out.append(dict(id='batagay', name='Батагай', lat=67.65501, lon=134.63821, storage_capacity_t=8000,
                    handling_capacity_t_day=800, holding_rub_t_day=17.4, idle_rub_t_day=5,
                    coordinate_source='https://geocoding-api.open-meteo.com/v1/search?language=ru&name=Батагай',
                    coordinate_kind='settlement_reference_point',
                    basis=f'координаты — центр населённого пункта; склад, перевалка, хранение и простой — {SYN}'))
    return out


def routes():
    base = {r['id']: deepcopy(r) for r in BASE['routes']}
    for r in base.values():
        if r['mode'] == 'river':
            r['allowed_cargo'] = sorted(set(r['allowed_cargo']) | {'containers'}) if r['id'] in (
                'lena_down', 'sea_indigirka', 'sea_yana', 'yana_river') else r['allowed_cargo']
    base['lena_down']['allowed_cargo'] = ['containers', 'food']
    base['air_chokurdakh']['allowed_cargo'] = ['containers', 'food']
    out = [base[k] for k in ('lena_down', 'sea_yana', 'yana_river', 'yana_lighter', 'sea_indigirka', 'indigirka_river',
                             'indigirka_lighter', 'air_kuyga', 'air_chokurdakh')]
    out.append(dict(id='yana_upper', name='Верхняя Яна: Усть-Куйга — Батагай', origin='ust_kuyga', destination='batagay',
                    mode='river', duration_days=5, capacity_t_day=600, transport_rub_t=6500, transfer_rub_t=1625,
                    trip_capacity_t=600, trip_fixed_rub=900000, empty_draft_m=0.8, loaded_draft_m=1.6, under_keel_m=0.2,
                    allowed_cargo=['diesel', 'food'], geometry_kind='schematic',
                    basis='направление — закупки АО «Энерготрансснаб» (перевозка нефтепродуктов по Яне Усть-Куйга — Батагай, '
                          f'2024; 9,4 тыс. т дизтоплива в 2019 г. — PortNews); танкер 600 т, осадка, тариф и рейс — {SYN}'))
    out.append(dict(id='winter_kuyga_batagay', name='Зимник: Усть-Куйга — Батагай', origin='ust_kuyga', destination='batagay',
                    mode='road', duration_days=3, capacity_t_day=200, transport_rub_t=9000, transfer_rub_t=800,
                    allowed_cargo=['diesel', 'food', 'coal'], geometry_kind='schematic',
                    basis=f'используется только после официального открытия; мощность и тариф — {SYN}'))
    out.append(dict(id='air_batagay', name='Авиа: Якутск — Батагай', origin='yakutsk', destination='batagay', mode='air',
                    duration_days=1, capacity_t_day=6, transport_rub_t=250000, transfer_rub_t=0, allowed_cargo=['food'],
                    geometry_kind='schematic', basis=f'тариф — внутри диапазона T-PAL-2026 (210–390 руб./кг); ёмкость — {SYN}'))
    return out


def orders():
    common = dict(change_rub_t=300)
    return [
        dict(id='ETS-DT-BATAGAY', cargo='diesel', cargo_name='Дизельное топливо (АО «Энерготрансснаб» для АО «Сахаэнерго»)',
             cargo_constraints='наливной груз: танкер или бочки на зимнике, авиация не допускается',
             quantity_t=2400, origin='ust_kuyga', destination='batagay', release_on='2026-08-28', due_on='2026-09-25',
             priority=1, allowed_modes=['river', 'road'], planned_departure='2026-09-03', planned_route=['yana_upper'],
             emergency_routes=['winter_kuyga_batagay'],
             basis=f'направление, груз и состав услуг — запрос RH26082600055 от 26.08.2026 (data/raw/procurement/01_*); масса и сроки — {SYN}', **common),
        dict(id='ETS-COAL-KUYGA', cargo='coal', cargo_name='Уголь для котельных (АО «Энерготрансснаб»)',
             cargo_constraints='навалочный груз', quantity_t=6000, origin='tiksi', destination='ust_kuyga',
             release_on='2026-08-28', due_on='2026-09-22', priority=1, allowed_modes=['river'],
             planned_departure='2026-09-08', planned_route=['sea_yana', 'yana_river'], emergency_routes=[],
             basis=f'направление — уголь Нижнеянск — Усть-Куйга (PortNews, 2019); масса и сроки — {SYN}', **common),
        dict(id='UGMS-CONT-CHOK', cargo='containers', cargo_name='Контейнерные грузы (ФГБУ «Якутское УГМС»)',
             cargo_constraints='2 контейнера (карточка закупки); масса и размер не раскрыты; авиацией — только мелкие места', quantity_t=40, origin='yakutsk',
             destination='chokurdakh', release_on='2026-08-28', due_on='2026-09-30', priority=2,
             allowed_modes=['river', 'air'], planned_departure='2026-09-05', planned_route=['lena_down', 'sea_indigirka'],
             emergency_routes=[],
             basis=f'направление, 2 контейнера, контракт 13.08.2026 — карточка закупки ФГБУ «Якутское УГМС» (data/raw/procurement/02_*); масса 40 т — {SYN}', **common),
        dict(id='IND-DT-BG', cargo='diesel', cargo_name='Дизельное топливо (Белая Гора)', cargo_constraints='наливной груз',
             quantity_t=1500, origin='tiksi', destination='belaya_gora', release_on='2026-08-28', due_on='2026-09-28',
             priority=1, allowed_modes=['river'], planned_departure='2026-09-06',
             planned_route=['sea_indigirka', 'indigirka_river'], emergency_routes=[],
             basis=f'{SYN}: масса, сроки', **common),
        dict(id='FOOD-BATAGAY', cargo='food', cargo_name='Продовольствие (Батагай)', cargo_constraints='генеральный груз',
             quantity_t=150, origin='yakutsk', destination='batagay', release_on='2026-08-28', due_on='2026-10-05',
             priority=1, allowed_modes=['river', 'air'], planned_departure='2026-09-01',
             planned_route=['lena_down', 'sea_yana', 'yana_river', 'yana_upper'], emergency_routes=['air_batagay'],
             basis=f'{SYN}: масса, сроки', **common),
    ]


def inventory():
    b = f'{SYN}: запас, потребление, страховой запас'
    return [dict(node='batagay', cargo='diesel', initial_t=900, daily_consumption_t=25, safety_stock_t=300, priority=1, basis=b),
            dict(node='ust_kuyga', cargo='coal', initial_t=800, daily_consumption_t=30, safety_stock_t=300, priority=1, basis=b),
            dict(node='chokurdakh', cargo='containers', initial_t=0, daily_consumption_t=0, safety_stock_t=0, priority=2, basis=b),
            dict(node='belaya_gora', cargo='diesel', initial_t=400, daily_consumption_t=12, safety_stock_t=150, priority=1, basis=b),
            dict(node='batagay', cargo='food', initial_t=120, daily_consumption_t=3, safety_stock_t=40, priority=1, basis=b)]


DEPTH = {'lena_down': 3.4, 'sea_yana': 3.2, 'yana_river': 3.6, 'yana_lighter': 3.6, 'sea_indigirka': 3.2,
         'indigirka_river': 3.5, 'indigirka_lighter': 3.5, 'yana_upper': 2.0}


def row(rid, d, published, *, kind, closed=False, capacity, depth=None, delay=0, source):
    return dict(route_id=rid, date=d.isoformat(), published_on=published.isoformat(), kind=kind, confirmed=True,
                closed=closed, capacity_t=capacity, depth_m=depth, delay_days=delay, source=source)


def base_calendar(rs):
    """Сведения на 27.08: реестр (официально), плановые глубины и мощности (синтетика), зимник не открыт."""
    out = []
    for r in rs:
        for d in DAYS:
            if r['id'] == 'winter_kuyga_batagay':
                out.append(row(r['id'], d, BASE_DATE, kind='official', closed=True, capacity=0,
                               source='Зимник не открыт: открытие только по официальному статусу; на дату решения его нет'))
            elif r['id'] in ('sea_yana', 'sea_indigirka') and d >= BAR_CLOSE:
                out.append(row(r['id'], d, BASE_DATE, kind='official', closed=True, capacity=0,
                               source='S09: закрытие баровых участков с 30.09'))
            elif r['id'] == 'lena_down' and d >= LENA_CLOSE:
                out.append(row(r['id'], d, BASE_DATE, kind='official', closed=True, capacity=0,
                               source='Реестр навигации 2026: Жиганск — Быков Мыс до 10.10'))
            elif r['mode'] == 'air':
                out.append(row(r['id'], d, BASE_DATE, kind='synthetic', capacity=r['capacity_t_day'],
                               source=f'{SYN}: ёмкость рейсов'))
            else:
                out.append(row(r['id'], d, BASE_DATE, kind='synthetic', capacity=r['capacity_t_day'], depth=DEPTH[r['id']],
                               source=f'{SYN}: плановая глубина и мощность на 27.08'))
    return out


def between(a, b):
    a, b = date.fromisoformat(a), date.fromisoformat(b)
    return [d for d in DAYS if a <= d <= b]


def restricted(rs):
    """Маловодье на верхней Яне и перекатах, шторм на море у Индигирки, нелётная погода в Батагае (публикации 31.08)."""
    up = {r['id']: r for r in rs}
    out = []
    for d in between('2026-09-01', '2026-09-13'):
        out.append(row('yana_upper', d, AS_OF, kind='forecast', capacity=600, depth=1.3,
                       source='Прогноз навигации, выпуск 31.08: спад воды на верхней Яне до 1,3 м; подъём с 14.09 (сценарий)'))
    for d in between('2026-09-14', '2026-10-20'):
        out.append(row('yana_upper', d, AS_OF, kind='forecast', capacity=600, depth=2.0,
                       source='Прогноз навигации, выпуск 31.08: подъём воды на верхней Яне с 14.09 (сценарий)'))
    for d in between('2026-09-05', '2026-09-20'):
        out.append(row('yana_river', d, AS_OF, kind='forecast', capacity=1200, depth=2.4,
                       source='Прогноз навигации, выпуск 31.08: перекаты Яны 2,4 м 05–20.09 — суда 2,9 м в грузу не проходят (сценарий)'))
    for d in between('2026-09-04', '2026-09-08'):
        out.append(row('sea_indigirka', d, AS_OF, kind='forecast', capacity=up['sea_indigirka']['capacity_t_day'],
                       depth=3.2, delay=2, source='Штормовое предупреждение 31.08: море у бара Индигирки, переход дольше на 2 сут (сценарий)'))
    for d in between('2026-09-10', '2026-09-11'):
        out.append(row('air_batagay', d, AS_OF, kind='forecast', closed=True, capacity=0,
                       source='Прогноз погоды 31.08: нелётная погода в Батагае 10–11.09 (сценарий)'))
    return out


def critical(rs):
    """Ранний лёд и маловодье на обеих реках: закрываются бар Индигирки, перекаты Яны и Индигирки, верхняя Яна.

    Исходный план по прежним датам и маршрутам почти не проходит; корректировка меняет пути:
    уголь и топливо Белой Горы — лихтерами, контейнеры Чокурдаха — авиацией вместо Лены и моря,
    топливо Батагая — раньше, пока верхняя Яна открыта. Часть угля всё равно не успевает.
    """
    out = []
    for d in between('2026-09-08', '2026-10-20'):
        out.append(row('yana_upper', d, AS_OF, kind='official', closed=True, capacity=0,
                       source='АЛБ, извещение 31.08: верхняя Яна закрывается для судов с 08.09 — маловодье (сценарий)'))
    for d in between('2026-09-03', '2026-10-20'):
        out.append(row('yana_river', d, AS_OF, kind='official', closed=True, capacity=0,
                       source='АЛБ, извещение 31.08: перекаты Нижнеянск — Усть-Куйга закрыты для судов с осадкой 2,9 м (сценарий)'))
        out.append(row('yana_lighter', d, AS_OF, kind='forecast', capacity=400, depth=1.2,
                       source='Прогноз навигации, выпуск 31.08: 1,2 м на перекатах — лихтеры с неполной загрузкой (сценарий)'))
    for d in between('2026-09-08', '2026-10-20'):
        out.append(row('sea_indigirka', d, AS_OF, kind='official', closed=True, capacity=0,
                       source='Штормовое предупреждение и прогноз льда 31.08: бар Индигирки закрыт с 08.09 (сценарий)'))
    for d in between('2026-09-04', '2026-10-20'):
        out.append(row('indigirka_river', d, AS_OF, kind='official', closed=True, capacity=0,
                       source='АЛБ, извещение 31.08: перекаты Чокурдах — Белая Гора закрыты для судов с осадкой 2,9 м (сценарий)'))
    return out


CASES = {
    'good': ('Всё хорошо', 'Условия благоприятные, речные маршруты доступны, мощности достаточны.', lambda rs: []),
    'restricted': ('Возникли ограничения', 'Маловодье на верхней Яне (до 13.09) и перекатах Яны (2,4 м, 05–20.09), шторм у бара '
                   'Индигирки (+2 сут), нелётная погода в Батагае 10–11.09.', restricted),
    'critical': ('Критическая ситуация', 'Ранний лёд и маловодье: бар Индигирки закрыт с 08.09, перекаты Яны (с 03.09) и '
                 'Индигирки (с 04.09) закрыты для судов, верхняя Яна — с 08.09; лихтеры на Яне идут с неполной загрузкой; '
                 'зимник ещё не открыт; авиация мала и не берёт топливо.', critical),
}


def build(key):
    title, text, extra = CASES[key]
    rs = routes()
    return dict(schema_version=1, id=f'experiment_{key}', title=f'Эксперимент: {title}', synthetic=True,
                base_date=BASE_DATE.isoformat(), as_of=AS_OF.isoformat(), horizon_days=HORIZON, plan_split_by_capacity=True,
                description=f'{text} Заказы, тарифы, запасы и сеть одинаковы во всех трёх сценариях. Исходный план — '
                            f'по сведениям на {BASE_DATE:%d.%m.%Y}; условия обновлены {AS_OF:%d.%m.%Y}. Все объёмы, '
                            'запасы, мощности и тарифы, кроме авиатарифа, — синтетические.',
                nodes=nodes(), routes=rs, orders=orders(), inventory=inventory(), execution=[],
                calendar=base_calendar(rs) + extra(rs), sources=BASE['sources'],
                conditions_changed=text)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    for key in CASES:
        (OUT / f'{key}.json').write_text(json.dumps(build(key), ensure_ascii=False, indent=1), encoding='utf-8')
        print('ok', key)


if __name__ == '__main__':
    main()
