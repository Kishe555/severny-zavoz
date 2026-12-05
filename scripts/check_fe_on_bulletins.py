"""Проверка feature engineering на реальных замерах: бюллетени АЛБ, Яна, 2026.

python scripts/check_fe_on_bulletins.py  ->  дописывает раздел в reports/navigation_forecast/feature_engineering.md

GloFAS сам рассчитан по погоде ERA5, поэтому признаки погоды ERA5 могут помогать предсказывать модель GloFAS,
а не реку. Независимая проверка — замеры путейцев: лимитирующая глубина Усть-Куйга — Северный и уровень поста
Усть-Куйга (бюллетени АЛБ, 15.06–30.09.2026; в обучение не входят).

Для каждого дня выпуска t и горизонта k модель (обучена на 1997–2025) даёт расход на t+k. Сравниваем его
ранговую корреляцию с замером на t+k и долю верно угаданных направлений «глубина упадёт / вырастет за k суток».
"""
from pathlib import Path
import importlib.util
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import numpy as np
import pandas as pd

spec = importlib.util.spec_from_file_location('fe', ROOT / 'scripts/feature_engineering_discharge.py')
FE = importlib.util.module_from_spec(spec)
spec.loader.exec_module(FE)

from okno import navigation_view as nav  # noqa: E402

REPORT = ROOT / 'reports/navigation_forecast/feature_engineering.md'
MARK = '## Проверка на замерах: бюллетени АЛБ, Яна, 2026'
LEADS = (3, 5, 7)
TOP5 = ['d1', 'p3', 'anom', 't7', 'logq']


def forecast_2026(k, kind, cols):
    d = FE.table('Яна', k)
    tr = d[d.year.isin(FE.YEARS) & FE.in_window(d.index, FE.TRAIN)]
    te = d[(d.year == 2026) & (d.index >= '2026-06-10') & (d.index <= '2026-09-30')]
    y = FE.fit_predict(kind, tr, tr.y, te, cols)
    logq_t = te['logq'].to_numpy()
    when = te.index + pd.Timedelta(days=k)
    return pd.DataFrame({'issue': te.index, 'valid': when, 'pred': logq_t + y, 'now': logq_t})


def main():
    b = nav.bulletins().set_index('date')
    rows = []
    for k in LEADS:
        variants = {'рабочая: линейная, 4 признака': forecast_2026(k, 'base', FE.BASE),
                    'CatBoost, топ-5 признаков': forecast_2026(k, 'cb', TOP5)}
        persist = variants['рабочая: линейная, 4 признака'].assign(pred=lambda f: f.now)
        variants = {'«как сегодня»': persist, **variants}
        for name, f in variants.items():
            for col, title in (('kuyga_severny_cm', 'глубина Усть-Куйга — Северный'), ('stage_cm', 'уровень поста Усть-Куйга')):
                m = f.assign(fact=f.valid.map(b[col]), fact_now=f.issue.map(b[col])).dropna(subset=['fact', 'fact_now'])
                if col == 'kuyga_severny_cm':
                    m = m[m.valid.map(b['kuyga_severny_kind']) == 'measured']
                rho = m[['pred', 'fact']].corr(method='spearman').iloc[0, 1]
                fact_move, pred_move = np.sign(m.fact - m.fact_now), np.sign(m.pred - m.now)
                moving = fact_move != 0
                hit = (fact_move[moving] == pred_move[moving]).mean() * 100 if name != '«как сегодня»' else np.nan
                rows.append(dict(k=k, model=name, target=title, n=len(m), rho=rho, direction=hit))
    R = pd.DataFrame(rows)
    fmt = lambda x, d=2: '—' if pd.isna(x) else f'{x:.{d}f}'.replace('.', ',')
    L = [MARK, '',
         'GloFAS рассчитан по погоде ERA5, поэтому погодные признаки ERA5 могут улучшать прогноз модели GloFAS, '
         'а не реки. Здесь прогноз сравнивается с **замерами** путейцев (бюллетени АЛБ, в обучение не входят). '
         'ρ — ранговая корреляция прогноза расхода на t+k с замером на t+k; «направление» — доля дней, когда модель '
         'верно сказала, упадёт или вырастет замер за k суток (только дни, когда замер изменился). '
         'Собрано `scripts/check_fe_on_bulletins.py`.', '',
         '| горизонт | модель | ρ с глубиной переката | направление глубины | ρ с уровнем поста | направление уровня | дней (глубина / уровень) |',
         '|---:|---|---:|---:|---:|---:|---:|']
    for (k, name), g in R.groupby(['k', 'model'], sort=False):
        dep = g[g.target.str.startswith('глубина')].iloc[0]
        lev = g[g.target.str.startswith('уровень')].iloc[0]
        pct = lambda x: '—' if pd.isna(x) else f'{fmt(x, 0)} %'
        L.append(f"| {k} сут | {name} | {fmt(dep.rho)} | {pct(dep.direction)} | {fmt(lev.rho)} | "
                 f"{pct(lev.direction)} | {int(dep.n)} / {int(lev.n)} |")
    text = REPORT.read_text(encoding='utf-8')
    if MARK in text:
        text = text[:text.index(MARK)]
    REPORT.write_text(text.rstrip() + '\n\n' + '\n'.join(L) + '\n', encoding='utf-8')
    R.to_csv(ROOT / 'reports/navigation_forecast/fe_bulletins.csv', index=False)
    print('\n'.join(L))


if __name__ == '__main__':
    main()
