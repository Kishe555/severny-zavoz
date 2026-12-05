'use strict';
const WinterAtlas=(()=>{
 const escape=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
 const safeUrl=v=>/^https?:\/\//i.test(String(v))?String(v):'#';
 const date=v=>v?String(v).slice(0,10).split('-').reverse().join('.'):'нет даты';
 const num=v=>Number(v).toLocaleString('ru-RU',{maximumFractionDigits:1});
 const metric={discharge_m3s:'Расход воды Q',water_level_cm:'Уровень воды H',ice_cm:'Толщина льда'};
 function currentAssessment(crossing,data,degraded=false,now=Date.now()){
  const a=crossing?.assessment;
  const unknown={status:'unknown',can_pass:null,label:'Нет свежего подтверждения проезда'};
  if(!a||degraded)return unknown;
  const check=data?.sources?.roads;
  const notice=a.record;
  if(![check?.last_success_at,notice?.published_at,notice?.available_at].every(v=>Number.isFinite(Date.parse(v))))return unknown;
  if(!notice||check?.status!=='ok'||now<Date.parse(notice.available_at)||now-Date.parse(check.last_success_at)>26*3600000||
    now<Date.parse(check.last_success_at)||now-Date.parse(notice.published_at)>72*3600000||
    now<Date.parse(notice.published_at))return {...unknown,label:'Нет свежей сводки; проезд не подтверждён'};
  return a;
 }
 function eventHTML(event,title){
  if(!event)return `<div class="ice-event"><span>${title}</span><strong>Нет оценки</strong><small>Недостаточно данных этого поста</small></div>`;
  const methods={m1_open:'М1 · прогноз',m1_close:'М1 · прогноз',historical_quantiles:'Многолетний ориентир',stefan_sensitivity:'Стефан · сценарий роста'};
  const range=event.method==='stefan_sensitivity'?'Чувствительность α ±30%':event.method==='historical_quantiles'?'Диапазон прошлых дат 10–90%':'Модельный диапазон 10–90%';
  return `<div class="ice-event"><span>${title}</span><strong>${date(event.date)}</strong><small>${escape(methods[event.method]||event.method)}</small><small>${range}:<br>${date(event.earliest)} — ${date(event.latest)}</small></div>`;
 }
 class Layer{
  constructor({catalogue,onChange=()=>{}}){this.catalogue=catalogue;this.onChange=onChange;this.data=null;this.degraded=false;this.load=20;this.days=14;this.request=0;this.receivedAt=Date.now();}
  now(){return this.data?Date.parse(this.data.as_of)+(Date.now()-this.receivedAt):Date.now();}
  gauge(id){return this.data?.gauges?.find(g=>g.id===id);}
  crossing(id){return this.data?.crossings?.find(c=>c.id===id);}
  assessment(id){return currentAssessment(this.crossing(id),this.data,this.degraded||Number(this.data?.load_t)!==this.load,this.now());}
  profile(id){const p=this.gauge(id)?.forecast;return p?.status==='ready'&&Number(this.data?.load_t)===this.load?p:null;}
  profileFresh(p){return p&&!this.degraded&&p.fresh&&this.now()-Date.parse(p.issued_at)<=26*3600000;}
  async refresh(){
   const sequence=++this.request;
   try{
    const r=await fetch('/api/winter?load_t='+encodeURIComponent(this.load)+'&days='+this.days);if(!r.ok)throw Error(r.status);
    const data=await r.json();if(sequence!==this.request)return;
    if(Number(data.load_t)!==this.load||Number(data.days)!==this.days)throw Error('wrong forecast settings');
    this.data=data;this.receivedAt=Date.now();this.degraded=false;
   }catch(error){if(sequence!==this.request)return;this.degraded=true;}
   this.paintStatus();this.onChange();
  }
  paintStatus(){
   if(typeof document==='undefined')return;
   const el=document.getElementById('winter-freshness');if(!el)return;
   const failed=Object.values(this.data?.sources||{}).filter(s=>s.status==='error').length;
   el.textContent=this.degraded?'Сводка недоступна · открытие не подтверждается':this.data?.updating?'Обновляем источники…':this.data?.checked_at?`Проверено ${date(this.data.checked_at)} · раз в ${num(this.data.interval_hours)} ч${failed?' · сбои источников: '+failed:''}`:'Свежая сводка ещё не получена';
   el.title='Проверка источника не означает новый замер. У каждого наблюдения есть собственная дата.';
   document.getElementById('winter-refresh').disabled=Boolean(this.data?.updating);
  }
  source(url,label='Источник'){return `<a href="${escape(safeUrl(url))}" target="_blank" rel="noopener noreferrer">${label} ↗</a>`;}
  gaugeTooltip(g){
   const live=this.gauge(g.id),p=this.profile(g.id),ice=live?.measurements?.ice_cm;
   return `<div class="ice-tooltip"><strong>${escape(g.river)} · ${escape(g.name)}</strong><small>Гидропост ${escape(g.station_code)}</small><p>${ice?`Замер льда: ${num(ice.value)} см · ${date(ice.observed_at)}${ice.fresh?'':' · устарел'}`:'Свежего датированного замера льда нет'}</p>${p?`<p>Расчётная толщина: ${p.estimated_ice_cm===null?'весенний рост не моделируется':num(p.estimated_ice_cm)+' см'}<br>На ${date(p.estimated_ice_date)} · ${this.profileFresh(p)?'оценка модели':'старый расчёт'}</p><p>Порог ${num(this.load)} т: ${p.open?date(p.open.date):'нет оценки'}<br>Начало таяния: ${p.close?date(p.close.date):'нет оценки'}</p>`:''}<b>Проезд по посту не подтверждается</b><small>Для проезда нужен статус конкретной переправы. Нажмите для подробностей.</small></div>`;
  }
  gaugeCard(g){
   const live=this.gauge(g.id),p=this.profile(g.id),ice=live?.measurements?.ice_cm,level=live?.measurements?.water_level_cm;
   const nearby=(this.catalogue().crossings||[]).filter(c=>c.reference_gauge_ids.includes(g.id));
   const forecast=p?`<p class="ice-estimate">Расчёт у поста: <strong>${p.estimated_ice_cm===null?'нет оценки толщины при таянии':num(p.estimated_ice_cm)+' см'}</strong><br><small>${date(p.estimated_ice_date)} · ${this.profileFresh(p)?'свежий расчёт':'расчёт устарел'}</small></p><p class="ice-threshold">Исследовательский порог модели для ${num(this.load)} т: ${num(p.research_threshold_cm)} см — допущение модели, не норматив допуска. ${p.estimated_ice_cm!==null?(p.threshold_estimated_reached?'По расчёту достигнут.':'Расчётная толщина ниже порога.'):''}</p><div class="ice-window">${eventHTML(p.open,'Достижение порога толщины')}${eventHTML(p.close,'Начало таяния у поста')}</div><p class="ice-caption">${p.close?.method==='historical_quantiles'?'До зимнего/весеннего периода М1 конец окна показан по истории. ':''}${p.window_complete?'':'Полное окно по имеющимся данным не определено. '}Начало таяния не является официальной датой закрытия дороги. Дальний прогноз использует прошлые сезоны.</p><details class="ice-method"><summary>Данные и метод расчёта</summary><p>М1, признаки и калибровка — из прежних наработок команды. Рост льда — закон Стефана. Порог 11√P — исследовательское допущение старого проекта, не подтверждённый норматив.</p><p>Погода по ${date(p.weather_observed_through)}; далее прогноз до ${date(p.climatology_after)}, после — климатология прошлых лет. Измерений на полосах переправы в модели нет.</p>${this.source(p.weather_source_url,'Погодный выпуск')}</details>`:`<p class="ice-caption">${escape(live?.forecast?.reason||'Расчёт ещё загружается.')}</p>`;
   return `<section class="ice-card" data-winter-gauge="${escape(g.id)}"><div class="ice-card-heading"><span>Лёд и зимний проезд</span><span class="ice-badge unknown">Нет допуска по посту</span></div><div class="ice-measurement">${ice?`<strong>Измеренная толщина: ${num(ice.value)} см</strong><small>${date(ice.observed_at)} · ${ice.fresh?'датированный замер':'устаревший замер'} · ${this.source(ice.source_url)}</small>`:'<strong>Нет свежего датированного замера льда</strong><small>Расчётная толщина ниже не является наблюдением.</small>'}</div>${level?`<p class="ice-caption">Уровень H: ${num(level.value)} см над нулём поста · ${date(level.observed_at)}${level.fresh?'':' · устарел'}. Это не толщина льда. Дата замера — UTC.</p>`:''}${live?.undated?.length?'<p class="ice-caption">В кэше есть толщина без даты замера; как текущее измерение она не используется.</p>':''}${forecast}${nearby.map(c=>`<div class="ice-nearby"><small>Отдельная переправа рядом · пост не измеряет её полосы</small><button data-crossing="${escape(c.id)}">${escape(c.name)} →</button><span class="ice-badge ${this.assessment(c.id).status}">${escape(this.assessment(c.id).label)}</span></div>`).join('')}<p class="ice-scope">Прогноз не разрешает выезд на лёд. На посту нет данных о состоянии и грузоподъёмности всех переправ реки.</p></section>`;
  }
  crossingTooltip(c){const a=this.assessment(c.id);return `<div class="ice-tooltip"><strong>Переправа ${escape(c.name)}</strong><p class="ice-badge ${a.status}">${escape(a.label)}</p><p>Масса машины с грузом: ${num(this.load)} т</p>${a.record?`<small>Извещение ${date(a.record.published_date||a.record.published_at)} · ${escape(a.record.reason)}</small>`:''}<small>Обзорная привязка. Нажмите для источника и подробностей.</small></div>`;}
  crossingCard(c){
   const a=this.assessment(c.id);
   return `<section class="ice-card" data-winter-crossing="${escape(c.id)}"><div class="ice-card-heading"><span>Официальная сводка</span><span class="ice-badge ${a.status}">${a.status==='closed'?'Закрыто':a.status==='open'?'Открыто по сводке':a.status==='overweight'?'Превышение массы':'Нет подтверждения'}</span></div><h3>${escape(a.label)}</h3><p>Полная масса автомобиля: <strong>${num(this.load)} т</strong>.</p>${a.record?`<p>${escape(a.record.reason)}<br>Извещение: ${date(a.record.published_date||a.record.published_at)}.</p>`:''}${a.source_url?this.source(a.source_url,'Сообщение Управтодора'):''}<p class="ice-scope">Оценивается эта переправа. Её статус не подтверждает проезд по всем подъездным дорогам. Следуйте действующим знакам и ограничениям оператора.</p></section>`;
  }
  routeStatus(route){
   const legs=route.legs.filter(l=>l.mode==='winter');if(!legs.length)return '';
   const ids=[...new Set(legs.flatMap(l=>l.crossing_ids||[]))];
   const closed=ids.some(id=>this.assessment(id).can_pass===false);
   return `<section class="ice-route-status" data-winter-route="${escape(route.id)}"><strong>Зимний проезд · ${num(this.load)} т</strong><p>${closed?'На пути есть переправа с запретом или превышением допустимой массы.':'Проезд по всему зимнику не подтверждён: нет полного реестра ограничений.'}</p>${ids.map(id=>`<button data-crossing="${escape(id)}">${escape(this.crossing(id)?.name||id)} · ${escape(this.assessment(id).label)} →</button>`).join('')}</section>`;
  }
  legTooltip(leg){if(leg.mode!=='winter')return '';const ids=leg.crossing_ids||[];return '<hr><strong>Зимний проезд</strong><br>'+(ids.length?ids.map(id=>escape(this.assessment(id).label)).join('<br>'):'Нет полного подтверждения проезда по зимнику')+'<br><small>Масса '+num(this.load)+' т · толщина у поста не является допуском.</small>';}
  lineColor(leg){return leg.mode==='winter'&&(leg.crossing_ids||[]).some(id=>this.assessment(id).can_pass===false)?'#b85048':null;}
  repaintCards(){
   document.querySelectorAll('[data-winter-gauge]').forEach(el=>{const g=this.catalogue().gauges.find(g=>g.id===el.dataset.winterGauge);if(g)el.outerHTML=this.gaugeCard(g);});
   document.querySelectorAll('[data-winter-crossing]').forEach(el=>{const c=this.catalogue().crossings.find(c=>c.id===el.dataset.winterCrossing);if(c)el.outerHTML=this.crossingCard(c);});
   document.querySelectorAll('[data-winter-route]').forEach(el=>{const r=this.catalogue().journeys.find(r=>r.id===el.dataset.winterRoute);if(r)el.outerHTML=this.routeStatus(r);});
  }
 }
 return {Layer,escape,safeUrl,metric,eventHTML,currentAssessment};
})();
if(typeof module!=='undefined')module.exports=WinterAtlas;
if(typeof window!=='undefined')window.WinterAtlas=WinterAtlas;
