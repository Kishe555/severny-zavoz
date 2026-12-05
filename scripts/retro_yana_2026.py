"""Ретро-проверка «как было / как было бы» на Яне и Индигирке.

python scripts/retro_yana_2026.py  ->  reports/retro_2026/   (~2 мин, 6 процессов)

1. Выбор правила использования прогноза на сезонах 2005–2025 (синтетические заявки
   сценария 2026, фактические условия — реконструкция по GloFAS и ERA5).
2. Проверка выбранного правила на навигации 2026 (шуга 05.10 — LORP, бар — S09).
Метод — okno/northern_retro.py и docs/RETRO_2026.md.
"""
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from datetime import datetime, timezone
import hashlib
import json
import sys
import warnings

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
warnings.filterwarnings('ignore')

import pandas as pd

from okno import northern_retro as R
from okno.northern_supply import load_scenario, engine_fingerprint

OUT = ROOT/'reports/retro_2026'
SCENARIO = ROOT/'data/northern_supply/yana_2026.json'
YEARS = range(2005, 2027)
# Кандидаты: квантиль глубины × дата закрытия по льду (None — только по факту).
RULES = {'plan': ('plan', None), 'no_forecast': ('no_forecast', None),
         'forecast: глубина 10 %, лёд 50 %': ('forecast', dict(depth_q='depth_low', ice_q='q50')),
         'forecast: глубина 10 %, лёд 90 %': ('forecast', dict(depth_q='depth_low', ice_q='q90')),
         'forecast: глубина 50 %, лёд 50 %': ('forecast', dict(depth_q='depth_50', ice_q='q50')),
         'forecast: глубина 50 %, лёд 90 %': ('forecast', dict(depth_q='depth_50', ice_q='q90')),
         'forecast: глубина 50 %, лёд по факту': ('forecast', dict(depth_q='depth_50', ice_q=None))}
CHOSEN = 'forecast: глубина 10 %, лёд 90 %'
NAMES = {'plan': 'Исходный план + реактивная авиация', 'no_forecast': 'Корректировка без прогноза', CHOSEN: 'Корректировка с прогнозом'}


def run(job):
    name, year = job
    policy, rule = RULES[name]
    out, log = R.simulate(load_scenario(SCENARIO), policy, year=year, rule=rule)
    close = R.closures(year)
    summary = dict(rule=name, year=year, critical_gap_t=out['critical_gap_t'], other_gap_t=out['other_gap_t'],
                   delivered_t=out['delivered_t'], stuck_midway_t=out['stuck_midway_t'], air_t=out['air_t'],
                   cost_mln_rub=out['cost_rub']/1e6, cut_by_actual_t=float((log.planned_t-log.executed_t).sum()) if len(log) else 0.,
                   yana_closed=close['Яна'][0], indigirka_closed=close['Индигирка'][0])
    return summary, out['orders'].assign(rule=name), log.assign(rule=name)


def md(frame):
    lines = ['| ' + ' | '.join(map(str, frame.columns)) + ' |', '|' + '---|'*len(frame.columns)]
    return '\n'.join(lines + ['| ' + ' | '.join(str(v) for v in row) + ' |' for row in frame.itertuples(index=False)])


def fmt(x):
    return f'{x:,.0f}'.replace(',', ' ')


def main():
    model_hash = engine_fingerprint()
    scenario_hash = hashlib.sha256(SCENARIO.read_bytes()).hexdigest()
    OUT.mkdir(parents=True, exist_ok=True)
    jobs = [(name, year) for year in YEARS for name in RULES]
    with ProcessPoolExecutor(6) as pool:
        results = list(pool.map(run, jobs))
    if engine_fingerprint() != model_hash or hashlib.sha256(SCENARIO.read_bytes()).hexdigest() != scenario_hash:
        raise RuntimeError('Модель или сценарий изменились во время ретро-расчёта; результаты не сохранены. Повторите запуск.')
    seasons = pd.DataFrame([r[0] for r in results])
    orders = pd.concat([r[1] for r in results]); logs = pd.concat([r[2] for r in results])
    seasons.to_csv(OUT/'seasons.csv', index=False)
    orders[orders.year == 2026].to_csv(OUT/'orders_2026.csv', index=False)
    logs[logs.year == 2026].to_csv(OUT/'dispatch_2026.csv', index=False)

    gap = seasons.pivot(index='year', columns='rule', values='critical_gap_t')
    past = gap.loc[:2025]
    selection = pd.DataFrame({'правило': list(RULES),
                              'недовоз 1-й кат. в среднем 2005–2025, т': [fmt(past[r].mean()) for r in RULES],
                              'сезонов лучше корректировки без прогноза': [int((past[r] < past['no_forecast'] - 1).sum()) for r in RULES],
                              'сезонов хуже': [int((past[r] > past['no_forecast'] + 1).sum()) for r in RULES]})
    s26 = seasons[(seasons.year == 2026) & seasons.rule.isin(NAMES)].set_index('rule').loc[list(NAMES)]
    base = s26.loc['plan', 'critical_gap_t']
    result26 = pd.DataFrame({'стратегия': [NAMES[r] for r in s26.index],
                             'недовоз 1-й кат. к сроку, т': [fmt(v) for v in s26.critical_gap_t],
                             'к исходному плану': ['—'] + [f'{100*(v/base-1):+.0f} %' for v in s26.critical_gap_t[1:]],
                             'доставлено к 15.10, т': [fmt(v) for v in s26.delivered_t],
                             'застряло в пути, т': [fmt(v) for v in s26.stuck_midway_t],
                             'авиация, т': [fmt(v) for v in s26.air_t],
                             'расходы, млн руб.': [f'{v:.1f}' for v in s26.cost_mln_rub],
                             'не ушло из-за факта, т': [fmt(v) for v in s26.cut_by_actual_t]})
    p = past[list(NAMES)]
    avg = pd.DataFrame({'стратегия': [NAMES[r] for r in NAMES],
                        'в среднем, т': [fmt(p[r].mean()) for r in NAMES],
                        'к исходному плану': ['—'] + [f'{100*(p[r].mean()/p["plan"].mean()-1):+.0f} %' for r in list(NAMES)[1:]],
                        'худший сезон, т': [fmt(p[r].max()) for r in NAMES]})
    by_year = gap[list(NAMES)].round(0).astype(int).reset_index()
    by_year.columns = ['год'] + [NAMES[r] for r in NAMES]
    closes = seasons[seasons.rule == 'plan'][['year', 'yana_closed', 'indigirka_closed']]
    by_year = by_year.merge(closes.rename(columns={'year': 'год', 'yana_closed': 'закрытие Яны', 'indigirka_closed': 'закрытие Индигирки'}))
    text = ['# Ретро-проверка «как было / как было бы»: Яна и Индигирка', '',
            'Собрано `scripts/retro_yana_2026.py`. Метод и ограничения — `docs/RETRO_2026.md`.',
            'Заявки синтетические (сценарий `yana_2026.json`), условия — реконструкция по GloFAS и ERA5, '
            'в 2026 г. закрытие Яны — факт LORP (05.10).', '',
            '## 1. Навигация 2026 (решения каждый день с 20.09 по 12.10)', '', md(result26), '',
            f'## 2. Сезоны 2005–2025: тот же набор заявок', '', md(avg), '',
            '## 3. Выбор правила использования прогноза (только 2005–2025)', '', md(selection), '',
            f'Выбрано: «{CHOSEN}» — больше всего сезонов с выигрышем при близком к лучшему среднем.', '',
            '## 4. По сезонам: недовоз грузов 1-й категории к сроку, т', '', md(by_year), '']
    (OUT/'summary.md').write_text('\n'.join(text), encoding='utf-8')
    (OUT/'provenance.json').write_text(json.dumps(dict(
        generated_at=datetime.now(timezone.utc).isoformat(), engine_sha256=model_hash,
        scenario_sha256=scenario_hash,
        synthetic=True, scope='2005–2026; синтетические заявки, реконструированные условия'),
        ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    print('\n'.join(text))


if __name__ == '__main__':
    main()
