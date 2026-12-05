"""Feature engineering прогноза расхода (а значит, и глубины) на Яне и Индигирке.

python scripts/feature_engineering_discharge.py  ->  reports/navigation_forecast/feature_engineering.md (+ csv, png)

Задача: по данным на день выпуска t предсказать y = ln Q(t+k) − ln Q(t), k = 1, 3, 5, 7, 14 суток.
Глубина на перекате — монотонная функция расхода (h ~ Q^0,4), поэтому ошибка расхода — ошибка глубины.

Сравниваем:
  base      — текущая модель (линейная регрессия, 4 признака: d3, d7, anom, seas)
  lin_full  — линейная (ridge) на всех признаках
  cb_full   — CatBoost на всех признаках
  cb_sel    — CatBoost на признаках с положительным вкладом (отбор по перестановочной важности)
и два ориентира без модели: «как сегодня» (y = 0) и многолетняя норма.

Проверка: «исключи один год» (1997–2025; год целиком вне обучения), выпуски ежедневно 01.08–05.10.
Отдельно 2026 г.: обучение только на 1997–2025.
Вклад признаков: перестановочная важность на 5 блоках лет (рост медианной ошибки, п. п.).
Погода — ERA5 (Open-Meteo), среднее по точкам бассейна выше по течению; на дату t используется
только погода до t включительно.
"""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import numpy as np
import pandas as pd
from sklearn.linear_model import Ridge

from okno import navigation_forecast as NF
from okno.paths import DATA

OUT = ROOT / 'reports/navigation_forecast'
LEADS = (1, 3, 5, 7, 14)
TRAIN = ('07-20', '10-15')          # строки обучения, как в рабочей модели
EVAL = ('08-01', '10-05')           # дни выпуска для оценки
YEARS = range(1997, 2026)
RIVERS = {
    'Яна': dict(point='ust_kuyga',
                weather=['weather/ust_kuyga.csv', 'weather/batagay.csv',
                         'weather/gauges/gauge_3414.csv', 'weather/gauges/gauge_3483.csv'],
                snow=['snow_depth/gauge_3414.csv', 'snow_depth/gauge_3483.csv']),
    'Индигирка': dict(point='belaya_gora',
                      weather=['weather/belaya_gora.csv', 'weather/gauges/gauge_3489.csv',
                               'weather/gauges/gauge_3507.csv', 'weather/gauges/gauge_3518.csv'],
                      snow=['snow_depth/gauge_3489.csv', 'snow_depth/gauge_3507.csv',
                            'snow_depth/gauge_3518.csv']),
}
BASE = ['d3', 'd7', 'anom', 'seas']
NAMES = {
    'd1': 'изменение расхода за 1 сут', 'd2': 'изменение за 2 сут', 'd3': 'изменение за 3 сут',
    'd5': 'изменение за 5 сут', 'd7': 'изменение за 7 сут', 'd14': 'изменение за 14 сут',
    'anom': 'отклонение от нормы дня', 'anom_7ago': 'отклонение от нормы 7 сут назад',
    'seas': 'сезонный ход нормы до t+k', 'logq': 'уровень расхода (ln Q)', 'doy': 'день года',
    'p3': 'осадки за 3 сут', 'p7': 'осадки за 7 сут', 'p14': 'осадки за 14 сут', 'p30': 'осадки за 30 сут',
    't7': 'температура за 7 сут', 't14': 'температура за 14 сут', 'tmax7': 'макс. температура за 7 сут',
    'snow': 'снег в бассейне сейчас', 'snowfall14': 'снегопад за 14 сут',
}


def basin_weather(cfg):
    frames = []
    for rel in cfg['weather']:
        w = pd.read_csv(DATA / rel, parse_dates=['date']).set_index('date')
        frames.append(w[['temperature_2m_mean', 'temperature_2m_max', 'precipitation_sum', 'snowfall_sum']])
    w = pd.concat(frames).groupby(level=0).mean()
    snow = pd.concat([pd.read_csv(DATA / rel, parse_dates=['date']).set_index('date').snow_depth_cm
                      for rel in cfg['snow']], axis=1).mean(axis=1)
    w['snow'] = snow
    return w.asfreq('D')


def design(cfg, k, clim):
    logq = NF._daily_log(cfg['point'])
    idx = logq.index
    c = clim.reindex(idx.day_of_year).to_numpy()
    ck = clim.reindex((idx + pd.Timedelta(days=k)).day_of_year).to_numpy()
    X = pd.DataFrame(index=idx)
    for n in (1, 2, 3, 5, 7, 14):
        X[f'd{n}'] = logq - logq.shift(n)
    X['anom'] = logq.to_numpy() - c
    X['anom_7ago'] = X['anom'].shift(7)
    X['seas'] = ck - c
    X['logq'] = logq
    X['doy'] = idx.day_of_year
    w = basin_weather(cfg).reindex(idx)
    for n in (3, 7, 14, 30):
        X[f'p{n}'] = w.precipitation_sum.rolling(n, min_periods=n).sum()
    X['t7'] = w.temperature_2m_mean.rolling(7).mean()
    X['t14'] = w.temperature_2m_mean.rolling(14).mean()
    X['tmax7'] = w.temperature_2m_max.rolling(7).max()
    X['snow'] = w.snow
    X['snowfall14'] = w.snowfall_sum.rolling(14).sum()
    y = logq.shift(-k) - logq
    clim_y = pd.Series(ck - logq.to_numpy(), index=idx)  # «норма»: ln Q(t+k) = норма дня t+k
    return X, y, clim_y


def in_window(idx, win):
    md = idx.strftime('%m-%d')
    return (md >= win[0]) & (md <= win[1])


def fit_predict(kind, Xtr, ytr, Xte, cols):
    if kind in ('base', 'lin_full'):
        mu, sd = Xtr[cols].mean(), Xtr[cols].std().replace(0, 1)
        m = Ridge(alpha=1e-6 if kind == 'base' else 1.0).fit((Xtr[cols] - mu) / sd, ytr)
        return m.predict((Xte[cols] - mu) / sd)
    from catboost import CatBoostRegressor
    m = CatBoostRegressor(iterations=400, depth=4, learning_rate=0.05, l2_leaf_reg=5, loss_function='RMSE',
                          random_seed=42, verbose=False, allow_writing_files=False)
    m.fit(Xtr[cols], ytr)
    return m.predict(Xte[cols])


def ape(pred, true):
    """Ошибка расхода, % от факта (как в metrics.md)."""
    return np.abs(np.exp(pred - true) - 1) * 100


def table(river, k, exclude=()):
    """Таблица признаков; норма дня считается без лет exclude (они в проверке)."""
    cfg = RIVERS[river]
    clim = NF._climatology(NF._daily_log(cfg['point']).dropna(), [y for y in YEARS if y not in set(exclude)])
    X, y, clim_y = design(cfg, k, clim)
    ok = X.notna().all(axis=1) & y.notna()
    d = X[ok].copy()
    d['y'], d['clim_y'], d['year'] = y[ok], clim_y[ok], d.index.year
    return d


def per_year_climatology(river, k, year):
    """Норма без года year (честная «исключи год»)."""
    cfg = RIVERS[river]
    clim = NF._climatology(NF._daily_log(cfg['point']).dropna(), [y for y in YEARS if y != year])
    _, _, clim_y = design(cfg, k, clim)
    return clim_y


def loyo(river, k, kind, cols):
    out = []
    for year in YEARS:
        d = table(river, k, exclude=(year,))
        tr = d[(d.year != year) & d.year.isin(YEARS) & in_window(d.index, TRAIN)]
        te = d[(d.year == year) & in_window(d.index, EVAL)]
        if te.empty:
            continue
        out.append(pd.Series(fit_predict(kind, tr, tr.y, te, cols), index=te.index))
    return pd.concat(out)


def test2026(d, kind, cols):
    tr = d[d.year.isin(YEARS) & in_window(d.index, TRAIN)]
    te = d[(d.year == 2026) & in_window(d.index, EVAL)]
    return pd.Series(fit_predict(kind, tr, tr.y, te, cols), index=te.index)


def importance(river, k, kind, cols, seed=0):
    """Перестановочная важность: на сколько п. п. растёт медианная ошибка без признака."""
    rng = np.random.default_rng(seed)
    years = np.array(list(YEARS))
    blocks = np.array_split(rng.permutation(years), 5)
    rows = []
    for block in blocks:
        d = table(river, k, exclude=tuple(block))
        tr = d[~d.year.isin(block) & d.year.isin(YEARS) & in_window(d.index, TRAIN)]
        te = d[d.year.isin(block) & in_window(d.index, EVAL)]
        # одна модель на блок: перестановка признака в тестовой части
        if kind == 'cb':
            from catboost import CatBoostRegressor
            m = CatBoostRegressor(iterations=400, depth=4, learning_rate=0.05, l2_leaf_reg=5,
                                  random_seed=42, verbose=False, allow_writing_files=False).fit(tr[cols], tr.y)
            pred = lambda Z: m.predict(Z[cols])
        else:
            mu, sd = tr[cols].mean(), tr[cols].std().replace(0, 1)
            m = Ridge(alpha=1e-6 if kind == 'base' else 1.0).fit((tr[cols] - mu) / sd, tr.y)
            pred = lambda Z: m.predict((Z[cols] - mu) / sd)
        base_err = np.median(ape(pred(te), te.y))
        for c in cols:
            Z = te.copy()
            Z[c] = rng.permutation(Z[c].to_numpy())
            rows.append(dict(feature=c, delta=np.median(ape(pred(Z), te.y)) - base_err))
    return pd.DataFrame(rows).groupby('feature').delta.mean()


def fmt(x, d=1):
    return '—' if pd.isna(x) else f'{x:.{d}f}'.replace('.', ',')


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    full = [c for c in NAMES]
    metrics, imps, selected = [], [], {}
    for river in RIVERS:
        # 1. Вклад признаков (k = 3 и 7 — рабочий горизонт), CatBoost на всех признаках и рабочая модель
        imp = {}
        for k in (3, 7):
            imp[k] = importance(river, k, 'cb', full)
            for f, v in imp[k].items():
                imps.append(dict(river=river, model='CatBoost, все признаки', lead=k, feature=f, delta_pp=v))
            for f, v in importance(river, k, 'base', BASE).items():
                imps.append(dict(river=river, model='рабочая (линейная, 4 признака)', lead=k, feature=f, delta_pp=v))
        mean_imp = (imp[3] + imp[7]) / 2
        sel = [f for f in full if mean_imp[f] >= 0.05 * mean_imp.max()]
        top5 = list(mean_imp.sort_values(ascending=False).index[:5])
        selected[river] = sel
        selected[river + ' топ-5'] = top5
        print(river, 'отобрано:', sel, flush=True)
        # 2. Метрики на всех горизонтах
        for k in LEADS:
            d = table(river, k)
            ev = d[in_window(d.index, EVAL)]
            past, now = ev[ev.year.isin(YEARS)], ev[ev.year == 2026]
            clim_past = pd.concat([per_year_climatology(river, k, y)[past.index[past.year == y]] for y in YEARS
                                   if (past.year == y).any()])
            refs = {'«как сегодня»': (np.zeros(len(past)), np.zeros(len(now))),
                    'многолетняя норма': (clim_past.to_numpy(), now.clim_y.to_numpy())}
            for name, (p_past, p_now) in refs.items():
                metrics.append(dict(river=river, lead=k, model=name, n_features=0,
                                    loyo=np.median(ape(p_past, past.y)), y2026=np.median(ape(p_now, now.y))))
            for kind, cols, title in (('base', BASE, 'рабочая: линейная, 4 признака'),
                                      ('lin_full', full, 'линейная, все признаки'),
                                      ('cb', full, 'CatBoost, все признаки'),
                                      ('cb', sel, 'CatBoost, отобранные признаки'),
                                      ('cb', top5, 'CatBoost, топ-5 признаков')):
                p = loyo(river, k, kind, cols)
                q = test2026(d, kind, cols)
                metrics.append(dict(river=river, lead=k, model=title, n_features=len(cols),
                                    loyo=np.median(ape(p.to_numpy(), past.y.loc[p.index])),
                                    y2026=np.median(ape(q.to_numpy(), now.y.loc[q.index]))))
                print(river, k, title, fmt(metrics[-1]['loyo']), fmt(metrics[-1]['y2026']), flush=True)
    M, I = pd.DataFrame(metrics), pd.DataFrame(imps)
    M.to_csv(OUT / 'fe_metrics.csv', index=False)
    I.to_csv(OUT / 'fe_importance.csv', index=False)
    report(M, I, selected)


def report(M, I, selected):
    order = ['«как сегодня»', 'многолетняя норма', 'рабочая: линейная, 4 признака', 'линейная, все признаки',
             'CatBoost, все признаки', 'CatBoost, отобранные признаки', 'CatBoost, топ-5 признаков']
    L = ['# Feature engineering: прогноз расхода и глубины (Яна, Индигирка)', '',
         'Собрано `scripts/feature_engineering_discharge.py`. Цель — изменение ln Q за k суток; глубина на перекате '
         'монотонно зависит от расхода (h ~ Q^0,4), поэтому ошибка расхода — это ошибка глубины. '
         'Метрика — медианная ошибка расхода, % от факта. Проверка «исключи один год» 1997–2025 и 2026 г. '
         '(обучение только на 1997–2025). Выпуски ежедневно 01.08–05.10. Погода — ERA5, среднее по точкам '
         'бассейна выше по течению, только до даты выпуска.', '']
    for river in RIVERS:
        m = M[M.river == river]
        L += [f'## {river}', '', '### Ошибка прогноза, % (меньше — лучше)', '',
              '| модель | признаков | ' + ' | '.join(f'{k} сут' for k in LEADS) + ' |',
              '|---|---:|' + '---:|' * len(LEADS)]
        for name in order:
            r = m[m.model == name].set_index('lead')
            L.append(f'| {name} | {int(r.n_features.iloc[0])} | ' +
                     ' | '.join(f"{fmt(r.loyo[k])} ({fmt(r.y2026[k])})" for k in LEADS) + ' |')
        L += ['', 'В скобках — 2026 г. (14–66 выпусков; одна навигация, разброс большой).', '',
              '### Вклад признаков (рост ошибки, п. п., если признак перемешать; среднее по горизонтам 3 и 7 сут)', '',
              '| признак | что это | CatBoost, все признаки | рабочая модель |', '|---|---|---:|---:|']
        ii = I[I.river == river]
        cb = ii[ii.model.str.startswith('CatBoost')].groupby('feature').delta_pp.mean().sort_values(ascending=False)
        lin = ii[ii.model.str.startswith('рабочая')].groupby('feature').delta_pp.mean()
        for f, v in cb.items():
            L.append(f'| {f} | {NAMES[f]} | {fmt(v, 2)} | {fmt(lin.get(f), 2)} |')
        L += ['', f"Отобрано (вклад не меньше 5 % от сильнейшего): {', '.join(selected[river])}.",
              f"Топ-5: {', '.join(NAMES[f] for f in selected[river + ' топ-5'])}.", '']
    (OUT / 'feature_engineering.md').write_text('\n'.join(L) + '\n', encoding='utf-8')
    print('\n'.join(L))


if __name__ == '__main__':
    main()
