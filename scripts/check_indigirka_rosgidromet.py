"""Индигирка, навигация 2026: наш сигнал мелководья против официального прогноза Росгидромета.

python scripts/check_indigirka_rosgidromet.py  ->  reports/navigation_forecast/indigirka_rosgidromet.md (+ csv)

Официальный прогноз: PortNews 20.09.2026 (S08, https://portnews.ru/news/397223/) — «согласно прогнозу
Росгидромета, в ближайшую неделю ожидается нагонный ветер и шторм, а также продолжится снижение уровня воды».
Сообщение про Индигирку. Факт: ограничение по осадке на участке Белая Гора — Чокурдах с 25.09.2026,
обстановка на баре снята 30.09.2026 (АЛБ, 19.10.2026, S03).

Наш сигнал — тот же, что в check_early_warning.py: прогноз в день выпуска показывает уход глубины-индекса
ниже 3,10 м в ближайшие 21 сутки. Для Индигирки шкала глубины перенесена с Яны по допущению
(та же доля расходов августа–сентября), замеров глубины по Индигирке у нас нет.
"""
from datetime import date
from pathlib import Path
import importlib.util
import sys

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('ew', ROOT / 'scripts/check_early_warning.py')
ew = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ew)

RIVER = 'Индигирка'
OFFICIAL = date(2026, 9, 20)
RESTRICTION = date(2026, 9, 25)
OUT = ROOT / 'reports/navigation_forecast'


def streak_start(d, col, until):
    """С какого выпуска сигнал горел без перерыва до даты until."""
    g = d[d.issue < until].sort_values('issue')
    start = None
    for r in g.itertuples():
        start = (r.issue if start is None else start) if getattr(r, col) else None
    return start


def main():
    rows = []
    for year in range(1997, 2027):
        try:
            rows += ew.season(year, RIVER)
        except ValueError as exc:
            print(year, exc)
    d = pd.DataFrame(rows)
    d.to_csv(OUT / 'indigirka_early_warning.csv', index=False)
    past, now = d[d.year <= 2025], d[d.year == 2026]
    s = {k: ew.scores(past, k) for k in ('low', 'median', 'climate')}
    n = now.set_index('issue')
    L = ['# Индигирка 2026: наш сигнал мелководья и прогноз Росгидромета', '',
         'Собрано `scripts/check_indigirka_rosgidromet.py`. Официальный прогноз — PortNews 20.09.2026 (S08): '
         '«согласно прогнозу Росгидромета… продолжится снижение уровня воды» на ближайшую неделю. '
         'Факт — ограничение по осадке Белая Гора — Чокурдах с 25.09.2026 (S03).', '',
         '**Оговорка.** Глубина Индигирки — индекс: шкала перенесена с Яны по допущению, замеров глубины '
         'на Индигирке у нас нет. Сравниваем даты сигнала, а не метры.', '',
         '## 2026 г.', '', '| правило | сигнал непрерывно с | за сколько суток до 20.09 | до 25.09 | что называл 20.09 |',
         '|---|---|---:|---:|---|']
    for col, title in ew.RULES:
        start = streak_start(now, f'alarm_{col}', RESTRICTION)
        named = n.loc[OFFICIAL, f'cross_{col}'] if OFFICIAL in n.index else None
        named = pd.Timestamp(named).strftime('%d.%m') if named is not None and not pd.isna(named) else 'не ниже порога за 21 сут'
        L.append(f"| {title} | {start:%d.%m} | {(OFFICIAL - start).days} | {(RESTRICTION - start).days} | {named} |"
                 if start else f'| {title} | сигнала нет | — | — | {named} |')
    first = now[now.alarm_low].issue.min()
    fa = now[now.alarm_low & ~now.event]
    below = now[now.event].event_on.dropna()
    L += ['', f"- Первый выпуск с сигналом (нижняя граница): {first:%d.%m}. "
          f"Ложных тревог в 2026 г.: {len(fa)}"
          + (f" ({fa.issue.min():%d.%m}–{fa.issue.max():%d.%m})." if len(fa) else '.'),
          f"- Индекс по фактическому расходу ушёл ниже порога: {min(below):%d.%m}." if len(below) else
          '- Индекс по фактическому расходу ниже порога в окне не уходил.',
          '', '## 1997–2025, «исключи год»', '',
          '| правило | ловит событий | ложных тревог | ошибка даты, сут |', '|---|---:|---:|---:|']
    for col, title in ew.RULES:
        r = s[col]
        L.append(f"| {title} | {ew.fmt(100*r['pod'])} % | {ew.fmt(100*r['far'])} % | {ew.fmt(r['timing_mae'], 1)} |")
    (OUT / 'indigirka_rosgidromet.md').write_text('\n'.join(L) + '\n', encoding='utf-8')
    print('\n'.join(L))


if __name__ == '__main__':
    main()
