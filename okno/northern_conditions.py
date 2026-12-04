"""Adapters to existing M1, M2 and timestamped public-source loaders."""
from datetime import date, datetime, timezone
from pathlib import Path

from . import flood_observations as observations
from . import handling_wind
from .flood_store import atomic_json, read_json, update_lock
from .northern_supply import ROOT

RUNTIME=ROOT/'data/northern_supply/runtime'
LOCATIONS={'nizhny_bestyakh':(61.9655,129.9223),'yakutsk':(62.0311,129.7229),
           'zhatay':(62.159,129.827),'sangar':(63.9241,127.4674)}


def weather_envelope(point_id, as_of=None):
    """Share map forecasts with M3; normal timestamp/coordinate checks still apply."""
    from .map_weather import point_path
    candidates=[read_json(RUNTIME/f'weather_{point_id}.json'),
                read_json(point_path(RUNTIME/'map_weather',{'id':point_id}))]
    now=datetime.now(timezone.utc)
    cutoff=min(now,datetime.combine(date.fromisoformat(str(as_of)[:10]),datetime.max.time(),tzinfo=timezone.utc)) if as_of else now
    valid=[]
    for candidate in candidates:
        try:
            fetched=datetime.fromisoformat(candidate['fetched_at'].replace('Z','+00:00'))
            handling_wind.parse(candidate,cutoff)
            if fetched.tzinfo is not None:valid.append((fetched,candidate))
        except (KeyError,ValueError,TypeError,AttributeError):pass
    return max(valid,key=lambda item:item[0])[1] if valid else {}


def model_forecast(issue):
    # Lazy import lets the planner and CSV validation work without ML startup.
    from .low_water import forecast
    frame,meta=forecast(issue)
    return frame,meta


def caution_policy(frame,threshold_cm):
    """Explicit operator policy, never a depth conversion or navigation permit."""
    return dict(threshold_cm=float(threshold_cm),lower_cm={str(r.target_date.date()):float(r.lower_cm)
                for r in frame.itertuples()})


def satellite(as_of):
    # A historical scene processed in 2026 is not an observed M2 result in 2023.
    from . import flood_m2 as M
    cutoff=datetime.combine(date.fromisoformat(str(as_of)[:10]),
                            datetime.max.time(),tzinfo=timezone.utc)
    eligible=[]
    for path in M.available_runs('lena_yakutsk'):
        candidate=read_json(path)
        stamps=[candidate.get(k) for k in ('acquired_at','product_generated_at','processed_at')]
        if not all(stamps):continue
        parsed=[datetime.fromisoformat(value.replace('Z','+00:00')) for value in stamps]
        if any(value.tzinfo is None for value in parsed):
            raise ValueError('М2: время съёмки, генерации и обработки должно иметь часовой пояс')
        if any(value>cutoff for value in parsed):continue
        meta=M.load_run(path)
        eligible.append((meta['acquired_at'],path,meta))
    if not eligible:return None
    _,path,meta=max(eligible,key=lambda item:item[0])
    return path,meta


def live_status(now=None):
    now=now or datetime.now(timezone.utc)
    rows=observations.observations('lena_yakutsk',directory=RUNTIME/'levels',now=now)
    latest=max(rows,key=lambda r:r['observed_at']) if rows else None
    return dict(checked_at=now.isoformat(),latest=latest,status=read_json(RUNTIME/'refresh.json'))


def refresh(*,directory=RUNTIME):
    directory=Path(directory);status={'started_at':datetime.now(timezone.utc).isoformat(),'sources':[]}
    with update_lock(directory/'refresh.lock') as acquired:
        if not acquired:return {'state':'busy','sources':[]}
        try:
            result=observations.refresh('lena_yakutsk',directory=directory/'levels')
            status['sources'].append({'source':'hydro','state':result['state'],'records':result['records']})
        except (RuntimeError,ValueError,OSError) as exc:
            status['sources'].append({'source':'hydro','state':'error','detail':str(exc)})
        for name,(lat,lon) in LOCATIONS.items():
            try:
                envelope=handling_wind.fetch(lat,lon,directory=directory/'weather')
                atomic_json(directory/f'weather_{name}.json',envelope)
                status['sources'].append({'source':name,'state':'ok','fetched_at':envelope['fetched_at']})
            except (handling_wind.requests.RequestException,ValueError,OSError) as exc:
                status['sources'].append({'source':name,'state':'error','detail':type(exc).__name__})
        status['finished_at']=datetime.now(timezone.utc).isoformat()
        status['state']='ok' if all(r['state'] in ('ok','no_data') for r in status['sources']) else 'partial_or_unavailable'
        atomic_json(directory/'refresh.json',status)
    return status


def operation_capacities(scenario,limits,envelopes):
    """Use unchanged hourly weather parser/capacity from the M3 handling-weather rules."""
    import pandas as pd
    from .northern_supply import day
    from datetime import timedelta
    as_of=day(scenario['as_of']);now=datetime.now(timezone.utc)
    cutoff=now if as_of==now.date() else datetime.combine(as_of,datetime.max.time(),tzinfo=timezone.utc)
    dates=[as_of+timedelta(days=i+1) for i in range(scenario['horizon_days'])]
    result={}
    for node in scenario['nodes']:
        envelope=envelopes.get(node['id'])
        if envelope is None:continue
        if abs(float(envelope['latitude'])-node['lat'])>.02 or abs(float(envelope['longitude'])-node['lon'])>.02:
            raise ValueError('Координаты погодного выпуска не соответствуют площадке '+node['name'])
        frame=handling_wind.capacity(envelope,dates,as_of=cutoff,tz='Asia/Yakutsk',**limits)
        for row in frame.itertuples():
            if row.known:result[(node['id'],str(row.date))]=float(row.capacity_t)
    return result
