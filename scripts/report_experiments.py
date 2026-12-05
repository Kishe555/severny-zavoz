"""Результаты трёх сценариев планировщика -> reports/planner/experiments.md (+ недельные CSV).

python scripts/build_experiments.py && python scripts/report_experiments.py
"""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from okno import plan_digest as D  # noqa: E402
from okno import planner_weekly as W  # noqa: E402
from okno.northern_supply import compare, load_scenario  # noqa: E402

OUT = ROOT / 'reports/planner'
CASES = {'good': 'Всё хорошо', 'restricted': 'Возникли ограничения', 'critical': 'Критическая ситуация'}


def md(df):
    cols = list(df.columns)
    lines = ['| ' + ' | '.join(cols) + ' |', '|' + '---|' * len(cols)]
    for r in df.itertuples(index=False):
        lines.append('| ' + ' | '.join('' if v is None else (f'{v:,.0f}'.replace(',', ' ') if isinstance(v, (int, float)) and abs(v) >= 1000
                                                               else str(v)) for v in r) + ' |')
    return '\n'.join(lines)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    L = ['# Три сценария планировщика: результаты', '',
         'Собрано `scripts/report_experiments.py` из `data/northern_supply/experiments/*.json` '
         '(`scripts/build_experiments.py`). Одинаковые заказы, тарифы, запасы и сеть; меняются условия. '
         'Все объёмы, запасы, мощности и тарифы, кроме авиатарифа, — СИНТЕТИЧЕСКИЕ. '
         'Исходный план — по сведениям на 27.08.2026, решение — 31.08.2026, горизонт 42 сут.', '']
    totals = []
    for key, title in CASES.items():
        s = load_scenario(ROOT / f'data/northern_supply/experiments/{key}.json')
        c = compare(s)
        p = c['proposal']
        L += [f'## {title}', '', f"Изменившиеся условия: {s['conditions_changed']}", '',
              f"Статус корректировки: **{'полный план' if p['status'] == 'optimal' else 'НЕПОЛНЫЙ ПЛАН'}**; "
              f"постановка: {p['formulation']}.", '', md(W.compare_table(c, s)), '',
              f"**Итог: {W.verdict(s, c)}**", '']
        e = W.economics(s, c)
        totals.append((title, e))
        L += ['| Заказ | План с довозом, ₽ | Корректировка с довозом, ₽ | Экономия, ₽ | Не довезено: план → корр., т |',
              '|---|---|---|---|---|']
        for oid, v in e['by_order'].items():
            L.append(f"| {oid} | {W.rub(v['plan_rub'])} | {W.rub(v['proposal_rub'])} | {W.rub(v['plan_rub'] - v['proposal_rub'])} | "
                     f"{W.t(v['plan_left_t'])} → {W.t(v['proposal_left_t'])} |")
        L += ['']
        (OUT / 'examples').mkdir(exist_ok=True)
        (OUT / 'examples' / f'{key}.md').write_text(D.report_md(s, c, title), encoding='utf-8')
        L += [f'Полный разбор примера: `reports/planner/examples/{key}.md`.', '']
        weekly = W.weekly(s, p)
        weekly.to_csv(OUT / f'{key}_weekly.csv', index=False, sep=';', encoding='utf-8-sig')
        L += [f'Недельный план: `reports/planner/{key}_weekly.csv` ({len(weekly)} строк).', '']
        cards = W.explain(s, c)
        if not cards:
            L += ['Изменений нет: исходный план выполним, экстренная авиация не нужна.', '']
        for card in cards:
            L += [f"### {card['title']}", '']
            for k, v in card['lines'].items():
                L += [f'*{k}*', ''] + [f'- {x}' for x in v] + ['']
        sf = W.shortfall(s, c)
        if sf:
            L += ['### Чего выполнить нельзя', '', sf['delivered'], '']
            for t, k in (('Дефицит', 'deficit'), ('Запасы', 'depletion'), ('Что мешает', 'blockers'), ('Что помогло бы', 'resources')):
                L += [f'*{t}*', ''] + [f'- {x}' for x in sf[k]] + ['']
    head = ['## Итог: сколько сэкономлено', '',
            'Корректировка сначала соблюдает сроки и запасы (1-я категория, затем 2-я), затем минимизирует полную стоимость. '
            'К плану, который не довозит груз, добавлена стоимость довоза: топливо и уголь — зимником '
            f'({W.WINTER_BASIS}), продовольствие и контейнеры — авиацией.', '',
            '| Сценарий | План с довозом, ₽ | Корректировка с довозом, ₽ | Сэкономлено, ₽ | % | Недовоз к сроку, т |',
            '|---|---|---|---|---|---|']
    for title, e in totals:
        head.append(f"| {title} | {W.rub(e['plan_full_rub'])} | {W.rub(e['proposal_full_rub'])} | **{W.rub(e['saved_rub'])}** | "
                    f"{e['saved_pct']:.1f} | {W.t(e['due_gap_plan_t'])} → {W.t(e['due_gap_proposal_t'])} |")
    head += [f"| **Всего** | | | **{W.rub(sum(e['saved_rub'] for _, e in totals))}** | | |", '']
    L[4:4] = head
    (OUT / 'experiments.md').write_text('\n'.join(L) + '\n', encoding='utf-8')
    print('ok', OUT / 'experiments.md')


if __name__ == '__main__':
    main()
