"""Оценка эффекта в двух сценариях: базовом и осторожном.

python scripts/effect_estimate.py  ->  reports/effect/effect.md, effect.csv

Относительный эффект берётся из ретро-проверки (reports/retro_2026/seasons.csv,
синтетические заявки, 21 сезон 2005–2025). Абсолютные тонны и рубли — перенос этого
эффекта на опубликованные итоги навигации 2026. Все допущения — в ASSUMPTIONS ниже
и в docs/PILOT_AND_EFFECT.md.
"""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import pandas as pd

OUT = ROOT/'reports/effect'
SEASONS = ROOT/'reports/retro_2026/seasons.csv'
CHOSEN = 'forecast: глубина 10 %, лёд 90 %'

# Опубликованные факты (data/external/incidents.csv, northern_supply_volumes.csv).
FACTS = dict(
    yana_indigirka_undelivered_t=41_500,   # баровые участки Яны и Индигирки → зимник, yk24.ru 11.2026
    yakutia_undelivered_t=65_700,          # навигация Якутии 2026, paluba.media 20.10.2026
    winter_delivery_rub=1_400_000_000,     # довоз недовоза по зимникам, «более 1,4 млрд руб.», там же
    air_2026_t=46,                         # 35 т «зелёными рейсами» ПАЛ (ЯСИА) + 11 т в Усть-Куйгу (S04)
    air_rub_t=280_000,                     # «Полярные авиалинии», Якутск — Усть-Куйга, с 24.09.2026 (S11)
)
# Допущения прототипа (не факты).
ASSUMPTIONS = dict(
    river_last_mile_rub_t=dict(base=8_000, cautious=11_000),  # речное плечо + перевалка, синтетические тарифы сценария
    adoption=dict(base=1.0, cautious=0.5),                     # доля рекомендаций, которые логист принял и смог исполнить
    pilot_budget_rub=10_000_000,                               # см. docs/PILOT_AND_EFFECT.md, раздел «Бюджет»
)


def retro():
    s = pd.read_csv(SEASONS)
    s = s[s.year <= 2025]
    g = s.pivot(index='year', columns='rule', values='critical_gap_t')
    air = s.pivot(index='year', columns='rule', values='air_t')
    rel = 1 - g[CHOSEN]/g['plan']
    return dict(gap_cut_mean=1 - g[CHOSEN].mean()/g['plan'].mean(),
                gap_cut_q25=float(rel.quantile(.25)),
                air_cut_mean=1 - air[CHOSEN].mean()/air['plan'].mean(),
                seasons_better=int((g[CHOSEN] < g['plan']).sum()), seasons=len(g))


def scenarios(r):
    winter_rub_t = FACTS['winter_delivery_rub']/FACTS['yakutia_undelivered_t']
    rows = []
    for name, cut, air_cut in (('базовый', r['gap_cut_mean'], r['air_cut_mean']),
                               ('осторожный', r['gap_cut_q25'], r['air_cut_mean']/2)):
        key = 'base' if name == 'базовый' else 'cautious'
        share = cut*ASSUMPTIONS['adoption'][key]
        net_rub_t = winter_rub_t - ASSUMPTIONS['river_last_mile_rub_t'][key]
        for scope, base_t in (('Яна и Индигирка (пилот)', FACTS['yana_indigirka_undelivered_t']),
                              ('Якутия, вся речная навигация (масштабирование)', FACTS['yakutia_undelivered_t'])):
            t = base_t*share
            air_t = FACTS['air_2026_t']*air_cut*ASSUMPTIONS['adoption'][key] if scope.startswith('Яна') else None
            rub = t*net_rub_t + (air_t or 0)*(FACTS['air_rub_t'] - winter_rub_t)
            rows.append(dict(сценарий=name, охват=scope, недовоз_до_т=base_t, снижение_недовоза=share,
                             довезено_рекой_т=t, недовоз_после_т=base_t - t, авиация_меньше_т=air_t,
                             экономия_млн_руб=rub/1e6,
                             окупаемость_пилота=rub/ASSUMPTIONS['pilot_budget_rub']))
    return pd.DataFrame(rows), winter_rub_t


def fmt(x, d=0):
    return '—' if x is None or pd.isna(x) else f'{x:,.{d}f}'.replace(',', ' ').replace('.', ',')


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    r = retro(); table, winter_rub_t = scenarios(r)
    table.to_csv(OUT/'effect.csv', index=False)
    lines = ['# Эффект в двух сценариях', '', 'Собрано `scripts/effect_estimate.py`. Метод и допущения — `docs/PILOT_AND_EFFECT.md`.', '',
             f"Ретро-проверка на сезонах 2005–2025 (n = {r['seasons']}): недовоз грузов 1-й категории к сроку ниже на "
             f"{100*r['gap_cut_mean']:.0f} % в среднем, в четверти худших сезонов — не больше чем на {100*r['gap_cut_q25']:.0f} %; "
             f"лучше исходного плана в каждом сезоне ({r['seasons_better']} из {r['seasons']}). Авиация ниже на {100*r['air_cut_mean']:.0f} %.", '',
             f"Довоз по зимникам 2026: {fmt(FACTS['winter_delivery_rub']/1e9, 1)} млрд руб. / {fmt(FACTS['yakutia_undelivered_t'])} т = "
             f"{fmt(winter_rub_t)} руб./т (наш расчёт).", '',
             '| Сценарий | Охват | Недовоз 2026, т | Снижение | Довезено рекой, т | Авиации меньше, т | Экономия, млн руб. | Экономия / бюджет пилота |',
             '|---|---|---:|---:|---:|---:|---:|---:|']
    for x in table.itertuples(index=False):
        lines.append(f'| {x[0]} | {x[1]} | {fmt(x[2])} | {100*x[3]:.0f} % | {fmt(x[4])} | {fmt(x[6], 0)} | {fmt(x[7], 0)} | ×{fmt(x[8], 0)} |')
    (OUT/'effect.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    print('\n'.join(lines))


if __name__ == '__main__':
    main()
