"""A freshly calculated no-air example and provenance-checked multi-season results."""
import hashlib
import json

import streamlit as st

from app import ui

from okno.case_evidence import aviation_evidence, route_diagram_svg
from okno.northern_supply import ROOT, engine_fingerprint
from okno import planner_weekly as W
from app import planner_view as PV


def _when(stamp):
    """ISO-время расчёта → «06.12.2026 01:57 UTC»; нераспознанное значение показываем как есть."""
    from datetime import datetime
    try:
        return datetime.fromisoformat(str(stamp)).strftime('%d.%m.%Y %H:%M UTC')
    except ValueError:
        return str(stamp)


def render(embedded=False):
    if not embedded:
        st.set_page_config(page_title='Северный завоз · ретроспектива', page_icon='📊', layout='wide')
    st.subheader('Ретроспектива и проверка эффекта')
    # Яна и Индигирка — основной кейс, поэтому их вкладка первая; Лена — дополнительная проверка метода.
    second, first = st.tabs(['Яна и Индигирка: сезоны 2005–2026', 'Лена: доставка без авиации'])
    with first:
        s, c = PV._run_experiment(str(ROOT/'data/northern_supply/lena_demo.json'))
        ev = aviation_evidence(s, c)
        st.warning('Ретросценарий на дату 15.08.2023. Погодные и гидрологические архивы — данные проекта; '
                   'заявки, тарифы, мощности и ограничения перевозок — синтетические. '
                   'Это проверка метода, не отчёт о фактических рейсах или экономии «Энерготрансснаба».')
        if ev['eligible']:
            st.success(f"Все {W.t(ev['delivered_t'])} доставлены в срок. Авиация: {W.t(ev['baseline_air_t'])} → 0 т. "
                       f"Расходы: {W.rub(ev['baseline_cost_rub'])} → {W.rub(ev['proposal_cost_rub'])}. "
                       f"Модельная экономия: {W.rub(ev['savings_rub'])}.")
        else:
            st.warning('Текущий пересчёт не подтвердил одновременно полный довоз, отказ от авиации и экономию. '
                       'Ниже показан фактический результат модели.')
        PV.plan_overview(s, c, 'retro_lena')
        for o in s['orders']:
            st.image(route_diagram_svg(s, c, o['id']), width='stretch')
        st.download_button('Скачать проверяемый результат', json.dumps(ev, ensure_ascii=False, indent=2),
                           'lena_no_air_evidence.json', 'application/json', key='retro_evidence')
    with second:
        metadata = ROOT/'reports/retro_2026/provenance.json'
        try:
            meta = json.loads(metadata.read_text())
            scenario = ROOT/'data/northern_supply/yana_2026.json'
            fresh = (meta['engine_sha256'] == engine_fingerprint() and
                     meta['scenario_sha256'] == hashlib.sha256(scenario.read_bytes()).hexdigest())
        except (OSError, ValueError, KeyError):
            fresh = False
        if fresh:
            from app.northern_supply_view import retro_tab
            s, _ = PV._run_experiment(str(ROOT/'data/northern_supply/yana_2026.json'))
            ui.caption('Версия расчёта проверена. Пересчитано: '+_when(meta['generated_at']))
            retro_tab(s)
        else:
            st.warning('Многолетний отчёт не подтверждён для текущей версии модели. '
                       'Старые суммы и утверждение об отсутствии авиации не показываются как актуальный результат.')
            st.code('python3 scripts/retro_yana_2026.py', language='bash')
