"""Экран планировщика: вкладки рек, недельный план, объяснения, сценарии, ввод данных, версии плана."""
from datetime import datetime, timezone
import json

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
import streamlit.components.v1 as components

from okno import planner_io as PIO
from okno import planner_weekly as W
from okno import river_view as RV
from okno.northern_supply import EPS, ROOT, compare, day, load_scenario
from app.lena_case_map import html as map_html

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


# ------------------------------------------------------------------ недельный план целиком
def weekly_tab(scenario, result, prefix='main'):
    if not result:
        st.info('Рассчитайте план кнопкой «Рассчитать риск и корректировку» над вкладками.')
        return
    st.subheader('Исходный и скорректированный план рядом')
    if result['proposal']['status'] != 'optimal':
        st.error('Статус: НЕПОЛНЫЙ ПЛАН — выполнить всё в горизонте невозможно. Сокращение доставленного объёма '
                 'не считается экономией.')
    st.caption(f"Постановка: {result['proposal'].get('formulation', 'LP')}. Расчёт по дням; таблица ниже сведена по неделям.")
    e = W.economics(scenario, result)
    m1, m2, m3 = st.columns(3)
    m1.metric('Сэкономлено (с учётом довоза)', W.rub(e['saved_rub']), f"{e['saved_pct']:.1f} %")
    m2.metric('Полная стоимость: план → корректировка', W.rub(e['proposal_full_rub']),
              f"{W.rub(e['proposal_full_rub'] - e['plan_full_rub'])}", delta_color='inverse')
    m3.metric('Недовоз к сроку', W.t(e['due_gap_proposal_t']),
              f"{W.t(e['due_gap_proposal_t'] - e['due_gap_plan_t'])}", delta_color='inverse')
    (st.success if e['saved_rub'] >= 0 and e['deadlines_kept'] else st.warning)(W.verdict(scenario, result))
    st.caption('Цель корректировки: сначала сроки и запасы 1-й категории, затем 2-й, затем минимум полной стоимости. '
               'Экономия считается честно: к плану, который не довозит груз, добавлена стоимость довоза '
               '(топливо и уголь — зимником, ' + W.WINTER_BASIS + '; продовольствие и контейнеры — авиацией).')
    st.dataframe(W.compare_table(result, scenario), hide_index=True, width='stretch')
    sf = W.shortfall(scenario, result)
    if sf:
        with st.container(border=True):
            st.markdown(f"**{sf['status']}**  \n{sf['delivered']}")
            for title, key in (('Остающийся дефицит', 'deficit'), ('Где и когда исчерпаются запасы', 'depletion'),
                               ('Что мешает', 'blockers'), ('Какие ресурсы помогли бы', 'resources')):
                if sf[key]:
                    st.markdown(f'*{title}*\n' + '\n'.join(f'- {x}' for x in sf[key]))
    st.subheader('Недельный график перевозок')
    which = st.radio('План', ['Корректировка', 'Исходный план'], horizontal=True, key=f'{prefix}_weekly_variant')
    res = result['proposal'] if which == 'Корректировка' else result['baseline']
    weekly = W.weekly(scenario, res, _reasons(scenario, result) if which == 'Корректировка' else {})
    st.dataframe(weekly, hide_index=True, width='stretch')
    st.download_button('Выгрузить недельный план (CSV)', weekly.to_csv(index=False, sep=';').encode('utf-8-sig'),
                       'weekly_plan.csv', 'text/csv', key=f'{prefix}_weekly_csv')
    if result['proposal'].get('trips'):
        st.markdown('*Целые рейсы (MILP)*')
        st.dataframe(pd.DataFrame(result['proposal']['trips']), hide_index=True)
    st.subheader('Таблица изменений')
    diff = W.plan_diff(result['baseline'], result['proposal'])
    st.dataframe(diff, hide_index=True, width='stretch') if len(diff) else st.caption('Корректировка совпадает с исходным планом.')
    st.subheader('Объяснение каждого изменения')
    cards = W.explain(scenario, result)
    if not cards:
        st.success('Исходный план выполним при новых условиях — изменений нет, экстренная авиация не нужна.')
    for c in cards:
        _card(c)
    export = dict(as_of=scenario['as_of'], scenario=scenario.get('title'), status=result['proposal']['status'],
                  summary=W.compare_table(result).to_dict('records'), weekly=weekly.to_dict('records'),
                  changes=diff.to_dict('records'), explanations=cards, shortfall=sf,
                  input_hash=result['proposal']['input_hash'], calculation_hash=result['calculation_hash'])
    st.download_button('Выгрузить результат и объяснения (JSON)', json.dumps(export, ensure_ascii=False, indent=1, default=str),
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
@st.cache_data(show_spinner=False)
def _run_experiment(path):
    s = load_scenario(path)
    return s, compare(s)


def experiments_tab():
    st.subheader('Три воспроизводимых сценария')
    st.caption('Одинаковые заказы, тарифы, начальные запасы и сеть; меняются только условия перевозки. Исходный план '
               'составлен по сведениям на 27.08.2026, условия обновлены 31.08.2026. Все объёмы, запасы, мощности и '
               'тарифы, кроме авиатарифа, — синтетические. Собирается scripts/build_experiments.py.')
    rows = []
    runs = {}
    with st.spinner('Расчёт трёх сценариев…'):
        for name, path in EXPERIMENTS.items():
            s, c = _run_experiment(str(path))
            runs[name] = (s, c)
            b, p = c['baseline'], c['proposal']
            e = W.economics(s, c)
            rows.append({'Сценарий': name.split(': ')[1], 'Статус': 'полный' if p['status'] == 'optimal' else 'НЕПОЛНЫЙ',
                         'СЭКОНОМЛЕНО, ₽': round(e['saved_rub']), 'Экономия, %': round(e['saved_pct'], 1),
                         'С довозом: план, ₽': round(e['plan_full_rub']), 'С довозом: корр., ₽': round(e['proposal_full_rub']),
                         'Расходы: план, ₽': round(b['remaining_cost_rub']), 'Расходы: корр., ₽': round(p['remaining_cost_rub']),
                         'Вовремя: план, т': round(sum(o['on_time_t'] for o in b['orders'])),
                         'Вовремя: корр., т': round(sum(o['on_time_t'] for o in p['orders'])),
                         'Недовоз: план, т': round(b['due_gap_t']), 'Недовоз: корр., т': round(p['due_gap_t']),
                         'Дефицит: план, т·сут': round(b['shortage_ton_days']), 'Дефицит: корр., т·сут': round(p['shortage_ton_days']),
                         'Авиация: план, т': round(b['air_t']), 'Авиация: корр., т': round(p['air_t'])})
    st.dataframe(pd.DataFrame(rows), hide_index=True, width='stretch')
    total = sum(r['СЭКОНОМЛЕНО, ₽'] for r in rows)
    st.success(f'Итог по трём сценариям: сэкономлено {W.rub(total)} при сохранении или улучшении сроков. '
               'Без довоза исходный план выглядит дешевле лишь потому, что не довозит груз.')
    pick = st.radio('Подробно', list(EXPERIMENTS), horizontal=True, key='exp_pick', format_func=lambda x: x.split(': ')[1])
    s, c = runs[pick]
    st.info('Изменившиеся условия: ' + s.get('conditions_changed', ''))
    with st.expander('Исходные данные сценария'):
        frames = PIO.frames(s)
        for sheet in ('Поставки', 'Получатели', 'Плечи'):
            st.markdown(f'*{sheet}*')
            st.dataframe(frames[sheet], hide_index=True, width='stretch')
    st.markdown('*Карта: исходный план (синий пунктир) и корректировка (зелёный)*')
    components.html(map_html(s, c['baseline'], c['proposal']), height=380, scrolling=False)
    weekly_tab(s, c, prefix='exp')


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
