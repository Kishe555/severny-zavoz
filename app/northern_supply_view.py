"""Focused operator workflow reusing the existing Lena M1, M2 and M3 core."""
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
import streamlit.components.v1 as components

from okno.northern_supply import load_scenario,validate,compare,ROOT,engine_fingerprint
from okno.northern_supply_io import merge_tables,csv_bytes,decision_report,save_decision,TABLE_FIELDS
from okno import northern_conditions as conditions
from okno.supply_economics import load_demo_case, DEMO_CASES, planned_budget, cost_audit
from app.lena_case_map import html as map_html

COST_LABELS={'transport':'Перевозка','transfer':'Перегрузка','storage':'Хранение','idle':'Ожидание / простой','revision':'Изменение плана'}
COLORS=['#24659b','#219b8a','#9bbd52','#d89e53','#9268b4']
CARGO_LABELS={'food':'Продовольствие','diesel':'Дизельное топливо','medicine':'Медицинские грузы'}
NAMES={'order_id':'Заявка','cargo':'Груз','origin':'Откуда','destination':'Куда','quantity_t':'Объём, т',
       'departure':'Отправка','arrival':'Прибытие','route_id':'Плечо','mode':'Транспорт','cost_rub':'Расходы, ₽',
       'already_delivered_t':'Уже доставлено, т','delivered_t':'Всего доставлено, т','on_time_t':'В срок, т',
       'due_gap_t':'Не доставлено в срок, т','remaining_t':'Остаток, т','due_on':'Срок','priority':'Категория',
       'complete_on':'Завершение','first_arrival':'Первая новая доставка','node':'Получатель','date':'Дата',
       'stock_t':'Запас, т','backlog_t':'Накопленный дефицит, т','safety_stock_t':'Страховой запас, т',
       'capacity_t':'Мощность отправки, т','reason':'Причина / ограничение','changed':'Изменено','locked':'Исполненное плечо',
       'id':'Идентификатор','release_on':'Готовность груза','planned_departure':'Плановая отправка',
       'planned_route':'Исходные плечи','emergency_routes':'Резервные плечи','change_rub_t':'Изменение, ₽/т·плечо',
       'requires_approval':'Нужно согласование','source':'Основание','published_on':'Опубликовано','known_on':'Известно с',
       'depth_m':'Глубина, м','confirmed':'Допуск подтверждён','closed':'Участок закрыт',
       'initial_t':'Начальный запас, т','daily_consumption_t':'Потребление, т/сут'}


@st.cache_data(show_spinner=False)
def forecast_cached(issue):
    return conditions.model_forecast(issue)


@st.cache_data(show_spinner=False)
def calculate(scenario,policy,weather,provenance):
    return compare(scenario,level_policy=policy,weather_capacity=weather,condition_provenance=provenance)


def table(rows,nodes=None,routes=None):
    frame=pd.DataFrame(rows)
    if 'cargo_name' in frame:frame=frame.drop(columns='cargo_name')
    if 'cargo' in frame:frame['cargo']=frame.cargo.map(lambda value:CARGO_LABELS.get(value,value))
    if nodes:
        for k in ('origin','destination','node'):
            if k in frame:frame[k]=frame[k].map(lambda v:nodes.get(v,{}).get('name',v))
    if routes and 'route_id' in frame:frame['route_id']=frame.route_id.map(lambda v:routes.get(v,{}).get('name',v))
    if routes:
        for key in ('planned_route','emergency_routes'):
            if key in frame:frame[key]=frame[key].map(lambda ids:' / '.join(routes.get(r,{}).get('name',r) for r in ids))
    if 'mode' in frame:frame['mode']=frame['mode'].map({'river':'Река','road_ferry':'Авто + переправа','road':'Авто','air':'Авиация','rail':'Ж/д'})
    numeric=frame.select_dtypes(include='number').columns
    frame[numeric]=frame[numeric].round(3)
    return frame.rename(columns=NAMES)


def render():
    st.set_page_config(page_title='Северный завоз · Лена',page_icon='🌊',layout='wide')
    st.markdown('''<style>.block-container{padding-top:2rem}h1{font-size:2rem}div[data-testid="stMetric"]{background:#f1f7fa;border:1px solid #e1eaf0;border-radius:10px;padding:14px}div[data-testid="stMetricLabel"]{font-size:14px}.case-eyebrow{letter-spacing:2px;color:#427b8c;font-size:13px;font-weight:600}</style>''',unsafe_allow_html=True)
    with st.sidebar:
        st.subheader('Северный завоз · Лена')
        st.caption('Нижний Бестях · Якутск · Жатай · Сангар')
        seed=st.session_state.get('case_upload_seed',0)
        use_demo=st.checkbox('Демонстрационный сценарий',True,key='case_use_demo')
        demo_kind=st.selectbox('Пример',list(DEMO_CASES),format_func=lambda key:DEMO_CASES[key]['title'],
                               key='case_demo_kind') if use_demo else None
        file=None
        if not use_demo:file=st.file_uploader('Сценарий JSON',type=['json'],key=f'case_scenario_{seed}')
        try:
            if not use_demo and file is None:
                st.info('Загрузите сценарий с заявками, запасами, маршрутами и календарём. Шаблон можно скачать в режиме демонстрации.');st.stop()
            if file is not None:
                if file.size>2_000_000:raise ValueError('JSON ограничен 2 МБ')
                scenario=validate(json.loads(file.getvalue().decode('utf-8-sig')))
            else:scenario=load_demo_case(demo_kind)
        except (ValueError,KeyError,TypeError) as exc:st.error(f'Сценарий: {exc}');st.stop()
        scenario['as_of']=str(st.date_input('Дата решения',pd.Timestamp(scenario['as_of']).date(),key='case_as_of'))
        scenario['horizon_days']=st.slider('Горизонт, суток',1,21,int(scenario['horizon_days']),key='case_horizon')
        uploads={}
        with st.expander('План и факт: импорт CSV'):
            st.caption('Заменяет выбранную таблицу сценария. Кодировка UTF-8; порядок столбцов — по шаблону.')
            for kind,label in [('orders','План поставок'),('inventory','Запасы и потребление'),('execution','Исполнение'),('calendar','Допуски, глубины и мощности')]:
                obj=st.file_uploader(label,type=['csv'],key=f'case_csv_{kind}_{seed}')
                if obj:uploads[kind]=obj.getvalue()
        try:scenario=merge_tables(scenario,uploads)
        except (ValueError,KeyError,TypeError) as exc:st.error(f'Импорт: {exc}');st.stop()
        st.divider()
        use_policy=st.checkbox('Политика предосторожности М1',False,key='case_policy')
        threshold=st.number_input('Порог уровня поста, см',value=-30.,disabled=not use_policy,key='case_threshold')
        basis=st.text_input('Основание порога',value='',disabled=not use_policy,key='case_threshold_basis')
        st.caption('Порог — уровень поста, не глубина. Нужны независимые допуски и глубины каждого участка.')
        use_weather=st.checkbox('Ограничивать обработку по погоде',False,key='case_weather')
        speed=st.number_input('Предел ветра, м/с',min_value=.1,value=12.,disabled=not use_weather,key='case_speed')
        gust=st.number_input('Предел порывов, м/с',min_value=.1,value=18.,disabled=not use_weather,key='case_gust')
        st.caption('12/18 м/с — только допущения примера. Рабочие пределы берутся из документов техники.')
        st.caption('Потенциальный заказчик — АО «Росатом Арктика». Партнёрство и финансирование не подтверждены.')
    st.markdown('<div class="case-eyebrow">СЕВЕРНЫЙ ЗАВОЗ · ПИЛОТ НА ЛЕНЕ</div>',unsafe_allow_html=True)
    st.title('Поставки, запасы и корректировка плана')
    st.write('Оцените оставшийся план, сравните стоимость и снабжение получателей, сохраните решение для согласования.')
    st.caption('Это дополнительный экран М3. Основной сайт теперь объединяет разделы «План и корректировка» и «Карта и условия» под одним адресом.')
    if use_demo:st.info(DEMO_CASES[demo_kind]['description'])
    if scenario['synthetic']:
        st.warning('ДЕМОНСТРАЦИЯ: заявки, запасы, тарифы, мощности и навигационные допуски синтетические. '
                   'М1 использует реальный архив Лены. Это не план Росатома и не доказанная экономия.')
    else:st.info('Расчёт по введённым данным оператора. Подтвердите применимость тарифов, мощностей и разрешений.')
    nodes={n['id']:n for n in scenario['nodes']};routes={r['id']:r for r in scenario['routes']}
    frame=meta=None;forecast_error=None
    try:frame,meta=forecast_cached(scenario['as_of'])
    except (ValueError,OSError,KeyError,RuntimeError) as exc:forecast_error=str(exc)
    policy=None;weather=None;policy_error=None
    if use_policy:
        if not basis.strip():policy_error='Укажите основание политики предосторожности.'
        elif frame is None:policy_error='Нет собственного прогноза для этой даты: политика М1 не может быть рассчитана.'
        else:policy=conditions.caution_policy(frame,threshold)
    tabs=st.tabs(['План и корректировка','М1 и наблюдения М2','Данные и обновление','Отчёт'])
    with tabs[2]:
        st.subheader('Входные данные и исходные допущения')
        st.download_button('Скачать полный сценарий JSON',json.dumps(scenario,ensure_ascii=False,indent=2),
                           'lena-scenario.json','application/json',key='case_download_scenario')
        for kind,label in [('orders','План поставок'),('inventory','Запасы и потребление'),('execution','Зафиксированное исполнение'),('calendar','Календарь условий')]:
            with st.expander(label,expanded=kind=='orders'):
                st.dataframe(table(scenario[kind],nodes,routes),hide_index=True)
                st.download_button(f'Скачать CSV: {label}',csv_bytes(scenario[kind],TABLE_FIELDS[kind]),f'lena-{kind}.csv','text/csv',key='case_template_'+kind)
        with st.expander('Транспорт, тарифы и мощности терминалов'):
            st.dataframe(pd.DataFrame(scenario['routes']),hide_index=True)
            st.dataframe(pd.DataFrame(scenario['nodes']),hide_index=True)
            st.caption('Стоимость ожидания — заданная ставка на тонну в сутки, не расчёт фрахта конкретного судна. '
                       'Мощности — выделенный лимит, а не неограниченный доступ к флоту.')
        st.subheader('Обновление открытых источников')
        st.caption('Загружаются свежие измерения поста Якутск и погода для четырёх обзорных точек. '
                   'Они сохраняются отдельно и не подменяют данные исторического решения или веса М1.')
        if st.button('Обновить гидроданные и погоду',key='case_refresh'):
            with st.spinner('Запрашиваем открытые источники…'):
                try:status=conditions.refresh();st.session_state['case_refresh_result']=status
                except (ValueError,OSError,RuntimeError) as exc:st.error(str(exc))
        status=st.session_state.get('case_refresh_result')
        if status:st.dataframe(pd.DataFrame(status['sources']),hide_index=True)
        live=conditions.live_status()
        if live['latest']:
            row=live['latest'];st.caption(f"Последнее известное свежее хранилищу измерение: {row['value_cm']:g} см, "
                                         f"{row['observed_at']}; впервые доступно {row['available_at']}. Это не текущий выпуск М1.")
        st.subheader('Почасовые выпуски погоды для обработки')
        envelopes={}
        for n in scenario['nodes']:
            item=st.file_uploader(f"Погодный JSON: {n['name']}",type=['json'],key='case_wind_'+n['id'])
            if item:
                try:envelopes[n['id']]=json.loads(item.getvalue())
                except ValueError:st.error(f"Не удалось прочитать погоду: {n['name']}")
            else:
                saved=conditions.weather_envelope(n['id'],scenario['as_of'])
                if saved:envelopes[n['id']]=saved
        st.caption('Свежие погодные выпуски из карты доступны и здесь. Для архивного сценария '
                   '2023 года текущая погода не применяется; её время и координаты проверяются отдельно.')
        if use_weather:
            try:
                weather=conditions.operation_capacities(scenario,dict(speed_limit=speed,gust_limit=gust,duration_h=2,batch_t=5,
                         start_hour=8,end_hour=20,max_operation_hours=12),envelopes)
                st.caption('Мощность: партии 5 т по 2 часа, смена 08–20, бюджет 12 часов. Это допущения пилота. '
                           'Неизвестный или просроченный выпуск запрещает отправку, а не даёт бесконечную мощность.')
            except (ValueError,KeyError,TypeError) as exc:policy_error=f'Погода: {exc}'
    provenance=dict(engine_sha256=engine_fingerprint(),threshold_basis=basis if use_policy else None,
                    weather_limits=dict(speed_limit=speed,gust_limit=gust,duration_h=2,batch_t=5) if use_weather else None,
                    weather_sources={k:dict(sha256=v.get('sha256'),fetched_at=v.get('fetched_at')) for k,v in envelopes.items()} if use_weather else {},
                    model=meta if use_policy else None)
    context=hashlib.sha256(json.dumps(dict(scenario=scenario,policy=policy,weather=sorted((str(k),v) for k,v in (weather or {}).items()),
                                       use_weather=use_weather,provenance=provenance),sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    result=st.session_state.get('case_result')
    with tabs[0]:
        a,b,c=st.columns(3)
        a.metric('Заявок',len(scenario['orders']));b.metric('Общий объём, т',f"{sum(o['quantity_t'] for o in scenario['orders']):g}")
        c.metric('Исполненных / начатых плеч',len([r for r in scenario['execution'] if r['reported_on']<=scenario['as_of']]))
        st.subheader('Исходные обязательства')
        st.dataframe(table(scenario['orders'],nodes,routes),hide_index=True)
        budget=planned_budget(scenario)
        st.caption(f"Смета оставшейся перевозки и перегрузки по исходным плечам: {budget['remaining_transport_handling_rub']:,.0f} ₽. "
                   'Без хранения, простоя и проверки расписания; не используется для расчёта экономии.')
        if policy_error:st.error(policy_error)
        run=st.button('Рассчитать риск и корректировку',type='primary',disabled=bool(policy_error),key='case_run')
        if run or (result is None and not policy_error):
            try:
                with st.spinner('М3: сначала критические поставки, затем полные расходы…'):
                    result=calculate(scenario,policy,weather if use_weather else None,provenance)
                st.session_state['case_result']=result;st.session_state['case_result_context']=context
            except (ValueError,RuntimeError,KeyError) as exc:
                st.error(str(exc));result=None
        current=bool(result) and st.session_state.get('case_result_context')==context and not policy_error
        if result and not current:st.info('Входные данные изменились. Пересчитайте корректировку; прежний результат скрыт.')
        if current:
            a,b=result['baseline'],result['proposal']
            columns=st.columns(4)
            columns[0].metric('М3: оставшиеся расходы',f"{b['remaining_cost_rub']:,.0f} ₽".replace(","," " ))
            columns[1].metric('М3: доставлено в срок',f"{sum(r['on_time_t'] for r in b['orders']):.1f} т")
            columns[2].metric('М3: дефицит',f"{b['shortage_ton_days']:.1f} т·сут")
            columns[3].metric('М3: авиация',f"{b['air_t']:.1f} т")
            st.dataframe(pd.DataFrame([
                {'Вариант':'Без раннего перепланирования + довоз','Оставшиеся расходы, ₽':round(a['remaining_cost_rub'],2),'Авиация, т':round(a['air_t'],3)},
                {'Вариант':'Корректировка М3','Оставшиеся расходы, ₽':round(b['remaining_cost_rub'],2),'Авиация, т':round(b['air_t'],3)}]),hide_index=True)
            if result['savings_eligible']:
                st.success(f"При сопоставимом сервисе расчётная разница: {result['savings_rub']:,.0f} ₽. {result['notice']}.")
            else:st.info('Сервис отличается или обязательства ещё не выполнены полностью. Разница затрат не называется экономией: сравните недопоставку и дефицит.')
            st.caption('Вариант без раннего перепланирования начинает отправки не раньше исходных дат и использует заданные резервные плечи, затем минимизирует '
                       'неизбежную недопоставку и расходы. М3 может переносить неисполненные отправки и выбирать совместимые плечи. '
                       'Оба варианта используют одинаковые тарифы, допуски и общие мощности.')
            st.subheader('Вариант без раннего перепланирования и М3 на карте')
            components.html(map_html(scenario,a,b),height=405,scrolling=False)
            st.caption('Синий пунктир — без раннего перепланирования с доступным довозом; зелёный — М3. '
                       'Точки — населённые пункты. Подтверждённой геометрии фарватеров нет.')
            left,right=st.columns(2)
            with left:
                st.subheader('Полные оставшиеся расходы')
                figure=go.Figure()
                for color,(key,label) in zip(COLORS,COST_LABELS.items()):
                    figure.add_bar(name=label,x=['Без раннего переноса','Корректировка'],y=[a['costs'][key],b['costs'][key]],marker_color=color)
                figure.update_layout(barmode='stack',height=330,margin=dict(l=5,r=5,t=10,b=10),yaxis_title='Рубли',legend=dict(orientation='h'))
                st.plotly_chart(figure,width='stretch')
                st.caption(f"Уже понесённые расходы: {b['sunk_cost_rub']:,.0f} ₽ в обоих вариантах; они не исчезают при пересчёте.")
                air=[r for r in cost_audit(scenario,result)['baseline'] if r['mode']=='air']
                if air:st.caption('Цена резерва: '+'; '.join(f"{r['quantity_t']:.1f} т × {r['transport_rub_t']:,.0f} ₽/т = {r['transport_rub']:,.0f} ₽ только перевозка" for r in air)+'. Тарифы примера синтетические.')
            with right:
                st.subheader('Запас и накопленный дефицит')
                choices=[(r['node'],r['cargo']) for r in scenario['inventory']]
                selected=st.selectbox('Получатель / груз',choices,format_func=lambda x:nodes[x[0]]['name']+' / '+CARGO_LABELS.get(x[1],x[1]),key='case_stock_selection')
                figure=go.Figure()
                for name,p,color in [('Исходный',a,'#6789b0'),('М3',b,'#168b7a')]:
                    rows=[r for r in p['inventory'] if (r['node'],r['cargo'])==selected]
                    figure.add_scatter(name=f'{name}: запас',x=[r['date'] for r in rows],y=[r['stock_t'] for r in rows],line=dict(color=color))
                    figure.add_scatter(name=f'{name}: дефицит',x=[r['date'] for r in rows],y=[r['backlog_t'] for r in rows],line=dict(color=color,dash='dot'))
                reserve=next(r['safety_stock_t'] for r in scenario['inventory'] if (r['node'],r['cargo'])==selected)
                figure.add_hline(y=reserve,line_dash='dash',line_color='#d39a43',annotation_text='Страховой запас')
                figure.update_layout(height=280,margin=dict(l=5,r=5,t=10,b=10),yaxis_title='Тонны',xaxis_tickformat='%d.%m',legend=dict(orientation='h'))
                st.plotly_chart(figure,width='stretch')
                st.caption('Страховой запас — предупреждающий ориентир. Жёсткая цель М3 — избежать дефицита потребления и выполнить сроки критических заявок.')
            st.subheader('Риск и результат по каждой заявке')
            combined=[]
            for before,after in zip(a['orders'],b['orders']):
                combined.append({'Заявка':after['order_id'],'Получатель':nodes[after['destination']]['name'],
                                 'В срок: исходный, т':before['on_time_t'],'В срок: М3, т':after['on_time_t'],
                                 'Не доставлено в срок: М3, т':after['due_gap_t'],'Завершение М3':after['complete_on'] or 'Не завершается в горизонте'})
            st.dataframe(pd.DataFrame(combined).round(3),hide_index=True)
            st.subheader('Почему предлагаются изменения')
            st.dataframe(table(result['changes']),hide_index=True)
            with st.expander('Отправки, зафиксированный факт и календарь ограничений'):
                st.write('Новые отправки М3');st.dataframe(table(b['movements'],nodes,routes),hide_index=True)
                st.write('Уже отправленные плечи — не перепланируются');st.dataframe(pd.DataFrame(b['locked_movements']),hide_index=True)
                st.write('Ограничения, известные на дату решения');st.dataframe(table(b['capacity'],nodes,routes),hide_index=True)
            for kind,rows in [('movements',b['movements']),('inventory',b['inventory']),('orders',b['orders'])]:
                st.download_button('Скачать '+{'movements':'отправки','inventory':'запасы','orders':'результат по заявкам'}[kind],csv_bytes(rows),f'lena-{kind}-result.csv','text/csv',key='case_export_'+kind)
            note=st.text_input('Комментарий логиста к выбранному варианту',key='case_decision_note')
            if st.button('Сохранить вариант для согласования',key='case_save_decision'):
                try:identifier=save_decision(scenario,result,note);st.success('Сохранён вариант '+identifier+'. Фактическое исполнение не изменено.')
                except (ValueError,OSError) as exc:st.error(str(exc))
    with tabs[1]:
        st.subheader('М1: уровень Лены у Якутска, пост 3045')
        st.caption('Повторно используются веса CatBoost и летняя калибровка okno/low_water.py. '
                   'Горизонт — 1–7 суток; статистический порог не является навигационным ограничением.')
        if frame is None:st.info(forecast_error or 'Для этой даты нет подготовленного пакета М1.')
        else:
            fig=go.Figure();fig.add_scatter(x=frame.target_date,y=frame.upper_cm,line=dict(width=0),showlegend=False)
            fig.add_scatter(x=frame.target_date,y=frame.lower_cm,line=dict(width=0),fill='tonexty',fillcolor='rgba(36,123,155,.15)',name='Номинальный 80%-й интервал')
            fig.add_scatter(x=frame.target_date,y=frame.predicted_cm,name='М1',line=dict(color='#167d9d'))
            fig.add_scatter(x=frame.target_date,y=frame.persistence_cm,name='Сохранение уровня',line=dict(color='#8a9cac',dash='dot'))
            fig.update_layout(height=350,xaxis_tickformat='%d.%m',yaxis_title='см относительно нуля поста',margin=dict(l=10,r=10,t=10,b=10))
            st.plotly_chart(fig,width='stretch');st.dataframe(frame,hide_index=True)
            st.caption(f"Обучение до {meta['train_until']}; калибровка {meta['calibration_year']}; последний вход: {meta['latest_input_cm']:g} см.")
            st.caption(f"Вероятности в таблице относятся к уровню ≤ {meta['threshold_cm']:.1f} см — статистическому порогу q20. Это не вероятность срыва поставки.")
            st.info('Уровень поста не преобразуется в глубину. По умолчанию М1 — предупреждающий контекст; '
                    'при явном включении порога действует только консервативная политика оператора поверх независимых допусков.')
        st.subheader('М2: спутниковое наблюдение, известное на дату решения')
        try:
            observed=conditions.satellite(scenario['as_of'])
            if observed is None:st.info('Для выбранной даты нет сохранённого доступного результата М2. Более поздние снимки не подставляются.')
            else:
                path,snapshot=observed
                st.write(f"Съёмка: {snapshot['acquired_at']}; генерация продукта: {snapshot['product_generated_at']}; обработка М2: {snapshot['processed_at']}.")
                st.json({k:v for k,v in snapshot.items() if k in ('algorithm','statistics','stats','acquired_at','product_generated_at')})
                previews=[path.parent/name for name in snapshot.get('files',{}) if name.endswith('.png')]
                if previews:st.image(str(previews[0]),caption='Сохранённый результат М2. Вода на снимке не подтверждает глубину и проход судна.')
        except (ValueError,OSError,KeyError) as exc:st.warning('М2: '+str(exc))
    with tabs[3]:
        if current:
            report=decision_report(scenario,result,meta)
            st.download_button('Скачать отчёт по решению',report,'lena-decision-report.md','text/markdown',key='case_report_download')
            st.markdown(report)
        else:st.info('Пересчитайте текущий сценарий, чтобы получить соответствующий входным данным отчёт.')
        st.subheader('Источники и происхождение')
        for source in scenario.get('sources',[]):
            if source.get('url'):st.link_button(source['title'],source['url'])
            else:st.caption(source['title']+' · '+source['kind'])
        st.caption('М1: okno/low_water.py и models/flood_m1_quantile. М2: okno/flood_m2.py. '
                   'М3: service-first из okno/economic_planner.py + okno/northern_supply.py. '
                   'Погода: okno/handling_wind.py. Измерения: okno/flood_observations.py.')
