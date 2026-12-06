"""Documented cases in the same plan template, with assumptions behind details."""
import json

import pandas as pd
import streamlit as st

from app import ui

from okno import real_shipments as R
from okno.northern_supply import compare, engine_fingerprint
from app import planner_view as PV


@st.cache_data(show_spinner=False, max_entries=24)
def _calculate(serialized, engine_sha256):
    # Include the input and model version: a changed parameter never reuses an old result.
    return compare(json.loads(serialized))


def _run(scenario):
    return _calculate(json.dumps(scenario, sort_keys=True, ensure_ascii=False), engine_fingerprint())


def _evidence(case, data, source, scenario=None):
    with st.expander('Полные исходные данные, источники и допущения', expanded=False):
        st.markdown('**Что опубликовано, отдельно от результатов модели**')
        st.link_button('Открыть источник поставки', source['url'])
        ui.caption(f"{source['publisher']} · публикация {source['published_on']} · проверено {source['checked_on']}. {source['access']}")
        st.dataframe(R.fact_table(case), hide_index=True, width='stretch')
        ui.caption('Пусто = не опубликовано. Отгрузка и прибытие к причалу не засчитываются как подтверждённая доставка.')
        for note in case['notes']:
            st.write('• ' + note)
        balance=R.volume_balance(case)
        if balance:
            st.markdown('**Опубликованный план → факт по получателям**')
            st.dataframe(pd.DataFrame(balance).rename(columns=dict(destination='Получатель', planned_t='План, т',
                         delivered_t='Доставлено, т', uncovered_t='Разница до плана, т', overdelivery_t='Сверх плана, т')),
                         hide_index=True, width='stretch')
            ui.caption('Это арифметика среза; индивидуальные договорные сроки отдельно не восстановлены.')
        if scenario:
            st.markdown('**Откуда взят каждый параметр расчёта**')
            st.dataframe(R.provenance_table(scenario), hide_index=True, width='stretch')
            st.download_button('Скачать сценарий со всеми допущениями', json.dumps(scenario, ensure_ascii=False, indent=2),
                               scenario['id']+'.json', 'application/json', key='mixed_download')
        st.download_button('Скачать реестр фактов и источников', json.dumps(data, ensure_ascii=False, indent=2),
                           'documented_shipments.json', 'application/json', key='real_all_facts')


def _sensitivity(case, cycle, rate):
    with st.expander('Дополнительно: сравнить нормальную воду, маловодье и закрытие', expanded=False):
        ui.caption('Одинаковые грузы, ставки и флот; меняется только состояние реки. '
                   'Меньшие расходы при недоставке не считаются экономией.')
        context=(case['id'], cycle, rate, engine_fingerprint())
        if st.button('Сравнить три состояния реки', key='mixed_compare'):
            with st.spinner('Сравниваем три состояния…'):
                rows=[]
                for name in R.CONDITIONS:
                    s=R.mixed_scenario(case['id'], name, cycle_days=cycle, rate_factor=rate)
                    v=_run(s);p=v['proposal']
                    rows.append({'Условия':R.CONDITIONS[name][0], 'Нужно, т':sum(o['quantity_t'] for o in s['orders']),
                                 'Доставлено, т':p['delivered_t'], 'Осталось, т':p['remaining_t'],
                                 'Расходы модели, руб.':p['remaining_cost_rub'],
                                 'Экономия модели при полном выполнении, руб.':v['savings_rub'] if v['savings_eligible'] else None})
                st.session_state['mixed_sensitivity']=dict(context=context, rows=rows)
        stored=st.session_state.get('mixed_sensitivity')
        if stored and stored['context']==context:
            st.dataframe(pd.DataFrame(stored['rows']), hide_index=True, width='stretch')


def _mixed(case, data, source):
    ui.caption('Реальные объёмы + сценарные даты, мощности и цены. Результат — условная проверка, '
               'а не утверждённый план компании и не доказанная историческая экономия.')
    with st.form('mixed_parameters', border=True):
        st.markdown('**Что можно изменить в расчёте**')
        a,b,c=st.columns(3)
        condition=a.selectbox('Состояние реки', list(R.CONDITIONS),
                              format_func=lambda x:R.CONDITIONS[x][0], key='mixed_condition',
                              help='Условная глубина: 2,0 м / 1,4 м / проход закрыт. Это не исторические замеры.')
        cycle=b.slider('Оборот судна, суток', 8, 14, 10, key='mixed_cycle',
                       help='Допущение. Меняет среднюю мощность: выделенный флот × 600 т / оборот.')
        rate=c.slider('Множитель стоимости перевозки', .5, 2., 1., .25, key='mixed_rate',
                      help='Меняет условные ставки перевозки и перегрузки. Другие расходы остаются прежними.')
        st.form_submit_button('Пересчитать план', key='mixed_run', type='primary')
    s=R.mixed_scenario(case['id'], condition, cycle_days=cycle, rate_factor=rate)
    with st.spinner('Рассчитываем поставки…'):
        result=_run(s)
    # The selector, passport, weekly comparison and effects are shared with the old examples.
    PV.weekly_tab(s, result, prefix='mixed_m3', per_delivery_maps=True)
    _sensitivity(case, cycle, rate)
    _evidence(case, data, source, s)


def _manifest(case):
    st.markdown('**Накладные известны; готового расчётного расписания пока нет**')
    st.info('Массы и маршрут документированы. Для расчёта нужны даты, тарифы, мощности, запасы, исполнение '
            'и календарь. Заполните заготовку и укажите происхождение параметров в parameter_provenance.')
    a,b=st.columns(2)
    a.download_button('Накладные CSV', (R.DIRECTORY/'yana_2024_waybills.csv').read_bytes(),
                      'yana_2024_waybills.csv', 'text/csv', key='real_manifest_csv')
    b.download_button('Заготовка для расчёта', json.dumps(R.blueprint(case), ensure_ascii=False, indent=2),
                      'yana_2024_operator_template.json', 'application/json', key='real_m3_template')
    with st.expander('Накладные: грузы и масса'):
        st.dataframe(pd.DataFrame(case['manifest'])[['waybill_id','cargo_name','quantity_t']], hide_index=True, width='stretch')
        ui.caption(f"{len(case['manifest'])} видимых строк; всего {sum(r['quantity_t'] for r in case['manifest']):.1f} т. Это перечисленная партия, не весь договор.")
    up=st.file_uploader('Дополненный сценарий JSON', type=['json'], key='real_m3_upload')
    ack=st.checkbox('Условия дополнены явно; результат модели не является доказанной исторической экономией', key='real_ack')
    if up and ack:
        try:
            if up.size>2_000_000:
                raise ValueError('JSON ограничен 2 МБ')
            s=R.bind_scenario(case, json.loads(up.getvalue().decode('utf-8-sig')))
            if st.button('Проверить и рассчитать', type='primary', key='real_m3_run'):
                st.session_state['real_operator_input']=json.dumps(s, sort_keys=True, ensure_ascii=False)
            if st.session_state.get('real_operator_input')==json.dumps(s, sort_keys=True, ensure_ascii=False):
                PV.weekly_tab(s, _run(s), prefix='real_m3', per_delivery_maps=True)
        except (ValueError,TypeError,KeyError,RuntimeError) as exc:
            st.error(str(exc))


def render():
    data=R.catalog();sources={s['id']:s for s in data['sources']}
    st.subheader('Реальные поставки')
    ui.caption('Отдельные примеры. Выбор здесь не меняет сценарии вкладок «Яна», «Индигирка» и недельного плана.')
    case=st.selectbox('Какую поставку разбираем', data['cases'], format_func=lambda c:c['title'], key='real_case')
    source=sources[case['source_id']]
    st.markdown('**'+case['title']+'**')
    st.write(case['organization'])
    ui.caption('Река: '+case['river']+' · срез источника: '+case['observed_on']+' · '+case['status'])
    if case['id'] in ('yana_2015','indigirka_2015'):
        _mixed(case, data, source)
    else:
        st.dataframe(R.fact_table(case), hide_index=True, width='stretch')
        if case.get('manifest'):
            _manifest(case)
        else:
            st.info('Источник подтверждает отгрузку, но не раскрывает полный план и конечное прибытие. '
                    'Этот случай пока показан как документированный факт, без расчёта экономии.')
        _evidence(case, data, source)
