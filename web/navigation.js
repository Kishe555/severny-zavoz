'use strict';
window.NavigationLayer=class {
 static labels={outside_plan:'Вне планового окна',aids_closed:'Обстановка снята',late:'Плановый срок превышен',restricted:'Есть ограничение',shallow:'Недостаточная глубина',in_plan:'В плановом периоде',unknown:'Нет полного допуска',conditional:'Условия примера выполнены',not_water:'Не речное плечо'};
 static colors={outside_plan:'#9561b0',aids_closed:'#b54848',late:'#c44c42',restricted:'#c08021',shallow:'#c44c42',in_plan:'#4385a6',unknown:'#8a99a3',conditional:'#3c8b7b'};
 constructor(network,onChange,onSelect,weather){
  this.network=network;this.onChange=onChange;this.onSelect=onSelect;this.weather=weather;this.data=null;this.result=null;this.conditions=[];this.demo=false;this.degraded=false;this.sequence=0;this.timer=null;
  this.$=id=>document.getElementById(id);
  this.today=new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Yakutsk'}).format(new Date());
  this.$('nav-asof').value=this.today;this.$('nav-asof').max=this.today;
  this.$('nav-route').innerHTML=network.routes.filter(r=>r.mode==='water').map(r=>`<option value="${NavigationLayer.escape(r.id)}">${NavigationLayer.escape(this.name(r.origin)+' — '+this.name(r.destination))}</option>`).join('');
  this.$('nav-asof').addEventListener('change',()=>{this.demo=false;this.invalidate();this.load();});
  this.$('nav-departure').addEventListener('change',()=>{this.invalidate();this.load();});
  this.$('route-layer').addEventListener('change',()=>this.onChange());
  this.$('nav-filter').addEventListener('change',()=>this.onChange());
  this.$('nav-route').addEventListener('change',()=>{this.invalidate();this.onSelect(this.$('nav-route').value);});
  this.$('nav-voyage-form').addEventListener('submit',event=>{event.preventDefault();this.check();});
  for(const id of ['nav-travel','nav-return','nav-draft','nav-ukc','nav-deadline','nav-tonnes'])this.$(id).addEventListener('input',()=>{this.invalidate();this.onChange();});
  this.$('nav-demo').addEventListener('click',()=>this.showDemo());
  this.$('nav-live').addEventListener('click',()=>this.showLive());
  this.$('nav-refresh').addEventListener('click',()=>this.refresh());
  this.$('nav-conditions').addEventListener('change',()=>this.importConditions());
  this.$('nav-template').addEventListener('click',()=>this.template());
  this.$('nav-export').addEventListener('click',()=>{if(this.result)this.download(this.result,'voyage-check.json');});
 }
 static escape(value){return WeatherLayer.escape(value);}
 static time(value){return WeatherLayer.time(value);}
 name(id){return this.network.points.find(p=>p.id===id)?.name||id;}
 localTime(value){return value?value+(value.length===16?':00':'')+'+09:00':null;}
 invalidate(){this.checkSequence=(this.checkSequence||0)+1;this.result=null;this.$('nav-check').disabled=!this.$('nav-route').value;this.$('nav-export').disabled=true;this.$('nav-check-status').textContent='Условия изменены. Пересчитайте проверку рейса.';}
 setRoute(id){const r=this.network.routes.find(r=>r.id===id);this.$('nav-route').value=r?.mode==='water'?id:'';this.$('nav-check').disabled=r?.mode!=='water';}
 row(id){
  if(this.degraded)return {route_id:id,status:'unknown',sections:[],unknown_reasons:['Нет связи с сервисом навигационных условий']};
  if(this.result?.route_id===id)return this.result;
  return this.data?.routes.find(r=>r.route_id===id)||{route_id:id,status:'unknown',sections:[],unknown_reasons:['Сведения ещё не загружены']};
 }
 matches(id){const filter=this.$('nav-filter').value;return filter==='all'||this.row(id).status===filter;}
 badge(id){const row=this.row(id);if(row.status==='not_water')return '';return `<span class="nav-badge ${row.status}">${NavigationLayer.labels[row.status]}</span>`;}
 color(id){const status=this.row(id).status;return status==='not_water'?null:NavigationLayer.colors[status];}
 legend(){return ['outside_plan','aids_closed','restricted','in_plan','unknown'].map(k=>`<span class="legend-item" style="--mode-color:${NavigationLayer.colors[k]}"><i class="legend-line"></i>${NavigationLayer.labels[k]}</span>`).join('');}
 detail(route){
  const r=this.row(route.id),esc=NavigationLayer.escape,dt=NavigationLayer.time;
  if(r.status==='not_water')return '<section class="route-navigation"><h3>Навигационные условия</h3><p>Это не речное плечо. Его собственные допуски и расписание проверяются отдельно.</p></section>';
  const window=r.planned_window;
  let html=`<section class="route-navigation"><div class="nav-result-heading"><h3>Проход судна</h3>${this.badge(route.id)}</div>`;
  if(window)html+=`<div class="nav-timeline"><span>Начало: ${esc(window.opens)}</span><i></i><span>Снятие обстановки: ${esc(window.closes)}</span></div><p>Плановый период работы обстановки. Рейс проверяется с завершением до начала дня снятия; фактическое разрешение отдельно.</p>`;
  if(r.notices?.length)html+=`<div class="nav-alert">${r.notices.map(n=>`<p>${esc(n.text)}</p>`).join('')}</div>`;
  if(r.arrival_at){html+=`<div class="nav-trip"><strong>Прибытие по плану: ${dt(r.arrival_at)} (UTC+9)</strong>${r.return_hours?`<span>С возвратом: ${dt(r.finish_at)}</span>`:''}${r.latest_departure_at?`<span>По календарю отправиться раньше ${dt(r.latest_departure_at)} (без простоев)</span>`:''}${r.late_by_hours!==null?`<span>${r.late_by_hours>0?'Плановый срок превышен на '+r.late_by_hours.toFixed(1)+' ч':'Плановый срок не превышен; выполнение ещё не подтверждено'}</span>`:''}${r.potential_affected_t!==null?`<span>Партия под указанным риском: ${r.potential_affected_t} т. Это не фактическая недопоставка.</span>`:''}</div>`;}
  if(r.sections?.length)html+=`<div class="nav-table-wrap"><table><thead><tr><th>Участок</th><th>Плановый габарит*</th><th>Глубина на рейс</th><th>Нужно: осадка + запас</th></tr></thead><tbody>${r.sections.map(s=>`<tr><td><strong>${esc(s.name)}</strong><small>${esc(s.id)} · ${s.calendar?esc(s.calendar.opens)+' — '+esc(s.calendar.closes):'нет доступного календаря сезона'}</small></td><td>${s.calendar?.reference_depth_m!=null?s.calendar.reference_depth_m.toFixed(2)+' м':'—'}</td><td>${s.depth?.known?s.depth.depth_m.toFixed(2)+' м':s.depth?.depth_m!=null?s.depth.depth_m.toFixed(2)+' м · неполный период':'нет данных'}${s.depth?.evidence?.includes('synthetic')?'<small>СИНТЕТИКА</small>':''}</td><td>${s.required_depth_m!=null?s.required_depth_m.toFixed(2)+' м':'нет параметров судна'}</td></tr>`).join('')}</tbody></table></div><small>* Проектный габарит при проектном уровне, не текущая глубина. Каждому участку нужна независимая глубина на весь рейс и необходимый возврат.</small>`;
  if(r.unknown_reasons?.length)html+=`<ul class="nav-unknowns">${r.unknown_reasons.map(x=>`<li>${esc(x)}</li>`).join('')}</ul>`;
  if(r.sources?.length)html+=`<div class="nav-sources">${r.sources.map(s=>`<a href="${esc(s.url)}" target="_blank" rel="noopener noreferrer">${esc(s.title)}</a>${s.note?`<small>${esc(s.note)}</small>`:''}`).join('')}</div>`;
  html+='<p class="nav-permit-note">Проверка не является разрешением на плавание. Замер уровня поста не заменяет глубину, а прогноз вскрытия не подтверждает очищение русла.</p></section>';
  return html;
 }
 models(){
  const m=this.data?.models;if(!m)return;
  const esc=NavigationLayer.escape;
  let html='<p>Опорная точка: <strong>Лена у Якутска / Нижнего Бестяха</strong>. Эти прогнозы не переносятся на остальные реки и посёлки.</p>';
  if(!this.data.is_live)html+='<p>Архивный расчёт сохранённых моделей. Он не подтверждает, что такой выпуск был доступен оператору в тот момент.</p>';
  const g=this.data.gauge;
  html+=g?`<p>Последний сохранённый уровень: <strong>${g.value_cm} см относительно нуля поста</strong>, ${NavigationLayer.time(g.observed_at)}. ${g.fresh?'Датированный замер не старше суток.':'Замер устарел для оперативной оценки.'}</p>`:'<p>Свежего датированного замера уровня в хранилище пока нет.</p>';
  html+='<div class="nav-model-grid">';
  for(const [key,name] of [['freezeup','Ледостав: многолетний ориентир'],['breakup','Вскрытие: многолетний ориентир']]){
   const c=m.ice_calendar?.[key];html+=`<div class="nav-model-card"><strong>${name}</strong>${c?`<p>${esc(c.early)} — ${esc(c.late)}<br>Медиана: ${esc(c.median)}</p><small>${c.n} прошлых сезонов, последнее наблюдение ${esc(c.last_observation)}. Диапазон спутниковых датировок, не подтверждение льда сегодня.</small>`:'<p>Недостаточно данных.</p>'}</div>`;
  }
  html+='</div>';
  const ice=m.ice_model;html+=ice.status==='available'?`<div class="nav-model-card"><strong>М1: начало разрушения ледостава</strong><p>${esc(ice.early)} — ${esc(ice.late)}; медиана ${esc(ice.median)}</p><small>Сезоны обучения до ${ice.training_last_hydro_year}. ${esc(ice.notice)}</small></div>`:`<p><strong>Ледовая М1:</strong> ${esc(ice.reason||'Нет прогноза на эту дату.')}</p>`;
  const low=m.low_water;
  if(low.status==='available')html+=`<h4>М1 маловодья · пост 3045 · прогноз уровня на 1–7 суток</h4><div class="nav-table-wrap"><table><thead><tr><th>Дата</th><th>Нижняя оценка, см</th><th>Прогноз, см</th><th>Верхняя оценка, см</th><th>P(уровень ≤ q20)</th></tr></thead><tbody>${low.rows.map(r=>`<tr><td>${esc(r.date)}</td><td>${r.lower_cm.toFixed(1)}</td><td>${r.predicted_cm.toFixed(1)}</td><td>${r.upper_cm.toFixed(1)}</td><td>${(100*r.low_level_probability).toFixed(0)}%</td></tr>`).join('')}</tbody></table></div><p>Статистический q20: ${low.meta.threshold_cm.toFixed(1)} см. Обучение до ${esc(low.meta.train_until)}, калибровка ${low.meta.calibration_year}. Это вероятность низкого уровня поста, не срыва рейса. Глубина судового хода из неё не выводится.</p>`;
  else html+=`<p><strong>М1 маловодья:</strong> ${esc(low.reason||'Нет прогноза на эту дату.')}</p>`;
  this.$('nav-models').innerHTML=html;
 }
 status(){
  const values=this.degraded?{unknown:this.network.routes.filter(r=>r.mode==='water').length}:this.data?.counts||{};
  this.$('nav-counts').innerHTML=Object.entries(values).filter(([k,n])=>n&&k!=='not_water').map(([k,n])=>`<span class="nav-badge ${k}">${NavigationLayer.labels[k]}: ${n}</span>`).join('');
  this.$('nav-status').textContent=this.degraded?'Не удалось получить навигационные условия. Оценка временно неизвестна.':`Гидропост: автообновление ${this.data?.auto_refresh?'каждые 6 часов':'выключено'}. Календарь и извещения — из сохранённых проверенных источников.`;
  this.$('nav-mode-note').textContent=this.demo?'СИНТЕТИЧЕСКИЙ ПРИМЕР 15.08.2023: глубины и рейс вымышлены, М1 уровня — реальный архив. Текущая погода исключена.':this.data?.is_live?'Оперативная дата. Обзорные привязки и плановый габарит не подтверждают полный допуск судна.':'Архивная дата: используются только источники, доступные к ней. Текущая погода исключена.';
  this.$('nav-mode-note').classList.toggle('demo',this.demo);
  const otherDeparture=Boolean(this.$('nav-departure').value&&this.$('nav-departure').value.slice(0,10)!==this.today);
  const historical=this.demo||this.$('nav-asof').value!==this.today||otherDeparture;
  this.weather.historical=historical;
  const weatherSummary=document.querySelector('.weather-section>summary');if(weatherSummary)weatherSummary.textContent=historical?'Погода даты рейса не подключена · текущий выпуск скрыт':'Погода: ветер, мороз и осадки · кольца у пунктов';
  if(otherDeparture&&!this.demo)this.$('nav-mode-note').textContent+=' Дата рейса отличается от сегодняшней: текущий погодный слой скрыт.';
  if(historical&&!this.weatherHistorical){this.savedWeather=this.weather.enabled;this.weatherHistorical=true;this.weather.enabled=false;this.$('weather-toggle').checked=false;this.$('weather-toggle').disabled=true;this.$('weather-filter').value='all';this.$('route-layer').value='navigation';}
  if(!historical&&this.weatherHistorical){this.weatherHistorical=false;this.weather.enabled=this.savedWeather;this.$('weather-toggle').checked=this.savedWeather;this.$('weather-toggle').disabled=false;}
 }
 async load(){
  clearTimeout(this.timer);const seq=++this.sequence;this.invalidate();this.status();
  const query=new URLSearchParams({as_of:this.$('nav-asof').value,demo:String(this.demo)});
  if(this.$('nav-departure').value)query.set('departure_at',this.localTime(this.$('nav-departure').value));
  try{
   const response=await fetch('/api/navigation?'+query,{cache:'no-store'});const data=await response.json();if(!response.ok)throw Error(data.detail||response.status);
   if(seq!==this.sequence)return;this.data=data;this.degraded=false;this.result=null;this.$('nav-export').disabled=true;this.status();this.models();this.onChange();
  }catch(error){if(seq!==this.sequence)return;this.degraded=true;this.status();this.$('nav-check-status').textContent=error.message;this.onChange();}
  finally{if(seq===this.sequence)this.timer=setTimeout(()=>this.load(),300000);}
 }
 async check(){
  const number=id=>this.$(id).value===''?null:Number(this.$(id).value);
  const payload={as_of:this.$('nav-asof').value,route_id:this.$('nav-route').value,demo:this.demo,
   departure_at:this.localTime(this.$('nav-departure').value),travel_hours:number('nav-travel'),return_hours:number('nav-return'),
   draft_m:number('nav-draft'),ukc_m:number('nav-ukc'),tonnes:number('nav-tonnes'),deadline_at:this.localTime(this.$('nav-deadline').value),conditions:this.conditions};
  const seq=this.checkSequence=(this.checkSequence||0)+1;this.$('nav-check').disabled=true;
  try{const response=await fetch('/api/navigation/check',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});const result=await response.json();if(!response.ok)throw Error(result.detail||response.status);if(seq!==this.checkSequence)return;this.result=result;this.$('nav-export').disabled=false;this.$('nav-check-status').textContent=`Результат: ${result.label}. Риск срока/прохода: ${result.risk==='high'?'высокий':result.risk==='watch'?'есть ограничение':result.risk==='conditional'?'условия примера выполнены':'не определён из-за неполных данных'}.`;this.onChange();}
  catch(error){if(seq===this.checkSequence){this.$('nav-check-status').textContent=error.message;this.result=null;this.onChange();}}
  finally{if(seq===this.checkSequence)this.$('nav-check').disabled=!this.$('nav-route').value;}
 }
 async showDemo(){
  this.invalidate();this.demo=true;this.conditions=[];this.$('nav-conditions').value='';this.$('nav-import-status').textContent='Синтетические глубины примера подставляются отдельно от реестра.';
  this.$('nav-asof').value='2023-08-15';this.$('nav-departure').value='2023-08-16T09:00';this.$('nav-travel').value='24';this.$('nav-return').value='';this.$('nav-draft').value='1.3';this.$('nav-ukc').value='0.2';this.$('nav-tonnes').value='30';this.$('nav-deadline').value='2023-08-17T18:00';
  this.$('basin').value='lena';this.$('weather-filter').value='all';this.$('nav-filter').value='all';this.$('search').value='';this.onChange();this.onSelect('lena-zhatay-sangar');this.$('nav-form-details').open=true;await this.load();await this.check();
 }
 showLive(){
  this.demo=false;this.conditions=[];this.$('nav-conditions').value='';this.$('nav-asof').value=this.today;
  for(const id of ['nav-departure','nav-travel','nav-return','nav-draft','nav-ukc','nav-deadline','nav-tonnes'])this.$(id).value='';
  this.invalidate();this.load();
 }
 async refresh(){const button=this.$('nav-refresh');button.disabled=true;try{const r=await fetch('/api/navigation/refresh',{method:'POST'});if(!r.ok)throw Error(r.status);this.$('nav-check-status').textContent='Обновление гидропоста запрошено. Официальный календарь автоматически не переписывается.';setTimeout(()=>this.load(),3000);}catch(error){this.$('nav-check-status').textContent='Не удалось запросить гидропост: '+error.message;}finally{button.disabled=false;}}
 async importConditions(){try{const file=this.$('nav-conditions').files[0];if(!file)return;if(file.size>512000)throw Error('Файл глубин должен быть меньше 500 КБ');const data=JSON.parse(await file.text());this.conditions=Array.isArray(data)?data:data.conditions;if(!Array.isArray(this.conditions))throw Error('Нужен массив записей глубины');this.invalidate();this.$('nav-import-status').textContent=`Загружено записей: ${this.conditions.length}. Корректность и время будут проверены при расчёте.`;}catch(error){this.conditions=[];this.$('nav-import-status').textContent=error.message;}}
 template(){const row=this.row(this.$('nav-route').value);this.download((row.sections||[]).map(s=>({section_id:s.id,depth_m:null,observed_at:null,available_at:null,valid_from:null,valid_until:null,evidence:'operator',source_url:'https://'})),'channel-depths-template.json');}
 download(value,name){const url=URL.createObjectURL(new Blob([JSON.stringify(value,null,2)],{type:'application/json'}));const a=document.createElement('a');a.href=url;a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(url),2000);}
};
