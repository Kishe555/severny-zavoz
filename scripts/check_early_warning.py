"""Заблаговременность и ложные тревоги прогноза мелководья на перекате Яны.

python scripts/check_early_warning.py  ->  reports/navigation_forecast/early_warning.md, early_warning.csv

Тревога в день выпуска t: прогноз (нижняя граница 10 % или медиана) показывает, что
глубина переката уйдёт ниже порога судна в грузу (3,10 м в шкале индекса) в ближайшие
21 сутки. Событие: глубина по фактическому расходу GloFAS (тот же пересчёт) уходит ниже
порога в эти 21 сутки. Дни, когда глубина уже ниже порога, не оцениваются: это не
предупреждение, а текущее состояние.

Сезоны 1997–2025 — «исключи один год» (обучение на остальных годах до 2026),
2026 — обучение только до 2026 г. Для 2026 г. есть и внешняя проверка: ограничение
по осадке 25.09 (S03) и бюллетени АЛБ.
"""
from datetime import date
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import numpy as np
import pandas as pd

from okno import navigation_forecast as NF

OUT = ROOT/'reports/navigation_forecast'
RIVER = 'Яна'
THRESHOLD = 3.1           # судно в грузу 2,9 м + запас 0,2 м (сценарий yana_2026.json)
HORIZON = 21
WINDOW = ('08-01', '10-05')
RESTRICTION_2026 = date(2026, 9, 25)  # S03
RULES = (('low', 'прогноз, нижняя граница 10 % (в М3)'), ('median', 'прогноз, медиана'),
         ('climate', 'без прогноза: многолетняя медиана дня'))


def actual_depth(rating, q, days):
    return pd.Series([float(rating.depth(q[d])) for d in days], index=days)


def season(year, river=RIVER):
    rating = NF.ratings()[river]
    q = NF.discharge(rating.point)
    years = NF.train_years(rating.point, f'{year}-09-01') if year == 2026 else NF.train_years(rating.point, None, exclude=year)
    first = pd.Timestamp(f'{year}-{WINDOW[0]}')
    last = pd.Timestamp(f'{year}-{WINDOW[1]}')
    depth = actual_depth(rating, q, pd.date_range(first, last + pd.Timedelta(days=HORIZON)))
    clim, _ = NF._fit(rating.point, tuple(years))  # многолетняя медиана log-расхода по дню года, только годы обучения
    rows = []
    for issue in pd.date_range(first, last):
        now = depth[issue]
        if now < THRESHOLD:
            continue
        if issue - pd.Timedelta(days=7) < q.index.min():
            continue
        # 2026: discharge_forecast проверяет, что годы обучения в прошлом; «исключи год» — как в evaluate_navigation_forecast.py
        f = NF.discharge_forecast(rating.point, issue, HORIZON, years) if year == 2026 else NF._forecast(rating.point, issue, HORIZON, years)
        fut = depth[issue + pd.Timedelta(days=1): issue + pd.Timedelta(days=HORIZON)]
        below = fut[fut < THRESHOLD]
        row = dict(year=year, issue=issue.date(), depth_now=now,
                   event=not below.empty, event_on=below.index[0].date() if len(below) else None)
        for col, name in (('q10', 'low'), ('q50', 'median')):
            d = rating.depth(f[col])
            cross = f.date[d < THRESHOLD]
            row[f'alarm_{name}'] = bool(len(cross))
            row[f'cross_{name}'] = cross.iloc[0] if len(cross) else None
        # Ориентир без прогноза: «как в среднем в этот день по многолетним данным».
        days = pd.date_range(issue + pd.Timedelta(days=1), periods=HORIZON)
        cd = pd.Series(rating.depth(np.exp(clim.reindex(days.day_of_year).to_numpy())), index=days)
        cross = cd[cd < THRESHOLD].index
        row['alarm_climate'] = bool(len(cross))
        row['cross_climate'] = cross[0].date() if len(cross) else None
        rows.append(row)
    return rows


def scores(d, name):
    a, e = d[f'alarm_{name}'], d['event']
    hit, fa, miss, cn = int((a & e).sum()), int((a & ~e).sum()), int((~a & e).sum()), int((~a & ~e).sum())
    err = (pd.to_datetime(d[f'cross_{name}']) - pd.to_datetime(d['event_on'])).dt.days[a & e]
    return dict(rule=name, issues=len(d), hits=hit, false_alarms=fa, misses=miss, quiet=cn,
                pod=hit/(hit+miss) if hit+miss else float('nan'),
                far=fa/(hit+fa) if hit+fa else float('nan'),
                timing_mae=float(err.abs().mean()) if len(err) else float('nan'),
                timing_bias=float(err.mean()) if len(err) else float('nan'))


def lead(d, name):
    """Для каждого события: за сколько суток до него тревога непрерывно горела."""
    out = []
    for year, g in d.groupby('year'):
        g = g.set_index(pd.to_datetime(g.issue))
        for when in sorted({x for x in g.event_on.dropna()}):
            run = g[(g.index < pd.Timestamp(when)) & (g.index >= pd.Timestamp(when) - pd.Timedelta(days=HORIZON))]
            days = 0
            for t in sorted(run.index, reverse=True):
                if not run.loc[t, f'alarm_{name}']:
                    break
                days = (pd.Timestamp(when) - t).days
            out.append(dict(year=year, event_on=when, lead_days=days))
    return pd.DataFrame(out).drop_duplicates(['year'])  # первое событие сезона


def fmt(x, d=0):
    return '—' if pd.isna(x) else f'{x:.{d}f}'.replace('.', ',')


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    rows = []
    for year in range(1997, 2027):
        try:
            rows += season(year)
        except ValueError as exc:
            print(year, exc)
    d = pd.DataFrame(rows)
    d.to_csv(OUT/'early_warning.csv', index=False)
    past, now = d[d.year <= 2025], d[d.year == 2026]
    lines = ['# Заблаговременность и ложные тревоги: мелководье на Яне (Усть-Куйга)', '',
             'Собрано `scripts/check_early_warning.py`. Тревога — прогноз в день выпуска показывает уход глубины ниже '
             f'{fmt(THRESHOLD, 2)} м (судно в грузу) в ближайшие {HORIZON} сутки. Событие — глубина по фактическому '
             'расходу GloFAS действительно уходит ниже порога в эти сутки. Глубина — индекс «расход → глубина» '
             '(см. сверку с бюллетенями АЛБ в docs/NAVIGATION_FORECAST.md). Выпуски ежедневно 01.08–05.10; дни, когда '
             'глубина уже ниже порога, не оцениваются.', '',
             '## 1. Все выпуски', '',
             '| выборка | правило | выпусков | подтвердились | ложные | пропуски | доля пойманных событий | доля ложных тревог | ошибка даты, сут | смещение даты, сут |',
             '|---|---|---:|---:|---:|---:|---:|---:|---:|---:|']
    for label, part in ((f'1997–2025, «исключи год»', past), ('2026, обучение до 2026', now)):
        for name, title in RULES:
            s = scores(part, name)
            lines.append(f"| {label} | {title} | {s['issues']} | {s['hits']} | {s['false_alarms']} | {s['misses']} | "
                         f"{fmt(100*s['pod'])} % | {fmt(100*s['far'])} % | {fmt(s['timing_mae'], 1)} | {fmt(s['timing_bias'], 1)} |")
    lines += ['', 'Смещение < 0 — прогноз называет дату раньше факта (осторожность нижней границы).', '']
    lines += ['## 2. За сколько суток до первого мелководья сезона тревога горела непрерывно', '',
              '| выборка | правило | событий | медиана, сут (21 = весь горизонт) | 25 % сезонов — не меньше, сут | ни одного дня |', '|---|---|---:|---:|---:|---:|']
    for label, part in (('1997–2025', past), ('2026', now)):
        for name, title in RULES:
            L = lead(part, name)
            if L.empty:
                continue
            lines.append(f"| {label} | {title} | {len(L)} | {fmt(L.lead_days.median())} | {fmt(L.lead_days.quantile(.25))} | {int((L.lead_days == 0).sum())} |")
    # 2026: внешняя проверка по ограничению S03
    n = now.set_index(pd.to_datetime(now.issue))
    false = n[n.alarm_low & ~n.event]
    good = n[(n.index >= '2026-09-10') & (n.index < pd.Timestamp(RESTRICTION_2026))]
    gap = (pd.to_datetime(good.cross_low) - pd.Timestamp(RESTRICTION_2026)).dt.days.abs().max()
    at = lambda day, col: pd.Timestamp(n.loc[pd.Timestamp(day), col]).strftime('%d.%m')
    sp, sm, sc = (scores(past, k) for k in ('low', 'median', 'climate'))
    lp, lm, lc = (lead(past, k) for k in ('low', 'median', 'climate'))
    lines += ['', '## 3. Навигация 2026: внешняя проверка по ограничению осадки 25.09 (S03) и бюллетеням АЛБ', '',
              f"- Многолетняя норма на 20.09 обещала мелководье с {at('2026-09-20', 'cross_climate')} — уже после закрытия бара "
              f"30.09, то есть «время есть». Медиана прогноза — с {at('2026-09-20', 'cross_median')}. "
              f"Нижняя граница — с {at('2026-09-20', 'cross_low')}.",
              f"- С 10.09 каждый ежедневный выпуск нижней границы называл {good.cross_low.min():%d.%m}–{good.cross_low.max():%d.%m}; "
              f"ограничение введено 25.09, резкое падение по бюллетеню АЛБ — 25.09 (1,35 → 1,05 м). "
              f"Предупреждение за 15 суток, ошибка даты не больше {gap} сут.",
              f"- Ложные тревоги: {len(false)} выпусков {false.index.min():%d.%m}–{false.index.max():%d.%m} называли "
              f"{false.cross_low.min():%d.%m}–{false.cross_low.max():%d.%m}, а ниже порога глубина ушла только 26.09. "
              'По бюллетеню в эти дни глубина действительно падала (1,70 м на 06.09), затем поднялась до 2,60 м (11.09); '
              'ограничений тогда не вводили.', '',
              '## Вывод', '',
              f"- Сам факт «к концу сентября станет мелко» почти сезонный: многолетняя норма ловит {sc['pod']*100:.0f} % событий "
              f"при {sc['far']*100:.0f} % ложных, медиана прогноза — {sm['pod']*100:.0f} % при {sm['far']*100:.0f} %. "
              'Здесь прогноз не лучше нормы.',
              f"- Прогноз выигрывает в дате: ошибка {fmt(sm['timing_mae'], 1)} сут против {fmt(sc['timing_mae'], 1)} у нормы; "
              f"сезонов без единого дня предупреждения — {int((lm.lead_days == 0).sum())} против {int((lc.lead_days == 0).sum())} из {len(lc)}. "
              f"В 2026 г. это решало: норма и медиана прогноза на 20.09 называли даты после закрытия бара 30.09 "
              f"({at('2026-09-20', 'cross_climate')} и {at('2026-09-20', 'cross_median')}), нижняя граница — {at('2026-09-20', 'cross_low')}, за 5 суток до него.",
              f"- В М3 идёт нижняя граница: ловит {sp['pod']*100:.0f} % событий, но {sp['far']*100:.0f} % её тревог ложные, "
              f"а дату она называет в среднем на {fmt(-sp['timing_bias'], 1)} сут раньше. Это намеренная осторожность: посадка на мель "
              'дороже раннего выхода. Цена ложных тревог уже учтена в ретро-проверке (docs/RETRO_2026.md): решения исполнялись против '
              'факта, и корректировка с прогнозом лучше корректировки без прогноза в 16 сезонах из 21.',
              '- Ограничение: событие здесь — уход индекса по фактическому расходу GloFAS ниже порога, а не официальное ограничение. '
              'Внешняя проверка по ограничениям и бюллетеням есть только для 2026 г.']
    (OUT/'early_warning.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    print('\n'.join(lines))


if __name__ == '__main__':
    main()
