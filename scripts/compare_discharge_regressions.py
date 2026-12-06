"""Chronological comparison of discharge predictors and a separate depth calibration check."""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import numpy as np
import pandas as pd
from catboost import CatBoostRegressor
from scipy.stats import spearmanr
from sklearn.isotonic import IsotonicRegression
from sklearn.linear_model import LinearRegression, Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import PolynomialFeatures, StandardScaler

from okno import navigation_forecast as NF
from scripts.feature_engineering_discharge import BASE, RIVERS, basin_weather, in_window


LEADS = (1, 3, 7, 14, 21)
TEST_YEARS = range(2019, 2027)
EVAL = ('08-01', '10-05')
WEATHER_LAG = 5
WITH_LAG = [*BASE, 'd1']
WITH_WEATHER = [*WITH_LAG, 'p3', 'p7', 't7']
REPORT = ROOT / 'reports/navigation_forecast/regression_comparison.md'


def catboost():
    return CatBoostRegressor(iterations=300, depth=4, learning_rate=0.05, l2_leaf_reg=5,
                             random_seed=42, thread_count=1, verbose=False, allow_writing_files=False)


def candidates():
    yield 'МНК, 4 признака (рабочая)', LinearRegression(), BASE
    yield 'Ridge, 4 признака', make_pipeline(StandardScaler(), Ridge(alpha=1)), BASE
    yield 'Полиномиальная 2-й степени + Ridge', make_pipeline(
        PolynomialFeatures(degree=2, include_bias=False), StandardScaler(), Ridge(alpha=10),
    ), BASE
    yield 'CatBoost, 4 признака', catboost(), BASE
    yield 'Ridge, + суточный тренд', make_pipeline(StandardScaler(), Ridge(alpha=1)), WITH_LAG
    yield 'Ridge, + тренд и погода', make_pipeline(StandardScaler(), Ridge(alpha=1)), WITH_WEATHER
    yield 'CatBoost, + тренд и погода', catboost(), WITH_WEATHER


def forecast_experiment():
    results = []
    for river, config in RIVERS.items():
        point = config['point']
        logq = NF._daily_log(point)
        index = logq.index
        issue_year = index.year
        weather = basin_weather(config).reindex(index)
        extra = pd.DataFrame({
            'd1': logq.diff(),
            'p3': weather.precipitation_sum.rolling(3).sum().shift(WEATHER_LAG),
            'p7': weather.precipitation_sum.rolling(7).sum().shift(WEATHER_LAG),
            't7': weather.temperature_2m_mean.rolling(7).mean().shift(WEATHER_LAG),
        }, index=index)
        for year in TEST_YEARS:
            years = NF.train_years(point, f'{year}-08-01')
            climate = NF._climatology(logq.dropna(), years)
            for lead in LEADS:
                target_date = index + pd.Timedelta(days=lead)
                target = logq.shift(-lead)
                design = NF._design(logq, climate, lead)[BASE].join(extra)
                usable = design.notna().all(axis=1) & target.notna()
                train = usable & issue_year.isin(years) & in_window(index, NF.TRAIN_WINDOW)
                train &= target_date < pd.Timestamp(f'{year}-01-01')
                test = usable & (issue_year == year) & in_window(index, EVAL)
                x_train, x_test = design.loc[train], design.loc[test]
                y_train = (target - logq).loc[train]
                initial = logq.loc[test].to_numpy()
                valid = target_date[test]
                forecasts = {
                    'Как сегодня': initial,
                    'Сезонная медиана': climate.reindex(valid.day_of_year).to_numpy(),
                }
                change = np.exp(target.loc[train]) - np.exp(logq.loc[train])
                additive = LinearRegression().fit(x_train[BASE], change)
                forecasts['МНК, прирост Q без логарифма'] = np.log(
                    np.maximum(1, np.exp(initial) + additive.predict(x_test[BASE])),
                )
                for name, model, columns in candidates():
                    model.fit(x_train[columns], y_train)
                    forecasts[name] = initial + model.predict(x_test[columns])
                actual = np.exp(target.loc[test].to_numpy())
                for name, prediction in forecasts.items():
                    results.append(pd.DataFrame({
                        'river': river, 'year': year, 'lead': lead, 'model': name,
                        'issue': x_test.index, 'target': valid, 'actual': actual,
                        'today': np.exp(initial), 'predicted': np.exp(prediction),
                    }))
    frame = pd.concat(results, ignore_index=True)
    frame['ape'] = 100 * (frame.predicted / frame.actual - 1).abs()
    return frame


def depth_experiment():
    """Train local Q→depth curves before 21 Aug and test on later measured values only."""
    data = pd.read_csv(NF.DATA / 'navigation/yana_bulletins_2026.csv', parse_dates=['date']).set_index('date')
    rating = NF.ratings()['Яна']
    discharge = NF.discharge(rating.point)
    for column, reach in (
        ('kuyga_severny', 'Усть-Куйга — Северный'),
        ('severny_nizhneyansk', 'Северный — Нижнеянск'),
    ):
        measured = data.loc[data[f'{column}_kind'].eq('measured'), f'{column}_cm'].to_frame('depth')
        measured['q'] = discharge.reindex(measured.index)
        measured = measured.dropna()
        train = measured.loc[measured.index < '2026-08-21']
        test = measured.loc[measured.index >= '2026-08-21']
        future = test.q.to_numpy().reshape(-1, 1)
        known = train.q.to_numpy().reshape(-1, 1)
        additive = LinearRegression(positive=True).fit(known, train.depth)
        power = LinearRegression(positive=True).fit(np.log(known), np.log(train.depth))
        monotone = IsotonicRegression(out_of_bounds='clip').fit(train.q, train.depth)
        variants = {
            'Рабочий степенной индекс (без подгонки)': 100 * rating.depth(test.q),
            'Медиана ранних замеров': np.full(len(test), train.depth.median()),
            'Линейная a + bQ, b ≥ 0': additive.predict(future),
            'Степенная aQᵇ, b ≥ 0': np.exp(power.predict(np.log(future))),
            'Изотоническая (монотонная)': monotone.predict(test.q),
        }
        yield reach, train, test, variants, additive.coef_[0], power.coef_[0]


def table(frame, keys):
    rows = frame.groupby(keys + ['model', 'lead'], sort=False).ape.agg(['median', 'size']).reset_index()
    for context, part in rows.groupby(keys, sort=False):
        labels = context if isinstance(context, tuple) else (context,)
        yield f'### {", ".join(labels)}'
        yield ''
        yield '| Модель | 1 сутки | 3 суток | 7 суток | 14 суток | 21 сутки |'
        yield '| --- | ---: | ---: | ---: | ---: | ---: |'
        for name, model in part.groupby('model', sort=False):
            scores = model.set_index('lead')['median']
            yield '| ' + name + ' | ' + ' | '.join(f'{scores[lead]:.2f}' for lead in LEADS) + ' |'
        n = part.drop_duplicates('lead').set_index('lead')['size']
        yield ''
        yield 'Число выпусков на горизонт: ' + ', '.join(f'{lead} сут — {n[lead]}' for lead in LEADS) + '.'
        yield ''


def write_report(frame):
    frame['sample'] = np.where(frame.year < 2026, '2019–2025, скользящее обучение', '2026, контрольный сезон')
    lines = [
        '# Линейная регрессия и альтернативы: расход и глубина', '',
        'Воспроизведение: `python scripts/compare_discharge_regressions.py`. Рабочий прогноз не изменён.', '',
        '## 1. Прогноз расхода GloFAS', '',
        'Яна — Усть-Куйга, Индигирка — Белая Гора. Для каждого сезона 2019–2026 обучение только на '
        'предыдущих годах (с 1997 г.), норма пересчитана на них же. Выпуски 01.08–05.10, обучение '
        '20.07–15.10, отдельная модель на каждый срок. Все кандидаты сравниваются на одних датах; '
        'гиперпараметры фиксированы. 2026 отделён от подгонки весов; этот сезон уже фигурировал в более ранних исследованиях.', '',
        'Цель: `ln(Q[t+k]) − ln(Q[t])`. Контрольный вариант МНК предсказывает `Q[t+k] − Q[t]` '
        'с теми же признаками, отрицательный расход ограничен снизу 1 м³/с. '
        'Рабочая МНК: изменения за 3 и 7 суток, отклонение от '
        'многолетней медианы, сезонное изменение медианы. Дополнительный тренд — изменение за сутки. '
        'Погодные признаки — осадки за 3/7 суток и температура за 7 суток с лагом 5 дней на ERA5. '
        'Лаг — сценарное допущение, а не проверка фактических сроков публикации ERA5.', '',
        'Метрика: медиана `100 × |прогноз / GloFAS − 1|`. Она оценивает прогноз **расхода модели**, '
        'а не ошибку в метрах реального судового хода.', '',
        *table(frame, ['river', 'sample']),
        '## 2. Независимая сверка направления по замерам Яны', '',
        'Семь суток, 2026. Сравнение прогноза расхода с точными замерами глубины на обе даты '
        'на участке Усть-Куйга — Северный. Замеры не участвовали в обучении прогноза расхода. '
        'Ранговая корреляция показывает согласованность уровней по порядку, не ошибку в сантиметрах. '
        'Направление считается только там, где замер изменился.', '',
        '| Модель | ρ Спирмена | Верный знак, % | Пар замеров | Пар с изменением |',
        '| --- | ---: | ---: | ---: | ---: |',
    ]
    bulletins = pd.read_csv(NF.DATA / 'navigation/yana_bulletins_2026.csv', parse_dates=['date'])
    depth = bulletins[bulletins.kuyga_severny_kind.eq('measured')].set_index('date').kuyga_severny_cm
    yana = frame[(frame.river == 'Яна') & (frame.year == 2026) & (frame.lead == 7)]
    for name, model in yana.groupby('model', sort=False):
        paired = model.assign(start=model.issue.map(depth), end=model.target.map(depth)).dropna()
        change = paired.end - paired.start
        active = change.ne(0)
        accuracy = 100 * (np.sign(change[active]) == np.sign((paired.predicted - paired.today)[active])).mean()
        rho = spearmanr(paired.predicted, paired.end).statistic
        lines.append(f'| {name} | {rho:.2f} | {accuracy:.1f} | {len(paired)} | {active.sum()} |')
    lines += [
        '', '## 3. Прямая регрессия «расход → глубина»', '',
        'Здесь **уже известен GloFAS на дату замера**: так измеряем ошибку самой функции перевода, '
        'без ошибки будущего прогноза расхода. Только строки `measured`, без гарантированных '
        'минимумов. До 21.08.2026 — подгонка; 21.08 и позже — проверка. '
        'Смещение = расчёт минус замер. Это один сезон Яны; для Индигирки аналогичной проверки нет.', '',
    ]
    for reach, train, test, variants, slope, exponent in depth_experiment():
        lines += [
            f'### {reach}', '',
            f'Замеров: обучение — {len(train)}, проверка — {len(test)}. Диапазон Q: '
            f'{train.q.min():.0f}–{train.q.max():.0f} → {test.q.min():.0f}–{test.q.max():.0f} м³/с. '
            f'Подогнанные параметры: линейный наклон {slope:.4f} см/(м³/с), показатель степени {exponent:.3f}.', '',
            '| Функция | MAE, см | Среднее смещение, см |',
            '| --- | ---: | ---: |',
        ]
        for name, prediction in variants.items():
            residual = np.asarray(prediction) - test.depth.to_numpy()
            lines.append(f'| {name} | {abs(residual).mean():.1f} | {residual.mean():+.1f} |')
        lines.append('')
    lines += [
        'В позднем периоде расход выходит ниже обучающего диапазона. Даже лучшая ошибка '
        'на этом разбиении не обосновывает допуск судна: требуется больше покрытых замерами '
        'сезонов и независимая проверка на низкой воде.', '',
        'Замена рабочего прогноза требует отдельно проверить нижний квантиль, '
        'ложные тревоги и влияние на ретропланы М3. Здесь сравнивались точечные прогнозы.',
    ]
    REPORT.write_text('\n'.join(lines) + '\n', encoding='utf-8')


if __name__ == '__main__':
    write_report(forecast_experiment())
