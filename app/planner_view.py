"""Экран планировщика: вкладки рек, недельный план, объяснения, сценарии, ввод данных, версии плана."""
from datetime import datetime, timezone
import json

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st
import streamlit.components.v1 as components

from okno import planner_io as PIO
from okno import planner_weekly as W
from okno import river_view as RV
from okno.northern_supply import EPS, ROOT, compare, day, load_scenario, engine_fingerprint
import hashlib
from app import plan_map as PM
from okno import plan_digest as D
from okno import organizations as O

EXPERIMENTS = {'Эксперимент: Всё хорошо': ROOT / 'data/northern_supply/experiments/good.json',
               'Эксперимент: Возникли ограничения': ROOT / 'data/northern_supply/experiments/restricted.json',
               'Эксперимент: Критическая ситуация': ROOT / 'data/northern_supply/experiments/critical.json'}
INK = '#283845'


# ------------------------------------------------------------------ вкладка реки
def river_tab(scenario, result, river):
    as_of = day(scenario['as_of'])
    st.subheader(f'{river}: условия на {as_of:%d.%m.%Y} и прогноз')
    st.caption('Сначала — подтверждённый на дату решения статус (опубликованные ограничения и наблюдения), затем прогноз. '
               'Расход GloFAS — модельный, не замер. Глубина перекатов — индекс по допущению «расход → глубина»; '
               'уровень поста не равен глубине судового хода.')
    audit = result['proposal']['capacity'] if result else None
    cond = RV.conditions(scenario, river, audit)
    off = RV.official(scenario, river)
    wl = RV.weather_limits(scenario, river)
    c1, c2 = st.columns(2)
    with c1:
        st.markdown('**Подтверждено на дату решения: официальные ограничения**')
        st.dataframe(off, hide_index=True, width='stretch') if len(off) else st.caption('Официальных закрытий, известных на дату решения, нет.')
    with c2:
        st.markdown('**Погодные ограничения, значимые для транспорта**')
        st.dataframe(wl, hide_index=True, width='stretch') if len(wl) else st.caption('Погодных ограничений в условиях сценария нет.')
    try:
        d = RV.daily(river, as_of)
        win = RV.navigation_window(river, as_of)
    except (ValueError, KeyError, OSError) as exc:
        st.warning(f'Прогноз модели на эту дату недоступен: {exc}')
        d = None
    if d is not None:
        ice = d['ice']
        m = st.columns(4)
        f = d['forecast']
        m[0].metric('Расход сейчас (модель)', f"{d['past'].q.iloc[-1]:,.0f} м³/с".replace(',', ' '))
        m[1].metric('Индекс глубины через 7 сут', f"{f.depth_50.iloc[min(6, len(f)-1)]:.2f} м".replace('.', ','),
                    delta=f"{f.depth_50.iloc[min(6, len(f)-1)] - d['past'].depth.iloc[-1]:+.2f} м".replace('.', ','), delta_color='off')
        m[2].metric('Начало ледовых явлений', 'уже начались' if ice['reached'] else f"{ice['q10']:%d.%m}–{ice['q90']:%d.%m}",
                    help=f"медиана {ice['q50']:%d.%m}; пункт {d['ice_point']}")
        m[3].metric('Окно навигации', f"{win['registry_open']:%d.%m} – {win['registry_close']:%d.%m}",
                    help='Реестр навигации 2026 (официально). Вероятное закрытие по льду — 10–90 % даты начала ледовых явлений.')
        st.plotly_chart(_river_chart(river, d, scenario), width='stretch', key=f'river_chart_{river}')
        st.caption(f"Пункт расхода: {d['point']}. {d['basis']}. Прогноз 1–21 сут; далее в условиях задачи — "
                   'сезонный сценарий (10-й процентиль расхода дня за 1997–2025), он подписан в источнике строки.')
    st.markdown('**Календарь условий по участкам (то, что видит планировщик)**')
    if len(cond):
        st.plotly_chart(_calendar_chart(cond), width='stretch', key=f'river_cal_{river}')
        kinds = cond.groupby('kind').size().to_dict()
        st.caption('Основание дней: ' + '; '.join(f'{k} — {v}' for k, v in kinds.items()) +
                   '. «Данных недостаточно» — нет подтверждения или глубины на весь период плеча, либо прибытие за горизонтом.')
    with st.expander('Гидропосты и точки данных'):
        st.dataframe(RV.gauges(river), hide_index=True, width='stretch')
        st.caption('Исторические посты не обозначаются действующими. Спутниковый модуль проекта (М2) обучен на точках Лены; '
                   'для Яны и Индигирки снимков в проекте нет. Снимок не заменяет глубину и допуск ледовой переправы.')
    with st.expander('Качество и свежесть данных'):
        st.dataframe(RV.freshness(river, as_of), hide_index=True, width='stretch')
    st.divider()
    orders = RV.river_orders(scenario, river)
    if not orders:
        st.info('В сценарии нет заказов с получателем на этой реке.')
        return
    if not result:
        st.info('Рассчитайте план кнопкой «Рассчитать риск и корректировку» над вкладками.')
        return
    names = {n['id']: n['name'] for n in scenario['nodes']}
    oid = st.selectbox('Рассматриваемый заказ', [o['id'] for o in orders], key=f'river_order_{river}',
                       format_func=lambda x: next(f"{o['id']}: {o.get('cargo_name', o['cargo'])}, {names[o['origin']]} → "
                                                  f"{names[o['destination']]}, {o['quantity_t']:g} т" for o in orders if o['id'] == x))
    order_view(scenario, result, oid)


def _river_chart(river, d, scenario):
    fig = go.Figure()
    p, f = d['past'], d['forecast']
    fig.add_scatter(x=p.date, y=p.depth, name='Индекс глубины до даты решения (модель)', line=dict(color=INK, width=2))
    fig.add_scatter(x=f.date, y=f.depth_90, line=dict(width=0), showlegend=False, hoverinfo='skip')
    fig.add_scatter(x=f.date, y=f.depth_10, fill='tonexty', fillcolor='rgba(22,125,157,.15)', line=dict(width=0),
                    name='Прогноз 10–90 %')
    fig.add_scatter(x=f.date, y=f.depth_50, name='Прогноз, медиана', line=dict(color='#167d9d', width=2, dash='dash'))
    rid = RV.RIFTS[river][0]
    r = next((x for x in scenario['routes'] if x['id'] == rid), None)
    if r:
        need = r['loaded_draft_m'] + r['under_keel_m']
        fig.add_hline(y=need, line=dict(color='#dc3c3d', width=1, dash='dot'),
                      annotation_text=f"судно в грузу: {need:.2f} м".replace('.', ','), annotation_position='bottom left')
    if river == 'Яна':
        from okno import navigation_view as nav
        b = nav.bulletins()
        b = b[(b.date >= pd.Timestamp(p.date.min())) & (b.date <= pd.Timestamp(day(scenario['as_of'])))]
        if len(b):
            fig.add_scatter(x=b.date, y=b.kuyga_severny_cm / 100, mode='markers', marker=dict(size=8, color='#f18a59'),
                            name='Замер АЛБ: лимитирующая глубина Усть-Куйга — Северный')
    ice = d['ice']
    if not ice['reached']:
        fig.add_vrect(x0=ice['q10'], x1=ice['q90'], fillcolor='rgba(120,150,200,.12)', line_width=0,
                      annotation_text='начало ледовых явлений 10–90 %', annotation_position='top left')
    fig.update_layout(height=340, margin=dict(l=5, r=5, t=30, b=5), yaxis_title='м', xaxis_tickformat='%d.%m',
                      legend=dict(orientation='h', y=-0.15), hovermode='x unified')
    return fig


def _calendar_chart(cond):
    order = list(RV.STATUS)
    code = {s: i for i, s in enumerate(order)}
    pivot = cond.pivot(index='Плечо', columns='date', values='status')
    z = pivot.apply(lambda col: col.map(code))
    text = cond.pivot(index='Плечо', columns='date', values='reason').fillna('')
    kind = cond.pivot(index='Плечо', columns='date', values='kind').fillna('')
    hover = pivot.fillna('') + '<br>' + kind + '<br>' + text.apply(lambda col: col.str.slice(0, 120))
    scale = []
    n = len(order)
    for i, s in enumerate(order):
        scale += [(i / n, RV.STATUS[s]), ((i + 1) / n, RV.STATUS[s])]
    fig = go.Figure(go.Heatmap(z=z.values, x=[f'{day(c):%d.%m}' for c in pivot.columns], y=pivot.index, zmin=-0.5,
                               zmax=n - 0.5, colorscale=scale, xgap=2, ygap=2, text=hover.values,
                               hovertemplate='%{y}<br>%{x}: %{text}<extra></extra>',
                               colorbar=dict(tickvals=list(range(n)), ticktext=order, title='')))
    fig.update_layout(height=80 + 34 * len(pivot), margin=dict(l=5, r=5, t=10, b=5),
                      xaxis=dict(type='category', tickangle=-60))
    return fig


# ------------------------------------------------------------------ заказ: маршрут, недели, объяснение
def order_view(scenario, result, oid):
    o = next(x for x in scenario['orders'] if x['id'] == oid)
    names = {n['id']: n['name'] for n in scenario['nodes']}
    routes = {r['id']: r for r in scenario['routes']}
    caps = {(c['route_id'], c['date']): c for c in result['proposal']['capacity']}
    st.markdown(f"**{o.get('cargo_name', o['cargo'])}** · {names[o['origin']]} → {names[o['destination']]} · "
                f"{o['quantity_t']:g} т · готов {day(o['release_on']):%d.%m}, срок {day(o['due_on']):%d.%m} · "
                f"{o['priority']}-я категория")
    if o.get('cargo_constraints'):
        st.caption('Ограничения груза: ' + o['cargo_constraints'])
    if o.get('basis'):
        st.caption('Основание: ' + o['basis'])
    for label, variant in (('Исходный маршрут', 'baseline'), ('Предложенный маршрут', 'proposal')):
        legs = [m for m in result[variant]['movements'] if m['order_id'] == oid]
        rows = []
        for m in sorted(legs, key=lambda m: m['departure']):
            r = routes[m['route_id']]
            c = caps.get((m['route_id'], m['departure']))
            rows.append({'Отправление': f"{day(m['departure']):%d.%m}", 'Прибытие': f"{day(m['arrival']):%d.%m}",
                         'Начало': names[r['origin']], 'Конец': names[r['destination']], 'Участок': r['name'],
                         'Транспорт': W.MODES.get(r['mode'], r['mode']),
                         'Перевалка': names[r['origin']] if r['origin'] != o['origin'] else '—',
                         'Тонн': round(m['quantity_t'], 1),
                         'Ограничения в этот день': c['reason'] if c else ''})
        st.markdown(f'*{label}*')
        if rows:
            st.dataframe(pd.DataFrame(rows), hide_index=True, width='stretch')
        else:
            st.caption('Отправок в горизонте нет.')
    weekly = W.weekly(scenario, result['proposal'], _reasons(scenario, result))
    st.markdown('*Недельный график по заказу (корректировка)*')
    st.dataframe(weekly[weekly['Заказ'] == oid], hide_index=True, width='stretch')
    card = next((e for e in W.explain(scenario, result) if e['order_id'] == oid), None)
    if card:
        _card(card)
    else:
        st.success('Исходный план по заказу выполним: менять нечего.')


def _card(card):
    with st.container(border=True):
        st.markdown(f"**{card['title']}**")
        for k, v in card['lines'].items():
            st.markdown(f'*{k}*')
            st.markdown('\n'.join(f'- {x}' for x in v))


def _reasons(scenario, result):
    out = {}
    for e in W.explain(scenario, result):
        first = e['lines'].get('Участок, период и ограничение', [''])[0]
        out[e['order_id']] = first[:160]
    return out


# ------------------------------------------------------------------ наглядный разбор плана
TRANSPORT_COLORS = PM.COLORS
PLAN_GREY, CORR_GREEN = '#9aa3ad', '#1f8a7a'


def _delta_t(new, old):
    d = new - old
    return None if abs(d) < 0.5 else f"{'+' if d > 0 else '-'}{W.t(abs(d))}"


def _share(c):
    return '—' if c['share'] is None else f"{100 * c['share']:.0f} %"


def priority_block(s, c):
    """Три показателя выбора рядом: покрытие 1-й и 2-й категории и стоимость; недопоставка — сразу видна."""
    ev = c.get('evaluation')
    if not ev:
        return
    b, p = ev['baseline'], ev['proposal']
    k = st.columns(3)
    for col, cat in zip(k[:2], (1, 2)):
        cp, cb = p['coverage'][str(cat)], b['coverage'][str(cat)]
        diff = cp['covered_t'] - cb['covered_t']
        col.metric(f'Покрытие {cat}-й категории', _share(cp),
                   None if cp['share'] is None or abs(diff) < 0.5 else f"{diff:+,.0f} т к исходному плану".replace(',', ' '))
        col.caption('Заявок этой категории нет.' if cp['share'] is None else
                    f"К сроку {W.t(cp['covered_t'])} из {W.t(cp['required_t'])}; исходный план — {_share(cb)}.")
    cost, base_cost = p['cost']['rub'], b['cost']['rub']
    k[2].metric('Стоимость плана', 'неизвестна' if cost is None else W.rub(cost))
    k[2].caption('; '.join(p['cost']['notes']) + '.' if p['cost']['notes'] else
                 'По запланированным рейсам и тарифам плеч, с хранением. Исходный план — '
                 + ('стоимость неизвестна.' if base_cost is None else W.rub(base_cost) + '.'))
    c1 = p['coverage']['1']
    if not c1['closed']:
        st.error(f"Обязательная потребность 1-й категории закрыта частично: не доставлено к сроку {W.t(c1['missing_t'])} "
                 f"из {W.t(c1['required_t'])}. Это лучший достижимый план; что, куда и почему — в таблице ниже.")
    st.caption(f"Выбран вариант «{ev['chosen']}»: {ev['reason']}. Порядок выбора: 1-я категория → 2-я категория → "
               'стоимость; экономия не перевешивает недопоставку.')
    if ev['shortfalls']:
        st.dataframe(pd.DataFrame([{'Категория': x['priority'], 'Груз': x['cargo'], 'Куда': x['destination'],
                                    'Срок': f"{pd.Timestamp(x['due_on']):%d.%m}", 'Нужно, т': round(x['required_t']),
                                    'Доставлено к сроку, т': round(x['delivered_t']), 'Не хватает, т': round(x['missing_t']),
                                    'Что помешало': x['reason']} for x in ev['shortfalls']]),
                     hide_index=True, width='stretch',
                     column_config={'Что помешало': st.column_config.TextColumn(width='large')})


def _kpis(h):
    k = st.columns(3)
    k[0].metric('Доставлено вовремя', W.t(h['on_time_prop']), _delta_t(h['on_time_prop'], h['on_time_plan']))
    k[1].metric('Недовоз к сроку', W.t(h['gap_prop']), _delta_t(h['gap_prop'], h['gap_plan']), delta_color='inverse')
    k[2].metric('Дефицит у получателей', f"{h['deficit_prop']:,.0f} т·сут".replace(',', ' '),
                None if abs(h['deficit_prop'] - h['deficit_plan']) < 0.5 else
                f"{h['deficit_prop'] - h['deficit_plan']:+,.0f} т·сут".replace(',', ' '), delta_color='inverse')
    st.caption(f"Доставлено всего: {W.t(h['delivered_prop'])}. Осталось доставить: {W.t(h['remaining_prop'])}.")
    if h['saved_rub'] is not None:
        st.info(f"Экономия относительно исходного плана с той же поставкой (те же тонны по каждой заявке): "
                f"{W.rub(h['saved_rub'])} ({h['saved_pct']:.1f} %).")
    else:
        st.caption('Экономия не заявляется: варианты доставляют разный объём или состав груза. '
                   'Сравнивайте покрытие категорий; условный будущий довоз к расходам не добавляется.')


def _maps(s, c, key):
    different_loads = len(W.plan_diff(c['baseline'], c['proposal'])) > 0
    if not D.routes_changed(c) and not different_loads:
        st.info('**Пути не изменились** — корректировка идёт теми же плечами, что и исходный план '
                '(меняются только даты или объёмы партий). Поэтому карта одна.')
        components.html(PM.html(s, c['proposal'], 'baseline'), height=430, scrolling=False)
        return
    if not D.routes_changed(c):
        st.caption('Плечи те же; на двух картах можно сравнить изменённую загрузку. Тонны и транспорт — в подсказках.')
    left, right = st.columns(2)
    with left:
        st.markdown('**Исходный план**  \n<span style="color:#c0392b">красный пунктир</span> — путь, по которому груз не прошёл',
                    unsafe_allow_html=True)
        components.html(PM.html(s, c['baseline'], 'baseline'), height=430, scrolling=False)
    with right:
        st.markdown('**Корректировка**  \n<span style="color:#d9822b">★ новое</span> — путь, которого не было в плане; '
                    'серый пунктир — от чего отказались', unsafe_allow_html=True)
        components.html(PM.html(s, c['proposal'], 'proposal', c['baseline']), height=430, scrolling=False)


def _tons_chart(s, c):
    labels = [D.label(s, o) for o in s['orders']]
    b = {x['order_id']: x['on_time_t'] for x in c['baseline']['orders']}
    p = {x['order_id']: x['on_time_t'] for x in c['proposal']['orders']}
    q = [o['quantity_t'] for o in s['orders']]
    fig = go.Figure()
    fig.add_bar(y=labels, x=[100 * b[o['id']] / o['quantity_t'] for o in s['orders']], name='Исходный план', orientation='h',
                marker_color=PLAN_GREY, text=[f"{W.t(b[o['id']])} из {W.t(o['quantity_t'])}" for o in s['orders']], textposition='auto')
    fig.add_bar(y=labels, x=[100 * p[o['id']] / o['quantity_t'] for o in s['orders']], name='Корректировка', orientation='h',
                marker_color=CORR_GREEN, text=[W.t(p[o['id']]) for o in s['orders']], textposition='auto')
    fig.update_layout(barmode='group', height=90 + 62 * len(labels), margin=dict(l=5, r=5, t=30, b=5),
                      xaxis=dict(range=[0, 104], dtick=25, ticksuffix=' %', title='доставлено к сроку, % заявки'),
                      yaxis=dict(autorange='reversed'), legend=dict(orientation='h', y=1.08, x=0))
    fig.update_traces(hovertemplate='%{y}: %{x:.0f} %%<extra>%{fullData.name}</extra>')
    return fig


def _cost_chart(s, c):
    fig = go.Figure()
    x = ['Исходный план', 'Корректировка']
    for name in c['proposal']['costs']:
        fig.add_bar(x=x, y=[c[k]['costs'].get(name, 0.) / 1e6 for k in ('baseline', 'proposal')],
                    name=W.COSTS.get(name, name))
    for xi, v in zip(x, (c['baseline']['remaining_cost_rub'], c['proposal']['remaining_cost_rub'])):
        fig.add_annotation(x=xi, y=v / 1e6, text=f'<b>{v / 1e6:,.1f} млн ₽</b>'.replace(',', ' ').replace('.', ','),
                           showarrow=False, yanchor='bottom')
    fig.update_layout(barmode='stack', height=320, margin=dict(l=5, r=5, t=30, b=5), yaxis_title='млн ₽',
                      legend=dict(orientation='h', y=-0.12))
    return fig


def _timeline(s, c):
    tl = D.timeline(s, c)
    if not len(tl):
        return None
    tl['end_plot'] = pd.to_datetime(tl.end) + pd.Timedelta(hours=20)
    order = []
    for o in s['orders']:
        order += [f"{D.label(s, o)} · план", f"{D.label(s, o)} · корр."]
    rows = [r for r in order if r in set(tl.row)]
    fig = px.timeline(tl, x_start='start', x_end='end_plot', y='row', color='main', color_discrete_map=TRANSPORT_COLORS,
                      text='text', hover_data={'how': True, 'start': True, 'end': True, 'end_plot': False, 'row': False, 'main': False,
                                               'text': False},
                      labels={'how': 'Чем', 'start': 'Первая отправка', 'end': 'Прибытие к получателю', 'main': 'Главное'},
                      category_orders={'row': rows})
    fig.update_traces(marker_line_width=0, opacity=.92, textposition='inside', insidetextanchor='start',
                      textfont=dict(color='white', size=11))
    for tr in fig.data:
        tr.marker.opacity = None
    due = {D.label(s, o): o['due_on'] for o in s['orders']}
    fig.add_scatter(x=[due[r.split(' · ')[0]] for r in rows], y=rows, mode='markers', name='срок заявки',
                    marker=dict(symbol='line-ns-open', size=20, color='#c0392b', line=dict(width=3, color='#c0392b')),
                    hoverinfo='skip')
    fig.add_vline(x=pd.Timestamp(s['as_of']).timestamp() * 1000, line=dict(color='#283845', width=1, dash='dot'))
    fig.update_layout(height=90 + 30 * len(rows), margin=dict(l=5, r=5, t=10, b=5), xaxis_tickformat='%d.%m',
                      yaxis_title=None, legend=dict(orientation='h', y=-0.1, title=None), bargap=.25)
    return fig


def plan_overview(s, c, prefix, title=None):
    """Наглядный разбор одного сравнения: итог, условия, карта, что поменяли, графики. Подробности — в файле."""
    h = D.headline(s, c)
    priority_block(s, c)
    _kpis(h)
    (st.success if h['complete'] else st.warning)(W.verdict(s, c) + ('' if h['complete'] else
                                                                            ' Выполнить всё в горизонте нельзя — см. «Чего не успеваем».'))
    if not h['has_movements'] and h['remaining_prop'] > EPS:
        st.error('Поставки не выполнены. Малая сумма расходов означает отсутствие отправок, а не выгодный план.')
    st.caption('Приоритет расчёта: 1-я категория (тонны к сроку, затем дефицит у получателей, затем довоз '
               'опоздавшего) → то же для 2-й категории → минимальные расходы. Исполненные перевозки не меняются.')
    cond = D.conditions(s)
    if len(cond):
        st.markdown('##### Что случилось')
        st.dataframe(cond, hide_index=True, width='stretch')
    st.markdown('##### Карта поставок')
    _maps(s, c, prefix)
    st.markdown('##### Что поменяли по каждой заявке')
    changes = D.order_changes(s, c)
    st.dataframe(changes[['Заказ', 'Было: путь', 'Стало: путь', 'Что сделали', 'Почему']], hide_index=True, width='stretch',
                 column_config={'Заказ': st.column_config.TextColumn(width=190),
                                'Было: путь': st.column_config.TextColumn(width=330),
                                'Стало: путь': st.column_config.TextColumn(width=330),
                                'Что сделали': st.column_config.TextColumn(width=380)})
    st.markdown('##### Почему выбрана корректировка')
    cards = W.explain(s, c)
    if cards:
        for card in cards:
            with st.expander(card['title'] + ' — причины, результат и альтернативы'):
                _card(card)
    else:
        st.info('Изменения не нужны: исходный план даёт тот же результат с сопоставимыми расходами.')
    if s.get('organization_id') == O.ORG_ID:
        st.markdown('##### Снабжение энергообъектов')
        st.dataframe(O.supply_table(s, c), hide_index=True, width='stretch')
        st.caption('Дни запаса и нехватка — условный расчёт по введённому расходу. '
                   'Страховой запас контролируется, его постоянное поддержание не гарантируется.')
    left, right = st.columns([3, 2])
    with left:
        st.markdown('##### Сколько груза успевает к сроку')
        st.plotly_chart(_tons_chart(s, c), width='stretch', key=f'{prefix}_tons')
    with right:
        st.markdown('##### Расходы в расчётном горизонте')
        st.plotly_chart(_cost_chart(s, c), width='stretch', key=f'{prefix}_cost')
    sf = W.shortfall(s, c)
    if sf:
        st.markdown('##### Чего не успеваем')
        a, b = st.columns(2)
        a.markdown('**Не хватит**\n' + '\n'.join(f'- {x}' for x in sf['deficit'] + sf['depletion']))
        b.markdown('**Что помогло бы**\n' + '\n'.join(f'- {x}' for x in sf['resources'] or ['дополнительных путей в сети нет']))
    fig = _timeline(s, c)
    if fig is not None:
        st.markdown('##### График перевозок: когда и чем идёт груз')
        st.caption('Полоса — плечо пути от первой отправки до последнего прибытия; красная черта — срок заявки, пунктир — дата решения.')
        st.plotly_chart(fig, width='stretch', key=f'{prefix}_timeline')
    st.download_button('Полный разбор примера (Markdown): объяснения, альтернативы, недельные таблицы',
                       D.report_md(s, c, title), f"{s.get('id', 'plan')}_razbor.md", 'text/markdown', key=f'{prefix}_md')


def weekly_tab(scenario, result, prefix='main'):
    if not result:
        st.info('Рассчитайте план кнопкой «Рассчитать риск и корректировку» над вкладками.')
        return
    st.subheader('Исходный план и корректировка')
    plan_overview(scenario, result, prefix)
    weekly_section(scenario, result, prefix)


def weekly_section(scenario, result, prefix):
    st.markdown('##### Недельный план')
    which = st.radio('План', ['Корректировка', 'Исходный план'], horizontal=True, key=f'{prefix}_weekly_variant',
                     label_visibility='collapsed')
    res = result['proposal'] if which == 'Корректировка' else result['baseline']
    st.dataframe(D.weekly_grid(scenario, res), hide_index=True, width='stretch')
    st.caption('В клетке — сколько тонн уходит из пункта отправления за неделю: 🚢 река, ✈️ авиация, 🚚 зимник.')
    weekly = W.weekly(scenario, res, _reasons(scenario, result) if which == 'Корректировка' else {})
    diff = W.plan_diff(result['baseline'], result['proposal'])
    cards = W.explain(scenario, result)
    with st.expander('Подробно: недельная таблица по плечам, изменения по партиям, объяснение каждого изменения'):
        st.dataframe(weekly, hide_index=True, width='stretch')
        if result['proposal'].get('trips'):
            st.markdown('*Целые рейсы (MILP)*')
            st.dataframe(pd.DataFrame(result['proposal']['trips']), hide_index=True)
        st.markdown('*Изменения по партиям*')
        st.dataframe(diff, hide_index=True, width='stretch') if len(diff) else st.caption('Корректировка совпадает с исходным планом.')
        for card in cards:
            _card(card)
    sf = W.shortfall(scenario, result)
    export = dict(as_of=scenario['as_of'], scenario=scenario.get('title'), status=result['proposal']['status'],
                  summary=W.compare_table(result).to_dict('records'), weekly=weekly.to_dict('records'),
                  changes=diff.to_dict('records'), explanations=cards, shortfall=sf,
                  input_hash=result['proposal']['input_hash'], calculation_hash=result['calculation_hash'])
    a, b = st.columns(2)
    a.download_button('Выгрузить недельный план (CSV)', weekly.to_csv(index=False, sep=';').encode('utf-8-sig'),
                      'weekly_plan.csv', 'text/csv', key=f'{prefix}_weekly_csv')
    b.download_button('Выгрузить результат и объяснения (JSON)', json.dumps(export, ensure_ascii=False, indent=1, default=str),
                      'plan_result.json', 'application/json', key=f'{prefix}_plan_json')


# ------------------------------------------------------------------ версии плана
def remember_version(scenario, result, label):
    versions = st.session_state.setdefault('plan_versions', [])
    key = (result['calculation_hash'], label)
    if versions and versions[-1]['key'] == key:
        return
    versions.append(dict(key=key, label=label, at=datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC'),
                         scenario=scenario.get('title'), as_of=scenario['as_of'], result=result['proposal'],
                         input_hash=result['proposal']['input_hash'][:12]))
    del versions[:-10]


def versions_section():
    versions = st.session_state.get('plan_versions', [])
    st.subheader('Версии плана и что изменилось после обновления')
    if len(versions) < 1:
        st.caption('Версий ещё нет.')
        return
    st.dataframe(pd.DataFrame([{'Версия': i + 1, 'Рассчитано': v['at'], 'Сценарий': v['scenario'], 'Дата решения': v['as_of'],
                                'Условия': v['label'], 'Входные данные (SHA-256)': v['input_hash']}
                               for i, v in enumerate(versions)]), hide_index=True, width='stretch')
    if len(versions) >= 2:
        a, b = versions[-2], versions[-1]
        diff = W.plan_diff(a['result'], b['result'])
        st.markdown(f"*Изменения версии {len(versions)} относительно {len(versions) - 1}*")
        st.dataframe(diff, hide_index=True, width='stretch') if len(diff) else st.caption('План не изменился.')
    st.caption('Уже исполненные и начатые перевозки учитываются по факту (лист «Исполнение»). Окончательное решение принимает логист.')


# ------------------------------------------------------------------ сценарии
def _run_experiment(path):
    return _cached_experiment(path, hashlib.sha256(ROOT.joinpath(path).read_bytes()).hexdigest(), engine_fingerprint())


@st.cache_data(show_spinner=False)
def _cached_experiment(path, scenario_sha256, engine_sha256):
    s = load_scenario(path)
    return s, compare(s)


def experiments_tab():
    st.subheader('Три примера: одни и те же заявки, разные условия')
    st.caption('Пять заявок на Яне и Индигирке; исходный план составлен 27.08.2026, новые условия пришли 31.08.2026. '
               'Объёмы, запасы, мощности и тарифы (кроме авиатарифа) — синтетические. Сборка — scripts/build_experiments.py.')
    runs = {}
    with st.spinner('Расчёт трёх примеров…'):
        for name, path in EXPERIMENTS.items():
            runs[name] = _run_experiment(str(path))
    short = {name: name.split(': ')[1] for name in EXPERIMENTS}
    heads = {name: D.headline(*runs[name]) for name in EXPERIMENTS}
    cols = st.columns(3)
    for col, name in zip(cols, EXPERIMENTS):
        h = heads[name]
        with col.container(border=True):
            st.markdown(f'**{short[name]}**')
            ev = runs[name][1]['evaluation']['proposal']
            cost = ev['cost']['rub']
            st.markdown(f"1-я категория: **{_share(ev['coverage']['1'])}** · 2-я: **{_share(ev['coverage']['2'])}**  \n"
                        f"Стоимость: **{'неизвестна' if cost is None else W.rub(cost)}**")
            st.caption('Экономия: ' + (W.rub(h['saved_rub']) if h['saved_rub'] is not None else 'не считается — поставка отличается от исходной'))
            st.caption(f"Недовоз к сроку: {W.t(h['gap_plan'])} → **{W.t(h['gap_prop'])}**  \n"
                       f"Пути: {'**изменены**' if h['routes_changed'] else 'те же'} · "
                       f"{'план полный' if h['complete'] else 'всё выполнить нельзя'}")
    fig = go.Figure()
    fig.add_bar(x=list(short.values()), y=[heads[n]['gap_plan'] for n in EXPERIMENTS], name='Исходный план', marker_color=PLAN_GREY,
                text=[W.t(heads[n]['gap_plan']) for n in EXPERIMENTS], textposition='outside')
    fig.add_bar(x=list(short.values()), y=[heads[n]['gap_prop'] for n in EXPERIMENTS], name='Корректировка', marker_color=CORR_GREEN,
                text=[W.t(heads[n]['gap_prop']) for n in EXPERIMENTS], textposition='outside')
    fig.update_layout(barmode='group', height=300, margin=dict(l=5, r=5, t=40, b=5), yaxis_title='т',
                      title=dict(text='Недовоз грузов к сроку', font=dict(size=14)), legend=dict(orientation='h', y=1.12, x=.6))
    st.plotly_chart(fig, width='stretch', key='exp_overview')
    tabs = st.tabs([f'{i + 1}. {short[n]}' for i, n in enumerate(EXPERIMENTS)])
    for i, (tab, name) in enumerate(zip(tabs, EXPERIMENTS)):
        s, c = runs[name]
        with tab:
            plan_overview(s, c, prefix=f'exp{i}', title=name)
            weekly_section(s, c, prefix=f'exp{i}')
            with st.expander('Исходные данные примера'):
                frames = PIO.frames(s)
                for sheet in ('Поставки', 'Получатели', 'Плечи'):
                    st.markdown(f'*{sheet}*')
                    st.dataframe(frames[sheet], hide_index=True, width='stretch')


# ------------------------------------------------------------------ ввод данных
def data_tab(scenario):
    st.subheader('Ввод данных: шаблоны, загрузка, редактирование')
    st.caption('Заполните шаблон XLSX (все листы) или CSV по одному листу, либо отредактируйте таблицы ниже. '
               'У каждой стоимости — единица в заголовке. Перевозку задайте в руб./т или в руб./т·км с расстоянием, '
               'но не обоими способами. Неизвестное можно задать вручную или синтетически — с пометкой в «Основании».')
    c1, c2 = st.columns(2)
    c1.download_button('Шаблон XLSX (пустой)', PIO.template_xlsx(), 'planner_template.xlsx', key='tpl_empty')
    c2.download_button('Текущий сценарий в XLSX', PIO.template_xlsx(scenario), 'planner_current.xlsx', key='tpl_current')
    up = st.file_uploader('Загрузить XLSX или CSV', type=['xlsx', 'csv'], key='planner_upload')
    sheet = st.selectbox('Лист для CSV', list(PIO.SHEETS), key='planner_csv_sheet')
    tables = {}
    if up is not None:
        try:
            tables, unknown = PIO.read_upload(up.getvalue(), up.name, sheet)
            if unknown:
                st.warning('Пропущены неизвестные листы: ' + ', '.join(unknown))
        except (ValueError, OSError) as exc:
            st.error(str(exc))
    frames = PIO.frames(scenario)
    edited = {}
    for name in PIO.SHEETS:
        base = tables.get(name, frames[name])
        with st.expander(f'{name} ({len(base)} строк)', expanded=name == 'Поставки'):
            edited[name] = st.data_editor(base, num_rows='dynamic', hide_index=True, width='stretch', key=f'edit_{name}')
    if st.button('Проверить и применить', type='primary', key='planner_apply'):
        s, errors, warnings = PIO.build_scenario(scenario, edited)
        for w in warnings:
            st.warning(w)
        if errors:
            st.error('Исправьте ошибки — план не пересчитан:\n' + '\n'.join(f'- {e}' for e in errors[:40]))
        else:
            st.session_state['planner_override'] = dict(base=scenario.get('id'), scenario=s)
            st.session_state.pop('case_result', None)
            st.success('Данные приняты. Пересчитайте план кнопкой «Рассчитать риск и корректировку» над вкладками.')
            st.rerun()
    if st.session_state.get('planner_override'):
        if st.button('Вернуть исходные данные сценария', key='planner_reset'):
            st.session_state.pop('planner_override', None)
            st.session_state.pop('case_result', None)
            st.rerun()
