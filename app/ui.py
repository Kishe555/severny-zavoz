"""Единая система оформления экрана логиста: токены, стили, шаблон графиков, статусы.

Правила и значения — .interface-design/system.md, тема «Лоция»: язык речных навигационных карт.
Пурпур надпечатки (действие), мелководье (поверхности), бакен (закрыто), отмель (ограничения), зелёный знак (проходимо).
Структура токенов (поверхность, текст по уровням прозрачности, пары «цвет + фон» для статусов,
семантические отступы 4/8/16/24) — по образцу deslop/primitives. Шрифт — Golos Text (ParaType, шрифт «Госуслуг»).
"""
import html as _html

import plotly.graph_objects as go
import plotly.io as pio
import streamlit as st

# ---------------------------------------------------------------- токены
INK = '#0f2a36'          # основной текст
INK_2 = '#0f2a36b8'      # вторичный (72 %)
INK_3 = '#0f2a368c'      # подписи, метаданные (55 %)
INK_4 = '#0f2a3661'      # неактивное (38 %)
CANVAS = '#edf3f4'       # боковая панель, шапки таблиц — «мелководье»
SURFACE = '#ffffff'      # карточки, таблицы
LINE = '#0f2a361a'       # граница по умолчанию (10 %)
LINE_STRONG = '#0f2a362e'
FAIRWAY = '#a1246f'      # главное действие и акцент — пурпур лоции (навигационная надпечатка на картах)
FAIRWAY_BG = '#f6e7f0'
WATER = '#1d5f78'        # ссылки и справка — вода на карте
ISOBATH = '#7fb0c2'      # линия глубины под заголовком

# Статусы: цвет текста/метки + фон. Значение всегда дублируется словом.
OK, OK_BG = '#2c7a4b', '#e6f2ea'            # проходимо — зелёный навигационный знак
WARN, WARN_BG = '#9a6a12', '#f8efdc'        # ограничения — «отмель»
DANGER, DANGER_BG = '#c33b23', '#fbe9e5'    # закрыто, срыв — красный бакен
NEUTRAL, NEUTRAL_BG = '#56666e', '#eaeff0'  # нет данных

# Данные на графиках: план всегда серый, корректировка — фарватер; вид транспорта — своя метка.
PLAN = '#9aa3ad'
CORR = FAIRWAY
TRANSPORT = {'суда': '#1f3864', 'лихтеры': '#1f8a7a', 'авиация': '#d9822b', 'зимник': '#8a5a2b', 'автомобиль': '#8a5a2b'}
STATUS_COLORS = {  # календарь и граф участков
    'доступен': '#4f9a6c', 'проходимо': '#4f9a6c',
    'доступен с ограничениями': '#e0a63a', 'риск льда': '#e0a63a', 'закрывается': '#e0a63a', 'неполная загрузка': '#e0a63a',
    'только лихтеры': '#d9822b',
    'закрыт': DANGER, 'закрыто': DANGER,
    'данных недостаточно': '#a7b0b8', 'нет прогноза': '#a7b0b8',
}
CHIP = {'ok': (OK, OK_BG), 'warn': (WARN, WARN_BG), 'danger': (DANGER, DANGER_BG), 'neutral': (NEUTRAL, NEUTRAL_BG),
        'info': (WATER, '#e3eff3')}

FONT = '"Golos Text", system-ui, -apple-system, "Segoe UI", sans-serif'

# ---------------------------------------------------------------- графики
_template = go.layout.Template()
_template.layout = go.Layout(
    font=dict(family=FONT, size=13, color=INK),
    paper_bgcolor='rgba(0,0,0,0)', plot_bgcolor='rgba(0,0,0,0)',
    colorway=[FAIRWAY, PLAN, '#1d5f78', '#d9822b', '#8a5a2b', '#1f3864'],
    xaxis=dict(gridcolor='#0f2a3612', linecolor=LINE_STRONG, zerolinecolor=LINE_STRONG, tickfont=dict(color=INK_3, size=12),
               title=dict(font=dict(color=INK_3, size=12))),
    yaxis=dict(gridcolor='#0f2a3612', linecolor=LINE_STRONG, zerolinecolor=LINE_STRONG, tickfont=dict(color=INK_3, size=12),
               title=dict(font=dict(color=INK_3, size=12))),
    legend=dict(font=dict(size=12, color=INK_2), bgcolor='rgba(0,0,0,0)'),
    hoverlabel=dict(font=dict(family=FONT, size=13), bgcolor=SURFACE, bordercolor=LINE_STRONG),
    separators=', ',
)
pio.templates['zavoz'] = _template
pio.templates.default = 'plotly_white+zavoz'

# ---------------------------------------------------------------- стили
CSS = f"""
<style>
:root {{
  --ink:{INK}; --ink-2:{INK_2}; --ink-3:{INK_3}; --line:{LINE}; --line-strong:{LINE_STRONG};
  --fairway:{FAIRWAY}; --fairway-bg:{FAIRWAY_BG}; --surface:{SURFACE}; --canvas:{CANVAS}; --water:{WATER}; --isobath:{ISOBATH};
  --gap-xs:4px; --gap-s:8px; --gap-m:16px; --gap-l:24px; --gap-xl:32px;
  --r-control:6px; --r-card:8px;
}}
html, body {{ -webkit-font-smoothing:antialiased; }}
.block-container {{ padding-top:3.75rem; padding-bottom:3rem; max-width:1320px; }}
h1, h2, h3, h4, h5 {{ letter-spacing:-0.01em; text-wrap-style:balance; color:var(--ink); }}
[data-testid="stMarkdownContainer"] p, [data-testid="stCaptionContainer"] {{ text-wrap-style:pretty; }}
[data-testid="stCaptionContainer"] {{ color:var(--ink-3); }}
/* Цифры не прыгают при пересчёте */
[data-testid="stMetricValue"], [data-testid="stDataFrame"], .zv-num {{ font-variant-numeric:tabular-nums; }}

/* Шапка страницы */
/* Под шапкой — изобата: сплошная линия и пунктир глубины, как на лоции. Единственный декоративный элемент. */
.zv-head {{ position:relative; display:flex; flex-wrap:wrap; align-items:flex-end; justify-content:space-between; gap:var(--gap-s) var(--gap-l);
  padding-bottom:var(--gap-m); border-bottom:1px solid var(--isobath); margin-bottom:calc(var(--gap-l) + 2px); }}
.zv-head::after {{ content:""; position:absolute; left:0; right:0; bottom:-6px; border-bottom:2px dotted var(--isobath); }}
.zv-eyebrow {{ font-size:13px; font-weight:500; color:var(--water); margin-bottom:4px; }}
.zv-title {{ font-size:30px; line-height:36px; font-weight:700; letter-spacing:-0.02em; color:var(--ink); margin:0; }}
.zv-sub {{ font-size:14px; color:var(--ink-2); margin-top:4px; }}
.zv-facts {{ display:flex; flex-wrap:wrap; gap:var(--gap-s) var(--gap-l); font-size:13px; color:var(--ink-3); }}
.zv-facts b {{ display:block; font-size:15px; font-weight:600; color:var(--ink); }}

/* Число внутри карточки (без второй рамки) */
.zv-stat-label {{ font-size:13px; font-weight:500; color:var(--ink-2); }}
.zv-stat-value {{ font-size:24px; font-weight:600; line-height:1.25; color:var(--ink); font-variant-numeric:tabular-nums; margin:2px 0 6px; }}

/* Статус-метки: цвет всегда с текстом */
.zv-chip {{ display:inline-flex; align-items:center; gap:6px; padding:2px 8px; border-radius:999px; font-size:12px;
  font-weight:600; line-height:18px; white-space:nowrap; vertical-align:middle; }}
.zv-chip::before {{ content:""; width:6px; height:6px; border-radius:50%; background:currentColor; }}

/* Показатели: тихая карточка, значение — главный уровень */
/* Показатели — как отметки глубины на карте: число и тонкая линия сверху, без коробки */
div[data-testid="stMetric"] {{ background:transparent; border:0; border-top:2px solid var(--ink); border-radius:0; padding:10px 2px 4px; }}
div[data-testid="stMetricLabel"] p {{ font-size:13px; font-weight:500; color:var(--ink-2); }}
div[data-testid="stMetricValue"] {{ font-size:28px; font-weight:650; line-height:1.2; letter-spacing:-0.01em; color:var(--ink); }}

/* Вкладки: читаемые, с явной активной (Streamlit 1.66: div[data-testid=stTab], react-aria) */
div[data-testid="stTab"] {{ padding:8px 12px; flex-shrink:0; border-radius:var(--r-control) var(--r-control) 0 0; }}
div[data-testid="stTab"] p {{ font-size:15px; font-weight:500; color:var(--ink-2); white-space:nowrap; }}
div[data-testid="stTab"][aria-selected="true"] p {{ color:var(--fairway); font-weight:600; }}
div[data-testid="stTab"]:hover p {{ color:var(--ink); }}
div[data-testid="stTab"]:focus-visible {{ outline:2px solid var(--fairway); outline-offset:-2px; }}
[data-testid="stSliderThumbValue"], [data-testid="stSliderTickBarMin"], [data-testid="stSliderTickBarMax"] {{ white-space:nowrap; }}

/* Кнопки и поля: видимый фокус, отклик на нажатие */
button[kind], [data-testid="stDownloadButton"] button {{ transition:transform .12s cubic-bezier(.23,1,.32,1), background-color .15s, border-color .15s; }}
button[kind]:active {{ transform:scale(.97); }}
button:focus-visible, input:focus-visible, textarea:focus-visible, [role="tab"]:focus-visible, summary:focus-visible {{
  outline:2px solid var(--fairway) !important; outline-offset:2px; }}
div[data-testid="stExpander"] details {{ border-color:var(--line); border-radius:var(--r-card); }}
div[data-testid="stExpander"] summary:hover {{ color:var(--fairway); }}
div[data-testid="stDataFrame"] {{ border-radius:var(--r-card); }}
div[data-testid="stAlert"] {{ border-radius:var(--r-card); }}

/* Боковая панель: группы с подписями */
section[data-testid="stSidebar"] .zv-group {{ font-size:14px; font-weight:650; color:var(--ink);
  margin:var(--gap-l) 0 var(--gap-xs); padding-top:var(--gap-s); border-top:1px solid var(--line); }}

/* Ноутбуки: чуть плотнее */
@media (max-width:1280px) {{ .block-container {{ padding-left:2rem; padding-right:2rem; }} }}
/* Телефоны: показатели по два в ряд, компактная шапка, вкладки прокручиваются */
@media (max-width:640px) {{
  .block-container {{ padding:3.5rem 1rem 2rem; }}
  .zv-title {{ font-size:24px; line-height:30px; }}
  div[data-testid="stHorizontalBlock"]:has(div[data-testid="stMetric"]) {{ flex-wrap:wrap; gap:8px; }}
  div[data-testid="stHorizontalBlock"]:has(div[data-testid="stMetric"]) > div[data-testid="stColumn"] {{
    flex:1 1 calc(50% - 8px) !important; min-width:calc(50% - 8px) !important; width:auto !important; }}
  div[data-testid="stMetricValue"] {{ font-size:20px; }}
  div[data-testid="stMetric"] {{ padding:8px 2px 2px; }}
  div[data-testid="stTab"] {{ padding:8px 10px; }}
  div[data-testid="stTab"] p {{ font-size:14px; }}
}}
@media (prefers-reduced-motion:reduce) {{ button[kind]:active {{ transform:none; }} }}
</style>
"""


def inject():
    st.markdown(CSS, unsafe_allow_html=True)


def chip(text, kind='neutral'):
    fg, bg = CHIP[kind]
    return f'<span class="zv-chip" style="color:{fg};background:{bg}">{_html.escape(text)}</span>'


def header(eyebrow, title, subtitle='', facts=None, chips=()):
    """Шапка экрана: что за сценарий, на какую дату, в каком статусе."""
    facts_html = ''.join(f'<div>{_html.escape(k)}<b class="zv-num">{_html.escape(v)}</b></div>' for k, v in (facts or {}).items())
    chips_html = ' '.join(chip(t, k) for t, k in chips)
    st.markdown(
        f'<div class="zv-head"><div><div class="zv-eyebrow">{_html.escape(eyebrow)}</div>'
        f'<h1 class="zv-title">{_html.escape(title)}</h1>'
        f'<div class="zv-sub">{_html.escape(subtitle)} {chips_html}</div></div>'
        f'<div class="zv-facts">{facts_html}</div></div>', unsafe_allow_html=True)


def stat(label, value):
    """Крупное число с подписью — внутри карточки, где рамка st.metric была бы второй."""
    st.markdown(f'<div class="zv-stat-label">{_html.escape(label)}</div><div class="zv-stat-value">{_html.escape(value)}</div>',
                unsafe_allow_html=True)


def group(label):
    """Подпись группы в боковой панели."""
    st.markdown(f'<div class="zv-group">{_html.escape(label)}</div>', unsafe_allow_html=True)
