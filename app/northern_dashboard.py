"""Единое окно: планирование, карта и организация.

.venv/bin/streamlit run app/northern_dashboard.py
Карта (map_server.py, FastAPI) запускается автоматически на порту MAP_PORT (по умолчанию 3017),
если он ещё свободен, и показывается внутри вкладки «Карта путей доставки».
"""
import os
from pathlib import Path
import socket
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import streamlit as st  # noqa: E402

from app import ui  # noqa: E402
from app.northern_supply_view import render  # noqa: E402

MAP_PORT = int(os.environ.get('MAP_PORT', '3017'))
MOBILE_MAX = 767  # ширина экрана, ниже которой Streamlit сворачивает верхнее меню разделов в боковую панель


def _listening(port):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex(('127.0.0.1', port)) == 0


@st.cache_resource(show_spinner=False)
def map_server(port=MAP_PORT):
    """Поднимает сервер карты один раз на процесс Streamlit; уже работающий сервер переиспользуется."""
    if _listening(port):
        return 'уже работал'
    subprocess.Popen([sys.executable, str(ROOT / 'map_server.py'), '--port', str(port)], cwd=ROOT,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    for _ in range(60):
        if _listening(port):
            return 'запущен'
        time.sleep(0.5)
    raise RuntimeError(f'Сервер карты не ответил на порту {port}')


def planner_page():
    render()


def organization_page():
    from app.organization_view import render as show
    show(planner_entry)


def map_page():
    st.set_page_config(page_title='Северный завоз · карта путей доставки', page_icon='🗺️', layout='wide')
    ui.inject()
    # На широком экране боковая панель карте не нужна: прячем её и стрелку «»» (только на этой странице).
    # На телефоне Streamlit убирает верхнее меню разделов в боковую панель, поэтому там её не трогаем,
    # даём свои ссылки на разделы над картой и уменьшаем карту, чтобы страницу можно было пролистать.
    st.markdown(f'<style>.block-container{{padding-bottom:0;max-width:100%}}'
                f'.st-key-zv_map_nav{{display:none}}'
                f'@media (min-width:{MOBILE_MAX + 1}px){{[data-testid="stExpandSidebarButton"],'
                f'[data-testid="stSidebarCollapsedControl"],section[data-testid="stSidebar"]{{display:none !important}}}}'
                f'@media (max-width:{MOBILE_MAX}px){{.st-key-zv_map_nav{{display:flex}}'
                # Без белых полос: страница начинается сразу под шапкой, карта тянется до низа экрана.
                f'.block-container{{padding-top:.9rem !important;padding-left:.4rem !important;padding-right:.4rem !important}}'
                f'.st-key-zv_map_nav{{margin-left:3rem;width:calc(100% - 3rem) !important;position:relative;z-index:1000000}}'
                f'[data-testid="stMainBlockContainer"] [data-testid="stVerticalBlock"]{{gap:.4rem}}'
                f'.st-key-zv_map_caption{{display:none}}'
                f'.stIFrame iframe,iframe[title="st.iframe"]{{height:calc(100dvh - 3.9rem) !important}}}}</style>',
                unsafe_allow_html=True)
    with st.container(key='zv_map_nav', horizontal=True):
        st.page_link(planner_entry, label='Планирование', icon=':material/local_shipping:')
        st.page_link(organization_entry, label='Организация', icon=':material/apartment:')
    try:
        with st.spinner('Запускаем карту…'):
            map_server()
    except (RuntimeError, OSError) as exc:
        st.error(f'Карта не запустилась: {exc}. Запустите её вручную командой '
                 f'`.venv/bin/python map_server.py --port {MAP_PORT}` и обновите страницу.')
        return
    # Карта открывается с того же адреса, что и приложение: с телефона в той же сети это IP ноутбука, а не localhost.
    # На сервере с доменом карта живёт по своему адресу (MAP_URL, например https://map.example.ru).
    base = os.environ.get('MAP_URL', '').rstrip('/')
    if not base:
        host = (st.context.headers.get('Host') or 'localhost').rsplit(':', 1)[0] or 'localhost'
        base = f'http://{host}:{MAP_PORT}'
    st.iframe(f'{base}/', height=880)
    with st.container(key='zv_map_caption'):
        ui.caption(f'Пути доставки, лёд и переправы, гидропосты. Открыть в отдельном окне: {base}/ · '
                   f'прежняя карта погоды и навигации: {base}/conditions.html')


ui.splash()
planner_entry = st.Page(planner_page, title='Планирование и корректировка', icon=':material/local_shipping:',
                        url_path='plan', default=True)
organization_entry = st.Page(organization_page, title='Организация', icon=':material/apartment:',
                             url_path='organization')
page = st.navigation([planner_entry,
                      st.Page(map_page, title='Карта путей доставки', icon=':material/map:', url_path='map'),
                      organization_entry],
                     position='top')
page.run()
ui.splash_done()
