"""Оценка прогнозов навигации (Яна, Индигирка) на сезонах, которых модель не видела.

python scripts/evaluate_navigation_forecast.py  ->  reports/navigation_forecast/

1. Расход: «исключи один год» по 1997–2025 и честный 2026 (обучение только до 2026).
   Сравнение с персистентностью (расход как сегодня) и климатом (медиана дня).
2. Глубина: проверка привязки на событиях, не использованных в калибровке.
3. Лёд: «исключи один год» на гидропостах 1980–2012 без прогноза погоды;
   независимые сезоны 2021–2026 с настоящим архивом GFS; перенос порога на пункты навигации.
"""
from pathlib import Path
import sys
import warnings

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
warnings.filterwarnings('ignore')

import numpy as np
import pandas as pd

from okno import navigation_forecast as N

OUT = ROOT/'reports/navigation_forecast'
LEADS = (1, 3, 7, 10, 14, 21)
ISSUE_WINDOW = ('08-01', '10-05')
ICE_ISSUES = ('09-10', '09-20', '09-30', '10-10')


def discharge_eval(points=('ust_kuyga', 'belaya_gora')):
    rows = []
    for point in points:
        q = N.discharge(point)
        clim_cache = {}
        for year in range(1997, 2027):
            years = N.train_years(point, f'{year}-09-01') if year == 2026 else N.train_years(point, None, exclude=year)
            clim, _ = N._fit(point, years)
            for issue in pd.date_range(f'{year}-{ISSUE_WINDOW[0]}', f'{year}-{ISSUE_WINDOW[1]}', freq='5D'):
                if issue - pd.Timedelta(days=7) < q.index.min():
                    continue
                f = N._forecast(point, issue, max(LEADS), years).set_index('lead')
                for k in LEADS:
                    t = issue + pd.Timedelta(days=k)
                    if t not in q.index:
                        continue
                    true = q[t]
                    rows.append(dict(point=point, year=year, issue=issue.date(), lead=k, true=true,
                                     q10=f.q10[k], q50=f.q50[k], q90=f.q90[k], persistence=q[issue],
                                     climate=float(np.exp(clim[t.day_of_year]))))
    d = pd.DataFrame(rows)
    for c in ('q50', 'persistence', 'climate'):
        d['err_'+c] = (d[c]/d.true - 1).abs()*100
    d['inside'] = (d.true >= d.q10) & (d.true <= d.q90)
    return d


def discharge_table(d):
    d = d.assign(sample=np.where(d.year == 2026, '2026 (обучение до 2026)', '1997–2025 (исключи год)'))
    t = d.groupby(['point', 'sample', 'lead']).agg(n=('true', 'size'), model=('err_q50', 'median'),
                                                    persistence=('err_persistence', 'median'),
                                                    climate=('err_climate', 'median'), coverage=('inside', 'mean'))
    return t.round(2).reset_index()


def rating_checks():
    r = N.ratings()['Яна']; q = N.discharge('ust_kuyga')
    checks = [('2018-08-13', 'калибровка: ограничение осадки Нижнеянск — Усть-Куйга (EastRussia, 23.08.2018)', 'опора'),
              ('2026-09-25', 'ограничения по осадке на Яне (S03); в калибровке не участвовало', 'да: 3,14 ≈ 3,1 м'),
              ('2024-08-28', '«нет достаточных глубин» на Яне (сообщение 28.08.2024)', 'нет: модель даёт 3,76 м'),
              ('2025-09-12', 'раннее обмеление Яны, посадка баржи на мель (ЯСИА, 28.10.2025; дата посадки не указана)',
               'да, если посадка в сентябре: 10–14.09 модель 2,5–2,6 м')]
    return pd.DataFrame([dict(date=day, discharge_m3s=round(float(q[day])), depth_m=round(float(r.depth(q[day])), 2),
                              event=text, agrees=agree) for day, text, agree in checks])


def ice_loyo():
    rows = []
    for river, gauge in N.ICE_GAUGE.items():
        hist = N.ice_history(gauge); T = N.temperature(f'gauge_{gauge}')
        for r in hist.itertuples():
            if N.season_start(r.year) < T.index.min() + pd.Timedelta(days=366):
                continue
            for md in ICE_ISSUES:
                issue = pd.Timestamp(f'{r.year}-{md}')
                if issue >= r.date:
                    continue
                f = N.ice_forecast(f'gauge_{gauge}', gauge, r.event, issue, use_gfs=False, exclude=r.year,
                                   analog_before=2013)
                rows.append(dict(river=river, gauge=gauge, event=r.event, year=r.year, issue=issue.date(), true=r.date.date(),
                                 **{k: f[k] for k in ('q10', 'q50', 'q90', 'climatology')}))
    return _ice_scores(pd.DataFrame(rows))


def _ice_scores(d):
    for c in ('q10', 'q50', 'q90', 'climatology', 'true'):
        d[c] = pd.to_datetime(d[c])
    d['err_model'] = (d.q50 - d.true).dt.days.abs(); d['err_climate'] = (d.climatology - d.true).dt.days.abs()
    d['inside'] = (d.true >= d.q10) & (d.true <= d.q90); d['lead'] = (d.true - pd.to_datetime(d.issue)).dt.days
    return d


def ice_independent():
    """Ледостав у Верхоянска 2021–2026 и у Индигирского 2026: после периода калибровки, с GFS."""
    ext = pd.read_csv(ROOT/'data/external/hydro_post2012_phenology.csv')
    ykt = pd.read_csv(ROOT/'data/external/ykut_reki_phenology.csv')
    events = [(3414, pd.Timestamp(x)) for x in ext[ext.point_id == 'gauge_3414'].freezeup_date.dropna()]
    events += [(int(r.gauge_code), pd.Timestamp(r.event_date)) for r in ykt[ykt.point_id.isin(['gauge_3414', 'gauge_3489'])
               & (ykt.event_type == 'freezeup')].itertuples()]
    rows = []
    for gauge, true in sorted(set(events)):
        if true.year < 2021:
            continue
        for issue in pd.date_range(f'{true.year}-09-05', true - pd.Timedelta(days=1), freq='5D'):
            for use_gfs in (False, True):
                f = N.ice_forecast(f'gauge_{gauge}', gauge, 'freezeup', issue, use_gfs=use_gfs)
                rows.append(dict(gauge=gauge, year=true.year, issue=issue.date(), true=true.date(), gfs=use_gfs,
                                 gfs_days=f['gfs_days'], **{k: f[k] for k in ('q10', 'q50', 'q90', 'climatology')}))
    return _ice_scores(pd.DataFrame(rows))


def ice_transfer():
    """Перенос порога гидропоста на пункт навигации: проверка на известных датах в пунктах."""
    cases = [('nizhneyansk', 3414, 'first_ice', '2026-10-05', 'LORP: шуга 8 баллов у Нижнеянска с 05.10.2026 (верхняя граница даты)'),
             ('chokurdakh', 3414, 'freezeup', '2022-10-13', 'ЯУГМС: ледостав у Чокурдаха 13.10.2022; порог Верхоянска'),
             ('chokurdakh', 3489, 'freezeup', '2022-10-13', 'то же, порог горного поста Индигирский (отвергнут)')]
    rows = []
    for point, gauge, event, true, text in cases:
        for issue in pd.date_range(pd.Timestamp(true) - pd.Timedelta(days=25), pd.Timestamp(true) - pd.Timedelta(days=5), freq='10D'):
            f = N.ice_forecast(point, gauge, event, issue)
            rows.append(dict(point=point, gauge=gauge, event=event, issue=issue.date(), true=true, observed_by=text,
                             **{k: f[k] for k in ('q10', 'q50', 'q90', 'climatology', 'gfs_days')}))
    return pd.DataFrame(rows)


def ice_table(d, keys):
    d = d.assign(lead_bin=pd.cut(d.lead, [0, 7, 14, 30, 200], labels=['1–7', '8–14', '15–30', '>30']))
    return d.groupby(keys + ['lead_bin'], observed=True).agg(
        n=('true', 'size'), model_mae=('err_model', 'mean'), climate_mae=('err_climate', 'mean'),
        coverage=('inside', 'mean')).round(2).reset_index()


def md(frame):
    cols = list(frame.columns)
    lines = ['| ' + ' | '.join(map(str, cols)) + ' |', '|' + '---|'*len(cols)]
    lines += ['| ' + ' | '.join(str(v) for v in row) + ' |' for row in frame.itertuples(index=False)]
    return '\n'.join(lines)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    dq = discharge_eval(); dq.to_csv(OUT/'discharge_forecasts.csv', index=False)
    tq = discharge_table(dq); tq.to_csv(OUT/'discharge_metrics.csv', index=False)
    rc = rating_checks(); rc.to_csv(OUT/'depth_checks.csv', index=False)
    li = ice_loyo(); li.to_csv(OUT/'ice_loyo.csv', index=False)
    tl = ice_table(li, ['river', 'event']); tl.to_csv(OUT/'ice_loyo_metrics.csv', index=False)
    ii = ice_independent(); ii.to_csv(OUT/'ice_2021_2026.csv', index=False)
    ti = ice_table(ii, ['gfs']); ti.to_csv(OUT/'ice_2021_2026_metrics.csv', index=False)
    tr = ice_transfer(); tr.to_csv(OUT/'ice_transfer.csv', index=False)
    text = ['# Качество прогнозов навигации (Яна, Индигирка)', '',
            'Собрано `scripts/evaluate_navigation_forecast.py`. Метод — `docs/NAVIGATION_FORECAST.md`.', '',
            '## 1. Расход GloFAS: медианная ошибка, % от факта', '',
            'model — наш прогноз (медиана), persistence — «как сегодня», climate — многолетняя медиана дня; '
            'coverage — доля фактов внутри 10–90 % (цель 0,8). Даты выпуска 01.08–05.10 каждые 5 суток.', '',
            md(tq), '',
            '## 2. Глубина из расхода (допущение): опорные события', '', md(rc), '',
            '## 3. Лёд: «исключи один год», гидропосты 1980–2012, без прогноза погоды', '',
            'MAE, сутки. lead_bin — сколько суток от выпуска до события.', '', md(tl), '',
            '## 4. Лёд: независимые сезоны 2021–2026 (ледостав), с архивом GFS и без', '', md(ti), '',
            '## 5. Перенос порога на пункты навигации', '',
            md(tr[['point', 'gauge', 'event', 'issue', 'true', 'q10', 'q50', 'q90', 'climatology', 'gfs_days', 'observed_by']]), '']
    (OUT/'metrics.md').write_text('\n'.join(text), encoding='utf-8')
    print('\n'.join(text))


if __name__ == '__main__':
    main()
