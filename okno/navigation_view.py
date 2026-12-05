"""Данные для экрана логиста: прогноз навигации на дату решения и ретро-проверка.

Прогноз берётся тот же, что попал в календарь сценария (последний выпуск модели
навигации, опубликованный не позже даты решения), поэтому график и расчёт М3
согласованы. «Что было потом» — реконструкция глубины по фактическому расходу
GloFAS; на дату решения она неизвестна и показывается только по запросу.
"""
from datetime import date, timedelta
from functools import lru_cache

import pandas as pd

from . import navigation_forecast as NF
from .paths import ROOT

RIVERS = {'Яна': ('yana_river', 'yana_lighter'), 'Индигирка': ('indigirka_river', 'indigirka_lighter')}
MODEL = 'Модель навигации'
HISTORY_DAYS = 14
SEASONS = ROOT/'reports/retro_2026/seasons.csv'
CHOSEN = 'forecast: глубина 10 %, лёд 90 %'
POLICIES = {'plan': 'Исходный план + реактивная авиация',
            'no_forecast': 'Корректировка без прогноза',
            CHOSEN: 'Корректировка с прогнозом'}


def _d(x):
    return x if isinstance(x, date) else date.fromisoformat(str(x)[:10])


def applies(scenario):
    ids = {r['id'] for r in scenario['routes']}
    return any(river in ids for river, _ in RIVERS.values())


def model_issue(scenario, river):
    """Дата последнего выпуска модели навигации по реке, известного на дату решения."""
    as_of = scenario['as_of'][:10]
    issued = [r['published_on'] for r in scenario['calendar']
              if r['route_id'] in RIVERS[river] and r['published_on'] <= as_of
              and str(r.get('source', '')).startswith(MODEL)]
    return _d(max(issued)) if issued else None


def known_closure(scenario, river):
    """Закрытие реки по факту (не по модели), опубликованное к дате решения: (дата, основание)."""
    as_of = scenario['as_of'][:10]
    rows = [r for r in scenario['calendar'] if r['route_id'] == RIVERS[river][0] and r['closed']
            and r['published_on'] <= as_of and not str(r.get('source', '')).startswith(MODEL)]
    if not rows:
        return None
    first = min(rows, key=lambda r: r['date'])
    return _d(first['date']), first['source']


def thresholds(scenario, river):
    routes = {r['id']: r for r in scenario['routes']}
    ship, lighter = (routes[i] for i in RIVERS[river])
    need = lambda r, kind: round(r[f'{kind}_draft_m'] + r['under_keel_m'], 2)
    return dict(loaded=need(ship, 'loaded'), empty=need(ship, 'empty'), lighter=need(lighter, 'loaded'),
                ship_draft=ship['loaded_draft_m'], lighter_draft=lighter['loaded_draft_m'], keel=ship['under_keel_m'])


@lru_cache(maxsize=64)
def _panel(river, issue, as_of):
    rating = NF.ratings()[river]
    forecast = NF.depth_forecast(river, issue)
    ice = NF.navigation_end(river, issue)
    q = NF.discharge(rating.point)
    first, last = issue - timedelta(days=HISTORY_DAYS), forecast.date.max()
    days = pd.date_range(first, last)
    depth = pd.Series([float(rating.depth(q[d])) if d in q.index else float('nan') for d in days], index=days)
    known = depth[depth.index <= pd.Timestamp(as_of)]
    later = depth[depth.index >= pd.Timestamp(as_of)]
    return dict(river=river, issue=issue, as_of=as_of, point=NF.POINTS[rating.point]['name'],
                ice_point=NF.POINTS[ice['point']]['name'], forecast=forecast, ice=ice,
                known=known, later=later)


def panel(scenario, river):
    """Всё для графика одной реки или None, если прогноза к дате решения нет."""
    issue = model_issue(scenario, river)
    if issue is None:
        return None
    p = dict(_panel(river, issue, _d(scenario['as_of'])))
    p['limits'] = thresholds(scenario, river)
    p['closure'] = known_closure(scenario, river)
    p['summary'] = summary(p)
    return p


def _fmt(d):
    return f'{d:%d.%m}'


def m(x, digits=2):
    return f'{x:.{digits}f}'.replace('.', ',')


def summary(p):
    """Короткий вывод для логиста: когда вода уходит ниже порогов, когда лёд."""
    f, lim, ice = p['forecast'], p['limits'], p['ice']
    out = []
    below = f[f.depth_low < lim['loaded']]
    if below.empty:
        out.append(f"глубина по нижней границе прогноза не опускается ниже {m(lim['loaded'])} м — суда в грузу проходят весь горизонт")
    else:
        start = below.date.iloc[0]
        out.append(f"с {_fmt(start)} глубина по нижней границе прогноза ниже {m(lim['loaded'])} м: "
                   f"суда с осадкой {m(lim['ship_draft'], 1)} м в грузу не пройдут")
        empty = f[f.depth_low < lim['empty']]
        if not empty.empty:
            out.append(f"с {_fmt(empty.date.iloc[0])} — ниже {m(lim['empty'])} м, не пройдут даже порожние")
        lighter = f[f.depth_low < lim['lighter']]
        out.append(f"лихтеры с осадкой {m(lim['lighter_draft'], 1)} м проходят" + (
            f" до {_fmt(lighter.date.iloc[0] - timedelta(days=1))}" if not lighter.empty else ' весь горизонт'))
    if ice['reached']:
        out.append(f"ледовые явления у пункта {p['ice_point']} уже начались")
    else:
        out.append(f"ледовые явления у пункта {p['ice_point']}: {_fmt(ice['q10'])}–{_fmt(ice['q90'])}, "
                   f"медиана {_fmt(ice['q50'])}; план закрывает реку с {_fmt(ice['q90'])}")
    if p['closure']:
        out.append(f"река закрыта по факту с {_fmt(p['closure'][0])}")
    return out


def verdict(p):
    """Сбылся ли прогноз нижней границы: первая дата ниже порога судна в грузу — прогноз и факт."""
    lim = p['limits']['loaded']
    f = p['forecast']
    later = p['later'][p['later'].index > pd.Timestamp(p['issue'])]
    fc = f[f.depth_low < lim].date
    ac = later[later < lim]
    return dict(forecast=fc.iloc[0] if len(fc) else None, actual=ac.index[0].date() if len(ac) else None)


@lru_cache(maxsize=1)
def retro():
    """Итоги ретро-проверки: недовоз 1-й категории к сроку по сезонам и трём стратегиям."""
    s = pd.read_csv(SEASONS)
    s = s[s.rule.isin(POLICIES)].copy()
    s['strategy'] = s.rule.map(POLICIES)
    past = s[s.year <= 2025]
    gap = past.pivot(index='year', columns='rule', values='critical_gap_t')
    mean = gap.mean()
    now = s[s.year == 2026].set_index('rule')
    return dict(
        seasons=s, n=len(gap), first=int(gap.index.min()), last=int(gap.index.max()),
        mean={k: float(mean[k]) for k in POLICIES},
        cut_mean={k: float(1 - mean[k]/mean['plan']) for k in POLICIES},
        better_than_plan=int((gap[CHOSEN] < gap['plan']).sum()),
        better_than_no_forecast=int((gap[CHOSEN] < gap['no_forecast'] - .5).sum()),
        worse_than_no_forecast=int((gap[CHOSEN] > gap['no_forecast'] + .5).sum()),
        y2026={k: now.loc[k].to_dict() for k in POLICIES},
    )
