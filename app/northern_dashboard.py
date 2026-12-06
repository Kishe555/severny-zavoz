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
    # На карте боковая панель не нужна: прячем и её, и стрелку «»» слева сверху (только на этой странице).
    st.markdown('<style>.block-container{padding-bottom:0;max-width:100%}'
                '[data-testid="stExpandSidebarButton"],[data-testid="stSidebarCollapsedControl"],'
                'section[data-testid="stSidebar"]{display:none !important}</style>', unsafe_allow_html=True)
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
    st.caption(f'Пути доставки, лёд и переправы, гидропосты. Открыть в отдельном окне: {base}/ · '
               f'прежняя карта погоды и навигации: {base}/conditions.html')


planner_entry = st.Page(planner_page, title='Планирование и корректировка', icon=':material/local_shipping:',
                        url_path='plan', default=True)
page = st.navigation([planner_entry,
                      st.Page(map_page, title='Карта путей доставки', icon=':material/map:', url_path='map'),
                      st.Page(organization_page, title='Организация', icon=':material/apartment:', url_path='organization')],
                     position='top')
page.run()
