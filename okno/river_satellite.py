"""Dated river imagery for visual review; never supplies navigation permission.

Sentinel-2 local RGB/SCL windows from Earth Search, Sentinel-1 whole-scene browse
images from ASF. Browse JPEGs are not calibrated VV/VH and do not enter Lena M2.
"""
from datetime import datetime, timedelta, timezone
from functools import lru_cache
import hashlib
import io
import json
import logging
import math
import os
from pathlib import Path
import threading
from urllib.parse import urlparse

import numpy as np
from PIL import Image
import requests

from .map_weather import atomic_json
from .paths import DATA

CONFIG=DATA/'satellite/river_points.json'
BOOTSTRAP=DATA/'satellite/bootstrap'
DIRECTORY=DATA/'northern_supply/runtime/river_satellite'
EARTH='https://earth-search.aws.element84.com/v1/search'
ASF='https://api.daac.asf.alaska.edu/services/search/param'
INTERVAL=timedelta(hours=24)
MAX_AGE=timedelta(days=7)  # display policy, not a navigation standard
SIZE=300
SOURCES={'optical':'Sentinel-2 · оптический снимок', 'radar':'Sentinel-1 · радарный обзор'}
ALGORITHM='visual-review-v1'
log=logging.getLogger(__name__)


def now_utc():return datetime.now(timezone.utc)


def stamp(value):
    t=datetime.fromisoformat(str(value).replace('Z','+00:00'))
    if t.tzinfo is None:raise ValueError('Нужна дата с временной зоной')
    return t.astimezone(timezone.utc)


def read_json(path):
    try:
        value=json.loads(Path(path).read_text(encoding='utf-8'))
        return value if isinstance(value,dict) else {}
    except (OSError,ValueError):return {}


def points():
    rows=read_json(CONFIG)['points']
    for row in rows:
        if not row['id'] or any(c not in 'abcdefghijklmnopqrstuvwxyz0123456789_-' for c in row['id']):raise ValueError('Код участка')
        if not -80<row['lat']<84 or not -180<=row['lon']<180:raise ValueError('Координата участка')
    return {row['id']:row for row in rows}


def grid(point):
    from pyproj import Transformer
    zone=int((point['lon']+180)//6)+1
    crs=f'EPSG:{32600+zone if point["lat"]>=0 else 32700+zone}'
    x,y=Transformer.from_crs('EPSG:4326',crs,always_xy=True).transform(point['lon'],point['lat'])
    x,y=round(x/10)*10,round(y/10)*10
    return dict(crs=crs,transform=[10,0,x-1500,0,-10,y+1500],width=SIZE,height=SIZE,resolution_m=10)


def bbox(point):
    dx=.018/max(.15,math.cos(math.radians(point['lat'])))
    return [point['lon']-dx,point['lat']-.018,point['lon']+dx,point['lat']+.018]


def assessment(observation,now=None):
    now=now or now_utc()
    if not observation:return dict(level='unknown',title='Снимок пока не загружен')
    try:
        if any(stamp(observation[k])>now for k in ('acquired_at','first_seen_at','processed_at')):
            return dict(level='unknown',title='Наблюдение ещё не доступно на эту дату')
        age=now-stamp(observation['acquired_at'])
    except (KeyError,ValueError,TypeError):return dict(level='unknown',title='Не подтверждены даты снимка')
    if age>MAX_AGE:return dict(level='stale',title=f'Архивный снимок: {age.days} суток назад')
    if observation.get('cloud_fraction',0)>.5:return dict(level='obscured',title='Облака и тени закрывают большую часть окна')
    if observation.get('coverage_fraction',1)<.9:return dict(level='partial',title='Неполное покрытие окна')
    return dict(level='recent',title=f'Съёмка {age.days} суток назад · визуальный контроль')


def check_due(record,now):
    try:
        elapsed=now-stamp(record['checked_at'])
        return elapsed<timedelta(0) or elapsed>=INTERVAL
    except (KeyError,ValueError,TypeError):return True


class Provider:
    def search(self,source,point,now):
        if source=='optical':
            response=requests.post(EARTH,json={'collections':['sentinel-2-l2a'],'bbox':bbox(point),
                'datetime':(now-timedelta(days=180)).isoformat()+'/'+now.isoformat(),
                'limit':12,'sortby':[{'field':'properties.datetime','direction':'desc'}]},timeout=(5,30))
            response.raise_for_status();body=response.json()
            rows=[]
            for item in body.get('features',[]):
                p=item.get('properties',{});assets=item.get('assets',{})
                if not {'visual','scl'}<=set(assets):continue
                acquired=stamp(p['datetime'])
                if acquired>now:continue
                rows.append(dict(item_id=item['id'],acquired_at=p['datetime'],platform=p.get('platform','Sentinel-2'),
                    source_url='https://earth-search.aws.element84.com/v1/collections/sentinel-2-l2a/items/'+item['id'],
                    assets=assets,geometry=item.get('geometry'),tile_cloud_cover=p.get('eo:cloud_cover')))
        elif source=='radar':
            response=requests.get(ASF,params={'platform':'Sentinel-1','processingLevel':'GRD_HD',
                'intersectsWith':f'POINT({point["lon"]} {point["lat"]})','maxResults':12,'output':'geojson',
                'start':(now-timedelta(days=90)).isoformat(),'end':now.isoformat()},timeout=(5,30))
            response.raise_for_status();rows=[]
            for item in response.json().get('features',[]):
                p=item.get('properties',{});browse=p.get('browse')
                if not browse or p.get('processingLevel')!='GRD_HD':continue
                if stamp(p['startTime'])>now:continue
                rows.append(dict(item_id=p['sceneName'],acquired_at=p['startTime'],platform=p.get('platform','Sentinel-1'),
                    browse_url=browse[0] if isinstance(browse,list) else browse,geometry=item.get('geometry'),
                    source_url=response.url,flight_direction=p.get('flightDirection')))
        else:raise ValueError('Неизвестный спутниковый источник')
        return sorted(rows,key=lambda r:stamp(r['acquired_at']),reverse=True)

    def read(self,source,item,point):
        if source=='radar':
            url=item['browse_url']
            if urlparse(url).scheme!='https' or urlparse(url).hostname!='datapool.asf.alaska.edu':raise ValueError('Источник радарного обзора')
            with requests.get(url,stream=True,timeout=(5,30)) as response:
                response.raise_for_status();parts=[];total=0
                for part in response.iter_content(65536):
                    total+=len(part)
                    if total>8_000_000:raise ValueError('Слишком большой обзорный снимок')
                    parts.append(part)
            with Image.open(io.BytesIO(b''.join(parts))) as image:
                if image.width*image.height>16_000_000:raise ValueError('Размер обзорного снимка')
                png=io.BytesIO();image.convert('RGB').save(png,format='PNG')
            return png.getvalue(),dict(scope='whole_scene',geometry=item.get('geometry'),cloud_quality='radar_not_optical',
                image_kind='Обзор всей радарной сцены, не вырезка русла',ml_ready=False)
        import rasterio
        from affine import Affine
        from rasterio.vrt import WarpedVRT
        from rasterio.enums import Resampling
        location=grid(point);arrays={}
        for key in ['visual','scl']:
            url=item['assets'][key]['href']
            if urlparse(url).scheme!='https' or urlparse(url).hostname!='sentinel-cogs.s3.us-west-2.amazonaws.com':raise ValueError('Источник оптического растра')
            with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN='EMPTY_DIR',CPL_VSIL_CURL_USE_HEAD='NO',GDAL_HTTP_TIMEOUT=30,
                              GDAL_HTTP_MAX_RETRY=0,GDAL_HTTP_CAINFO=os.environ.get('SSL_CERT_FILE',requests.certs.where())):
                with rasterio.open(url) as src:
                    if src.crs is None:raise ValueError('Нет системы координат растра')
                    with WarpedVRT(src,crs=location['crs'],transform=Affine(*location['transform']),width=SIZE,height=SIZE,
                                   resampling=Resampling.nearest,src_nodata=0,nodata=0) as vrt:
                        arrays[key]=vrt.read([1,2,3] if key=='visual' else 1)
        rgb=np.moveaxis(arrays['visual'],0,-1).astype('uint8');scl=arrays['scl']
        covered=(scl!=0)&(scl!=1)
        fraction=float(covered.mean())
        if fraction<.5:raise ValueError('Сцена почти не покрывает окно наблюдения')
        cloud=float((np.isin(scl,[3,8,9,10])&covered).sum()/covered.sum())
        # SCL 11 includes snow on land, so it is never called river ice.
        snow=float(((scl==11)&covered).sum()/covered.sum())
        out=io.BytesIO();Image.fromarray(rgb).save(out,format='PNG')
        return out.getvalue(),dict(scope='local_3km',grid=location,coverage_fraction=fraction,cloud_fraction=cloud,
            snow_ice_scl_fraction=snow,cloud_quality='Sentinel-2 SCL, whole window',image_kind='Цветная вырезка 3 × 3 км, 10 м/пиксель',ml_ready=False)


class SatelliteService:
    def __init__(self,directory=None,provider=None,clock=now_utc,bootstrap=BOOTSTRAP):
        self.directory=Path(directory or os.environ.get('RIVER_SATELLITE_DIRECTORY',DIRECTORY))
        self.bootstrap=Path(bootstrap) if bootstrap else None
        self.provider=provider or Provider();self.clock=clock
        self._guard=threading.Lock();self._worker=None;self._scheduler=None;self._stop=threading.Event()

    def state(self):return read_json(self.directory/'state.json')

    def observations(self,pid,source=None,cutoff=None):
        if pid not in points():raise ValueError('Неизвестный участок')
        rows={}
        for root in [self.bootstrap,self.directory]:
            if root is None:continue
            for path in (root/pid).glob('*/manifest.json'):
                obs=read_json(path)
                if obs.get('point_id')!=pid or obs.get('source') not in SOURCES:continue
                if source and obs['source']!=source:continue
                try:
                    dates=[stamp(obs[k]) for k in ['acquired_at','first_seen_at','processed_at']]
                    if max(dates)>self.clock() or (cutoff and max(dates)>cutoff):continue
                    png=path.parent/'preview.png'
                    if not png.is_file() or hashlib.sha256(png.read_bytes()).hexdigest()!=obs['preview_sha256']:continue
                    rows[(obs['source'],obs['item_id'])]=dict(obs,preview_path=str(png),manifest_path=str(path))
                except (KeyError,ValueError,OSError):continue
        return sorted(rows.values(),key=lambda r:stamp(r['acquired_at']),reverse=True)

    def _save(self,pid,source,item):
        if stamp(item['acquired_at'])>self.clock():raise ValueError('Будущая дата съёмки')
        key=hashlib.sha256((source+item['item_id']+ALGORITHM).encode()).hexdigest()[:24]
        folder=self.directory/pid/key
        # A cached success is immutable: searching today does not re-date the image.
        for obs in self.observations(pid,source):
            if obs['item_id']==item['item_id']:return obs,False
        png,quality=self.provider.read(source,item,points()[pid])
        with Image.open(io.BytesIO(png)) as image:image.verify()
        now=self.clock().isoformat();point=points()[pid]
        obs=dict(schema_version=1,point_id=pid,point_name=point['name'],river=point['river'],lat=point['lat'],lon=point['lon'],
            source=source,item_id=item['item_id'],acquired_at=item['acquired_at'],first_seen_at=now,processed_at=now,
            platform=item['platform'],source_url=item['source_url'],preview_sha256=hashlib.sha256(png).hexdigest(),
            algorithm=ALGORITHM,usage='visual_review_only',ice_classification=None,
            attribution=f'Contains modified Copernicus Sentinel data ({stamp(item["acquired_at"]).year}); ASF DAAC / Element 84 Earth Search',**quality)
        folder.mkdir(parents=True,exist_ok=True)
        temp=folder/'preview.tmp';temp.write_bytes(png);os.replace(temp,folder/'preview.png')
        atomic_json(folder/'manifest.json',obs)  # publish only after image is complete
        return obs,True

    def refresh_one(self,pid,source):
        now=self.clock();items=self.provider.search(source,points()[pid],now)
        updated=0;ok=0;errors=0;days=set();clear=False
        for item in items:
            day=stamp(item['acquired_at']).date()
            if day in days:continue
            try:obs,changed=self._save(pid,source,item)
            except Exception as exc:
                errors+=1;log.warning('Satellite image failed for %s/%s: %s',pid,source,type(exc).__name__);continue
            days.add(day);ok+=1;updated+=int(changed)
            clear=clear or (obs.get('cloud_fraction',1)<.5 and obs.get('coverage_fraction',0)>=.9)
            if ok>=2 and (source=='radar' or clear):break
        return dict(state=('updated' if updated else 'unchanged') if ok else ('error' if errors else 'no_scene'),
                    checked_at=now.isoformat(),updated_images=updated,errors=errors)

    def due(self,point_ids=None):
        rows=self.state().get('checks',{})
        for pid in point_ids or points():
            for source in SOURCES:
                if check_due(rows.get(pid+'/'+source,{}),self.clock()):return True
        return False

    def refresh(self,force=False,point_ids=None):
        import fcntl
        ids=list(point_ids or points())
        if any(pid not in points() for pid in ids):raise ValueError('Неизвестный участок')
        self.directory.mkdir(parents=True,exist_ok=True)
        with (self.directory/'refresh.lock').open('a') as lock:
            try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:return self.state()
            rows=self.state().get('checks',{})
            for pid in ids:
                for source in SOURCES:
                    key=pid+'/'+source;prior=rows.get(key,{})
                    if not force and not check_due(prior,self.clock()):continue
                    try:rows[key]=self.refresh_one(pid,source)
                    except Exception as exc:
                        rows[key]=dict(state='error',checked_at=self.clock().isoformat(),error_type=type(exc).__name__)
                        log.warning('Satellite source failed for %s: %s',key,type(exc).__name__)
                    atomic_json(self.directory/'state.json',dict(schema_version=1,checks=rows,updated_at=self.clock().isoformat()))
            return self.state()

    def request_refresh(self,force=False,point_ids=None):
        with self._guard:
            if self._worker and self._worker.is_alive():return False
            if not force and not self.due(point_ids):return False
            def work():
                try:self.refresh(force,point_ids)
                except Exception:log.exception('Satellite refresh failed')
            self._worker=threading.Thread(target=work,daemon=True,name='river-satellite-update');self._worker.start()
            return True

    def start(self):
        with self._guard:
            if self._scheduler and self._scheduler.is_alive():return
            self._stop.clear()
            def loop():
                while not self._stop.is_set():
                    self.request_refresh();self._stop.wait(60)
            self._scheduler=threading.Thread(target=loop,daemon=True,name='river-satellite-scheduler');self._scheduler.start()

    def stop(self):
        self._stop.set()
        if self._scheduler:self._scheduler.join(timeout=1)


@lru_cache(maxsize=1)
def service():return SatelliteService()
