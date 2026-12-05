"""Daily, non-blocking post/ice-road collection with an auditable local cache."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import threading
from urllib.parse import urljoin

from bs4 import BeautifulSoup
import requests

from . import hydro_ingest as I, official_hydro as H
from .map_weather import atomic_json
from .route_atlas import CATALOGUE
from .winter_model import build_profile, profile_for_load, official_status

ROOT=Path(__file__).resolve().parents[1]
DIRECTORY=ROOT/'data/northern_supply/runtime/winter'
BOOTSTRAP=ROOT/'data/winter/bootstrap.json'
ROADS='https://xn--14-6kcik3dbdjfsh.xn--p1ai/'
WEATHER='https://api.open-meteo.com/v1/forecast'
log=logging.getLogger(__name__)


def load_json(path, default=None):
    try:
        return json.loads(Path(path).read_text())
    except (OSError,ValueError):
        return {} if default is None else default


def parse_roads(html, crossings, now):
    """Use dated individual notices, never the surrounding page or inferred seasons."""
    soup=BeautifulSoup(html,'html.parser')
    blocks=soup.select('.sppb-article-info-wrap,.sppb-articles-carousel-content')
    if not blocks:
        raise ValueError('Изменился формат оперативной сводки Управтодора')
    records=[]
    for block in blocks:
        date_node=block.select_one('[itemprop="datePublished"]')
        title=block.select_one('h3,.sppb-articles-carousel-link')
        if not date_node or not title:
            continue
        published=I._russian_date(date_node.get_text(' ',strip=True))
        if not published:
            continue
        # Source dates are local calendar dates; first_seen is the actual
        # availability time. Never backdate a newly downloaded notice.
        published=datetime(published.year,published.month,published.day,
                           tzinfo=timezone(timedelta(hours=9))).astimezone(timezone.utc)
        if published>now:
            continue
        body=block.select_one('.sppb-article-introtext')
        text=title.get_text(' ',strip=True)+' '+(body.get_text(' ',strip=True) if body else '')
        norm=H.normalise(text)
        closed=bool(re.search(r'закрыт|приостанов',text,re.I))
        opened=bool(re.search(r'открыт|разрешен[оаы]?\s+движение|проезд\s+разрешен',text,re.I))
        if not closed and (not opened or re.search(r'планир|подготов|будет\s+открыт|не\s+открыт',text,re.I)):
            continue
        limit=re.search(r'до\s*(\d+(?:[.,]\d+)?)\s*тонн',text,re.I)
        effective=published
        start=re.search(r'\bс\s+(\d{1,2}\s+[а-яё]+\s+20\d{2}|\d{2}[./]\d{2}[./]20\d{2})',text,re.I)
        if start:
            value=I._russian_date(start[1])
            if value:effective=datetime(value.year,value.month,value.day,tzinfo=timezone(timedelta(hours=9))).astimezone(timezone.utc)
        ambiguous=closed and (bool(re.search(r'буд[еут]|планир|кроме|за\s+исключением|для\s+(?:грузов|тяжел)',text,re.I)) and not start)
        link=title.select_one('a[href]')
        source=urljoin(ROADS,link['href']) if link else ROADS
        for crossing in crossings:
            if not all(alias in norm for alias in crossing['aliases']):
                continue
            row=dict(crossing_id=crossing['id'],status='unknown' if ambiguous else 'closed' if closed else 'open',
                load_limit_t=None if closed or not limit else float(limit[1].replace(',','.')),
                published_at=published.isoformat(),effective_at=effective.isoformat(),published_date=published.astimezone(timezone(timedelta(hours=9))).date().isoformat(),available_at=now.isoformat(),
                first_seen_at=now.isoformat(),source_url=source,
                reason='Наледь / вода на льду' if re.search(r'налед|выступивш.*вод',text,re.I) else 'Извещение оператора',
                evidence=text[:160])
            row['id']=hashlib.sha256(json.dumps({k:v for k,v in row.items() if k not in ('available_at','first_seen_at')},sort_keys=True).encode()).hexdigest()[:24]
            records.append(row)
    return records


def fetch_weather(gauge, now):
    params=dict(latitude=gauge['lat'],longitude=gauge['lon'],
        daily='temperature_2m_mean,snowfall_sum',timezone='auto',past_days=14,forecast_days=16,
        temperature_unit='celsius')
    response=requests.get(WEATHER,params=params,timeout=(6,20))
    response.raise_for_status()
    value=response.json()
    if abs(float(value['latitude'])-gauge['lat'])>.25 or abs(float(value['longitude'])-gauge['lon'])>.25:
        raise ValueError('Погодная сетка относится к другому месту')
    daily=value['daily']
    if value.get('daily_units',{}).get('temperature_2m_mean')!='°C':
        raise ValueError('Неизвестные единицы температуры')
    if not (len(daily['time'])==len(daily['temperature_2m_mean'])==len(daily['snowfall_sum'])):
        raise ValueError('Неполный суточный погодный ответ')
    days=[]
    for day,t,snow in zip(daily['time'],daily['temperature_2m_mean'],daily['snowfall_sum']):
        if t is None or snow is None:
            raise ValueError('Пропуск в оперативной погоде')
        days.append(dict(date=day,temperature_2m_mean=float(t),snowfall_sum=float(snow)))
    if not days:
        raise ValueError('Пустой погодный ответ')
    return dict(lat=gauge['lat'],lon=gauge['lon'],fetched_at=now.isoformat(),
        source_url=response.url,sha256=hashlib.sha256(response.content).hexdigest(),
        utc_offset_seconds=value['utc_offset_seconds'],days=days)


def update(directory=DIRECTORY, *, now=None, catalogue=None, weather_fetcher=fetch_weather):
    directory=Path(directory);now=now or datetime.now(timezone.utc)
    catalogue=catalogue or load_json(CATALOGUE)
    with I.update_lock(directory) as locked:
        if not locked:
            return dict(status='already_running')
        old=load_json(directory/'snapshot.json',load_json(BOOTSTRAP))
        sources=dict(old.get('sources',{}));observations=[];notices=[]
        points={g['id']:dict(point_id=g['id'],region=g.get('region','yakutia'),station_code=int(g['station_code']),
            river=g['river'],site=g['name'],scope='post',lat=g['lat'],lon=g['lon']) for g in catalogue['gauges']}
        def state(key, error=None):
            sources[key]={**sources.get(key,{}),'status':'error' if error else 'ok','checked_at':now.isoformat()}
            if error:
                sources[key]['error']=str(error)[:200]
            else:
                sources[key].pop('error',None);sources[key]['last_success_at']=now.isoformat()
        try:
            response,digest=I._get(I.BASE+'cgi/get_info.php',directory,params=dict(
                regions='all',type=2,date_time_type='Last',date_loc=now.date().isoformat()+' 00:00',time_offset=0))
            rows,_=I.parse_station_list(response.json(),now,response.url,digest,points)
            observations.extend(rows);state('hydro')
        except Exception as exc:
            state('hydro',exc)
        def card(point):
            try:
                response,digest=I._get(I.BASE+'cgi/get_modal_info.php',directory,params=dict(
                    station_code=point['station_code'],date_loc=now.date().isoformat()+' 00:00',time_offset=0))
                value=response.json()
                if not value:
                    return [],None
                if value.get('code') is not None and int(value['code'])!=point['station_code']:
                    raise ValueError('Карточка другого гидропоста')
                return I.parse_modal(value,point,now,response.url,digest),None
            except Exception as exc:
                return [],str(exc)[:160]
        errors=[]
        with ThreadPoolExecutor(max_workers=4) as pool:
            for rows,error in pool.map(card,points.values()):
                observations.extend(rows)
                if error:errors.append(error)
        state('ice_cards','; '.join(errors[:2]) if errors else None)
        try:
            response,digest=I._get(I.YAKUTIA,directory)
            bulletins=I.parse_yakutia(response.text,digest,points=points)
            from .hydro_training import extract_dated_ice
            for bulletin in bulletins:
                observations.extend(extract_dated_ice(bulletin,now,points=points))
            state('ice_bulletins')
        except Exception as exc:
            state('ice_bulletins',exc)
        try:
            response=requests.get(ROADS,timeout=(6,20));response.raise_for_status()
            notices=parse_roads(response.text,catalogue.get('crossings',[]),now)
            state('roads')
        except Exception as exc:
            state('roads',exc)
        profiles=dict(old.get('profiles',{}))
        weather_dir=directory/'weather';weather_dir.mkdir(parents=True,exist_ok=True)
        targets=[g for g in catalogue['gauges'] if g.get('model_point_id')]
        def weather(gauge):
            try:
                envelope=weather_fetcher(gauge,now)
                atomic_json(weather_dir/(gauge['id']+'.json'),envelope)
                return gauge,envelope,None
            except Exception as exc:
                return gauge,None,str(exc)[:160]
        with ThreadPoolExecutor(max_workers=3) as pool:
            for gauge,envelope,error in pool.map(weather,targets):
                key='weather:'+gauge['id'];state(key,error)
                if not envelope:
                    continue  # preserve last profile with its original issue time
                try:
                    profiles[gauge['id']]=build_profile(gauge,envelope,now)
                    state('model:'+gauge['id'])
                except Exception as exc:
                    state('model:'+gauge['id'],exc)
        payload=dict(schema_version=1,checked_at=now.isoformat(),sources=sources,
            observations=I.merge_records(old.get('observations',[]),observations),
            notices=I.merge_records(old.get('notices',[]),notices),profiles=profiles,
            policy='Forecasts describe ice at a post, not a road permit. Missing, stale or failed official status cannot be open.')
        atomic_json(directory/'snapshot.json',payload)
        return dict(status='ok',gauges=len(points),observations=len(payload['observations']),
                    profiles=sum(p.get('status')=='ready' for p in profiles.values()),
                    errors=sum(s['status']=='error' for s in sources.values()))


class WinterService:
    def __init__(self, directory=DIRECTORY, interval_seconds=86400, clock=None, collector=update):
        self.directory=Path(directory);self.interval_seconds=max(60,float(interval_seconds))
        self.clock=clock or (lambda:datetime.now(timezone.utc));self.collector=collector
        self._stop=threading.Event();self._lock=threading.Lock();self._worker=None;self._scheduler=None

    def due(self, data):
        try:
            elapsed=self.clock()-H.stamp(data['checked_at'])
            return elapsed<timedelta(0) or elapsed>=timedelta(seconds=self.interval_seconds)
        except (KeyError,ValueError,TypeError):
            return True

    @property
    def auto_refresh(self):
        return self._scheduler is not None and self._scheduler.is_alive()

    def snapshot(self, load_t=20, days=14):
        if not 0<load_t<=100:
            raise ValueError('Масса должна быть больше 0 и не больше 100 т')
        if not isinstance(days, int) or not 1 <= days <= 30:
            raise ValueError('Горизонт должен быть от 1 до 30 дней')
        now=self.clock();data=load_json(self.directory/'snapshot.json',load_json(BOOTSTRAP))
        catalogue=load_json(CATALOGUE)
        gauges=[]
        for gauge in catalogue['gauges']:
            rows=[r for r in data.get('observations',[]) if r['point_id']==gauge['id']
                and H.stamp(r['available_at'])<=now and (not r.get('observed_at') or H.stamp(r['observed_at'])<=now)]
            dated={}
            for metric in ('water_level_cm','ice_cm','snow_on_ice_cm'):
                own=[r for r in rows if r['metric']==metric and r.get('observed_at') and r.get('quality')=='measured']
                if own:
                    last=max(own,key=lambda r:(r['observed_at'],r['available_at']))
                    dated[metric]={**last,'fresh':now-H.stamp(last['observed_at'])<=timedelta(days=2 if metric=='water_level_cm' else 10)}
            profile=data.get('profiles',{}).get(gauge['id'],dict(status='unavailable',reason='У поста нет готового расчёта.'))
            gauges.append(dict(id=gauge['id'],measurements=dated,
                undated=sorted([r for r in rows if not r.get('observed_at') and r['metric']=='ice_cm'],
                               key=lambda r:r.get('fetched_at',r['available_at']))[-1:],
                forecast=profile_for_load(profile,load_t,now,days)))
        return dict(as_of=now.isoformat(),checked_at=data.get('checked_at'),interval_hours=self.interval_seconds/3600,
            auto_refresh=self.auto_refresh,
            updating=self._worker is not None and self._worker.is_alive(),sources=data.get('sources',{}),
            gauges=gauges,crossings=[{**c,'assessment':official_status(c['id'],data.get('notices',[]),data.get('sources',{}),load_t,now)}
                for c in catalogue.get('crossings',[])],load_t=load_t,days=days,
            target_date=(now+timedelta(days=days)).date().isoformat())

    def request_refresh(self):
        with self._lock:
            if self._worker and self._worker.is_alive():return False
            def work():
                try:self.collector(self.directory,now=self.clock())
                except Exception:log.exception('Winter refresh failed; retaining last snapshot')
            self._worker=threading.Thread(target=work,daemon=True,name='winter-update');self._worker.start()
            return True

    def start(self):
        if self._scheduler and self._scheduler.is_alive():return
        self._stop.clear()
        def loop():
            while not self._stop.is_set():
                data=load_json(self.directory/'snapshot.json')
                if self.due(data):self.request_refresh()
                self._stop.wait(60)
        self._scheduler=threading.Thread(target=loop,daemon=True,name='winter-scheduler');self._scheduler.start()

    def stop(self):
        self._stop.set()
        if self._scheduler:self._scheduler.join(timeout=2)
