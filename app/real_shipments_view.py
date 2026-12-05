"""Actual cargo records, missing-data audit and a gated conditional M3 run."""
import json
import hashlib

import pandas as pd
import streamlit as st

from okno import real_shipments as R
from okno.northern_supply import compare, engine_fingerprint
from app import planner_view as PV


def render():
    data=R.catalog();sources={s['id']:s for s in data['sources']}
    st.subheader('Реальные поставки: источники, план и факт')
    st.write('Здесь документированные перевозки. Исходные числа сохранены с источниками, датами и стадией исполнения. '
             'Ниже — смешанные расчёты: реальные объёмы, аналоги судов и явно указанные синтетические условия.')
    case=st.selectbox('Какой реальный случай разбираем',data['cases'],format_func=lambda c:c['title'],key='real_case')
    source=sources[case['source_id']]
    st.markdown('**'+case['title']+'**')
    st.caption('Река: '+case['river']+' · срез: '+case['observed_on']+' · '+case['status'])
    st.write(case['organization'])
    st.link_button('Открыть источник',source['url'])
    st.caption(f"{source['publisher']} · публикация {source['published_on']} · проверено {source['checked_on']}. {source['access']}")
    st.dataframe(R.fact_table(case),hide_index=True,width='stretch')
    st.caption('Пусто = не опубликовано. Отгрузка и прибытие к причалу не засчитываются как подтверждённая доставка.')
    for note in case['notes']:st.write('• '+note)
    balance=R.volume_balance(case)
    if balance:
        st.markdown('**Проверка опубликованного объёма: план → факт**')
        st.dataframe(pd.DataFrame(balance).rename(columns=dict(destination='Получатель',planned_t='План, т',
                     delivered_t='Доставлено, т',uncovered_t='Разница до плана, т',overdelivery_t='Сверх плана, т')),
                     hide_index=True,width='stretch')
        st.caption('Это арифметика среза по пунктам; договорные сроки и их соблюдение отдельно не восстановлены.')
    st.markdown('**Готовность к честному расчёту корректировки**')
    st.dataframe(pd.DataFrame([{'Данные':'Груз и опубликованные объёмы','Состояние':'Есть, с указанной стадией исполнения'},
                  {'Данные':'Индивидуальные рейсы, даты готовности и сроки','Состояние':'Не раскрыты полностью'},
                  {'Данные':'Измеренные глубины, осадка, подтверждённые допуски','Состояние':'Нужны для всех расчётных плеч и дат'},
                  {'Данные':'Тарифы, хранение, простой, доступный флот и мощности','Состояние':'Не раскрыты; не заменяются нулём'},
                  {'Данные':'Подтверждённая экономия реальной организации','Состояние':'По этим публикациям не вычисляется'}]),
                 hide_index=True,width='stretch')
    if case['id'] in ('yana_2015','indigirka_2015'):
        st.markdown('### Условный расчёт: реальные объёмы + открытые допущения')
        st.warning('Это не восстановленный утверждённый план компании. Сведения из публикации — факты, '
                   'параметры ниже — аналоги и синтетика. Расчёт не доказывает историческую экономию.')
        a,b,c=st.columns(3)
        condition=a.selectbox('Условия для подробного разбора',list(R.CONDITIONS),format_func=lambda x:R.CONDITIONS[x][0],key='mixed_condition')
        cycle=b.slider('Оборот судна, суток (допущение)',8,14,10,key='mixed_cycle')
        rate=c.slider('Множитель условных ставок',.5,2.,1.,.25,key='mixed_rate')
        s=R.mixed_scenario(case['id'],condition,cycle_days=cycle,rate_factor=rate)
        st.dataframe(R.provenance_table(s),hide_index=True,width='stretch')
        st.caption('Это не статистические средние: для них нет выборки рейсов. Глубина меняет допустимую загрузку '
                   'и суточную мощность. При полном закрытии подтверждённого обхода нет — модель показывает недопоставку.')
        st.download_button('Скачать смешанный сценарий со всеми допущениями',json.dumps(s,ensure_ascii=False,indent=2),
                           s['id']+'.json','application/json',key='mixed_download')
        context=hashlib.sha256((json.dumps(s,sort_keys=True,ensure_ascii=False)+engine_fingerprint()).encode()).hexdigest()
        if st.button('Рассчитать и сравнить три состояния реки',key='mixed_run',type='primary'):
            with st.spinner('М3: нормальные условия, маловодье и закрытие…'):
                variants={}
                for name in R.CONDITIONS:
                    variant=R.mixed_scenario(case['id'],name,cycle_days=cycle,rate_factor=rate)
                    variants[name]=compare(variant)
                st.session_state['mixed_calculation']=dict(context=context,variants=variants)
        stored=st.session_state.get('mixed_calculation')
        if stored and stored['context']==context:
            st.markdown('**Чувствительность к состоянию реки: одинаковые грузы, ставки и флот**')
            rows=[]
            for name,v in stored['variants'].items():
                p=v['proposal']
                rows.append({'Условия':R.CONDITIONS[name][0],'Нужно, т':sum(o['quantity_t'] for o in s['orders']),
                             'Доставлено, т':p['delivered_t'],'Осталось, т':p['remaining_t'],
                             'Расходы модели, руб.':p['remaining_cost_rub'],
                             'Сопоставимая экономия модели, руб.':v['savings_rub'] if v['savings_eligible'] else None})
            st.dataframe(pd.DataFrame(rows),hide_index=True,width='stretch')
            st.caption('Меньшие расходы при недоставке не являются экономией. Отсутствие изменений — допустимый '
                       'результат: исходный план уже пытается отгрузить груз при первой возможности.')
            PV.plan_overview(s,stored['variants'][condition],'mixed_m3')
    if case.get('manifest'):
        st.markdown('**Реальные накладные: вход для М3**')
        st.dataframe(pd.DataFrame(case['manifest'])[['waybill_id','cargo_name','quantity_t']],hide_index=True,width='stretch')
        st.caption(f"Видимых строк: {len(case['manifest'])}, сумма: {sum(r['quantity_t'] for r in case['manifest']):.1f} т. "
                   'Это перечисленная партия, не весь договор и не весь завоз региона.')
        a,b=st.columns(2)
        a.download_button('Скачать фактические накладные CSV',(R.DIRECTORY/'yana_2024_waybills.csv').read_bytes(),
                           'yana_2024_waybills.csv','text/csv',key='real_manifest_csv')
        b.download_button('Заготовка сценария М3: заполнить неизвестное',json.dumps(R.blueprint(case),ensure_ascii=False,indent=2),
                           'yana_2024_operator_template.json','application/json',key='real_m3_template')
        st.info('Известных масс недостаточно для расчёта экономии. Заполните в заготовке даты, тарифы, мощности, '
                'запасы, исполнение и календарь, укажите источники в parameter_provenance. Null нельзя заменять нулём '
                'без основания. Можно оставить подмножество накладных для пилота. Расчёт будет условной реконструкцией.')
        up=st.file_uploader('Сценарий с реальными накладными и дополненными условиями',type=['json'],key='real_m3_upload')
        ack=st.checkbox('Понимаю: изменённый план — расчётная гипотеза; допущения и сведения после даты решения не являются фактом прошлого',key='real_ack')
        if up and ack:
            try:
                if up.size>2_000_000:raise ValueError('JSON ограничен 2 МБ')
                s=R.bind_scenario(case,json.loads(up.getvalue().decode('utf-8-sig')))
                context=hashlib.sha256((json.dumps(s,sort_keys=True,ensure_ascii=False)+engine_fingerprint()).encode()).hexdigest()
                if st.button('Проверить и рассчитать корректировку',type='primary',key='real_m3_run'):
                    with st.spinner('М3: реальные объёмы, явно введённые условия…'):c=compare(s)
                    st.session_state['real_calculation']=dict(context=context,result=c)
                stored=st.session_state.get('real_calculation')
                if stored and stored['context']==context:
                    st.warning('Реальные накладные + дополненные условия. Это результат модели, не доказанная историческая экономия.')
                    PV.plan_overview(s,stored['result'],'real_m3')
            except (ValueError,TypeError,KeyError,RuntimeError) as exc:st.error(str(exc))
    st.download_button('Скачать весь реестр фактов и источников',json.dumps(data,ensure_ascii=False,indent=2),
                       'documented_shipments.json','application/json',key='real_all_facts')
