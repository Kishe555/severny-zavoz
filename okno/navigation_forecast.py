"""Прогнозы навигации на Яне и Индигирке для модели корректировки (М3).

Два прогноза, оба строятся только по данным, известным на дату выпуска:

1. Расход воды на 1–21 сутки (мелководье). Ряд — модельный расход GloFAS v4
   (Open-Meteo Flood API) в речной ячейке у пункта; это не замер гидропоста.
   Прогноз — регрессия в логарифмах: сегодняшний расход, его изменение за 3 и 7
   суток, отклонение от многолетней медианы и сезонный ход медианы. Квантили
   10/90 % — по остаткам на годах обучения.
   Глубина на перекатах из расхода — ЯВНОЕ ДОПУЩЕНИЕ (см. RATINGS): степенная
   зависимость h = h_ref·(Q/Q_ref)^b с b = 0,4, привязанная к опубликованному
   событию. Это индекс: по бюллетеням АЛБ 2026 г. динамика совпадает, а абсолютная
   величина примерно вдвое выше лимитирующих глубин (okno/navigation_view.py).

2. Дата начала ледовых явлений и ледостава (конец навигации). Порог суммы
   градусо-дней мороза (ниже 0 °C с 1 сентября) калибруется по датам на
   гидропосту (Shiklomanov et al., 1980–2012) только за годы до сезона прогноза.
   Будущая погода — температуры прошлых лет (ERA5) в самом пункте; ансамбль
   «год-аналог × порог прошлого года» даёт квантили 10/50/90 %. Прогноз GFS на
   6 суток подключается флагом use_gfs, но на сезонах 2021–2026 выигрыша не дал.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from functools import lru_cache
import hashlib
import json

import numpy as np
import pandas as pd

from .paths import DATA, WEATHER

GLOFAS_DIR = DATA / 'navigation' / 'glofas'
GFS_DIR = DATA / 'navigation' / 'gfs'
GLOFAS_SOURCE = 'https://open-meteo.com/en/docs/flood-api'
HORIZON = 21
LEADS = range(1, HORIZON + 1)
TRAIN_WINDOW = ('07-20', '10-15')  # сезон обучения: межень и спад к ледоставу
MIN_TRAIN_YEARS = 8

# Ячейки GloFAS: наибольший средний расход за июль 2020 в окне ±0,2° / ±0,4° от пункта.
POINTS = {
    'ust_kuyga': dict(river='Яна', name='Усть-Куйга', lat=70.00208, lon=135.54877),
    'nizhneyansk': dict(river='Яна', name='Нижнеянск', lat=71.4403, lon=136.13585),
    'verkhoyansk': dict(river='Яна', name='Верхоянск', lat=67.5447, lon=133.385),
    'belaya_gora': dict(river='Индигирка', name='Белая Гора', lat=68.53823, lon=146.1852),
    'chokurdakh': dict(river='Индигирка', name='Чокурдах', lat=70.6183, lon=147.8946),
}


@dataclass(frozen=True)
class Rating:
    """Допущение «расход → глубина лимитирующего переката»."""
    point: str
    q_ref: float      # м³/с в ячейке GloFAS
    depth_ref: float  # м при q_ref
    exponent: float
    basis: str

    def depth(self, q):
        q = np.maximum(np.asarray(q, dtype=float), 1.0)
        return self.depth_ref * (q / self.q_ref) ** self.exponent


# Привязка Яны: 13.08.2018 Администрация Ленского бассейна ввела ограничение осадки
# на участке Нижнеянск — Усть-Куйга (EastRussia, 23.08.2018). Принимаем, что в этот
# день глубина переката сравнялась с осадкой в грузу 2,9 м + запас 0,2 м = 3,1 м;
# расход GloFAS в ячейке Усть-Куйги в этот день — 514 м³/с.
# Проверка вне калибровки: ограничения 2026 г. (S03) введены 25.09, расход — 531 м³/с.
# Индигирка: событий с числами нет; берём ту же долю (процентиль) расходов
# августа–сентября 1997–2017 гг., что у Яны (RATINGS дополняется в _indigirka_rating).
EXPONENT = 0.4  # показатель степени h~Q^b для глубины (Leopold & Maddock, 1953: 0,3–0,5)
YANA_REF = ('2018-08-13', 3.1)
YANA_BASIS = ('ДОПУЩЕНИЕ: h = 3,1 м·(Q/Q₁₃.₀₈.₂₀₁₈)^0,4; 13.08.2018 введено ограничение осадки '
              'Нижнеянск — Усть-Куйга (EastRussia, 23.08.2018)')


# ------------------------------------------------------------------ расход GloFAS
def read_envelope(path):
    envelope = json.loads(path.read_text(encoding='utf-8'))
    raw = json.dumps(envelope['payload'], ensure_ascii=True, separators=(',', ':'))
    if hashlib.sha256(raw.encode()).hexdigest() != envelope['sha256']:
        raise ValueError(f'{path.name}: не совпала SHA-256 исходного ответа')
    if envelope['source'] != GLOFAS_SOURCE or 'models=seamless_v4' not in envelope['url']:
        raise ValueError(f'{path.name}: неизвестный источник')
    return envelope


@lru_cache(maxsize=16)
def discharge(point):
    """Суточный расход GloFAS, м³/с; пропуски (до 1997 г.) отброшены."""
    payload = read_envelope(GLOFAS_DIR / f'{point}.json')['payload']
    if payload['daily_units'].get('river_discharge') != 'm³/s':
        raise ValueError('Не подтверждены единицы м³/с')
    s = pd.Series(payload['daily']['river_discharge'], index=pd.to_datetime(payload['daily']['time']),
                  dtype=float, name=point).dropna()
    if (s < 0).any() or not s.index.is_monotonic_increasing:
        raise ValueError('Некорректный ряд расхода')
    return s


def _climatology(logq, years):
    d = logq[logq.index.year.isin(years)]
    c = d.groupby(d.index.day_of_year).median()
    return c.reindex(range(1, 367)).interpolate().bfill().ffill()


def _daily_log(point):
    s = np.log(np.maximum(discharge(point), 1.0))
    return s.reindex(pd.date_range(s.index.min(), s.index.max()))


def _design(logq, clim, k):
    """Признаки для всех дат сразу: d3, d7, аномалия, сезонный ход медианы до t+k."""
    doy = logq.index.day_of_year.to_numpy()
    doy_k = (logq.index + pd.Timedelta(days=k)).day_of_year.to_numpy()
    c, ck = clim.reindex(doy).to_numpy(), clim.reindex(doy_k).to_numpy()
    return pd.DataFrame({'one': 1.0, 'd3': logq - logq.shift(3), 'd7': logq - logq.shift(7),
                         'anom': logq.to_numpy() - c, 'seas': ck - c}, index=logq.index)


@lru_cache(maxsize=256)
def _fit(point, train_years):
    logq = _daily_log(point)
    clim = _climatology(logq.dropna(), list(train_years))
    idx = logq.index
    window = (idx.year.isin(train_years) & (idx.strftime('%m-%d') >= TRAIN_WINDOW[0])
              & (idx.strftime('%m-%d') <= TRAIN_WINDOW[1]))
    models = {}
    for k in LEADS:
        X = _design(logq, clim, k)
        y = logq.shift(-k) - logq
        ok = window & X.notna().all(axis=1).to_numpy() & y.notna().to_numpy()
        Xk, yk = X[ok].to_numpy(), y[ok].to_numpy()
        beta, *_ = np.linalg.lstsq(Xk, yk, rcond=None)
        lo, hi = np.quantile(yk - Xk @ beta, [0.1, 0.9])
        models[k] = (beta, lo, hi)
    return clim, models


def train_years(point, issue, exclude=None):
    """Годы обучения: только целиком прошедшие до сезона выпуска (или все, кроме exclude)."""
    years = sorted(set(discharge(point).index.year))
    if exclude is not None:
        return tuple(y for y in years if y != exclude and y < 2026)
    return tuple(y for y in years if y < pd.Timestamp(issue).year)


def discharge_forecast(point, issue, horizon=HORIZON, years=None):
    """Прогноз расхода на 1..horizon суток от даты выпуска: q10, q50, q90 (м³/с).

    Используется только ряд до даты выпуска включительно и годы обучения до неё.
    """
    issue = pd.Timestamp(issue).normalize()
    years = years or train_years(point, issue)
    if len(years) < MIN_TRAIN_YEARS:
        raise ValueError('Недостаточно лет для обучения')
    if max(years) >= issue.year:
        raise ValueError('Годы обучения должны предшествовать сезону выпуска')
    return _forecast(point, issue, horizon, years)


def _forecast(point, issue, horizon, years):
    clim, models = _fit(point, tuple(years))
    known = _daily_log(point)[:issue]
    if issue not in known.index or np.isnan(known[issue]):
        raise ValueError(f'Нет расхода на дату выпуска {issue.date()}')
    rows = []
    for k in range(1, horizon + 1):
        beta, lo, hi = models[k]
        f = _design(known.iloc[-8:], clim, k).iloc[-1].to_numpy()
        if np.isnan(f).any():
            raise ValueError('Нет расхода за 7 суток до даты выпуска')
        mid = known[issue] + f @ beta
        rows.append(dict(date=(issue + pd.Timedelta(days=k)).date(), lead=k,
                         q10=float(np.exp(mid + lo)), q50=float(np.exp(mid)), q90=float(np.exp(mid + hi))))
    return pd.DataFrame(rows)


def _yana_rating():
    day, depth = YANA_REF
    return Rating('ust_kuyga', float(discharge('ust_kuyga')[day]), depth, EXPONENT, YANA_BASIS)


def _indigirka_rating():
    yana = _yana_rating()
    def season(point):
        s = discharge(point)
        return s[(s.index.month.isin([8, 9])) & (s.index.year < 2018)]
    pct = float((season('ust_kuyga') <= yana.q_ref).mean())
    q_ref = float(season('belaya_gora').quantile(pct))
    basis = (f'ДОПУЩЕНИЕ: та же доля расходов августа–сентября 1997–2017 гг., что у Яны '
             f'({pct:.0%}): Q_ref = {q_ref:.0f} м³/с ↔ 3,1 м; показатель 0,4')
    return Rating('belaya_gora', q_ref, yana.depth_ref, EXPONENT, basis)


@lru_cache(maxsize=1)
def ratings():
    return {'Яна': _yana_rating(), 'Индигирка': _indigirka_rating()}


def depth_forecast(river, issue, horizon=HORIZON):
    """Глубина переката по прогнозу расхода (м): depth_low по q10 — для планирования."""
    rating = ratings()[river]
    f = discharge_forecast(rating.point, issue, horizon)
    for col in ('q10', 'q50', 'q90'):
        f['depth_' + col[1:]] = rating.depth(f[col])
    f['depth_low'] = f['depth_10']
    return f


# ------------------------------------------------------------------ лёд
@lru_cache(maxsize=16)
def temperature(point):
    """Среднесуточная температура ERA5 (Open-Meteo archive) в пункте или у гидропоста."""
    path = WEATHER / (f'gauges/{point}.csv' if point.startswith('gauge_') else f'{point}.csv')
    w = pd.read_csv(path, parse_dates=['date'])
    return w.set_index('date').temperature_2m_mean.astype(float)


@lru_cache(maxsize=16)
def gfs(point):
    """Архив прогнозов GFS (дата выпуска → 6 суток вперёд); пусто, если не загружен."""
    path = GFS_DIR / f'{point}.csv'
    if not path.exists():
        return pd.DataFrame(columns=['issue_date', 'valid_date', 'temperature_2m_mean'])
    frame = pd.read_csv(path, parse_dates=['issue_date', 'valid_date'])
    return frame[['issue_date', 'valid_date', 'temperature_2m_mean']]


def gfs_bias(point, year):
    """Среднее смещение GFS − ERA5 по прошлым осеням (только сезоны до year); None — нет истории."""
    g = gfs(point)
    g = g[g.issue_date.dt.year < year]
    if g.empty:
        return None
    era5 = g.valid_date.map(temperature(point))
    return float((g.temperature_2m_mean - era5).mean())


def season_start(year):
    return pd.Timestamp(year, 9, 1)


def _fdd(temps):
    return np.cumsum(np.clip(-np.asarray(temps, dtype=float), 0, None))


@lru_cache(maxsize=8)
def ice_history(gauge_code):
    """Даты first_ice / freezeup на гидропосту (день от 1 сентября), Shiklomanov et al."""
    from . import hydro
    _, _, events = hydro.read_all()
    ev = events[(events.gauge_code == gauge_code) & events.event.isin(['first_ice', 'freezeup'])].copy()
    ev['date'] = pd.to_datetime(ev.date)
    ev['year'] = ev.hydro_year - 1  # год начала осени
    ev['day'] = (ev.date - ev.year.map(season_start)).dt.days
    return ev[(ev.day >= 0) & (ev.day <= 150)][['event', 'year', 'day', 'date']].reset_index(drop=True)


def ice_thresholds(gauge_code, event, before_year, exclude=None):
    """Суммы градусо-дней мороза (с 1 сентября) на дату события по годам до сезона прогноза."""
    T = temperature(f'gauge_{gauge_code}')
    h = ice_history(gauge_code)
    sums = []
    for r in h[(h.event == event) & (h.year < before_year)].itertuples():
        if r.year == exclude or season_start(r.year) < T.index.min():
            continue
        sums.append(_fdd(T[season_start(r.year):r.date])[-1])
    if len(sums) < MIN_TRAIN_YEARS:
        raise ValueError('Недостаточно лет с датами ледовых явлений')
    return np.array(sums)


def ice_forecast(point, gauge_code, event, issue, use_gfs=False, exclude=None, analog_before=None):
    """Дата события у пункта: квантили 10/50/90 % и климатическая дата гидропоста.

    point — где берётся погода: ERA5 до даты выпуска, затем (по желанию) GFS на 6 суток
    с поправкой смещения по прошлым осеням, затем температуры прошлых лет (аналоги).
    gauge_code — гидропост, по датам которого откалиброваны пороги.
    Ансамбль = аналоги погоды × пороги прошлых лет. Учитываем факт на дату выпуска:
    событие ещё не наступило, поэтому пороги ниже уже набранной суммы отбрасываются;
    если таких не осталось, событие считается наступившим (reached).
    """
    issue = pd.Timestamp(issue).normalize()
    # Июль–август — до начала сезона (1 сентября): мороз ещё не набирался. Раньше такие выпуски
    # ошибочно попадали в прошлый сезон и показывали «лёд уже начался».
    year = issue.year if issue.month >= 7 else issue.year - 1
    before = analog_before or year
    s0 = season_start(year); end = s0 + pd.Timedelta(days=150); issue_day = (issue - s0).days
    pre_season = issue < s0
    thresholds = ice_thresholds(gauge_code, event, before, exclude=exclude)
    T = temperature(point)
    observed = T[s0:issue] if not pre_season else T.iloc[:0]
    if not pre_season and len(observed) != issue_day + 1:
        raise ValueError(f'Нет фактической погоды до {issue.date()}')
    forecast = pd.Series(dtype=float)
    if use_gfs and not pre_season:
        bias = gfs_bias(point, year)
        if bias is not None:  # без прошлых сезонов для поправки прогнозом GFS не пользуемся
            g = gfs(point)
            g = g[g.issue_date == issue].set_index('valid_date').temperature_2m_mean.sort_index()
            forecast = g[g.index > issue] - bias
    so_far = _fdd(observed)[-1] if len(observed) else 0.
    alive = thresholds[thresholds > so_far]
    start_analog = s0 if pre_season else issue + pd.Timedelta(days=len(forecast) + 1)
    analogs = [y for y in sorted(set(T.index.year)) if y < before and y != exclude
               and season_start(y) >= T.index.min()]
    hits = []
    for y in analogs:
        past = T[season_start(y) + (start_analog - s0):season_start(y) + (end - s0)]
        c = _fdd(np.concatenate([observed.to_numpy(), forecast.to_numpy(), past.to_numpy()]))
        hits.extend(np.minimum(np.searchsorted(c, alive, side='left'), 150))
    reached = len(alive) == 0
    if reached:
        hits = [issue_day]
    hist = ice_history(gauge_code)
    clim_days = hist[(hist.event == event) & (hist.year < before) & (hist.year != exclude)].day
    q10, q50, q90 = np.percentile(hits, [10, 50, 90])
    to_date = lambda d: (s0 + pd.Timedelta(days=int(round(d)))).date()
    return dict(point=point, gauge=gauge_code, event=event, issue=issue.date(),
                q10=to_date(q10), q50=to_date(q50), q90=to_date(q90),
                climatology=to_date(clim_days.mean()), threshold_fdd=round(float(np.median(thresholds)), 1),
                calibration_years=len(thresholds), analog_years=len(analogs), gfs_days=len(forecast),
                fdd_so_far=round(float(so_far), 1), reached=reached)


# Гидропосты, где проверяется модель: Яна — Верхоянск (3414), Индигирка — Индигирский (3489).
ICE_GAUGE = {'Яна': 3414, 'Индигирка': 3489}
# Порог для пунктов навигации берём с равнинной Яны у Верхоянска и для Индигирки:
# пост Индигирский — горный участок у Усть-Неры (порог ледостава в 6 раз выше), и с ним
# ледостав у Чокурдаха 13.10.2022 прогнозируется на 2 недели позже; с Верхоянском — на 5 суток.
NAV_ICE_GAUGE = {'Яна': 3414, 'Индигирка': 3414}
ICE_POINT = {'Яна': 'nizhneyansk', 'Индигирка': 'chokurdakh'}
ICE_BASIS = ('пороги градусо-дней мороза — по датам гидропоста {gauge} (Shiklomanov et al., годы до сезона); '
             'погода в пункте {point}: ERA5 до даты выпуска, далее ансамбль прошлых лет. '
             'ДОПУЩЕНИЕ: пороги гидропоста переносятся на пункт навигации')


def navigation_end(river, issue):
    """Прогноз начала ледовых явлений (шуга, забереги) — конец навигации по реке."""
    return ice_forecast(ICE_POINT[river], NAV_ICE_GAUGE[river], 'first_ice', issue)


def as_date(x):
    return x if isinstance(x, date) else pd.Timestamp(x).date()
