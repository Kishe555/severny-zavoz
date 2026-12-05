"""Ice-condition windows at named posts. A prediction never opens an ice road.

Reuses Okno Zavoza's M1 models, causal seasonal features, calibration and Stefan
law. Opening target is the research 20 t thickness threshold; closing target is
the start of melting at a post, not an operator's road-closure order.
"""
from datetime import datetime, timedelta, timezone
import math

import numpy as np
import pandas as pd

from . import features as F, forecast as M1
from .ice import load_weather, season_start, from_season_day, stefan_thickness, required_thickness_cm
from .official_hydro import stamp

UTC = timezone.utc
MAX_CACHE_AGE = timedelta(hours=26)
MAX_ICE_AGE = timedelta(days=10)


def finite(value):
    return value is not None and math.isfinite(float(value))


def event_dates(values, year, method, count=None):
    q = np.sort(np.asarray(values, dtype=float))
    if len(q) != 3 or not np.isfinite(q).all() or q[0] < 0 or q[-1] > 365:
        return None
    return dict(earliest=from_season_day(q[0], year).date().isoformat(),
                date=from_season_day(q[1], year).date().isoformat(),
                latest=from_season_day(q[2], year).date().isoformat(),
                method=method, seasons=count)


def build_profile(gauge, weather, now):
    """One cached profile; weather is an independently dated operational envelope."""
    pid = gauge.get('model_point_id')
    empty = dict(gauge_id=gauge['id'], status='unavailable',
                 reason='У поста нет обученного ряда льда и погоды.', supports_admission=False)
    if not pid or not weather:
        return empty
    fetched = stamp(weather['fetched_at'])
    if not timedelta(0) <= now-fetched <= MAX_CACHE_AGE:
        return {**empty, 'reason': 'Нет свежего погодного выпуска для расчёта.'}
    if abs(weather['lat']-gauge['lat'])>.001 or abs(weather['lon']-gauge['lon'])>.001:
        return {**empty, 'reason': 'Погодный выпуск относится к другому посту.'}
    today = (now+timedelta(seconds=weather.get('utc_offset_seconds', 0))).date()
    year = today.year+(today.month>=9)
    issue = pd.Timestamp(today)-pd.Timedelta(days=1)
    day = int((issue-season_start(year)).days)
    if not 0 <= day < 365:
        return empty
    archive = load_weather(pid, live=False)
    recent = pd.DataFrame(weather['days'])
    recent['date'] = pd.to_datetime(recent['date'])
    recent = recent.rename(columns={'temperature_2m_mean':'t', 'snowfall_sum':'snow_cm'})
    if recent.date.duplicated().any():
        raise ValueError('Повторная дата погоды')
    current = pd.concat([archive[['date','t','snow_cm']], recent[['date','t','snow_cm']]], ignore_index=True)
    # A recent operational analysis supersedes ERA5 only in this inference frame,
    # never on disk or in a historical training dataset.
    current = current.drop_duplicates('date', keep='last').sort_values('date')
    observed = current[current.date <= issue].copy()
    observed['hydro_year'] = observed.date.dt.year+(observed.date.dt.month>=9).astype(int)
    starts = pd.to_datetime(dict(year=observed.hydro_year-1, month=9, day=1))
    observed['season_day'] = (observed.date-starts).dt.days
    def matrix(col):
        return observed.pivot(index='hydro_year', columns='season_day', values=col).reindex(columns=range(365))
    T, S = matrix('t'), matrix('snow_cm')
    if year not in T.index or not np.isfinite(T.loc[year].iloc[:day+1]).all():
        return {**empty, 'reason':'В погоде текущего сезона есть пропуск; расчёт не выпущен.'}
    full = T[T.notna().sum(axis=1)>330]
    clim = F.past_clim(full, year)
    if clim is None:
        return {**empty, 'reason':'Недостаточно прошлых сезонов для погодной базы.'}
    hist = M1.history(pid)
    alpha = M1._alpha(M1.point_meta(pid).get('gauge'), year)
    if not finite(alpha) or not 0 < alpha < 5:
        return {**empty, 'reason':'Не определён коэффициент роста льда.'}
    ahead = np.full(365, np.nan)
    for row in recent.itertuples():
        d = int((row.date-season_start(year)).days)
        if day < d < 365:
            ahead[d] = float(row.t)
    projected = clim.copy()
    projected[:day+1] = T.loc[year].to_numpy()[:day+1]
    future = (np.arange(365)>day)&np.isfinite(ahead)
    projected[future] = ahead[future]
    freeze = F._freezeup_est(projected[:day+1])
    if not finite(freeze):
        return {**empty, 'reason':'По доступным данным ещё не определён устойчивый морозный период.'}
    freeze = int(freeze)
    growth_end = F.SPRING_START  # the Stefan growth law does not model spring decay
    h = stefan_thickness(projected[:growth_end], alpha, freeze)
    result = dict(gauge_id=gauge['id'], status='ready', supports_admission=False,
        issued_at=now.isoformat(), weather_fetched_at=weather['fetched_at'],
        weather_source_url=weather['source_url'], weather_observed_through=issue.date().isoformat(),
        forecast_days_used=int(future.sum()), climatology_after=recent.date.max().date().isoformat(),
        hydro_year=year, alpha=float(alpha), freezeup_date=from_season_day(freeze,year).date().isoformat(),
        estimated_ice_cm=round(float(h[day]),1) if day<growth_end else None,
        estimated_ice_date=issue.date().isoformat(),
        thermal_curve=[round(float(v),3) for v in h], open=None, close=None,
        target_open='Расчётное достижение исследовательского порога толщины для 20 т',
        target_close='Начало таяния на гидропосте; не дата закрытия переправы')
    # Keep M1 within its issue-date domain. In December spring melting is a
    # historical baseline, rather than a falsely precise out-of-domain ML run.
    from .northeast import STATIONS
    original_model = int(gauge['station_code']) not in STATIONS
    for kind, allowed in [('open',F.OPEN_ISSUE_DAYS), ('close',F.CLOSE_ISSUE_DAYS)]:
        past = hist.loc[hist.index<year, kind+'_day'].dropna().tail(F.CAL_WINDOW)
        if len(past)<F.CAL_MIN:
            continue
        result[kind] = event_dates(np.quantile(past,[.1,.5,.9]), year, 'historical_quantiles', len(past))
        if not original_model or not min(allowed)<=day<=max(allowed):
            continue
        cal = float(past.mean())
        theta = np.nan
        if kind=='close':
            theta_values=F.thaw_thresholds(full,hist.close_day)
            previous=[v for y,v in theta_values.items() if y<year and finite(v)]
            theta=previous[-1] if previous else np.nan
        features=F.season_features(T,S,year,day,clim,alpha,np.nan,theta,t_ahead=ahead)
        physics=features.pop('phys_'+kind)
        features.pop('phys_close' if kind=='open' else 'phys_open')
        physics=physics if finite(physics) else cal
        row=dict(issue_day=day,lat=gauge['lat'],is_satellite=0,cal_target=cal,
                 phys_pred=physics,phys_minus_cal=physics-cal,**features)
        quantiles=np.sort(np.asarray(M1._model(kind).predict(pd.DataFrame([row])[F.FEATURES[kind]]))[0])+cal
        correction=M1._conformal(kind)
        quantiles[0]-=correction;quantiles[2]+=correction
        result[kind]=event_dates(quantiles,year,'m1_'+kind,len(past)) or result[kind]
    return result


def window_at(profile, days, now):
    """Evaluate a model window at a chosen date; never issue a traffic permit."""
    target = (now + timedelta(days=days)).date()
    result = dict(status='unknown', label='Нет оценки окна', target_date=target.isoformat(),
                  days=days, can_pass=None, supports_admission=False)
    try:
        age = now - stamp(profile['issued_at'])
        if profile.get('status') != 'ready' or not timedelta(0) <= age <= MAX_CACHE_AGE:
            return {**result, 'reason': 'Нет свежего расчёта ледового окна.'}
        if not profile.get('window_complete'):
            return {**result, 'reason': 'Не определены обе границы ледового окна.'}
        opening, closing = profile['open'], profile['close']
        dates = [datetime.fromisoformat(e[k]).date() for e in (opening, closing)
                 for k in ('earliest', 'date', 'latest')]
        a, b, c, d, e, f = dates
        if not a <= b <= c or not d <= e <= f or b >= e:
            return {**result, 'reason': 'Границы окна противоречат друг другу.'}
        year = profile['hydro_year']
        if not datetime(year-1, 9, 1).date() <= target < datetime(year, 9, 1).date():
            return {**result, 'reason': 'Выбранная дата относится к другому сезону.'}
        result['basis'] = ('weather_forecast' if target.isoformat() <= profile['climatology_after']
                           else 'climatology_tail')
        if target < a:
            return {**result, 'status': 'closed', 'label': 'До модельного открытия',
                    'reason': 'К выбранной дате порог модели ещё не ожидается.'}
        if target >= f:
            return {**result, 'status': 'closed', 'label': 'После модельного закрытия',
                    'reason': 'К выбранной дате ожидается начало таяния.'}
        if c <= target < d:
            if result['basis'] == 'climatology_tail':
                return {**result, 'status': 'uncertain', 'label': 'Окно по климатическому сценарию',
                        'reason': 'Дата внутри модельного окна, но за горизонтом погоды. Рост льда продолжен по климатологии; уверенная оценка не выпускается.'}
            return {**result, 'status': 'favorable', 'label': 'В модельном окне льда',
                    'reason': 'Дата между поздней оценкой достижения порога и ранней оценкой таяния. Проезд требует отдельного подтверждения.'}
        return {**result, 'status': 'uncertain', 'label': 'Граница ледового окна',
                'reason': 'Дата попадает в диапазон неопределённости открытия или таяния.'}
    except (KeyError, TypeError, ValueError):
        return {**result, 'reason': 'Недостаточно данных о границах окна.'}


def profile_for_load(profile, load_t, now, days=14):
    """Load-specific physics is a sensitivity scenario, not a normative permit."""
    if profile.get('status')!='ready':
        return {**profile, 'window_at': window_at(profile, days, now)}
    result={k:v for k,v in profile.items() if k!='thermal_curve'}
    result['load_t']=load_t
    result['research_threshold_cm']=round(required_thickness_cm(load_t),1)
    result['fresh']=timedelta(0)<=now-stamp(profile['issued_at'])<=MAX_CACHE_AGE
    curve=np.asarray(profile['thermal_curve'],dtype=float)
    def crossing(factor):
        indices=np.flatnonzero(curve*factor>=required_thickness_cm(load_t))
        return float(indices[0]) if len(indices) else np.nan
    physics=event_dates([crossing(1.3),crossing(1),crossing(.7)],profile['hydro_year'],'stefan_sensitivity')
    reached=finite(profile.get('estimated_ice_cm')) and profile['estimated_ice_cm']>=required_thickness_cm(load_t)
    # M1 was trained before the threshold event, only for 20 t. Other loads and
    # an already reached threshold use an explicitly labelled physical scenario.
    if load_t!=20 or reached or not result.get('open'):
        result['open']=physics
    result['threshold_estimated_reached']=reached
    result['window_complete']=bool(result.get('open') and result.get('close'))
    if result['window_complete'] and result['open']['date']>=result['close']['date']:
        result['window_complete']=False
    result['window_at'] = window_at(result, days, now)
    index = ((now + timedelta(days=days)).date() - datetime(profile['hydro_year']-1, 9, 1).date()).days
    result['target_ice_cm'] = round(float(curve[index]), 1) if 0 <= index < len(curve) else None
    return result


def official_status(crossing_id, records, sources, load_t, now):
    """Only a fresh, explicit operator statement for this crossing may be open."""
    candidates=[r for r in records if r['crossing_id']==crossing_id
                and stamp(r['available_at'])<=now and stamp(r['published_at'])<=now
                and stamp(r.get('effective_at',r['published_at']))<=now]
    base=dict(status='unknown',can_pass=None,load_t=load_t,
              label='Нет свежего подтверждения проезда',source_url=None)
    if not candidates:
        return base
    # A closure wins any same-date conflict, even if an old opening is fetched later.
    row=dict(max(candidates,key=lambda r:(r.get('effective_at',r['published_at']),r['published_at'],r['status']=='closed')))
    row.setdefault('published_date',stamp(row['published_at']).astimezone(timezone(timedelta(hours=9))).date().isoformat())
    base.update(record=row,source_url=row['source_url'])
    check=sources.get('roads',{}).get('last_success_at')
    fresh=bool(sources.get('roads',{}).get('status')=='ok' and check and timedelta(0)<=now-stamp(check)<=MAX_CACHE_AGE
               and timedelta(0)<=now-stamp(row['published_at'])<=timedelta(hours=72))
    base['fresh']=fresh
    if not fresh:
        return {**base,'label':'Сведения о переправе устарели; проезд не подтверждён'}
    if row['status']=='closed':
        return {**base,'status':'closed','can_pass':False,'label':'Движение официально приостановлено'}
    if row['status']!='open':
        return {**base,'label':'Условия последнего сообщения требуют проверки'}
    limit=row.get('load_limit_t')
    if not finite(limit) or limit<=0:
        return {**base,'label':'Нет подтверждённой грузоподъёмности'}
    if load_t>limit:
        return {**base,'status':'overweight','can_pass':False,'label':f'Масса {load_t:g} т превышает допуск {limit:g} т'}
    return {**base,'status':'open','can_pass':True,'label':f'По сводке оператора открыто до {limit:g} т'}
