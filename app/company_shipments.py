"""Public procurement evidence and clearly separated model deliveries."""
import json

import pandas as pd
import streamlit as st

from app import ui

from okno import organizations as O
from okno import plan_digest as D
from okno.case_evidence import route_diagram_svg
from app import planner_view as PV
from app.scenario_selection import choose_example


def render(planner_page=None, embedded=False):
    if not embedded:
        st.set_page_config(page_title='Энерготрансснаб · перевозки', page_icon='🚢', layout='wide')
    st.subheader('Перевозки АО «Энерготрансснаб»')
    st.write('Открытые закупки показывают, какие перевозки нужны организации. '
             'Модельные примеры ниже показывают работу корректировщика на таких направлениях.')
    evidence, examples = st.tabs(['Открытые закупки', 'Пример снабжения и изменения маршрутов'])
    p = O.profile()
    sources = {s['id']: s for s in p['sources']}
    with evidence:
        st.info('Карточки закупок не доказывают выполнение рейса. Массы, расписание, флот и итоговые ставки '
                'берутся из договора и ТЗ; неизвестные параметры здесь не дополняются вымышленными значениями.')
        rows = [dict(Закупка=r['id'], Предмет=r['subject'], Дата=r['published_on'],
                     Статус=r['status'], Услуги=r['services'],
                     Цена='Не раскрыта' if r['price_rub'] is None else f"{r['price_rub']:,.2f} {r['price_unit']}",
                     Источник=sources[r['source_id']]['url']) for r in p['procurements']]
        st.dataframe(pd.DataFrame(rows), hide_index=True, width='stretch',
                     column_config={'Источник': st.column_config.LinkColumn('Источник')})
        ui.caption('Усть-Куйга → Батагай — подтверждённое направление запроса по Яне. '
                   'Закупка по трём рекам не раскрывает полный маршрут каждой партии. '
                   'Заказ Якутского УГМС в Чокурдах не объявляется заказом этой компании.')
        st.download_button('Скачать сведения о закупках', json.dumps(p['procurements'], ensure_ascii=False, indent=2),
                           'energotranssnab_procurements.json', 'application/json', key='ets_procurements')
    with examples:
        st.info('Разбираем отдельный учебный план снабжения «Энерготрансснаба». Он не зависит от выбора слева, '
                'пока вы не нажмёте «Открыть этот пример в планировщике».')
        s, c = PV._run_experiment(str(O.DEMO_PATH))
        st.warning('СИНТЕТИЧЕСКИЙ ПРИМЕР: 4 модельных получателя, 9 940 т. '
                   'Массы, сроки, тарифы, объекты, расход и ограничения заданы для проверки модели. '
                   'Это не утверждённые рейсы и не подтверждённая экономия компании.')
        if st.button('Открыть этот пример в планировщике', key='ets_shipments_open', type='primary',
                     on_click=choose_example, args=(O.DEMO_NAME, O.DEMO_PATH)):
            if planner_page is not None:
                st.switch_page(planner_page)
        PV.plan_overview(s, c, 'ets_shipments')
        st.subheader('Схема изменения отдельной поставки')
        names = {n['id']: n['name'] for n in s['nodes']}
        changed = [o['id'] for o in s['orders'] if
                   set(D.used_routes(c['proposal'], o['id'])) !=
                   set(D.used_routes(c['baseline'], o['id']) or D.planned(s, o))]
        options = changed + [o['id'] for o in s['orders'] if o['id'] not in changed]
        oid = st.selectbox('Поставка', options, key='ets_route_order',
                           format_func=lambda value: next(f"{o.get('cargo_name',o['cargo'])} → {names[o['destination']]}" for o in s['orders'] if o['id']==value))
        svg = route_diagram_svg(s, c, oid)
        st.image(svg, width='stretch')
        st.download_button('Скачать схему (SVG)', svg, f'{oid}_routes.svg', 'image/svg+xml', key='ets_route_svg')
        with st.expander('Договоры и состав тарифов'):
            st.dataframe(O.tariff_table(s), hide_index=True, width='stretch')
            ui.caption('Признак включённой обработки исключает её повторное начисление. '
                       'Цена всего лота не превращается в тариф руб./т.')
