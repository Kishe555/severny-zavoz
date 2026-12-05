'use strict';
/* Forecast overlays remain separate from transport permissions and geometry. */
window.WeatherLayer = class {
 constructor(onChange,network) {
  this.network=network;
  this.onChange=onChange;this.enabled=true;this.data=null;this.layers=new Map();this.degraded=false;this.timer=null;this.loading=false;
  document.getElementById('weather-toggle').addEventListener('change',event=>{this.enabled=event.target.checked;this.onChange();});
  document.getElementById('weather-filter').addEventListener('change',()=>this.onChange());
  document.getElementById('weather-refresh').addEventListener('click',()=>this.refresh());
  document.addEventListener('visibilitychange',()=>{if(!document.hidden)this.load();});
 }
 static escape(value){return String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));}
 static time(value){return value?new Date(value).toLocaleString('ru-RU',{timeZone:'Asia/Yakutsk',day:'2-digit',month:'2-digit',hour:'2-digit',minute:'2-digit'}):'нет выпуска';}
 static colors={unknown:'#83929f',calm:'#468d79',attention:'#d18a23',high:'#cb514c'};
 static labels={unknown:'Нет свежих данных',calm:'Пороги не превышены',attention:'Погодные факторы',high:'Сильные факторы'};
 static ranks={unknown:0,calm:1,attention:2,high:3};
 start(network,map){this.network=network;this.map=map;map.createPane('weather');map.getPane('weather').style.zIndex=450;this.load();}
 point(id){
  const p=this.data?.points.find(item=>item.id===id);
  if(!p)return {id,level:'unknown',freshness:'missing',hours:[],alerts:[]};
  const old=!p.fetched_at||Date.now()-Date.parse(p.fetched_at)>this.data.refresh_interval_minutes*60000;
  if(this.historical)return {...p,level:'unknown',freshness:'outside_scenario'};
  return this.degraded||old?{...p,level:'unknown',freshness:old?'stale':'unavailable'}:p;
 }
 routeLevel(id){
  const r=this.network?.routes.find(item=>item.id===id);if(!r)return 'unknown';
  const rows=[this.point(r.origin),this.point(r.destination)];
  let worst=rows.reduce((level,p)=>WeatherLayer.ranks[p.level]>WeatherLayer.ranks[level]?p.level:level,'unknown');
  if(worst==='calm'&&rows.some(p=>p.level==='unknown'))worst='unknown';
  return worst;
 }
 matches(id){const filter=document.getElementById('weather-filter').value,level=this.routeLevel(id);return filter==='all'||(filter==='affected'?['attention','high'].includes(level):level===filter);}
 badge(id){if(this.historical)return '';const level=this.routeLevel(id);return `<span class="weather-badge ${level}">${WeatherLayer.labels[level]}</span>`;}
 color(id){const level=this.routeLevel(id);return this.enabled&&['attention','high'].includes(level)?WeatherLayer.colors[level]:null;}
 summary(p){
  const s=p.summary;if(!s)return 'Почасовой прогноз ещё не получен или неполон.';
  return `Ветер до ${s.wind_max_ms.toFixed(1)} м/с · порывы до ${s.gust_max_ms.toFixed(1)} м/с · минимум ${s.temperature_min_c.toFixed(0)} °C · осадки до ${s.precipitation_max_mm.toFixed(1)} мм/ч`;
 }
 detail(route){
  if(this.historical)return '<section class="route-weather"><h3>Погода для даты рейса</h3><p>Текущий прогноз исключён: нужны погодные выпуски, доступные на выбранную дату и покрывающие этот рейс.</p></section>';
  const esc=WeatherLayer.escape;
  const cards=[...new Set([route.origin,route.destination])].map(id=>{
   const p=this.point(id),node=this.network.points.find(n=>n.id===id);
   const hours=p.hours?.filter((_,i)=>[0,3,6,12,23].includes(i))||[];
   return `<div class="weather-point-detail"><strong>${esc(node.name)}</strong><span class="weather-badge ${p.level}">${WeatherLayer.labels[p.level]}</span><p>${esc(this.summary(p))}</p><small>Получено: ${WeatherLayer.time(p.fetched_at)} · ${p.freshness==='fresh'?'свежий выпуск':p.freshness==='stale'?'устарело':p.freshness==='missing'?'нет данных':'нужна проверка'}</small>${p.last_attempt?.state==='error'?'<p class="weather-update-error">Последняя попытка обновления неуспешна. Проверьте время сохранённого выпуска.</p>':''}${p.alerts?.length?`<ul>${p.alerts.map(a=>`<li>${esc(a.message)} · с ${WeatherLayer.time(a.first_at)}</li>`).join('')}</ul>`:''}${hours.length?`<details><summary>Почасовой прогноз</summary><table><thead><tr><th>Якутск, UTC+9</th><th>°C</th><th>Ветер</th><th>Порывы, м/с</th><th>мм/ч</th></tr></thead><tbody>${hours.map(h=>`<tr><td>${WeatherLayer.time(h.valid_at)}</td><td>${h.temperature_2m.toFixed(0)}</td><td>${h.wind_speed_10m.toFixed(1)}</td><td>${h.wind_gusts_10m.toFixed(1)}</td><td>${h.precipitation.toFixed(1)}</td></tr>`).join('')}</tbody></table></details>`:''}</div>`;
  }).join('');
  const level=this.routeLevel(route.id),advice=['attention','high'].includes(level)?'Проверьте время отправки и погрузки, доступность транспорта и ограничения участка.':level==='unknown'?'Для оценки нужны свежие данные в обоих пунктах.':'Погодные пороги в пунктах не превышены. Доступность пути проверяется отдельно.';
  return `<section class="route-weather"><h3>Погодные условия направления</h3><p>${advice}</p><div class="weather-point-grid">${cards}</div><small>Оценены только конечные пункты. Погода по всей трассе, волна, лёд и глубины не определены. Время — Якутск (UTC+9). Пороги прототипа: ветер 10/15 м/с, порывы 15/20 м/с, осадки 2/5 мм за час, мороз −30/−40 °C.</small></section>`;
 }
 renderPoints(routes){
  for(const layer of this.layers.values())layer.remove();this.layers.clear();
  if(!this.enabled||!this.map)return;
  const ids=new Set(routes.flatMap(r=>[r.origin,r.destination]));
  for(const id of ids){
   const node=this.network.points.find(p=>p.id===id),p=this.point(id),color=WeatherLayer.colors[p.level];
   const layer=L.circleMarker([node.lat,node.lon],{pane:'weather',radius:p.level==='high'?16:12,color,weight:2,fillColor:color,fillOpacity:.18});
   layer.bindTooltip(`<strong>${WeatherLayer.escape(node.name)}</strong><br>${WeatherLayer.labels[p.level]}<br>${WeatherLayer.escape(this.summary(p))}<br>Получено ${WeatherLayer.time(p.fetched_at)} (UTC+9)`);
   layer.addTo(this.map);this.layers.set(id,layer);
  }
 }
 renderStatus(){
  const $=id=>document.getElementById(id),counts={unknown:0,calm:0,attention:0,high:0};
  for(const node of this.network.points)counts[this.point(node.id).level]++;
  $('weather-counts').innerHTML='<small>По всей сети:</small>'+Object.entries(counts).map(([level,n])=>`<span class="weather-badge ${level}">${WeatherLayer.labels[level]}: ${n}</span>`).join('');
  $('weather-status').textContent=this.degraded?'Не удалось связаться с сервером. Погодная оценка временно неизвестна.':this.data?.updating?'Загружаем прогнозы; готовые точки уже доступны.':`${this.data?.last_refresh?.state==='partial'?'Часть точек не обновилась. ':''}Автообновление ${this.data?.auto_refresh?'включено':'выключено'} · интервал ${this.data?.refresh_interval_minutes??120} мин. Карта проверяет обновления каждую минуту.`;
  const last=this.data?.last_refresh?.finished_at;
  $('weather-time').textContent=`Open-Meteo · Последний завершённый цикл: ${WeatherLayer.time(last)} (Якутск, UTC+9). Время отдельных выпусков — в карточке направления.`;
 }
 async load(){
  if(this.loading||!this.network)return;this.loading=true;clearTimeout(this.timer);
  try{
   const response=await fetch('/api/weather',{cache:'no-store'});if(!response.ok)throw Error(response.status);
   const data=await response.json();if(!Array.isArray(data.points)||!Array.isArray(data.routes))throw Error('Invalid weather response');
   this.data=data;this.degraded=false;
  }catch(error){this.degraded=true;}
  finally{this.loading=false;this.renderStatus();this.onChange();this.timer=setTimeout(()=>this.load(),this.data?.updating&&!this.degraded?5000:60000);}
 }
 async refresh(){
  const button=document.getElementById('weather-refresh');button.disabled=true;
  try{const response=await fetch('/api/weather/refresh',{method:'POST'});if(!response.ok)throw Error(response.status);await this.load();}
  catch(error){this.degraded=true;this.renderStatus();this.onChange();}
  finally{setTimeout(()=>{button.disabled=false;this.load();},2000);}
 }
};
