"""Насколько модельный расход GloFAS совпадает с измеренным: Яна у Верхоянска (пост 3414).

python scripts/check_glofas_vs_measured.py  ->  reports/navigation_forecast/glofas_vs_measured.md

Измеренный суточный расход: R-ArcticNET v4.0 (University of New Hampshire), российские суточные данные,
https://www.r-arcticnet.sr.unh.edu/v4.0/russia-arcticnet/discharge_m3_s_UNH-UCLA.txt (выписка постов Яны и Индигирки — data/raw/r_arcticnet/), пост 3414
«Yana At Verkhoyansk», 1936–2002. Модельный: GloFAS v4 через Open-Meteo, ячейка 67,58° с. ш., 133,78° в. д.
(у поста 67,34° с. ш., 133,38° в. д.). Общие годы 1997–2002: ряд GloFAS в Open-Meteo начинается с 1997 г.

Прогноз мелководья работает с изменениями и отклонениями расхода, а не с его абсолютной величиной,
поэтому главное — совпадают ли изменения за 3 и 7 суток и отклонения сезона от нормы.
"""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import json

import numpy as np
import pandas as pd

RAW = ROOT / 'data/raw/r_arcticnet/yana_indigirka_daily_m3_s.txt'
GLOFAS = ROOT / 'data/navigation/glofas/verkhoyansk.json'
OUT = ROOT / 'reports/navigation_forecast/glofas_vs_measured.md'
CODE = 3414
WINDOW = ('07-20', '10-15')
MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']


def measured(code=CODE):
    t = pd.read_csv(RAW, sep='\t', dtype=str)
    t = t[pd.to_numeric(t.Code, errors='coerce') == code]
    rows = []
    for r in t.itertuples(index=False):
        year, day = int(r.Year), int(r.Day)
        for m, name in enumerate(MONTHS, 1):
            v = getattr(r, name)
            if v is None or not str(v).strip():
                continue
            try:
                rows.append((pd.Timestamp(year, m, day), float(v)))
            except ValueError:  # 31 февраля и т. п.
                continue
    s = pd.Series(dict(rows)).sort_index()
    return s[s > 0]


def fmt(x, d=2):
    return f'{x:.{d}f}'.replace('.', ',')


def main():
    meas = measured()
    p = json.loads(GLOFAS.read_text())['payload']['daily']
    glo = pd.Series(p['river_discharge'], index=pd.to_datetime(p['time']), dtype=float)
    d = pd.DataFrame({'meas': meas, 'glo': glo}).dropna()
    md = d.index.strftime('%m-%d')
    d = d[(md >= WINDOW[0]) & (md <= WINDOW[1])]
    years = sorted(set(d.index.year))
    lm, lg = np.log(d.meas), np.log(d.glo)
    out = {}
    out['n'] = len(d)
    out['corr_q'] = np.corrcoef(d.meas, d.glo)[0, 1]
    out['ratio'] = float(np.median(d.glo / d.meas))
    out['ape'] = float(np.median(np.abs(d.glo / d.meas - 1)) * 100)
    for k in (3, 7):
        dm = (lm - lm.shift(k))[d.index.to_series().diff(k).dt.days == k]
        dg = (lg - lg.shift(k)).loc[dm.index]
        ok = dm.notna() & dg.notna()
        out[f'corr_d{k}'] = np.corrcoef(dm[ok], dg[ok])[0, 1]
        out[f'sign_d{k}'] = float((np.sign(dm[ok]) == np.sign(dg[ok])).mean() * 100)
    season = d.groupby(d.index.year).mean()
    out['corr_season'] = np.corrcoef(np.log(season.meas), np.log(season.glo))[0, 1]
    rank = season.rank()
    out['corr_rank'] = np.corrcoef(rank.meas, rank.glo)[0, 1]
    low_m = season.meas.nsmallest(2).index.tolist()
    low_g = season.glo.nsmallest(2).index.tolist()
    out['years'] = len(season)
    L = ['# GloFAS против измеренного расхода: Яна у Верхоянска', '',
         'Собрано `scripts/check_glofas_vs_measured.py`. Замер — R-ArcticNET v4.0 (пост 3414, суточный расход), '
         f'модель — GloFAS v4 (Open-Meteo). Общие годы {years[0]}–{years[-1]}, дни 20.07–15.10 (межень и спад), '
         f"{out['n']} суток.", '',
         '| показатель | значение | что значит |', '|---|---:|---|',
         f"| корреляция суточного расхода | {fmt(out['corr_q'])} | форма гидрографа |",
         f"| GloFAS / замер, медиана | {fmt(out['ratio'])} | систематическое смещение уровня расхода |",
         f"| ошибка суточного расхода, медиана | {fmt(out['ape'], 0)} % | абсолютная ошибка |",
         f"| корреляция изменений за 3 сут | {fmt(out['corr_d3'])} | то, на чём учится прогноз |",
         f"| совпадение знака изменения за 3 сут | {fmt(out['sign_d3'], 0)} % | «вода растёт / падает» |",
         f"| корреляция изменений за 7 сут | {fmt(out['corr_d7'])} | |",
         f"| совпадение знака изменения за 7 сут | {fmt(out['sign_d7'], 0)} % | |",
         f"| корреляция средних за сезон (лог) | {fmt(out['corr_season'])} | маловодный год или нет |",
         f"| ранговая корреляция сезонов | {fmt(out['corr_rank'])} | порядок лет по водности |", '',
         f"Два самых маловодных сезона по замеру: {', '.join(map(str, sorted(low_m)))}; "
         f"по GloFAS: {', '.join(map(str, sorted(low_g)))}. "
         f"**Общих сезонов всего {out['years']}**: GloFAS в Open-Meteo начинается с 1997 г., замер кончается "
         '2002 г. Сезонные корреляции на 6 точках — ориентир, а не доказательство; суточные — на 528 сутках.', '',
         '## Вывод', '',
         f"- Абсолютная величина расхода GloFAS смещена (медиана отношения {fmt(out['ratio'])}), поэтому "
         'глубину из расхода всё равно нужно калибровать по замерам (бюллетени АЛБ).',
         '- Для прогноза важнее изменения и водность сезона: их совпадение показано в таблице. '
         'Это проверка входных данных модели на реальном замере, а не на другой модели.',
         '- Ограничение: замер кончается в 2002 г. и стоит у Верхоянска, выше Усть-Куйги; '
         'по Индигирке суточного замера в R-ArcticNET нет.']
    OUT.write_text('\n'.join(L) + '\n', encoding='utf-8')
    print('\n'.join(L))


if __name__ == '__main__':
    main()
