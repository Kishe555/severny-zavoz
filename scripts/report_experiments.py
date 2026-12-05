"""Результаты трёх сценариев планировщика -> reports/planner/experiments.md (+ недельные CSV).

python scripts/build_experiments.py && python scripts/report_experiments.py
"""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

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
    for key, title in CASES.items():
        s = load_scenario(ROOT / f'data/northern_supply/experiments/{key}.json')
        c = compare(s)
        p = c['proposal']
        L += [f'## {title}', '', f"Изменившиеся условия: {s['conditions_changed']}", '',
              f"Статус корректировки: **{'полный план' if p['status'] == 'optimal' else 'НЕПОЛНЫЙ ПЛАН'}**; "
              f"постановка: {p['formulation']}.", '', md(W.compare_table(c)), '']
        if not c['savings_eligible']:
            L += ['Выполнение различается — разница расходов не называется экономией.', '']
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
    (OUT / 'experiments.md').write_text('\n'.join(L) + '\n', encoding='utf-8')
    print('ok', OUT / 'experiments.md')


if __name__ == '__main__':
    main()
