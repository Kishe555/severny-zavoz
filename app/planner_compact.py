"""One concise decision screen; complete detail is downloaded as one report."""
import hashlib
import json

import pandas as pd
import streamlit as st

from app import ui
import streamlit.components.v1 as components

from okno import planner_presentation as P, planner_weekly as W, river_view as RV
from okno.northern_supply import compare, engine_fingerprint, load_scenario, day
from app.lena_case_map import html as map_html
from okno import organizations as O


def organization_tools(s,cmp):
    st.subheader('Запасы объектов снабжения')
    rows=O.supply_rows(s,cmp)
    risky=[r for r in rows if r['proposal_first_shortage']]
    if risky:
        earliest=min(r['proposal_first_shortage'] for r in risky)
        st.warning(f'В расчётном плане дефицит у {len(risky)} получателей; первая дата {earliest}. '
                   'Сравните сроки прибытия и доступные мощности.')
    st.dataframe(O.supply_table(s,cmp),hide_index=True,width='stretch')
    ui.caption('Дни без новых поставок рассчитаны по запасу на дату решения и постоянному введённому расходу. '
               'Это условный расчёт, не прогноз отключения. Дефицит учитывает прибытия, включая уже отправленные партии. '
               'Страховой запас — контрольный показатель; М3 не гарантирует его постоянное поддержание.')
    with st.expander('Договорные тарифы: что оплачивается отдельно'):
        st.dataframe(O.tariff_table(s),hide_index=True,width='stretch')
        ui.caption('Если обработка включена в базовый тариф, дополнительная обработка равна нулю. '
                   'Фиксированные рейсы, хранение и простой учитываются отдельно. '
                   'Договор / закупка — справочная связь, не автоматический допуск изменения договора.')


def result_view(s,cmp,prefix='main'):
    if not s['orders']:
        st.info('Нет поставок. Добавьте заказы в разделе «Ввод данных».')
        return
    p=cmp['proposal']
    remaining=p['remaining_t']
    message=W.verdict(s,cmp)
    (st.success if p['status']=='optimal' else st.warning)(message)
    cols=st.columns(3)
    cols[0].metric('Доставлено, т',W.t(p['delivered_t']))
    cols[0].caption('Из них вовремя: '+W.t(sum(o['on_time_t'] for o in p['orders'])))
    cols[1].metric('Осталось доставить, т',W.t(remaining))
    cols[2].metric('Расходы по плану, ₽',f"{p['remaining_cost_rub']:,.0f}".replace(',',' '))
    if not p['movements']:
        st.info('Новых отправок нет. В расходах ниже учтены хранение и ожидание имеющихся запасов. '
                'Проверьте горизонт, допуски и доступность транспорта.')
        routes={r['id']:r['name'] for r in s['routes']}
        blockers=list(dict.fromkeys((routes[c['route_id']],c['reason']) for c in p['capacity'] if c['capacity_t']<=1e-6))
        if blockers:st.dataframe(pd.DataFrame(blockers[:6],columns=['Участок','Причина ограничения']),hide_index=True,width='stretch')
    if p.get('orders_outside_horizon'):
        st.info(f"Горизонт заканчивается {p['horizon_end']}; сроки {len(p['orders_outside_horizon'])} заказов лежат дальше. "
                'Увеличьте горизонт, чтобы оценить их выполнение.')
    st.subheader('Выполнение поставок')
    st.dataframe(P.orders_table(s,cmp),hide_index=True,width='stretch')
    if s.get('organization_id')==O.ORG_ID or any(r.get('facility_id') for r in s['inventory']):
        organization_tools(s,cmp)
    st.subheader('Изменения на карте')
    names={n['id']:n['name'] for n in s['nodes']}
    options=[None]+[o['id'] for o in s['orders']]
    chosen=st.selectbox('Показать груз',options,key=prefix+'_map_order',format_func=lambda oid:'Все поставки' if oid is None else
                        next(f"{o['id']} · {o.get('cargo_name',o['cargo'])} → {names[o['destination']]}" for o in s['orders'] if o['id']==oid))
    components.html(map_html(s,cmp['baseline'],p,order_id=chosen),height=470,scrolling=False)
    ui.caption('На карте можно выбрать неделю. В подсказке участка — тонны, даты и изменение загрузки. Линии схематичны.')
    changes=P.actions_table(s,cmp)
    if chosen is not None:changes=changes[changes['Заказ']==chosen]
    if len(changes):
        shown=changes.copy();shown['Причина']=shown['Причина'].str.slice(0,260)
        st.dataframe(shown,hide_index=True,width='stretch',column_config={
            'Заказ':st.column_config.TextColumn(width='small'),
            'Было':st.column_config.TextColumn(width='medium'),
            'Стало':st.column_config.TextColumn(width='medium'),
            'Первая отправка':st.column_config.TextColumn(width='small'),
            'Причина':st.column_config.TextColumn(width='large')})
    else:st.info('Дополнительных изменений маршрута и графика нет.')
    left,right=st.columns([1.2,1])
    with left:
        st.subheader('График по неделям')
        weekly=P.weekly_compact(s,p,chosen)
        if len(weekly):st.dataframe(weekly,hide_index=True,width='stretch')
        else:ui.caption('Отправок и прибытий в периоде нет.')
        ui.caption('Тонны за выбранный период, включая прибытие уже отправленных партий. Перегрузки не увеличивают доставленный объём.')
    with right:
        st.subheader('Состав расходов')
        st.dataframe(P.costs_table(cmp),hide_index=True,width='stretch')
        ui.caption('Стоимость только рассчитанных операций. Будущий незапланированный довоз сюда не добавляется.')
    saved=W.economics(s,cmp)['saved_rub']
    if saved is not None and saved>0:st.success('Расчётная экономия при одинаковом выполнении: '+W.rub(saved))


@st.cache_data(show_spinner=False)
def example_result(path,content_hash,engine_hash):
    scenario=load_scenario(path)
    return scenario,compare(scenario)


def choose_example(name,path):
    scenario=load_scenario(path)
    st.session_state.update(case_use_demo=True,case_bundled=name,case_as_of=day(scenario['as_of']),
                            case_horizon=scenario['horizon_days'],planner_section='План',case_model_forecast=False,
                            case_weather=False,case_policy=False)
    st.session_state.pop('case_result',None)
    st.session_state.pop('planner_override',None)


def examples_view(experiments):
    st.subheader('Три варианта условий для одних поставок')
    ui.caption('Объёмы, запасы и тарифы одинаковы. Меняются глубины, закрытия и погода. Это демонстрационные сценарии.')
    rows=[]
    for name,path in experiments.items():
        with st.spinner('Проверяем '+name.split(': ')[-1]+'…'):
            s,cmp=example_result(str(path),hashlib.sha256(path.read_bytes()).hexdigest(),engine_fingerprint())
        rows.append(P.scenario_row(name.split(': ')[-1],s,cmp))
    st.dataframe(pd.DataFrame(rows),hide_index=True,width='stretch')
    picked=st.selectbox('Открыть пример',list(experiments),format_func=lambda n:n.split(': ')[-1],key='compact_example')
    st.button('Загрузить в планировщик',type='primary',on_click=choose_example,args=(picked,experiments[picked]),key='compact_load_example')
    ui.caption('В хорошем сценарии изменения могут не требоваться: экономия 0 ₽ — нормальный результат. '
                'При ограничениях важен доставленный объём; при закрытии всех подходящих путей недопоставка показывается явно.')


def river_view(s,cmp):
    river=st.radio('Река',['Яна','Индигирка'],horizontal=True,key='compact_river')
    st.subheader('Условия, влияющие на план: '+river)
    ui.caption('Прогнозный индекс по расходу не является измеренной глубиной. Официальное закрытие действует независимо от прогноза.')
    cond=RV.conditions(s,river,cmp['proposal']['capacity'] if cmp else None)
    if len(cond):
        group=cond.groupby(['Плечо','status'],dropna=False).agg(Дней=('date','size'),Причина=('reason','first')).reset_index()
        group=group.rename(columns={'status':'Состояние'})
        group['Причина']=group['Причина'].str.slice(0,220)
        st.dataframe(group,hide_index=True,width='stretch')
    try:
        from app.planner_view import _river_chart
        data=RV.daily(river,day(s['as_of']))
        st.plotly_chart(_river_chart(river,data,s),width='stretch',key='compact_river_plot')
    except (ValueError,KeyError,OSError) as exc:st.info('Прогноз для этой даты недоступен: '+str(exc))
    ui.caption('Подробный календарь, источники и аудит ограничений включены в полный файл отчёта внизу.')
