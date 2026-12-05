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

from okno.northern_supply import load_scenario,validate,compare,ROOT,engine_fingerprint,MAX_HORIZON,day
from okno.northern_supply_io import merge_tables,csv_bytes,decision_report,save_decision,TABLE_FIELDS
from okno import northern_conditions as conditions
from okno import recommendations
from okno import navigation_view as nav
from okno import river_graph
from okno import river_view as RV
from app import planner_view as PV
from app import planner_compact as C
from okno import planner_presentation as P
from okno import organizations as O
from okno.supply_economics import cost_audit
from app.lena_case_map import html as map_html

COST_LABELS={'transport':'Перевозка','transfer':'Перегрузка','storage':'Хранение','idle':'Ожидание / простой','revision':'Изменение плана'}
COLORS=['#24659b','#219b8a','#9bbd52','#d89e53','#9268b4']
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
        fig.add_vrect(x0=str(ice['q10']),x1=str(ice['q90']),fillcolor='rgba(110,150,215,.14)',line_width=0)
        _mark(fig,ice['q50'],'лёд: медиана','#4f78b8','dot',.93)
        _mark(fig,ice['q90'],'закрытие по плану (лёд 90 %)','#2d4f8a','dash',.86)
    fig.add_scatter(x=f.date,y=f.depth_90,line=dict(width=0),showlegend=False,hoverinfo='skip')
    fig.add_scatter(x=f.date,y=f.depth_10,line=dict(width=0),fill='tonexty',fillcolor='rgba(33,155,138,.18)',name='Прогноз 10–90 %')
    fig.add_scatter(x=f.date,y=f.depth_50,name='Прогноз, медиана',line=dict(color='#219b8a',dash='dash'))
    fig.add_scatter(x=f.date,y=f.depth_low,name='Нижняя граница — в плане М3',line=dict(color='#0f6b5f',width=3))
    fig.add_scatter(x=p['known'].index,y=p['known'].values,name='До даты решения (реконструкция GloFAS)',mode='lines',line=dict(color='#283845',width=2))
    if show_later:
        fig.add_scatter(x=p['later'].index,y=p['later'].values,name='Что было потом (ретро)',mode='lines',line=dict(color='#c0504d',width=2,dash='dot'))
        if p['river']=='Яна':_mark(fig,date(2026,10,5),'шуга, Яна закрыта (LORP)','#c0504d','solid',.79)
    for value,label,color in [(lim['loaded'],f"судно в грузу: {nav.m(lim['loaded'])} м",'#c0504d'),
                              (lim['empty'],f"порожнее: {nav.m(lim['empty'])} м",'#d39a43'),
                              (lim['lighter'],f"лихтер в грузу: {nav.m(lim['lighter'])} м",'#7a8a99')]:
        fig.add_hline(y=value,line_color=color,line_dash='dash',line_width=1,annotation_text=label,annotation_position='bottom left',annotation_font_color=color)
    _mark(fig,p['as_of'],'дата решения','#283845','solid',.72)
    if p['closure']:_mark(fig,p['closure'][0],'закрыта по факту','#c0504d','solid',.65)
    fig.update_layout(height=340,margin=dict(l=5,r=5,t=10,b=10),yaxis_title='Глубина переката, м',xaxis_tickformat='%d.%m',
                      legend=dict(orientation='h',y=-.18),hovermode='x unified')
    return fig


def navigation_section(scenario):
    panels=[p for p in (nav.panel(scenario,river) for river in nav.RIVERS) if p]
    if not panels:return
    st.subheader('Что видит модель на дату решения: глубина перекатов и лёд')
    st.caption('Тот же выпуск модели навигации, что попал в календарь и в расчёт М3. Глубина — индекс по прогнозу расхода '
               'GloFAS, привязанный к ограничению осадки 2018 г.: по абсолютной величине он примерно вдвое выше лимитирующих '
               'глубин из бюллетеней АЛБ, по динамике совпадает (сверка — на вкладке «Ретро-проверка»). Пороги судов — в той же шкале. '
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
        fig.add_trace(go.Scattergeo(lat=lat,lon=lon,mode='lines',line=dict(width=6,color=color),hoverinfo='text',
                                    text=[hover]*len(lat),showlegend=False,name=e['name']))
        mid=len(e['path'])//2;a,b=e['path'][max(mid-1,0)],e['path'][mid]
        pos={'lena_down':'middle right','sea_yana':'top center','yana_river':'middle left','sea_indigirka':'top center',
             'indigirka_river':'middle right'}.get(e['id'],'middle right')
        la,lo=((a[0]+b[0])/2,(a[1]+b[1])/2) if e['id']!='lena_down' else (68.2,127.3)
        fig.add_trace(go.Scattergeo(lat=[la],lon=[lo],mode='text',text=[f"<b>{e['status']}</b>"],textposition=pos,
                                    textfont=dict(size=12,color='#1f2328'),hoverinfo='skip',showlegend=False))
    n=g['nodes']
    fig.add_trace(go.Scattergeo(lat=[x['lat'] for x in n],lon=[x['lon'] for x in n],mode='markers+text',
                                marker=dict(size=10,color='#283845',line=dict(width=2,color='white')),
                                text=[x['name'] for x in n],textfont=dict(size=12,color='#283845'),
                                textposition=[{'tiksi':'middle left','nizhneyansk':'top right','ust_kuyga':'middle right',
                                               'chokurdakh':'middle right','belaya_gora':'middle left','yakutsk':'middle right'}.get(x['id'],'top center') for x in n],
                                hoverinfo='text',name='пункты',showlegend=True))
    c=list(g['critical'].values())
    fig.add_trace(go.Scattergeo(lat=[x[1] for x in c],lon=[x[2] for x in c],mode='markers',
                                marker=dict(size=11,symbol=['diamond' if x[3]=='глубина' else 'triangle-up' for x in c],
                                            color='white',line=dict(width=2,color='#283845')),
                                text=[x[0] for x in c],hoverinfo='text',name='критические точки (◆ глубина, ▲ лёд)',showlegend=True))
    for label,color in river_graph.LEVELS:
        fig.add_trace(go.Scattergeo(lat=[None],lon=[None],mode='lines',line=dict(width=6,color=color),name=label,showlegend=True))
    fig.update_geos(projection_type='conic conformal',projection_parallels=[66,72],lataxis_range=[66.3,73.6],
                    lonaxis_range=[123,153],showland=True,landcolor='#f4f1ea',showocean=True,oceancolor='#e3edf5',
                    showrivers=True,rivercolor='#9cc3df',riverwidth=1,showlakes=True,lakecolor='#e3edf5',
                    showcountries=False,showcoastlines=True,coastlinecolor='#b8c4cf',resolution=50)
    fig.update_layout(height=560,margin=dict(l=0,r=0,t=10,b=0),legend=dict(orientation='h',y=-.02,font=dict(size=11)))
    return fig


def graph_section(scenario):
    g=river_graph.graph(scenario)
    if not g:return
    st.subheader(f"Участки пути на {g['as_of']:%d.%m}: что пройдёт в ближайшие {river_graph.HORIZON} суток")
    st.caption('Узлы — пункты, рёбра — плечи пути судна (схема, не фарватер). Состояние ребра даёт критическая точка его типа: '
               'глубина — прогноз по расходу у перекатов (◆), лёд — пороги гидропоста и погода пункта (▲). '
               'Бары прогнозом не покрыты — по опубликованным датам; Лена — транзит из Якутска по реестру навигации (Якутск и пост Индигирский — южнее края карты). '
               'Наведите на ребро — почему такое состояние.')
    st.plotly_chart(graph_figure(g),width='stretch',key='river_graph')
    st.dataframe(river_graph.table(g),hide_index=True,width='stretch')


def bulletin_section(scenario):
    lim=nav.thresholds(scenario,'Яна')['loaded'];issue=date(2026,9,20)
    c=nav.bulletin_check(issue,lim);b=nav.bulletins()
    b=b[b.date>=pd.Timestamp('2026-09-01')]
    st.markdown('**Проверка прогноза на опубликованных глубинах: бюллетени АЛБ, Яна, сентябрь 2026**')
    fig=go.Figure()
    for (key,name),color in zip(nav.SEGMENTS.items(),['#c0504d','#d39a43']):
        fig.add_scatter(x=b.date,y=b[f'{key}_cm']/100,name=name,mode='lines+markers',line=dict(color=color,width=2),marker=dict(size=5))
    _mark(fig,issue,'прогноз от 20.09','#283845','solid',1.0)
    if c['forecast_cross']:
        _mark(fig,c['forecast_cross'],f"прогноз: ниже порога с {c['forecast_cross']:%d.%m}",'#0f6b5f','dash',.9)
    _mark(fig,date(2026,9,25),'ограничение по осадке (S03)','#c0504d','dot',.8)
    _mark(fig,date(2026,9,30),'закрытие бара (S03)','#2d4f8a','dot',.7)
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
    for k,color in zip(keys,['#8a9cac','#d39a43','#168b7a']):
        rows=seasons[seasons.rule==k].sort_values('year')
        fig.add_bar(name=nav.POLICIES[k],x=rows.year,y=rows.critical_gap_t,marker_color=color)
    fig.update_layout(barmode='group',height=360,margin=dict(l=5,r=5,t=45,b=10),yaxis_title='Недовоз 1-й кат. к сроку, т',
                      legend=dict(orientation='h',y=1.12,x=0),xaxis=dict(dtick=1,tickangle=-45))
    fig.add_vrect(x0=2025.5,x1=2026.5,fillcolor='rgba(33,155,138,.08)',line_width=0)
    fig.add_annotation(x=2026,y=1,yref='paper',text='проверка',showarrow=False,yanchor='bottom',font=dict(size=11,color='#168b7a'))
    st.plotly_chart(fig,width='stretch',key='retro_seasons')
    st.markdown('**Что это значит**')
    st.markdown(
        f"- Ежедневная корректировка с прогнозом лучше исходного плана во всех {r['better_than_plan']} сезонах из {r['n']}: "
        f"недовоз ниже на {100*r['cut_mean'][chosen]:.0f}\u00a0% в среднем, в 2026 г. — на {100*(1-y[chosen]['critical_gap_t']/plan):.0f}\u00a0%.\n"
        f"- Прогноз поверх корректировки даёт ещё {nav.m(100*(r['cut_mean'][chosen]-r['cut_mean']['no_forecast']),1)} п. п.: "
        f"лучше в {r['better_than_no_forecast']} сезонах, хуже в {r['worse_than_no_forecast']}; правило выбрано только на {r['first']}–{r['last']}, 2026 г. — проверка.\n"
        f"- В 2026 г. стратегия без прогноза довезла больше: поздний лёд и подъём воды в начале октября — ей повезло. "
        f"Зато с прогнозом из-за фактических условий не ушло {recommendations.t(y[chosen]['cut_by_actual_t'])} т "
        f"запланированного против {recommendations.t(y['no_forecast']['cut_by_actual_t'])} т, застряло в пути "
        f"{recommendations.t(y[chosen]['stuck_midway_t'])} т против {recommendations.t(y['no_forecast']['stuck_midway_t'])} т, "
        f"авиация не понадобилась: меньше сорванных обещаний перевозчикам и получателям.")


# Фокус проекта — Яна и Индигирка. Сценарий Лены оставлен как архив и скрыт по умолчанию.
FOCUS={**PV.EXPERIMENTS,O.DEMO_NAME:O.DEMO_PATH,'Яна и Индигирка: навигация 2026':ROOT/'data/northern_supply/yana_2026.json'}
ARCHIVE={'Лена: Жатай и Сангар (архив, демо 2023)':ROOT/'data/northern_supply/lena_demo.json'}
BUNDLED={**FOCUS,**ARCHIVE}


def _reset_dates():
    # A new scenario brings its own decision date and horizon; setting the widget
    # values (not only deleting keys) also updates the browser-side widgets.
    chosen=load_scenario(BUNDLED[st.session_state['case_bundled']])
    st.session_state['case_as_of']=pd.Timestamp(chosen['as_of']).date()
    st.session_state['case_horizon']=int(chosen['horizon_days'])


def _cover_horizon(value):
    st.session_state['case_horizon']=value


def render():
    st.set_page_config(page_title='Северный завоз · корректировка плана',page_icon='🌊',layout='wide')
    st.markdown('''<style>.block-container{padding-top:3.5rem}h1{font-size:2rem}div[data-testid="stMetric"]{background:#f1f7fa;border:1px solid #e1eaf0;border-radius:10px;padding:14px}div[data-testid="stMetricLabel"]{font-size:14px}.case-eyebrow{letter-spacing:2px;color:#427b8c;font-size:13px;font-weight:600}</style>''',unsafe_allow_html=True)
    with st.sidebar:
        st.subheader('Северный завоз')
        seed=st.session_state.get('case_upload_seed',0)
        use_demo=st.checkbox('Готовый сценарий',True,key='case_use_demo')
        show_archive=st.checkbox('Показать архивный сценарий Лены',False,key='case_show_archive')
        options=list(BUNDLED) if show_archive else list(FOCUS)
        if st.session_state.get('case_bundled') not in options:st.session_state.pop('case_bundled',None)
        bundled=st.selectbox('Сценарий',options,key='case_bundled',disabled=not use_demo,on_change=_reset_dates)
        file=None
        if not use_demo:file=st.file_uploader('Сценарий JSON',type=['json'],key=f'case_scenario_{seed}')
        try:
            if not use_demo and file is None:
                st.info('Загрузите сценарий с заявками, запасами, маршрутами и календарём. Шаблон можно скачать в режиме демонстрации.');st.stop()
            if file is not None:
                if file.size>2_000_000:raise ValueError('JSON ограничен 2 МБ')
                scenario=validate(json.loads(file.getvalue().decode('utf-8-sig')))
            else:scenario=load_scenario(BUNDLED[bundled])
        except (ValueError,KeyError,TypeError) as exc:st.error(f'Сценарий: {exc}');st.stop()
        token=hashlib.sha256(file.getvalue()).hexdigest() if file is not None else bundled
        if st.session_state.get('case_source_token')!=token:
            st.session_state['case_as_of']=pd.Timestamp(scenario['as_of']).date()
            st.session_state['case_horizon']=int(scenario['horizon_days'])
            st.session_state['case_source_token']=token
        st.session_state.setdefault('case_as_of',pd.Timestamp(scenario['as_of']).date())
        st.session_state.setdefault('case_horizon',int(scenario['horizon_days']))
        scenario['as_of']=str(st.date_input('Дата решения',key='case_as_of'))
        scenario['horizon_days']=st.slider('Горизонт, суток',1,MAX_HORIZON,key='case_horizon')
        needed=max(1,(max((day(o['due_on']) for o in scenario['orders']),default=day(scenario['as_of']))-day(scenario['as_of'])).days)
        if scenario['horizon_days']<needed<=MAX_HORIZON:
            st.button('План до срока последней поставки',on_click=_cover_horizon,args=(needed,),key='case_cover_deadlines')
        st.caption('Расчёт по дням, результат — и по неделям. Прогноз модели — 21 сут, дальше — сезонный сценарий.')
        uploads={}
        with st.expander('План и факт: импорт CSV'):
            st.caption('Заменяет выбранную таблицу сценария. Кодировка UTF-8; порядок столбцов — по шаблону.')
            for kind,label in [('orders','План поставок'),('inventory','Запасы и потребление'),('execution','Исполнение'),('calendar','Допуски, глубины и мощности')]:
                obj=st.file_uploader(label,type=['csv'],key=f'case_csv_{kind}_{seed}')
                if obj:uploads[kind]=obj.getvalue()
        try:scenario=merge_tables(scenario,uploads)
        except (ValueError,KeyError,TypeError) as exc:st.error(f'Импорт: {exc}');st.stop()
        override=st.session_state.get('planner_override')
        if override and override['base']==scenario.get('id'):
            keep=scenario['as_of'],scenario['horizon_days'];scenario=dict(override['scenario']);scenario['as_of'],scenario['horizon_days']=keep
            st.info('Используются данные со вкладки «Ввод данных».')
        has_rifts=any(r['id'] in sum(RV.RIFTS.values(),()) for r in scenario['routes'])
        use_model=st.checkbox('Подставить прогноз модели в условия перекатов',False,key='case_model_forecast',disabled=not has_rifts,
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
            st.caption('Потенциальный заказчик ПО — АО «Энерготрансснаб» (заказывает перевозки по Лене, Яне и Индигирке для «Сахаэнерго» и «Теплоэнергосервиса»). Договорённостей о внедрении нет.')
    st.markdown(f'<div class="case-eyebrow">СЕВЕРНЫЙ ЗАВОЗ · {html.escape(scenario.get("title","сценарий оператора")).upper()}</div>',unsafe_allow_html=True)
    st.title('Поставки, запасы и корректировка плана')
    st.write('Оцените оставшийся план, сравните стоимость и снабжение получателей, сохраните решение для согласования.')
    if scenario['synthetic']:
        st.warning('ДЕМОНСТРАЦИЯ: заявки, запасы, тарифы, мощности и навигационные допуски синтетические. '
                   'Источники и все допущения — в полном файле отчёта внизу.')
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
    envelopes={}
    if use_weather:
        for n in scenario['nodes']:
            saved=conditions.weather_envelope(n['id'],scenario['as_of'])
            if saved:envelopes[n['id']]=saved
        try:
            weather=conditions.operation_capacities(scenario,dict(speed_limit=speed,gust_limit=gust,duration_h=2,batch_t=5,
                     start_hour=8,end_hour=20,max_operation_hours=12),envelopes)
        except (ValueError,KeyError,TypeError) as exc:policy_error=f'Погода: {exc}'
    provenance=dict(engine_sha256=engine_fingerprint(),threshold_basis=basis if use_policy else None,
                    weather_limits=dict(speed_limit=speed,gust_limit=gust,duration_h=2,batch_t=5) if use_weather else None,
                    weather_sources={k:dict(sha256=v.get('sha256'),fetched_at=v.get('fetched_at')) for k,v in envelopes.items()},
                    model=meta if use_policy else None)
    context=hashlib.sha256(json.dumps(dict(scenario=scenario,policy=policy,weather=sorted((str(k),v) for k,v in (weather or {}).items()),
                                       use_weather=use_weather,provenance=provenance),sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    result=st.session_state.get('case_result')
    if policy_error:st.error(policy_error)
    run=st.button('Рассчитать план',type='primary',disabled=bool(policy_error),key='case_run')
    if run or (result is None and not policy_error):
        try:
            with st.spinner('Сначала поставки и запасы, затем минимальные расходы…'):
                result=calculate(scenario,policy,weather if use_weather else None,provenance)
            st.session_state['case_result']=result;st.session_state['case_result_context']=context
            PV.remember_version(scenario,result,'прогноз модели' if use_model else 'условия сценария')
        except (ValueError,RuntimeError,KeyError) as exc:
            st.error(str(exc));result=None
    current=bool(result) and st.session_state.get('case_result_context')==context and not policy_error
    if result and not current:st.info('Входные данные изменились. Пересчитайте план; прежний результат скрыт.')
    active=result if current else None
    section=st.radio('Раздел',['План','Условия рек','Примеры','Ввод данных'],horizontal=True,key='planner_section',label_visibility='collapsed')
    if section=='План':
        if active:
            C.result_view(scenario,active,prefix='case')
            if st.button('Сохранить вариант для согласования',key='case_save_decision'):
                path=save_decision(scenario,active,meta)
                st.success('Вариант сохранён. Фактическое исполнение не изменено.')
        else:st.info('Рассчитайте план для текущих параметров.')
    elif section=='Условия рек':C.river_view(scenario,active)
    elif section=='Примеры':C.examples_view(PV.EXPERIMENTS)
    else:PV.data_tab(scenario)
    st.divider()
    st.markdown('**Полный файл с данными и расчётом**')
    st.caption('Все исходные таблицы, оба плана, календарь ограничений, причины, источники и версии — в одном архиве. '
               'Откройте report.html для чтения; CSV и JSON подходят для дальнейшей обработки.')
    if active:
        details=dict(explanations=PV.W.explain(scenario,active),versions=st.session_state.get('plan_versions',[]),
                     model=meta,forecast=frame.to_dict('records') if frame is not None else None,
                     live_source_status_not_used_for_historical_decisions=conditions.live_status(),weather_sources=provenance['weather_sources'])
        st.download_button('Скачать полный отчёт ZIP',P.full_report(scenario,active,details),
                           'planner_full_report.zip','application/zip',key='case_full_report')
    else:st.caption('Архив будет доступен после пересчёта текущих данных.')
