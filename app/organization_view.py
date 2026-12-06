"""Evidence-backed customer page, with a path into the energy-supply workflow."""
import json

import pandas as pd
import streamlit as st

from okno import organizations as O
from app import ui
from app.scenario_selection import choose_example


def _ru_date(value):
    """2026-12-05 → 05.12.2026, как в остальном интерфейсе; нераспознанное значение оставляем как есть."""
    parts=str(value).split('-')
    return '.'.join(reversed(parts)) if len(parts)==3 and all(x.isdigit() for x in parts) else value


def render(planner_page=None):
    p=O.profile();sources={s['id']:s for s in p['sources']}
    st.set_page_config(page_title='Северный завоз · Энерготрансснаб',page_icon='🏢',layout='wide')
    ui.inject()
    ui.header('Северный завоз · организация', p['name'],
              f"ИНН {p['inn']} · {p['location']} · источники проверены {_ru_date(p['checked_at'])}")
    st.info(p['pilot_status'])
    st.write(p['purpose'])
    left,right=st.columns([1.3,1])
    with left:
        st.subheader('Рабочий сценарий логиста')
        st.write('Загрузить заявки и факт → проверить запас у объекта → сравнить доступные способы и сроки '
                 '→ согласовать корректировку → скачать полный расчёт.')
        st.write(p['user_hypothesis'])
        if st.button('Открыть демо снабжения энергообъектов',type='primary',key='ets_open_demo'):
            choose_example(O.DEMO_NAME,O.DEMO_PATH)
            if planner_page is not None:st.switch_page(planner_page)
            else:st.success('Демо выбрано для планировщика.')
    with right:
        st.subheader('Что помогает принять решение')
        st.markdown('- Запасы и первая дата расчётного дефицита по объектам.\n'
                    '- Недельные объёмы и изменённая загрузка на карте.\n'
                    '- Состав тарифа без повторного начисления обработки.\n'
                    '- Договор / закупка и организация-получатель в исходных данных.')
        ui.caption('Объекты, запасы, мощности, сроки и цены демо синтетические. Это не реестр заказчика и не его утверждённый план.')
    st.subheader('Что известно и как это влияет на проект')
    facts=[{'Факт':f['fact'],'Следствие для решения':f['implication'],
            'Источник':sources[f['source_id']]['url']} for f in p['facts']]
    st.dataframe(pd.DataFrame(facts),hide_index=True,width='stretch',column_config={
        'Факт':st.column_config.TextColumn(width='large'),
        'Следствие для решения':st.column_config.TextColumn(width='large'),
        'Источник':st.column_config.LinkColumn(display_text='Открыть источник',width='small')})
    st.subheader('Опубликованные запросы и закупки')
    ui.caption('Предмет закупки подтверждает направление работы. Массы и ставки из неполной карточки не восстанавливаются.')
    for item in p['procurements']:
        with st.expander(item['id']+' · '+item['subject']):
            st.write(item['status']+'. Публикация: '+item['published_on']+'.')
            st.write('Состав услуг: '+item['services']+'. НДС: '+item['vat']+'.')
            if item['price_rub'] is None:st.write('Цена: '+item['price_unit']+'.')
            else:st.write(f"Начальная цена: {item['price_rub']:,.2f} {item['price_unit']}.")
            st.link_button('Карточка закупки',sources[item['source_id']]['url'])
    with st.expander('Какие данные нужны от заказчика'):
        for value in p['requested_inputs']:st.write('• '+value)
        ui.caption('Годовой сезонный план и календарь конкретной перегрузочной техники — следующие этапы. '
                   'Сейчас М3 рассчитывает до 70 суток и общие мощности узлов. Страховой запас контролируется в отчёте; '
                   'расчёт не гарантирует его постоянное поддержание.')
    with st.expander('Источники и границы подтверждённых сведений'):
        st.write(p['limitations'])
        for source in p['sources']:
            st.markdown(f"[{source['title']}]({source['url']}) — {source['kind']}; публикация: "
                        f"{source['published_on'] or 'дата не указана'}, проверено {source['checked_at']}.")
        st.download_button('Скачать сведения об организации',json.dumps(p,ensure_ascii=False,indent=2),
                           'energotranssnab_profile.json','application/json',key='ets_profile_download')
