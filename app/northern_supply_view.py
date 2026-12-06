"""Focused operator workflow reusing the existing Lena M1, M2 and M3 core."""
from copy import deepcopy
from datetime import date, datetime, timezone
import hashlib
import html
import json
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
import streamlit.components.v1 as components

from okno.northern_supply import load_scenario,validate,compare,ROOT,engine_fingerprint,day
from okno.northern_supply_io import MAX_CSV_UPLOAD_MB, merge_tables,csv_bytes,decision_report,save_decision,TABLE_FIELDS
from okno import northern_conditions as conditions
from okno import recommendations
from okno import navigation_view as nav
from okno import river_graph
from okno import river_view as RV
from okno import organizations as O
from okno import plan_comparison as PC
from okno import planner_weekly as W
from okno.northern_supply import MAX_HORIZON
from app import planner_view as PV
from okno.supply_economics import cost_audit
from app.lena_case_map import html as map_html
from app import ui

MAX_SCENARIO_UPLOAD_MB = 2
COST_LABELS={'transport':'Перевозка','transfer':'Перегрузка','storage':'Хранение','idle':'Ожидание / простой','revision':'Изменение плана'}
COLORS=[ui.FAIRWAY,'#1f8a7a','#9aa3ad','#d9822b','#8a5a2b']
CARGO_LABELS={'food':'Продовольствие','diesel':'Дизельное топливо','medicine':'Медицинские грузы','coal':'Уголь','build':'Стройматериалы'}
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


def _mark(fig,x,text,color,dash='dot',y=1.0):
    # add_vline с подписью падает на датах в plotly; подпись ставим отдельно.
    x=str(x);fig.add_vline(x=x,line_color=color,line_dash=dash,line_width=1.5)
    fig.add_annotation(x=x,y=y,yref='paper',text=text,showarrow=False,font=dict(size=11,color=color),xanchor='left',yanchor='top',bgcolor='rgba(255,255,255,.7)')


def depth_figure(p,show_later):
    f,lim,ice=p['forecast'],p['limits'],p['ice']
    fig=go.Figure()
    if not ice['reached']:
        fig.add_vrect(x0=str(ice['q10']),x1=str(ice['q90']),fillcolor='rgba(27,94,122,.07)',line_width=0)
        _mark(fig,ice['q50'],'лёд: медиана',ui.FAIRWAY,'dot',.93)
        _mark(fig,ice['q90'],'закрытие по плану (лёд 90 %)',ui.INK,'dash',.86)
    fig.add_scatter(x=f.date,y=f.depth_90,line=dict(width=0),showlegend=False,hoverinfo='skip')
    fig.add_scatter(x=f.date,y=f.depth_10,line=dict(width=0),fill='tonexty',fillcolor='rgba(27,94,122,.14)',name='Прогноз 10–90 %')
    fig.add_scatter(x=f.date,y=f.depth_50,name='Прогноз, медиана',line=dict(color=ui.FAIRWAY,dash='dash'))
    fig.add_scatter(x=f.date,y=f.depth_low,name='Нижняя граница — в плане М3',line=dict(color=ui.FAIRWAY,width=3))
    fig.add_scatter(x=p['known'].index,y=p['known'].values,name='До даты решения (реконструкция GloFAS)',mode='lines',line=dict(color=ui.INK,width=2))
    if show_later:
        fig.add_scatter(x=p['later'].index,y=p['later'].values,name='Что было потом (ретро)',mode='lines',line=dict(color=ui.DANGER,width=2,dash='dot'))
        if p['river']=='Яна':_mark(fig,date(2026,10,5),'шуга, Яна закрыта (LORP)',ui.DANGER,'solid',.79)
    for value,label,color in [(lim['loaded'],f"судно в грузу: {nav.m(lim['loaded'])} м",ui.DANGER),
                              (lim['empty'],f"порожнее: {nav.m(lim['empty'])} м",'#e0a63a'),
                              (lim['lighter'],f"лихтер в грузу: {nav.m(lim['lighter'])} м",ui.NEUTRAL)]:
        fig.add_hline(y=value,line_color=color,line_dash='dash',line_width=1,annotation_text=label,annotation_position='bottom left',annotation_font_color=color)
    _mark(fig,p['as_of'],'дата решения',ui.INK,'solid',.72)
    if p['closure']:_mark(fig,p['closure'][0],'закрыта по факту',ui.DANGER,'solid',.65)
    fig.update_layout(height=340,margin=dict(l=5,r=5,t=10,b=10),yaxis_title='Глубина переката, м',xaxis_tickformat='%d.%m',
                      legend=dict(orientation='h',y=-.18),hovermode='x unified')
    return fig


def navigation_section(scenario):
    panels=[p for p in (nav.panel(scenario,river) for river in nav.RIVERS) if p]
    if not panels:return
    st.subheader('Что видит модель на дату решения: глубина перекатов и лёд')
    st.caption('Тот же выпуск модели навигации, что попал в календарь и в расчёт М3. Глубина — индекс по прогнозу расхода '
               'GloFAS, привязанный к ограничению осадки 2018 г.: по абсолютной величине он примерно вдвое выше лимитирующих '
               'глубин из бюллетеней АЛБ, по динамике совпадает (сверка — «Справка» → «Ретро-проверка»). Пороги судов — в той же шкале. '
               'Лёд — сумма градусо-дней мороза по ERA5 и датам гидропоста.')
    show_later=st.toggle('Показать, что было на самом деле (ретро; на дату решения неизвестно)',False,key='nav_show_later')
    for column,p in zip(st.columns(len(panels)),panels):
        with column:
            st.markdown(f"**{p['river']}: перекат у пункта {p['point']}** · выпуск {p['issue']:%d.%m}")
            try:st.plotly_chart(depth_figure(p,show_later),width='stretch',key=f"nav_{p['river']}")
            except Exception as exc:st.error(f'График: {exc}')
            st.markdown('\n'.join(f'- {line}' for line in p['summary']))
            if show_later:
                v=nav.verdict(p);lim=nav.m(p['limits']['loaded'])
                if v['forecast'] and v['actual']:
                    lag=(v['actual']-v['forecast']).days
                    when='день в день' if lag==0 else f"прогноз на {abs(lag)} сут {'раньше' if lag>0 else 'позже'}"
                    st.caption(f"Ниже {lim} м: по прогнозу с {v['forecast']:%d.%m}, по факту с {v['actual']:%d.%m} ({when}).")
                elif v['forecast']:st.caption(f"Прогноз: ниже {lim} м с {v['forecast']:%d.%m}; по факту глубина не опускалась ниже порога.")
                elif v['actual']:st.caption(f"Прогноз не видел мелководья; по факту ниже {lim} м с {v['actual']:%d.%m}.")


def graph_figure(g):
    fig=go.Figure()
    for e in g['edges']:
        lat,lon=zip(*e['path']);color=river_graph.STATUS.get(e['status'],'#8a8f98')
        hover=f"<b>{e['name']}</b><br>Состояние: {e['status']}<br>"+'<br>'.join(e['lines'])+f"<br><i>{e['basis']}</i>"
        fig.add_trace(go.Scatter(x=lon,y=lat,mode='lines',line=dict(width=6,color=color),hoverinfo='text',
                                    text=[hover]*len(lat),showlegend=False,name=e['name']))
        mid=len(e['path'])//2;a,b=e['path'][max(mid-1,0)],e['path'][mid]
        pos={'lena_down':'middle right','sea_yana':'top center','yana_river':'middle left','sea_indigirka':'top center',
             'indigirka_river':'middle right'}.get(e['id'],'middle right')
        la,lo=((a[0]+b[0])/2,(a[1]+b[1])/2) if e['id']!='lena_down' else (68.2,127.3)
        fig.add_trace(go.Scatter(x=[lo],y=[la],mode='text',text=[f"<b>{e['status']}</b>"],textposition=pos,
                                    textfont=dict(size=12,color=ui.INK),hoverinfo='skip',showlegend=False))
    n=g['nodes']
    fig.add_trace(go.Scatter(x=[x['lon'] for x in n],y=[x['lat'] for x in n],mode='markers+text',
                                marker=dict(size=10,color=ui.INK,line=dict(width=2,color='white')),
                                text=[x['name'] for x in n],textfont=dict(size=12,color=ui.INK),
                                textposition=[{'tiksi':'middle left','nizhneyansk':'top right','ust_kuyga':'middle right',
                                               'chokurdakh':'middle right','belaya_gora':'middle left','yakutsk':'middle right'}.get(x['id'],'top center') for x in n],
                                hoverinfo='text',name='пункты',showlegend=True))
    c=list(g['critical'].values())
    fig.add_trace(go.Scatter(x=[x[2] for x in c],y=[x[1] for x in c],mode='markers',
                                marker=dict(size=11,symbol=['diamond' if x[3]=='глубина' else 'triangle-up' for x in c],
                                            color='white',line=dict(width=2,color=ui.INK)),
                                text=[x[0] for x in c],hoverinfo='text',name='критические точки (◆ глубина, ▲ лёд)',showlegend=True))
    for label,color in river_graph.LEVELS:
        fig.add_trace(go.Scatter(x=[None],y=[None],mode='lines',line=dict(width=6,color=color),name=label,showlegend=True))
    # A reference diagram needs no external Plotly world topojson. Geographic
    # maps with bundled land/rivers remain in the main route comparison.
    fig.update_layout(height=560,margin=dict(l=0,r=0,t=10,b=0),plot_bgcolor=ui.CANVAS,
                      xaxis=dict(title='Долгота',range=[123,153],showgrid=False),
                      yaxis=dict(title='Широта',range=[61,74],showgrid=False),
                      legend=dict(orientation='h',y=-.18,font=dict(size=11)))
    return fig


def graph_section(scenario):
    g=river_graph.graph(scenario)
    if not g:return
    st.subheader(f"Участки пути на {g['as_of']:%d.%m}: что пройдёт в ближайшие {river_graph.HORIZON} суток")
    st.caption('Узлы — пункты, рёбра — плечи пути судна (схема, не фарватер). Состояние ребра даёт критическая точка его типа: '
               'глубина — прогноз по расходу у перекатов (◆), лёд — пороги гидропоста и погода пункта (▲). '
               'Бары прогнозом не покрыты — по опубликованным датам; Лена — транзит из Якутска по реестру навигации. '
               'Это координатная схема; карты с речной подложкой находятся в сравнении планов. '
               'Наведите на ребро — почему такое состояние.')
    st.plotly_chart(graph_figure(g),width='stretch',key='river_graph')
    st.dataframe(river_graph.table(g),hide_index=True,width='stretch')


def bulletin_section(scenario):
    lim=nav.thresholds(scenario,'Яна')['loaded'];issue=date(2026,9,20)
    c=nav.bulletin_check(issue,lim);b=nav.bulletins()
    b=b[b.date>=pd.Timestamp('2026-09-01')]
    st.markdown('**Проверка прогноза на опубликованных глубинах: бюллетени АЛБ, Яна, сентябрь 2026**')
    fig=go.Figure()
    for (key,name),color in zip(nav.SEGMENTS.items(),[ui.DANGER,'#e0a63a']):
        fig.add_scatter(x=b.date,y=b[f'{key}_cm']/100,name=name,mode='lines+markers',line=dict(color=color,width=2),marker=dict(size=5))
    _mark(fig,issue,'прогноз от 20.09',ui.INK,'solid',1.0)
    if c['forecast_cross']:
        _mark(fig,c['forecast_cross'],f"прогноз: ниже порога с {c['forecast_cross']:%d.%m}",ui.FAIRWAY,'dash',.9)
    _mark(fig,date(2026,9,25),'ограничение по осадке (S03)',ui.DANGER,'dot',.8)
    _mark(fig,date(2026,9,30),'закрытие бара (S03)',ui.INK,'dot',.7)
    fig.update_layout(height=320,margin=dict(l=5,r=5,t=10,b=10),yaxis_title='Лимитирующая глубина, м',xaxis_tickformat='%d.%m',
                      legend=dict(orientation='h',y=-.15),hovermode='x unified')
    st.plotly_chart(fig,width='stretch',key='retro_bulletins')
    st.markdown(
        f"- Прогноз от {c['issue']:%d.%m} (по расходу GloFAS, без бюллетеней) показал уход ниже порога судна в грузу "
        f"с {c['forecast_cross']:%d.%m}.\n"
        f"- По бюллетеню глубина на участке Усть-Куйга — Северный: {nav.m(c['on_issue'])} м на {c['issue']:%d.%m}, "
        f"самое резкое падение — {c['drop_date']:%d.%m} ({nav.m(c['drop_from'])} → {nav.m(c['drop_to'])} м), "
        f"{nav.m(c['last'])} м к {c['last_date']:%d.%m}. Ограничение по осадке введено 25.09.\n"
        f"- Масштаб: по абсолютной величине наш индекс завышен — бюллетень составляет около {100*c['ratio']:.0f}\u00a0% от него "
        f"в сентябре; по динамике корреляция {nav.m(c['corr'])} на {c['n']} выпусках 15.06–30.09. "
        'Перекалибровка по этим бюллетеням и реальные осадки флота — первый шаг пилота.')
    st.caption('Источник: северные бюллетени РЕЧ-22 ФБУ «Администрация Ленского бассейна», 108 выпусков 15.06–30.09.2026, '
               'ссылка на каждый выпуск — в data/navigation/yana_bulletins_2026.csv (ряд собран в форке команды filledWithRum/testik). '
               'Бюллетень может называть разные перекаты одного участка в разные дни.')


def retro_tab(scenario):
    r=nav.retro();chosen=nav.CHOSEN;keys=list(nav.POLICIES)
    st.subheader('Ретро-проверка: как было и как было бы')
    st.info('Разбираем исторический эксперимент Яны и Индигирки, а не текущую поставку компании. '
            'Паспорт ниже относится к сезону 2026 года; для 2005–2025 годов тот же набор учебных заявок сдвигается по датам.')
    PV.plan_passport(scenario)
    st.caption('Логист каждый день с 20.09 перепланирует остаток по тому, что известно в этот день; отправки исполняются против '
               'фактических условий (глубина — реконструкция по GloFAS, закрытие Яны в 2026 г. — шуга 05.10 по LORP). '
               'Заявки синтетические — тот же набор сценария для каждого года. Посадки на мель не моделируются. '
               'Подробно — docs/RETRO_2026.md.')
    bulletin_section(scenario)
    st.markdown('**Навигация 2026: недовоз грузов 1-й категории к сроку**')
    y=r['y2026'];plan=y['plan']['critical_gap_t']
    cols=st.columns(3)
    for col,k in zip(cols,keys):
        v=y[k]['critical_gap_t']
        col.metric(nav.POLICIES[k],f"{recommendations.t(v)} т",delta=None if k=='plan' else f"{100*(v/plan-1):.0f} % к плану",delta_color='inverse')
    st.dataframe(pd.DataFrame([{'Стратегия':nav.POLICIES[k],'Доставлено к 15.10, т':round(y[k]['delivered_t']),
                                'Застряло в пути, т':round(y[k]['stuck_midway_t']),'Не ушло из-за фактических условий, т':round(y[k]['cut_by_actual_t']),
                                'Авиация, т':round(y[k]['air_t']),'Расходы, млн ₽':round(y[k]['cost_mln_rub'],1)} for k in keys]),hide_index=True)
    st.markdown(f"**Сезоны {r['first']}–{r['last']} (n = {r['n']}), тот же набор заявок: недовоз 1-й категории в среднем за сезон**")
    cols=st.columns(3)
    for col,k in zip(cols,keys):
        col.metric(nav.POLICIES[k],f"{recommendations.t(r['mean'][k])} т",
                   delta=None if k=='plan' else f"-{100*r['cut_mean'][k]:.0f} % к плану",delta_color='inverse')
    seasons=r['seasons']
    fig=go.Figure()
    for k,color in zip(keys,[ui.PLAN,'#e0a63a',ui.FAIRWAY]):
        rows=seasons[seasons.rule==k].sort_values('year')
        fig.add_bar(name=nav.POLICIES[k],x=rows.year,y=rows.critical_gap_t,marker_color=color)
    fig.update_layout(barmode='group',height=360,margin=dict(l=5,r=5,t=45,b=10),yaxis_title='Недовоз 1-й кат. к сроку, т',
                      legend=dict(orientation='h',y=1.12,x=0),xaxis=dict(dtick=1,tickangle=-45))
    fig.add_vrect(x0=2025.5,x1=2026.5,fillcolor='rgba(27,94,122,.07)',line_width=0)
    fig.add_annotation(x=2026,y=1,yref='paper',text='проверка',showarrow=False,yanchor='bottom',font=dict(size=11,color=ui.FAIRWAY))
    st.plotly_chart(fig,width='stretch',key='retro_seasons')
    st.markdown('**Что это значит**')
    st.markdown(
        f"- Ежедневная корректировка с прогнозом лучше исходного плана в {r['better_than_plan']} сезонах из {r['n']}: "
        f"недовоз ниже на {100*r['cut_mean'][chosen]:.0f}\u00a0% в среднем, в 2026 г. — на {100*(1-y[chosen]['critical_gap_t']/plan):.0f}\u00a0%.\n"
        f"- Разница эффекта прогноза относительно корректировки без него: {nav.m(100*(r['cut_mean'][chosen]-r['cut_mean']['no_forecast']),1)} п. п.; "
        f"лучше в {r['better_than_no_forecast']} сезонах, хуже в {r['worse_than_no_forecast']}. "
        f"Проверяется фиксированное правило глубина 10 % / лёд 90 %; 2026 г. рассматривается отдельно.\n"
        f"- В 2026 г. недовоз к сроку с прогнозом — {recommendations.t(y[chosen]['critical_gap_t'])} т, "
        f"без прогноза — {recommendations.t(y['no_forecast']['critical_gap_t'])} т. "
        f"С прогнозом из-за фактических условий не ушло {recommendations.t(y[chosen]['cut_by_actual_t'])} т "
        f"запланированного против {recommendations.t(y['no_forecast']['cut_by_actual_t'])} т, застряло в пути "
        f"{recommendations.t(y[chosen]['stuck_midway_t'])} т против {recommendations.t(y['no_forecast']['stuck_midway_t'])} т, "
        f"авиацией перевезено {recommendations.t(y[chosen]['air_t'])} т. "
        f"Это сравнение модельных стратегий, не подтверждение эффекта у организации.")


# Фокус проекта — Яна и Индигирка. Сценарий Лены оставлен как архив и скрыт по умолчанию.
FOCUS={'Яна и Индигирка: навигация 2026':ROOT/'data/northern_supply/yana_2026.json',O.DEMO_NAME:O.DEMO_PATH,**PV.EXPERIMENTS}
ARCHIVE={'Лена: Жатай и Сангар (архив, демо 2023)':ROOT/'data/northern_supply/lena_demo.json'}
BUNDLED={**FOCUS,**ARCHIVE}


def _reset_dates():
    # A new scenario brings its own decision date and horizon; setting the widget
    # values (not only deleting keys) also updates the browser-side widgets.
    chosen=load_scenario(BUNDLED[st.session_state['case_bundled']])
    st.session_state['case_as_of']=pd.Timestamp(chosen['as_of']).date()
    st.session_state['case_horizon']=int(chosen['horizon_days'])


def render():
    st.set_page_config(page_title='Северный завоз · корректировка плана',page_icon='🌊',layout='wide')
    ui.inject()
    with st.sidebar:
        st.subheader('Северный завоз')
        ui.group('Данные')
        seed=st.session_state.get('case_upload_seed',0)
        use_demo=st.checkbox('Взять готовый сценарий',True,key='case_use_demo',help='Снимите, чтобы загрузить свой сценарий в JSON.')
        show_archive=st.checkbox('Показывать архив: Лена, 2023',False,key='case_show_archive')
        options=list(BUNDLED) if show_archive else list(FOCUS)
        previous=st.session_state.get('case_bundled')
        if previous not in options:
            st.session_state.pop('case_bundled',None)
            if previous is not None:
                # A retired real-data example must not leave its 2015 dates in the restored demo.
                restored=load_scenario(BUNDLED[options[0]])
                st.session_state['case_as_of']=pd.Timestamp(restored['as_of']).date()
                st.session_state['case_horizon']=int(restored['horizon_days'])
        bundled=st.selectbox('Сценарий',options,key='case_bundled',disabled=not use_demo,on_change=_reset_dates)
        file=None
        if not use_demo:
            file=st.file_uploader('Файл сценария (JSON)',type=['json'],key=f'case_scenario_{seed}',
                                  max_upload_size=MAX_SCENARIO_UPLOAD_MB)
        try:
            if not use_demo and file is None:
                st.info('Загрузите файл сценария: заявки, запасы, маршруты и календарь условий. Пример формата — в готовом сценарии, вкладка «Справка» → «Скачать полный сценарий JSON».');st.stop()
            if file is not None:
                if file.size>MAX_SCENARIO_UPLOAD_MB * 1024**2:
                    raise ValueError(f'JSON ограничен {MAX_SCENARIO_UPLOAD_MB} МБ')
                scenario=validate(json.loads(file.getvalue().decode('utf-8-sig')))
            else:scenario=load_scenario(BUNDLED[bundled])
        except (ValueError,KeyError,TypeError) as exc:st.error(f'Не удалось прочитать сценарий: {exc}. Проверьте файл и загрузите его снова.');st.stop()
        base_scenario=deepcopy(scenario)
        from app.planner_input_state import consume_settings
        consume_settings(st.session_state,base_scenario.get('id'))
        override=st.session_state.get('planner_override')
        if override and override['base']==base_scenario.get('id'):
            scenario=deepcopy(override['scenario'])
            st.info('Используются данные со вкладки «Ввод данных».')
        st.caption('Пункты: '+' · '.join(n['name'] for n in scenario['nodes']))
        ui.group('Дата и горизонт')
        st.session_state.setdefault('case_as_of',pd.Timestamp(scenario['as_of']).date())
        st.session_state.setdefault('case_horizon',int(scenario['horizon_days']))
        scenario['as_of']=str(st.date_input('Дата решения',key='case_as_of'))
        scenario['horizon_days']=st.slider('Горизонт, суток',1,MAX_HORIZON,key='case_horizon')
        st.caption('План считается по дням, показывается по неделям. Прогноз модели — на 21 сут, дальше — сезонный сценарий.')
        uploads={}
        with st.expander('Заменить таблицы из CSV (технические шаблоны)'):
            st.caption('Здесь принимаются CSV из «Справка» → «Исходные данные и обновление». '
                       'Для XLSX и CSV с русскими заголовками используйте вкладку «Ввод данных».')
            for kind,label in [('orders','План поставок'),('inventory','Запасы и потребление'),('execution','Исполнение'),('calendar','Допуски, глубины и мощности')]:
                obj=st.file_uploader(label,type=['csv'],key=f'case_csv_{kind}_{seed}_{st.session_state.get("case_csv_epoch",0)}',
                                     max_upload_size=MAX_CSV_UPLOAD_MB)
                if obj:uploads[kind]=obj.getvalue()
        try:scenario=merge_tables(scenario,uploads)
        except (ValueError,KeyError,TypeError) as exc:st.error(f'Не удалось загрузить CSV: {exc}');st.stop()
        has_rifts=any(r['id'] in sum(RV.RIFTS.values(),()) for r in scenario['routes'])
        ui.group('Условия')
        use_model=st.checkbox('Учитывать прогноз глубины перекатов',False,key='case_model_forecast',disabled=not has_rifts,
                              help='Глубина перекатов Яны и Индигирки на дату решения: 1–21 сут — нижняя граница прогноза, '
                                   'дальше — сезонный сценарий; закрытие — с 90 % даты льда. Официальные закрытия остаются в силе.')
        if use_model and has_rifts:
            try:scenario=RV.apply_model_forecast(scenario)
            except (ValueError,KeyError,OSError) as exc:st.error(f'Прогноз: {exc}')
        with st.expander('Дополнительные ограничения'):
            use_policy=st.checkbox('Политика предосторожности М1',False,key='case_policy')
            threshold=st.number_input('Порог уровня поста, см',value=-30.,disabled=not use_policy,key='case_threshold')
            basis=st.text_input('Основание порога',value='',disabled=not use_policy,key='case_threshold_basis')
            st.caption('Порог — уровень поста, не глубина. Нужны независимые допуски и глубины каждого участка.')
            use_weather=st.checkbox('Ограничивать обработку по погоде',False,key='case_weather')
            speed=st.number_input('Предел ветра, м/с',min_value=.1,value=12.,disabled=not use_weather,key='case_speed')
            gust=st.number_input('Предел порывов, м/с',min_value=.1,value=18.,disabled=not use_weather,key='case_gust')
            st.caption('12/18 м/с — только допущения примера. Рабочие пределы берутся из документов техники.')
        st.caption('Потенциальный заказчик — АО «Энерготрансснаб», ежедневный пользователь — логист или диспетчер. '
                   'Профиль, закупки и пример снабжения вынесены в отдельные страницы. Пилот и оплата не подтверждены.')
    real_view=st.session_state.get('planner_main_tab')=='Реальные поставки'
    if real_view:
        ui.header('Северный завоз · реальные поставки','Реальные поставки',
                  'Документированные факты отделены от учебных сценариев. Параметры этой вкладки меняются в центре страницы; '
                  'настройки слева относятся к учебному плану. Реальные объёмы дополнены явно указанными допущениями.',
                  chips=[('факты + допущения','info')])
    else:
        ui.header('Северный завоз · '+scenario.get('title','сценарий оператора'),'Поставки, запасы и корректировка плана',
                  'Оцените оставшийся план, сравните стоимость и снабжение получателей, сохраните решение для согласования.',
                  chips=[('демо-данные','warn')] if scenario['synthetic'] else [('данные оператора','info')])
        passport=PC.identity(scenario)
        with st.container(border=True):
            st.markdown('**Выбранный план: '+passport['title']+'**')
            st.caption(f"Решение на {day(scenario['as_of']):%d.%m.%Y} · период {passport['start']:%d.%m.%Y}–"
                       f"{passport['end']:%d.%m.%Y} · заявок {len(passport['order_ids'])} · {W.t(passport['quantity_t'])}")
            st.write(passport['basis'])
            st.caption('Этот выбор слева относится к вкладкам «Яна», «Индигирка» и «Недельный план и объяснения». '
                       'Во вкладках «Реальные поставки», «Сценарии», «Ретроспектива» и «Перевозки организации» есть отдельные подписанные примеры.')
        if scenario.get('data_mode')=='evidence_based_reconstruction':
            st.warning('Смешанный пример: опубликованные объёмы сохранены, даты, стоимость и условия — явно указанные допущения. '
                       'Это не утверждённый план и не доказанная историческая экономия.')
        elif scenario['synthetic']:
            st.warning('Демонстрация: заявки, запасы, тарифы, мощности и навигационные допуски синтетические. '
                       'Реальные источники — «Справка» → «Отчёт по решению». Это не утверждённый план компании и не доказанная экономия.')
        else:st.info('Расчёт по введённым данным оператора. Подтвердите применимость тарифов, мощностей и разрешений.')
    nodes={n['id']:n for n in scenario['nodes']};routes={r['id']:r for r in scenario['routes']}
    frame=meta=None;forecast_error=None
    if not real_view:
        try:frame,meta=forecast_cached(scenario['as_of'])
        except (ValueError,OSError,KeyError,RuntimeError) as exc:forecast_error=str(exc)
    policy=None;weather=None;policy_error=None
    if use_policy:
        if not basis.strip():policy_error='Укажите основание политики предосторожности.'
        elif frame is None:policy_error='Нет собственного прогноза для этой даты: политика М1 не может быть рассчитана.'
        else:policy=conditions.caution_policy(frame,threshold)
    action=st.container()
    main=st.tabs(['Яна','Индигирка','Недельный план и объяснения','Сценарии','Ввод данных',
                  'Реальные поставки','Ретроспектива','Перевозки организации','Справка'],
                 key='planner_main_tab',on_change='rerun')
    if main[5].open:
        with main[5]:
            from app.real_shipments_view import render as show_real_shipments
            show_real_shipments()
        return
    with main[8]:
        st.subheader('Как читать расчёт')
        st.write('Сначала снабжение и сроки грузов 1-й категории, затем 2-й, затем довоз остатка и расходы. '
                 'Недовоз всегда показан отдельно; отсутствие отправок не считается экономией.')
        st.caption('Глубина переката и официальный допуск проверяются независимо от уровня поста, '
                   'модельного расхода и спутникового снимка. Полные таблицы и архив — по запросу ниже.')
        ref=[st.expander('Подробный расчёт и аудит'),st.expander('Исходные данные и обновление'),
             st.expander('Полный отчёт и источники'),st.expander('Архив: прогнозы Лены (М1, М2)')]
    # Прежние индексы вкладок: 0 Яна, 1 Индигирка, 2 расчёт, 3 недельный план, 4 сценарии, 5 ввод,
    # 6 ретро, 7 архив Лены, 8 данные, 9 отчёт.
    tabs=[main[0],main[1],ref[0],main[2],main[3],main[4],None,ref[3],ref[1],ref[2]]
    with tabs[8]:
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
    with tabs[2]:
        a,b,c=st.columns(3)
        a.metric('Заявок',len(scenario['orders']));b.metric('Общий объём',recommendations.t(sum(o['quantity_t'] for o in scenario['orders']))+' т')
        c.metric('Исполненных / начатых плеч',len([r for r in scenario['execution'] if r['reported_on']<=scenario['as_of']]))
        st.subheader('Исходные обязательства')
        st.dataframe(table(scenario['orders'],nodes,routes),hide_index=True)
        if policy_error:action.error(policy_error)
        run=False if real_view else action.button('Рассчитать риск и корректировку',type='primary',disabled=bool(policy_error),key='case_run',
                                                  help='Пересчитывает исходный план и корректировку по текущим данным и условиям.')
        if run or (result is None and not policy_error):
            try:
                with action, st.spinner('Считаем: сначала сроки грузов 1-й категории, затем стоимость…'):
                    result=calculate(scenario,policy,weather if use_weather else None,provenance)
                st.session_state['case_result']=result;st.session_state['case_result_context']=context
                PV.remember_version(scenario,result,'прогноз модели в условиях' if use_model else 'условия сценария')
            except (ValueError,RuntimeError,KeyError) as exc:
                action.error(str(exc));result=None
        current=bool(result) and st.session_state.get('case_result_context')==context and not policy_error
        if result and not current:action.info('Данные изменились, прежний результат скрыт. Нажмите «Рассчитать риск и корректировку».')
        if main[4].open:
            # Keep the actual calculation, but do not render every hidden scenario/chart while editing.
            with main[4]:
                PV.data_tab(scenario,base_scenario=base_scenario)
            return
        if main[2].open:
            with main[2]:
                PV.weekly_tab(scenario,result if current else None)
                PV.versions_section()
            return
        if current:
            a,b=result['baseline'],result['proposal']
            columns=st.columns(4)
            columns[0].metric('Корректировка: расходы',f"{b['remaining_cost_rub']:,.0f} ₽".replace(",","\u00a0"))
            columns[1].metric('Доставлено в срок',recommendations.t(sum(r['on_time_t'] for r in b['orders']))+' т')
            columns[2].metric('Дефицит у получателей',recommendations.t(b['shortage_ton_days'])+' т·сут')
            columns[3].metric('Авиацией',recommendations.t(b['air_t'])+' т')
            if result['savings_eligible']:
                st.success(f"При сопоставимом сервисе расчётная разница: {result['savings_rub']:,.0f} ₽. {result['notice']}.")
            else:st.info('Сервис отличается или обязательства ещё не выполнены полностью. Разница затрат не называется экономией: сравните недопоставку и дефицит.')
            st.caption('Базовый вариант сохраняет исходные даты старта и заданные резервные плечи, затем минимизирует '
                       'неизбежную недопоставку и расходы. М3 может переносить неисполненные отправки и выбирать совместимые плечи. '
                       'Оба варианта используют одинаковые тарифы, допуски и общие мощности.')
            navigation_section(scenario)
            graph_section(scenario)
            st.subheader('Исходный план и корректировка на карте')
            components.html(map_html(scenario,a,b),height=405,scrolling=False)
            st.caption('Синий пунктир — исходный план с реактивным довозом; зелёный — М3. '
                       'Точки — населённые пункты. Подтверждённой геометрии фарватеров нет.')
            left,right=st.columns(2)
            with left:
                st.subheader('Полные оставшиеся расходы')
                figure=go.Figure()
                for color,(key,label) in zip(COLORS,COST_LABELS.items()):
                    figure.add_bar(name=label,x=['Исходный + довоз','Корректировка'],y=[a['costs'][key],b['costs'][key]],marker_color=color)
                figure.update_layout(barmode='stack',height=330,margin=dict(l=5,r=5,t=10,b=10),yaxis_title='Рубли',legend=dict(orientation='h'))
                st.plotly_chart(figure,width='stretch')
                st.caption(f"Уже понесённые расходы: {b['sunk_cost_rub']:,.0f} ₽ в обоих вариантах; они не исчезают при пересчёте.")
                audit=cost_audit(scenario,result)
                for variant,label in (('baseline','исходный план'),('proposal','М3')):
                    air=[r for r in audit[variant] if r['mode']=='air' and r['quantity_t']>recommendations.EPS]
                    if air:st.caption(f'Цена резерва, {label}: '+'; '.join(
                        f"{routes[r['route_id']]['name']}: {recommendations.t(r['quantity_t'])} т × {recommendations.t(r['transport_rub_t'])} ₽/т = {recommendations.mln(r['transport_rub'])} млн ₽"
                        for r in air)+' (только перевозка).')
            with right:
                st.subheader('Запас и накопленный дефицит')
                choices=[(r['node'],r['cargo']) for r in scenario['inventory']]
                selected=st.selectbox('Получатель / груз',choices,format_func=lambda x:nodes[x[0]]['name']+' / '+CARGO_LABELS.get(x[1],x[1]),key='case_stock_selection')
                figure=go.Figure()
                for name,p,color in [('Исходный',a,ui.PLAN),('М3',b,ui.FAIRWAY)]:
                    rows=[r for r in p['inventory'] if (r['node'],r['cargo'])==selected]
                    figure.add_scatter(name=f'{name}: запас',x=[r['date'] for r in rows],y=[r['stock_t'] for r in rows],line=dict(color=color))
                    figure.add_scatter(name=f'{name}: дефицит',x=[r['date'] for r in rows],y=[r['backlog_t'] for r in rows],line=dict(color=color,dash='dot'))
                reserve=next(r['safety_stock_t'] for r in scenario['inventory'] if (r['node'],r['cargo'])==selected)
                figure.add_hline(y=reserve,line_dash='dash',line_color='#e0a63a',annotation_text='Страховой запас')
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
            st.subheader('Рекомендации и почему они предложены')
            st.caption('Каждое число в карточке взято из расчёта и календаря ограничений, известного на дату решения. '
                       'Рекомендация не исполняется без решения логиста.')
            for card in recommendations.explain(scenario,result):
                with st.container(border=True):
                    st.markdown(f"**{card['order_id']} · {card['title']}**")
                    better=card['gap_plan_t']-card['gap_m3_t']
                    (st.success if better>recommendations.EPS else st.warning if better<-recommendations.EPS else st.info)(card['headline'])
                    k=st.columns(4)
                    k[0].metric('В срок, т',recommendations.t(card['on_time_m3_t']),
                                delta=recommendations.t(card['on_time_m3_t']-card['on_time_plan_t']) if abs(card['on_time_m3_t']-card['on_time_plan_t'])>recommendations.EPS else None)
                    k[1].metric('Не успевает, т',recommendations.t(card['gap_m3_t']),
                                delta=recommendations.t(card['gap_m3_t']-card['gap_plan_t']) if abs(better)>recommendations.EPS else None,delta_color='inverse')
                    k[2].metric('Самолётом, т',recommendations.t(card['air_m3_t']),
                                delta=recommendations.t(card['air_m3_t']-card['air_plan_t']) if abs(card['air_m3_t']-card['air_plan_t'])>recommendations.EPS else None,delta_color='inverse')
                    k[3].metric('Перевозка, млн ₽',recommendations.mln(card['cost_m3_rub']),
                                delta=recommendations.mln(card['cost_m3_rub']-card['cost_plan_rub']) if abs(card['cost_m3_rub']-card['cost_plan_rub'])>1e4 else None,delta_color='inverse')
                    left,right=st.columns(2)
                    left.markdown('**Что сделать**\n'+('\n'.join(f'- {a}' for a in card['actions']) or '- Ничего не отправлять в горизонте'))
                    right.markdown('**Почему**\n'+'\n'.join(f'- {r}' for r in card['reasons']))
                    if card['remainder']:st.warning(card['remainder'])
                    st.caption('Нужно согласование логиста' if card['requires_approval'] else 'Изменений нет')
            with st.expander('Технический журнал причин'):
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
    with tabs[7]:
        st.subheader('М1: уровень Лены у Якутска, пост 3045')
        st.caption('Повторно используются веса CatBoost и летняя калибровка okno/low_water.py. '
                   'Горизонт — 1–7 суток; статистический порог не является навигационным ограничением.')
        if frame is None:st.info(forecast_error or 'Для этой даты нет подготовленного пакета М1.')
        else:
            fig=go.Figure();fig.add_scatter(x=frame.target_date,y=frame.upper_cm,line=dict(width=0),showlegend=False)
            fig.add_scatter(x=frame.target_date,y=frame.lower_cm,line=dict(width=0),fill='tonexty',fillcolor='rgba(27,94,122,.14)',name='Номинальный 80%-й интервал')
            fig.add_scatter(x=frame.target_date,y=frame.predicted_cm,name='М1',line=dict(color=ui.FAIRWAY))
            fig.add_scatter(x=frame.target_date,y=frame.persistence_cm,name='Сохранение уровня',line=dict(color=ui.PLAN,dash='dot'))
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
    with tabs[9]:
        if current:
            report=decision_report(scenario,result,meta)
            st.download_button('Скачать отчёт по решению',report,'lena-decision-report.md','text/markdown',key='case_report_download')
            st.markdown(report)
        else:st.info('Пересчитайте текущий сценарий, чтобы получить соответствующий входным данным отчёт.')
        st.subheader('Источники и происхождение')
        for source in scenario.get('sources',[]):
            label=source.get('title') or source.get('note') or source.get('id') or 'Источник'
            if source.get('url'):st.link_button(label,source['url'])
            else:st.caption(label+' · '+source.get('kind','тип не указан'))
        st.caption('М1: okno/low_water.py и models/flood_m1_quantile. М2: okno/flood_m2.py. '
                   'М3: service-first из okno/economic_planner.py + okno/northern_supply.py. '
                   'Погода: okno/handling_wind.py. Измерения: okno/flood_observations.py.')
    live=result if (result and current) else None
    for i,river in ((0,'Яна'),(1,'Индигирка')):
        with tabs[i]:
            PV.river_tab(scenario,live,river)
    with tabs[3]:
        PV.weekly_tab(scenario,live)
        PV.versions_section()
    with tabs[4]:
        PV.experiments_tab()
    with tabs[5]:
        PV.data_tab(scenario,base_scenario=base_scenario)
    if main[6].open:
        with main[6]:
            from app.retrospective_view import render as show_retrospective
            show_retrospective(embedded=True)
    if main[7].open:
        with main[7]:
            from app.company_shipments import render as show_shipments
            show_shipments(embedded=True)
