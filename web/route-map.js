'use strict';
const AtlasData=(()=>{
 const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
 const text=v=>String(v??'').toLocaleLowerCase('ru').replace(/ё/g,'е');
 const group=mode=>['road','winter','road_ferry'].includes(mode)?'road':['river','sea','river_sea'].includes(mode)?'river':mode;
 const groups=route=>[...new Set(route.legs.map(l=>group(l.mode)))];
 const pointIds=route=>[...new Set([route.origin,...route.legs.flatMap(l=>[l.origin,...l.via,l.destination])])];
 function filterRoutes(data,state){
  const points=Object.fromEntries(data.points.map(p=>[p.id,p]));const q=text(state.query);
  return data.journeys.filter(r=>(state.basin==='all'||r.basin_ids.includes(state.basin))&&
   (state.mode==='all'||groups(r).includes(state.mode))&&(!state.transferOnly||groups(r).length>1||r.legs.some(l=>l.mode==='road_ferry'))&&
   (!q||text([r.name,r.summary,r.cargo,...pointIds(r).map(id=>points[id].name)].join(' ')).includes(q)));
 }
 const safeUrl=v=>/^https?:\/\//i.test(String(v))?String(v):'#';
 function searchPoints(data){
  const ids=new Set(data.journeys.flatMap(r=>r.legs.flatMap(l=>[l.origin,l.destination])));
  return data.points.filter(p=>ids.has(p.id)&&p.coordinate_kind==='settlement_center').sort((a,b)=>a.name.localeCompare(b.name,'ru'));
 }
 function pathsUrl(origin,destination,modes){
  const q=new URLSearchParams({origin,destination});modes.forEach(m=>q.append('mode',m));return '/api/atlas/paths?'+q;
 }
 return {esc,text,group,groups,pointIds,filterRoutes,safeUrl,searchPoints,pathsUrl};
})();
if(typeof module!=='undefined')module.exports=AtlasData;

if(typeof document!=='undefined'){
const {esc,text,group,groups,pointIds,filterRoutes,safeUrl,searchPoints,pathsUrl}=AtlasData;
const $=id=>document.getElementById(id);
const ICONS={
 road:'<path d="m4 10 2-6h12l2 6M3 10h18v8H3zM6 18v3m12-3v3M6 14h2m8 0h2"/>',
 winter:'<path d="M12 2v20M3.3 7l17.4 10M3.3 17 20.7 7M8 4l4 4 4-4M8 20l4-4 4 4"/>',
 rail:'<rect x="5" y="2" width="14" height="17" rx="4"/><path d="M5 10h14M8 5h8M8 19l-3 3m11-3 3 3M8 14h1m6 0h1"/>',
 river:'<path d="m3 13 9-4 9 4-3 6H6zM12 9V3m0 1h5v5M2 22q3-4 5 0 3-4 5 0 3-4 5 0 3-4 5 0"/>',
 air:'<path d="m3 10 7 2 5-9 3 1-3 10 5 3-1 2-7-2-4 4-2-1 2-5-6-3z"/>',
 map:'<path d="m3 6 6-3 6 3 6-3v15l-6 3-6-3-6 3zM9 3v15m6-12v15"/>',
 search:'<circle cx="10" cy="10" r="6"/><path d="m15 15 6 6"/>',
 fit:'<path d="M8 3H3v5m13-5h5v5M3 16v5h5m8 0h5v-5"/><circle cx="12" cy="12" r="3"/>',
 layers:'<path d="m12 3 10 5-10 5L2 8zM2 12l10 5 10-5M2 16l10 5 10-5"/>',
 info:'<circle cx="12" cy="12" r="9"/><path d="M12 11v6m0-10v1"/>',
 book:'<path d="M3 4h6a4 4 0 0 1 3 2 4 4 0 0 1 3-2h6v15h-6a4 4 0 0 0-3 2 4 4 0 0 0-3-2H3zM12 6v15"/>',
 external:'<path d="M14 3h7v7m0-7L10 14M10 3H3v18h18v-7"/>',
 download:'<path d="M12 3v12m-5-5 5 5 5-5M4 16v4h16v-4"/>',
 gauge:'<path d="M5 3h8v13H5zM9 6h4m-2 3h2m-4 3h4M2 20q3-4 5 0 3-4 5 0 3-4 5 0 3-4 5 0"/>'};
const icon=n=>`<svg class="icon" viewBox="0 0 24 24" aria-hidden="true">${ICONS[n]||ICONS.info}</svg>`;
const MODES={road:{name:'Автомобиль',color:'#bb7043',icon:'road'},winter:{name:'Зимник',color:'#9b7940',icon:'winter'},road_ferry:{name:'Авто + паром',color:'#bb7043',icon:'road'},rail:{name:'Железная дорога',color:'#68718f',icon:'rail'},river:{name:'Река',color:'#318eab',icon:'river'},sea:{name:'Морской участок',color:'#457caf',icon:'river'},river_sea:{name:'Река и море',color:'#457caf',icon:'river'},air:{name:'Авиация',color:'#9673a9',icon:'air'}};
const EVIDENCE={documented:'Опубликованная схема',service:'Направление услуги',assembled:'Собрано по участкам'};
let data,points,sources,basins,riversData,map,tileLayer,winterLayer,crossingLayer,forecastLayer;
let riverLayer,riverLabels,nodeLayer,gaugeLayer,pathLayer,regionLayer,boundaryLayer;
const state={tab:'routes',query:'',basin:'all',mode:'all',transferOnly:false,journeyId:null,gaugeId:null,pointId:null,crossingId:null,leg:null,lastJourneyId:null,search:null,searchModes:['road','rail','river','air'],reach:null};
const allJourneys=()=>[...data.journeys,...(state.search?.paths||[])];
const selected=()=>allJourneys().find(r=>r.id===state.journeyId);
const SEARCH_MODES=[['road','Авто'],['rail','Ж/д'],['river','Река'],['air','Авиация']];
const date=v=>v?String(v).split('-').reverse().join('.'):'дата не указана';
const number=v=>Number(v).toLocaleString('ru-RU',{maximumFractionDigits:2});
const chip=mode=>`<span class="mode-chip" style="--mode-color:${MODES[mode].color}">${icon(MODES[mode].icon)}${MODES[mode].name}</span>`;
const modes=r=>[...new Set(r.legs.map(l=>l.mode))];
function status(message){$('atlas-map-status').hidden=!message;$('atlas-map-status').textContent=message||'';}
function sourceLink(id,label='Источник'){const s=sources[id];return s?`<a class="stage-source" href="${esc(safeUrl(s.url))}" target="_blank" rel="noopener noreferrer">${esc(label)}${icon('external')}</a>`:'';}
function sourceItems(ids){return [...new Set(ids)].map(id=>{const s=sources[id];return `<div class="detail-source-item"><a href="${esc(safeUrl(s.url))}" target="_blank" rel="noopener noreferrer">${esc(s.title)}</a><small>${esc(s.publisher)}${s.published_at?' · '+date(s.published_at):''} · проверено ${date(s.checked_at)}</small>${s.note?`<p>${esc(s.note)}</p>`:''}</div>`;}).join('');}
function clearSelection(){state.journeyId=null;state.gaugeId=null;state.pointId=null;state.crossingId=null;state.leg=null;$('atlas-detail').scrollTop=0;}
function writeUrl(){
 const u=new URL(location.href);for(const k of ['route','gauge','point','basin','crossing'])u.searchParams.delete(k);
 if(forecastLayer){if(forecastLayer.days!==14)u.searchParams.set('days',forecastLayer.days);else u.searchParams.delete('days');if(forecastLayer.mode==='water')u.searchParams.set('forecast','water');else u.searchParams.delete('forecast');}
 for(const k of ['from','to','via'])u.searchParams.delete(k);
 if(state.search){u.searchParams.set('from',state.search.origin);u.searchParams.set('to',state.search.destination);if(state.search.groups.length<4)u.searchParams.set('via',state.search.groups.join(','));}
 if(state.journeyId&&!selected()?.search)u.searchParams.set('route',state.journeyId);
 if(state.gaugeId)u.searchParams.set('gauge',state.gaugeId);
 if(state.crossingId)u.searchParams.set('crossing',state.crossingId);
 if(state.pointId)u.searchParams.set('point',state.pointId);
 if(state.basin!=='all')u.searchParams.set('basin',state.basin);
 history.replaceState(null,'',u.pathname+u.search);
}
function renderTabs(){
 document.querySelectorAll('[data-tab]').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.tab===state.tab)));
 const labels={routes:['ВЫБЕРИТЕ ЦЕПОЧКУ ДОСТАВКИ','Пути доставки','Нажмите на путь: увидите начало, конец, участки и смену транспорта.'],points:['ОТПРАВЛЕНИЕ · ПЕРЕВАЛКА · ПОЛУЧЕНИЕ','Основные точки','Обзорные координаты населённых пунктов и входных узлов.'],gauges:['ЛЕНА · ЯНА · ИНДИГИРКА · КОЛЫМА · ОЛЕНЁК','Гидропосты','Выберите горизонт над картой. Цвет показывает ледовое окно или сигнал маловодья; подробности — при наведении.']};
 const [eyebrow,title,description]=labels[state.tab];$('list-eyebrow').textContent=eyebrow;$('list-title').textContent=title;$('list-description').textContent=description;
 $('path-search').hidden=state.tab!=='routes';$('catalogue-controls').hidden=state.tab==='routes'&&Boolean(state.search);
 $('transport-filters').hidden=state.tab!=='routes';$('transfer-filter-label').hidden=state.tab!=='routes';$('path-reset').hidden=!state.search;
 $('atlas-search').placeholder=state.tab==='routes'?'Откуда, куда или через какой пункт':state.tab==='gauges'?'Река, гидропост или код':'Населённый пункт или узел';
 $('sidebar-note').textContent=state.tab==='gauges'?'Лёд у поста не определяет допуск конкретной переправы.':'Проверяемые ссылки — в карточке каждого пути.';
}
function foundCard(r,i){
 const names=[r.origin,...r.legs.map(l=>l.destination)].map(p=>points[p].name);
 const open=r.transitions.filter(t=>!t.confirmed).length;
 const check=r.known_journey_id?'<span class="path-card-check ok">Готовый путь из справочника</span>':`<span class="path-card-check">${open?`Стыковок без подтверждения: ${open}`:'Все стыковки подтверждены'}</span>`;
 return `<button class="path-card ${state.journeyId===r.id?'selected':''}" data-route="${esc(r.id)}" aria-pressed="${state.journeyId===r.id}" aria-label="Показать вариант ${i+1}: ${esc(names.join(' → '))}"><span class="path-card-top"><span class="path-card-number">ВАРИАНТ ${String(i+1).padStart(2,'0')}</span><span class="path-card-evidence">${r.legs.length} ${r.legs.length===1?'участок':r.legs.length<5?'участка':'участков'}</span></span><strong>${esc(names[0])} → ${esc(names[names.length-1])}</strong><span class="path-card-via">${names.length>2?'Через '+esc(names.slice(1,-1).join(' · ')):'Без промежуточных пунктов'}</span><span class="path-card-modes">${modes(r).map(chip).join('')}</span>${check}</button>`;
}
function routeCard(r,i){
 const names=[r.origin,...r.legs.map(l=>l.destination)].map(p=>points[p].name);
 const via=[...new Set(r.legs.flatMap(l=>l.via))].map(id=>points[id].name);
 const summary=names.length>2?names.slice(1,-1).join(' · '):via.slice(0,3).join(' · ');
 return `<button class="path-card ${state.journeyId===r.id?'selected':''}" data-route="${esc(r.id)}" aria-pressed="${state.journeyId===r.id}" aria-label="Показать путь: ${esc(r.name)}"><span class="path-card-top"><span class="path-card-number">ПУТЬ ${String(i+1).padStart(2,'0')}</span><span class="path-card-evidence">${EVIDENCE[r.evidence]}</span></span><strong>${esc(points[r.origin].name)} → ${esc(points[r.destination].name)}</strong><span class="path-card-via">${summary?'Через '+esc(summary):esc(r.cargo)}</span><span class="path-card-modes">${modes(r).map(chip).join('')}</span></button>`;
}
function visiblePoints(){
 let ids=null;
 if(state.basin!=='all')ids=new Set(data.journeys.filter(r=>r.basin_ids.includes(state.basin)).flatMap(pointIds));
 return data.points.filter(p=>(!ids||ids.has(p.id))&&(!state.query||text(p.name+' '+p.role).includes(text(state.query))));
}
function visibleGauges(){return data.gauges.filter(g=>(state.basin==='all'||g.basin_id===state.basin)&&(!state.query||text(g.river+' '+g.name+' '+g.station_code).includes(text(state.query))));}
function renderList(){
 let html='',count=0;
 if(state.tab==='routes'&&state.search){
  const s=state.search,rows=s.paths;count=rows.length;
  const allowed=SEARCH_MODES.filter(([m])=>s.groups.includes(m)).map(([,n])=>n).join(', ');
  html=`<div class="found-summary"><strong>${esc(points[s.origin].name)} → ${esc(points[s.destination].name)}</strong>${rows.length?`Найдено вариантов: ${s.total}${s.total>rows.length?`, показаны ${rows.length} самых коротких`:''}. Транспорт: ${esc(allowed)}.`:''}</div>`+(rows.length?rows.map(foundCard).join(''):`<div class="empty"><strong>Путь не найден</strong>В справочнике нет цепочки из ${esc(points[s.origin].name)} в ${esc(points[s.destination].name)} с выбранным транспортом. Участки идут только в направлении завоза — попробуйте добавить вид транспорта или поменять пункты.</div>`);
  $('atlas-visible').textContent=count;$('atlas-list').innerHTML=html;return;
 }
 if(state.tab==='routes'){
  const rows=filterRoutes(data,state);count=rows.length;html=rows.map((r)=>routeCard(r,data.journeys.indexOf(r))).join('');
 }else if(state.tab==='points'){
  const rows=visiblePoints();count=rows.length;html=rows.map(p=>`<button class="point-card ${state.pointId===p.id?'selected':''}" data-point="${esc(p.id)}"><strong>${esc(p.name)}</strong><small>${esc(p.role)}</small></button>`).join('');
 }else{
  const rows=visibleGauges();count=rows.length;html=rows.map(g=>`<button class="point-card ${state.gaugeId===g.id?'selected':''}" data-gauge="${esc(g.id)}"><strong>${esc(g.river)} · ${esc(g.name)}</strong><small>Пост ${esc(g.station_code)} · ${esc(WinterAtlas.metric[g.variable])}<br>${esc(forecastLayer?.assessment(g).label||'Ожидаем прогноз')} · через ${forecastLayer?.days||14} дн.</small></button>`).join('');
 }
 $('atlas-visible').textContent=count;$('atlas-list').innerHTML=html||'<div class="empty"><strong>Ничего не найдено</strong>Измените бассейн, вид транспорта или поисковый запрос.</div>';
}
function welcome(){
 return `<div class="detail-inner welcome"><div class="eyebrow">КАК УСТРОЕНА ДОСТАВКА</div><div class="welcome-mark">${icon('map')}</div><h2>Один путь —<br>вся цепочка</h2><p>Выберите направление слева. На карте появятся начало и конец, промежуточные участки и места передачи груза.</p><button class="welcome-example" data-route="rail-yakutsk">${icon('rail')}Поезд → автомобиль → паром</button><button class="welcome-example" data-route="yana-water-winter">${icon('river')}Река → море → река → зимник</button><button class="welcome-example" data-route="air-white">${icon('air')}Авиадоставка из Якутска</button><button class="welcome-example" data-gauge="gauge-3219">${icon('winter')}Томмот · расчёт ледового окна</button><div class="welcome-counts"><div><strong>${data.basins.length}</strong><span>бассейнов с гидропостами</span></div><div><strong>${data.journeys.length}</strong><span>справочных путей</span></div></div><p>Лёд и проезд — в панели над картой. Наведите на гидропост или снежинку переправы: увидите наблюдения, прогноз и официальный статус.</p></div>`;
}
function transition(t){
 return `<div class="transition ${!t.cargo_transshipment?'geographic':''}"><strong>${esc(points[t.at].name)} · ${esc(t.title)}</strong>${esc(t.description)}${!t.confirmed?'<span class="unconfirmed">Технология этой стыковки требует подтверждения.</span>':''}<br>${sourceLink(t.source_ids[0])}</div>`;
}
function routeDetail(r){
 const transferCount=r.transitions.filter(t=>t.cargo_transshipment&&t.confirmed).length;
 const related=data.gauges.filter(g=>r.basin_ids.includes(g.basin_id));
 return `<div class="detail-inner"><div class="detail-header"><div><div class="detail-step-label">${r.search?'НАЙДЕННЫЙ ВАРИАНТ':'ВЫБРАННЫЙ ПУТЬ'}</div><h2>${esc(points[r.origin].name)} <span>→</span><br>${esc(points[r.destination].name)}</h2></div><button class="detail-close" data-clear aria-label="Закрыть путь">×</button></div><p class="detail-description">${esc(r.summary)}</p>${winterLayer?.routeStatus(r)||''}<div class="detail-tags">${modes(r).map(chip).join('')}</div><div class="detail-facts"><span>${r.legs.length} ${r.legs.length===1?'участок':r.legs.length<5?'участка':'участков'}</span><span>Перегрузок подтверждено: ${transferCount}</span><span>${EVIDENCE[r.evidence]}</span></div><h3>Как едет груз</h3><div class="route-timeline">${r.legs.map((l,i)=>`<article class="route-stage"><span class="stage-index">${i+1}</span><button class="stage-button ${state.leg===i?'active':''}" data-leg="${i}" style="--mode-color:${MODES[l.mode].color}" aria-pressed="${state.leg===i}" aria-label="Показать участок ${i+1}: ${esc(points[l.origin].name)} — ${esc(points[l.destination].name)}">${icon(MODES[l.mode].icon)}<span>${esc(points[l.origin].name)} → ${esc(points[l.destination].name)}</span></button><p>${esc(l.title)}</p>${l.via.length?`<p class="stage-via">Ориентиры: ${l.via.map(id=>esc(points[id].name)).join(' · ')}</p>`:''}${l.note?`<p>${esc(l.note)}</p>`:''}<p class="stage-geometry">${esc(l.geometry_notice)}</p>${sourceLink(l.source_ids[0])}${r.transitions.filter(t=>t.after_leg===i).map(transition).join('')}</article>`).join('')}<article class="route-stage"><span class="stage-index">${r.legs.length+1}</span><strong class="stage-button">${esc(points[r.destination].name)}</strong><p>Пункт назначения</p></article></div><div class="detail-actions"><button class="primary-button" data-fit>${icon('fit')}Весь путь</button>${r.search&&!r.known_journey_id?'':`<button class="quiet-button" id="atlas-download">${icon('download')}GeoJSON</button>`}</div>${r.search&&!r.known_journey_id?'<p class="detail-note">Вариант собран поиском из участков разных справочных путей. Смену транспорта в пунктах стыковки, сроки и стоимость нужно подтвердить у перевозчиков.</p>':''}<p class="detail-note">Точки — обзорные координаты. Пункт по пути не означает обязательную остановку или выгрузку. Доступность перевозки сегодня здесь не проверяется.</p><details><summary>Гидропосты бассейнов этого пути · ${related.length}</summary><p class="detail-note">Это связь по бассейну, а не подтверждение глубин каждого участка.</p>${related.map(g=>`<button class="gauge-link" data-gauge="${esc(g.id)}">${esc(g.river)} · ${esc(g.name)}<small>Пост ${esc(g.station_code)} · последнее значение ${date(g.last_date)}</small></button>`).join('')}</details><details><summary>Источники этого пути · ${r.source_ids.length}</summary>${sourceItems(r.source_ids)}</details></div>`;
}
function gaugeDetail(g){
 const archiveLink=sources[g.source_ids[0]].url;
 const flag={P:'Предварительное (P)',A:'Утверждённое (A)',archive:'Архив измерений',measured:'Сохранённое измерение'};
 return `<div class="detail-inner"><div class="detail-header"><div><div class="detail-step-label">ГИДРОПОСТ · ${esc(g.station_code)}</div><h2>${esc(g.river)}<br>${esc(g.name)}</h2></div><button class="detail-close" data-clear aria-label="Закрыть гидропост">×</button></div><p class="detail-description">${esc(g.scope_note)}</p>${forecastLayer?.card(g)||''}${winterLayer?.gaugeCard(g)||''}<details class="gauge-archive"><summary>Сохранённая выборка · ${esc(WinterAtlas.metric[g.variable])}</summary><dl class="gauge-metadata"><div><dt>Показатель</dt><dd>${esc(WinterAtlas.metric[g.variable])}</dd></div><div><dt>Первое значение</dt><dd>${date(g.first_date)}</dd></div><div><dt>Последнее значение</dt><dd>${date(g.last_date)}</dd></div><div><dt>Значение в эту дату</dt><dd>${number(g.last_value)} ${esc(g.units)}</dd></div><div><dt>Статус</dt><dd>${esc(flag[g.last_flag])}</dd></div><div><dt>Версия</dt><dd>${esc(g.version)}</dd></div><div><dt>Значений / пропусков</dt><dd>${number(g.records)} / ${number(g.missing_rows)}</dd></div></dl><p class="data-age-note">Выборка проверена ${date(g.checked_at)}. Это не новое измерение сегодня. Расход воды не является уровнем поста или глубиной судового хода.</p><a class="source-dialog-link" href="${esc(safeUrl(archiveLink))}" target="_blank" rel="noopener noreferrer">Источник сохранённой выборки ↗</a></details><div class="detail-actions">${state.lastJourneyId?'<button class="quiet-button" data-return-route>К пути</button>':''}</div><h3>Источники данных и координат</h3>${sourceItems(g.source_ids)}</div>`;
}
function crossingDetail(c){return `<div class="detail-inner"><div class="detail-header"><div><div class="detail-step-label">ЛЕДОВАЯ ПЕРЕПРАВА</div><h2>${esc(c.name)}</h2></div><button class="detail-close" data-clear aria-label="Закрыть переправу">×</button></div><p class="detail-description">${esc(c.notice)}</p>${winterLayer.crossingCard(c)}<h3>Посты поблизости</h3><p class="detail-note">Это отдельные посты наблюдений, не измерения на полосах переправы.</p>${c.reference_gauge_ids.map(id=>{const g=data.gauges.find(g=>g.id===id);return `<button class="gauge-link" data-gauge="${esc(id)}">${esc(g.river)} · ${esc(g.name)}</button>`;}).join('')}</div>`;}
function pointDetail(p){
 const paths=data.journeys.filter(r=>pointIds(r).includes(p.id));
 return `<div class="detail-inner"><div class="detail-header"><div><div class="detail-step-label">ТОЧКА ДОСТАВКИ</div><h2>${esc(p.name)}</h2></div><button class="detail-close" data-clear aria-label="Закрыть точку">×</button></div><p class="detail-description">${esc(p.role)}</p><p class="detail-note">${p.coordinate_kind==='geographic_reference'?'Географический ориентир; это не терминал.':'Координата центра населённого пункта. Точный склад, причал или аэропортовый терминал не выбран.'}</p><p>${`<a class="source-dialog-link" href="${esc(safeUrl(p.coordinate_source))}" target="_blank" rel="noopener noreferrer">Источник координат ↗</a>`}</p><h3>Пути через этот пункт</h3>${paths.length?paths.map(r=>`<button class="welcome-example" data-route="${esc(r.id)}">${icon(MODES[r.legs[0].mode].icon)}${esc(r.name)}</button>`).join(''):'<p class="detail-note">Пункт добавлен в справочник. Подтверждённую цепочку доставки для него ещё предстоит описать.</p>'}</div>`;
}
function renderDetail(){
 const r=selected(),g=data.gauges.find(g=>g.id===state.gaugeId),p=points[state.pointId],c=(data.crossings||[]).find(c=>c.id===state.crossingId);
 $('atlas-detail').innerHTML=r?routeDetail(r):g?gaugeDetail(g):c?crossingDetail(c):p?pointDetail(p):welcome();
 if(r){$('map-heading').textContent=points[r.origin].name+' → '+points[r.destination].name;$('map-subtitle').textContent=state.leg===null?'Вся цепочка · нажмите на участок в карточке':`Участок ${state.leg+1} из ${r.legs.length}`;}
 else if(g){$('map-heading').textContent=g.river+' · гидропост '+g.station_code;$('map-subtitle').textContent=g.name+' · прогноз на выбранную дату';}
 else if(c){$('map-heading').textContent=c.name;$('map-subtitle').textContent='Официальный статус переправы · '+winterLayer.load+' т';}
 else if(p){$('map-heading').textContent=p.name;$('map-subtitle').textContent='Обзорная точка доставки';}
 else{$('map-heading').textContent=state.basin==='all'?'Якутия и входные узлы':basins[state.basin].name;$('map-subtitle').textContent='Выберите путь слева или точку на карте';}
 const show=r?modes(r):['road','winter','rail','river','air'];
 $('atlas-legend').innerHTML=show.map(mode=>`<span class="legend-entry"><span class="legend-stroke" style="--mode-color:${MODES[mode].color}"></span>${MODES[mode].name}</span>`).join('');
}
function renderRiverLayer(){
 riverLayer.clearLayers();riverLabels.clearLayers();if(!riversData||!$('layer-rivers').checked)return;
 L.geoJSON(riversData,{pane:'rivers',onEachFeature:(f,l)=>l.bindTooltip(forecastLayer.mode==='water'?forecastLayer.riverTooltip(f.properties.name):'<strong>'+esc(f.properties.name)+'</strong><br>Статус всей реки не определяется.<br>Выберите конкретную переправу или гидропост.'),style:f=>({color:forecastLayer.mode==='water'?forecastLayer.river(f.properties.name).color:basins[f.properties.basin_id].color,weight:state.basin==='all'||f.properties.basin_id===state.basin?2:1,opacity:state.basin==='all'||f.properties.basin_id===state.basin?.72:.17})}).addTo(riverLayer);
 for(const f of riversData.features){
  if(state.basin!=='all'&&f.properties.basin_id!==state.basin)continue;
  const lines=f.geometry.type==='MultiLineString'?f.geometry.coordinates:[f.geometry.coordinates];const longest=[...lines].sort((a,b)=>b.length-a.length)[0];const p=longest[Math.floor(longest.length*.55)];
  L.marker([p[1],p[0]],{pane:'rivers',interactive:false,icon:L.divIcon({className:'river-label',html:esc(f.properties.name),iconSize:[100,16],iconAnchor:[50,8]})}).addTo(riverLabels);
 }
}
function renderPointLayer(){
 nodeLayer.clearLayers();if(!$('layer-points').checked)return;
 const r=selected();const used=new Set(r?pointIds(r):[]);const primary=new Set(['yakutsk','nizhny_bestyakh','berkakit','ust_kut','tiksi','nizhneyansk','ust_kuyga','belaya_gora','chokurdakh','chersky','olenek']);
 const pointFilter=state.basin==='all'?null:new Set(data.journeys.filter(r=>r.basin_ids.includes(state.basin)).flatMap(pointIds));
 for(const p of data.points){
  if(pointFilter&&!pointFilter.has(p.id)&&!used.has(p.id))continue;
  const active=used.has(p.id)||state.pointId===p.id;const label=active||primary.has(p.id)||map.getZoom()>=6;
  const offset=p.id==='yakutsk'?'style="left:-52px;top:-11px"':p.id==='nizhny_bestyakh'?'style="top:7px;left:8px"':'';
  const marker=L.marker([p.lat,p.lon],{title:p.name,keyboard:true,icon:L.divIcon({className:'atlas-node'+(active?' active':''),html:`<span class="atlas-node-dot"></span>${label?`<span class="atlas-node-label" ${offset}>${esc(p.name)}</span>`:''}`,iconSize:[8,8],iconAnchor:[4,4]})});
  marker.bindTooltip(`<strong>${esc(p.name)}</strong><br>${esc(p.role)}<br><small>Нажмите, чтобы открыть пути через пункт.</small>`);marker.on('click',()=>selectPoint(p.id));marker.addTo(nodeLayer);
 }
}
function renderGaugeLayer(){
 gaugeLayer.clearLayers();if(!$('layer-gauges').checked)return;
 for(const g of data.gauges){
  if(state.basin!=='all'&&g.basin_id!==state.basin&&g.id!==state.gaugeId)continue;
  const marker=L.marker([g.lat,g.lon],{title:g.river+' · '+g.name,zIndexOffset:500,icon:L.divIcon({className:'gauge-marker forecast-'+forecastLayer.assessment(g).status,html:icon('gauge'),iconSize:[24,24],iconAnchor:[12,12]})});
  marker.bindTooltip(forecastLayer.tooltip(g),{className:'winter-map-tooltip',opacity:1});marker.on('click',()=>selectGauge(g.id));marker.addTo(gaugeLayer);
 }
}
function renderPathLayer(){
 pathLayer.clearLayers();const r=selected();if(!r)return;
 r.legs.forEach((leg,i)=>{
  const latlngs=leg.geometry.coordinates.map(c=>[c[1],c[0]]);const active=state.leg===null||state.leg===i;
  L.polyline(latlngs,{color:'#fff',weight:active?9:5,opacity:active?.94:.3,interactive:false}).addTo(pathLayer);
  const lineColor=winterLayer.lineColor(leg)||MODES[leg.mode].color;
  const line=L.polyline(latlngs,{color:lineColor,weight:active?5:3,opacity:active?1:.35,dashArray:['winter','air','sea'].includes(leg.mode)?'8 6':null});
  const tooltip=`<strong>${i+1}. ${esc(leg.title)}</strong><br>${esc(points[leg.origin].name)} → ${esc(points[leg.destination].name)}<br>Примерная схема · нажмите для выбора участка${winterLayer.legTooltip(leg)}`;
  line.bindTooltip(tooltip);line.on('click',()=>selectLeg(i));line.addTo(pathLayer);
  L.polyline(latlngs,{color:'#000',opacity:0,weight:16,className:'route-hit-area'}).bindTooltip(tooltip).on('click',()=>selectLeg(i)).addTo(pathLayer);
  if(latlngs.length>=2){const m=Math.floor((latlngs.length-1)/2);const a=map.latLngToLayerPoint(latlngs[m]),b=map.latLngToLayerPoint(latlngs[m+1]);const angle=Math.atan2(b.y-a.y,b.x-a.x)*180/Math.PI;
   L.marker(latlngs[m],{interactive:false,icon:L.divIcon({className:'path-direction',html:`<span style="display:block;color:${MODES[leg.mode].color};font-size:23px;font-weight:700;transform:rotate(${angle}deg)">›</span>`,iconSize:[14,20],iconAnchor:[7,10]})}).addTo(pathLayer);
  }
 });
 const stops=[r.origin,...r.legs.map(l=>l.destination)];
 const badges=[];
 stops.forEach((id,i)=>{
  const p=points[id];const transfer=r.transitions.find(t=>t.at===id&&t.cargo_transshipment);
  const position=map.latLngToLayerPoint([p.lat,p.lon]);
  const offsets=[[0,0],[-32,-24],[32,24],[32,-24],[-32,24],[0,-48],[0,48]];
  const [dx,dy]=offsets.find(([x,y])=>badges.every(b=>Math.hypot(position.x+x-b.x,position.y+y-b.y)>29))||[32,24];
  badges.push({x:position.x+dx,y:position.y+dy});
  const leader=dx||dy?`<span class="stop-anchor"></span><span class="stop-leader" style="width:${Math.hypot(dx,dy)}px;transform:rotate(${Math.atan2(dy,dx)}rad)"></span>`:'';
  const marker=L.marker([p.lat,p.lon],{zIndexOffset:1000,title:`${i+1}. ${p.name}`,icon:L.divIcon({className:'stop-marker'+(transfer?' transfer':''),html:leader+`<span class="stop-badge" style="transform:translate(${dx}px,${dy}px)">${i+1}</span>`,iconSize:[23,23],iconAnchor:[11.5,11.5]})});
  marker.bindTooltip(`<strong>${i+1}. ${esc(p.name)}</strong><br>${i===0?'Начало пути':i===stops.length-1?'Пункт назначения':transfer?esc(transfer.title):'Переход между участками'}`);marker.on('click',()=>{if(i<r.legs.length)selectLeg(i);else fitSelected();});marker.addTo(pathLayer);
 });
}
function renderCrossingLayer(){
 crossingLayer.clearLayers();if(!$('layer-winter').checked)return;
 for(const c of data.crossings||[]){
  if(state.basin!=='all'&&state.basin!==c.basin_id)continue;
  const p=points[c.origin],a=winterLayer.assessment(c.id);
  L.marker([p.lat,p.lon],{title:'Переправа '+c.name,zIndexOffset:950,icon:L.divIcon({className:'crossing-pin '+a.status,html:icon('winter'),iconSize:[30,30],iconAnchor:[15,15]})}).bindTooltip(winterLayer.crossingTooltip(c),{className:'winter-map-tooltip',opacity:1}).on('click',()=>selectCrossing(c.id)).addTo(crossingLayer);
 }
}
function renderMap(){renderRiverLayer();renderPointLayer();renderGaugeLayer();renderCrossingLayer();renderPathLayer();}
function update(){renderTabs();renderList();renderDetail();renderMap();writeUrl();}
function fitBounds(values){map.stop();if(values.length)map.fitBounds(values,{padding:[70,65],maxZoom:9,animate:!matchMedia('(prefers-reduced-motion: reduce)').matches});}
function fitOverview(){
  const fs=riversData?.features.filter(f=>state.basin==='all'||f.properties.basin_id===state.basin)||[];
  const all=fs.flatMap(f=>(f.geometry.type==='MultiLineString'?f.geometry.coordinates:[f.geometry.coordinates]).flat()).map(c=>[c[1],c[0]]);
  const boundary=boundaryLayer.getBounds();
  if(state.basin==='all'&&boundary.isValid())all.push(boundary.getSouthWest(),boundary.getNorthEast());
  const ps=state.basin==='all'?data.points:visiblePoints();fitBounds([...all,...ps.map(p=>[p.lat,p.lon])]);
}
function fitSelected(){const r=selected();if(r){const legs=state.leg===null?r.legs:[r.legs[state.leg]];fitBounds(legs.flatMap(l=>l.geometry.coordinates.map(c=>[c[1],c[0]])));}else fitOverview();}
function mobileMap(){if(innerWidth<=660)$('map').scrollIntoView({block:'start',behavior:matchMedia('(prefers-reduced-motion: reduce)').matches?'auto':'smooth'});}
function selectRoute(id){
 const r=allJourneys().find(r=>r.id===id);if(!r)return;
 if(!r.search&&state.search){state.search=null;syncControls();}
 if(!r.search&&!filterRoutes(data,state).some(j=>j.id===id)){state.basin='all';state.mode='all';state.query='';state.transferOnly=false;syncControls();}
 clearSelection();state.journeyId=id;state.lastJourneyId=id;state.tab='routes';update();
 document.querySelector('.path-card.selected')?.scrollIntoView({block:'nearest'});
 fitSelected();mobileMap();
}
function selectLeg(i){const r=selected();if(!r||i<0||i>=r.legs.length)return;state.leg=state.leg===i?null:i;renderDetail();renderPathLayer();fitSelected();mobileMap();}
function selectPoint(id){if(!points[id])return;clearSelection();state.pointId=id;state.tab='points';state.query='';syncControls();update();map.stop().setView([points[id].lat,points[id].lon],8,{animate:false});mobileMap();}
function selectCrossing(id){const c=(data.crossings||[]).find(c=>c.id===id);if(!c)return;clearSelection();state.crossingId=id;state.tab='gauges';state.query='';state.basin=c.basin_id;syncControls();update();fitBounds([points[c.origin],points[c.destination]].map(p=>[p.lat,p.lon]));mobileMap();}
function selectGauge(id){const g=data.gauges.find(g=>g.id===id);if(!g)return;clearSelection();state.gaugeId=id;state.tab='gauges';state.query='';state.basin=g.basin_id;$('layer-gauges').checked=true;syncControls();update();map.stop().setView([g.lat,g.lon],7,{animate:false});mobileMap();}
function syncControls(){
 $('atlas-search').value=state.query;$('atlas-basin').value=state.basin;$('transfer-filter').checked=state.transferOnly;
 document.querySelectorAll('[data-mode]').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.mode===state.mode)));
 document.querySelectorAll('[data-search-mode]').forEach(b=>b.setAttribute('aria-pressed',String(state.searchModes.includes(b.dataset.searchMode))));
 if(state.search){$('path-from').value=state.search.origin;$('path-to').value=state.search.destination;}
}
function hint(message,kind='warn'){const h=$('path-hint');h.hidden=!message;h.textContent=message||'';h.className='path-hint'+(kind==='info'?' info':'');}
function renderSearchOptions(preferTo){
 const r=state.reach,from=$('path-from'),to=$('path-to');if(!r)return;
 const name=id=>points[id].name,current=from.value,ids=r.points;
 const origins=ids.filter(id=>Object.keys(r.reach[id]||{}).length),closed=ids.filter(id=>!origins.includes(id));
 const opt=(id,label,disabled)=>`<option value="${esc(id)}"${disabled?' disabled':''}>${esc(label)}</option>`;
 from.innerHTML=`<optgroup label="Есть пути отсюда">${origins.map(id=>opt(id,name(id))).join('')}</optgroup>`+(closed.length?`<optgroup label="Нет путей отсюда в справочнике">${closed.map(id=>opt(id,name(id),true)).join('')}</optgroup>`:'');
 from.value=origins.includes(current)?current:(origins[0]||'');
 const o=from.value,row=r.reach[o]||{},targets=ids.filter(id=>row[id]),rest=ids.filter(id=>id!==o&&!row[id]);
 const want=preferTo||to.value;
 to.innerHTML=targets.length?`<optgroup label="Есть путь">${targets.map(id=>opt(id,`${name(id)} (${row[id]})`)).join('')}</optgroup>`+(rest.length?`<optgroup label="Нет пути в справочнике">${rest.map(id=>opt(id,name(id),true)).join('')}</optgroup>`:''):'<option value="">Нет доступных пунктов</option>';
 to.value=targets.includes(want)?want:(targets[0]||'');
 $('path-find').disabled=!targets.length;
 if(!state.searchModes.length)hint('Выберите хотя бы один вид транспорта.');
 else if(!origins.length)hint('С выбранным транспортом в справочнике нет ни одного пути. Добавьте вид транспорта.');
 else if(preferTo&&!targets.includes(preferTo))hint(`Из пункта «${name(o)}» в «${name(preferTo)}» пути в справочнике нет: участки идут только в направлении завоза. Выбран первый доступный пункт назначения.`);
 else hint('');
}
let reachRequest=0;
async function loadReach(){
 const ticket=++reachRequest,q=new URLSearchParams();state.searchModes.forEach(m=>q.append('mode',m));
 if(!state.searchModes.length){state.reach={points:state.reach?.points||[],reach:{}};renderSearchOptions();return;}
 try{const response=await fetch('/api/atlas/reach?'+q);if(!response.ok)throw Error(response.status);const result=await response.json();if(ticket!==reachRequest)return;state.reach=result;renderSearchOptions();}
 catch(error){if(ticket!==reachRequest)return;console.error(error);hint('Не удалось загрузить список доступных пунктов. Обновите страницу.');}
}
async function runSearch(origin,destination){
 const b=$('path-find');
 if(!origin||!destination){hint('Выберите пункт отправления и пункт назначения.');return;}
 if(origin===destination){hint('Пункт отправления и пункт назначения совпадают. Выберите разные пункты.');return;}
 if(!state.searchModes.length){hint('Выберите хотя бы один вид транспорта.');return;}
 b.disabled=true;hint('Ищем пути…','info');
 try{
  const response=await fetch(pathsUrl(origin,destination,state.searchModes));if(!response.ok)throw Object.assign(Error(response.status),{status:response.status});
  const result=await response.json();
  clearSelection();state.tab='routes';state.query='';state.search=result;
  if(result.paths.length){state.journeyId=result.paths[0].id;state.lastJourneyId=result.paths[0].id;}
  syncControls();update();
  if(result.paths.length){hint('');fitSelected();mobileMap();}else{hint(`Из пункта «${points[origin].name}» в «${points[destination].name}» пути в справочнике нет.`);fitOverview();}
 }catch(error){console.error(error);hint(error.status===400?'Такой пункт нельзя выбрать для поиска.':'Не удалось выполнить поиск. Проверьте, что сервер карты запущен, и повторите.');}
 finally{b.disabled=!$('path-to').value;}
}
function resetSearch(){clearSelection();state.search=null;syncControls();update();fitOverview();}
function switchTab(tab){if(!['routes','points','gauges'].includes(tab))return;clearSelection();state.tab=tab;state.query='';syncControls();update();fitOverview();}
function filterChanged(){
 const r=selected();if(r&&!r.search&&!filterRoutes(data,state).some(j=>j.id===r.id))clearSelection();
 renderList();renderDetail();renderMap();writeUrl();
}
function initMap(){
 map=L.map('map',{zoomAnimation:false,zoomControl:false,minZoom:2,maxZoom:12,zoomSnap:.25,worldCopyJump:true}).setView([65,133],4);
  map.createPane('base');map.getPane('base').style.zIndex=150;map.createPane('rivers');map.getPane('rivers').style.zIndex=220;
  map.createPane('boundary').style.zIndex=185;
  boundaryLayer=L.geoJSON(null,{pane:'boundary',interactive:false,style:{stroke:true,fill:false,color:'#78607c',weight:2,opacity:.9}});
 L.control.zoom({position:'topright'}).addTo(map);map.attributionControl.setPrefix(false);
 map.attributionControl.addAttribution('<a href="https://www.naturalearthdata.com/">Natural Earth</a> · <a href="https://www.geonames.org/">GeoNames</a> · <a href="https://www.openstreetmap.org/copyright">OSM contributors</a>');
 riverLayer=L.layerGroup().addTo(map);riverLabels=L.layerGroup().addTo(map);nodeLayer=L.layerGroup().addTo(map);gaugeLayer=L.layerGroup().addTo(map);pathLayer=L.layerGroup().addTo(map);crossingLayer=L.layerGroup().addTo(map);regionLayer=L.layerGroup().addTo(map);
 L.marker([66.5,133],{interactive:false,icon:L.divIcon({className:'region-label',html:'РЕСПУБЛИКА САХА<br>(ЯКУТИЯ)',iconSize:[245,40],iconAnchor:[120,20]})}).addTo(regionLayer);
 map.on('zoomend',()=>{if(data){renderPointLayer();renderPathLayer();}});new ResizeObserver(()=>map.invalidateSize()).observe($('map'));
 const resizeHeader=()=>document.documentElement.style.setProperty('--atlas-offset',Array.from(document.querySelectorAll('.atlas-header,.atlas-toolbar,.winter-toolbar,.gauge-forecast-toolbar')).reduce((n,el)=>n+el.offsetHeight,0)+'px');
 const observer=new ResizeObserver(resizeHeader);for(const el of document.querySelectorAll('.atlas-header,.atlas-toolbar,.winter-toolbar,.gauge-forecast-toolbar'))observer.observe(el);resizeHeader();
}
function renderForecast(){
 if(!forecastLayer)return;
 forecastLayer.paintControls();renderList();renderGaugeLayer();renderRiverLayer();
 document.querySelectorAll('[data-gauge-forecast]').forEach(el=>{const g=data.gauges.find(g=>g.id===el.dataset.gaugeForecast);if(g)el.outerHTML=forecastLayer.card(g);});
}
function installEvents(){
 $('gauge-forecast-days').addEventListener('change',()=>{
  const days=Number($('gauge-forecast-days').value);
  if(!Number.isInteger(days)||days<1||days>30){$('gauge-forecast-days').value=forecastLayer.days;return;}
  forecastLayer.days=winterLayer.days=days;writeUrl();renderForecast();
  winterLayer.refresh();forecastLayer.refresh();
 });
 $('gauge-forecast-mode').addEventListener('change',()=>{forecastLayer.mode=$('gauge-forecast-mode').value;writeUrl();renderForecast();});
 $('path-search').addEventListener('submit',e=>{e.preventDefault();runSearch($('path-from').value,$('path-to').value);});
 $('path-swap').addEventListener('click',()=>{
  const a=$('path-from').value,b=$('path-to').value;if(!a||!b)return;
  if(!Object.keys(state.reach?.reach[b]||{}).length){hint(`Из пункта «${points[b].name}» в справочнике нет исходящих путей: участки идут только в направлении завоза.`);return;}
  $('path-from').value=b;renderSearchOptions(a);
 });
 $('path-from').addEventListener('change',()=>{hint('');renderSearchOptions();});
 $('path-to').addEventListener('change',()=>hint(''));
 $('path-reset').addEventListener('click',resetSearch);
 $('path-modes').addEventListener('click',e=>{const b=e.target.closest('[data-search-mode]');if(!b)return;const m=b.dataset.searchMode;state.searchModes=state.searchModes.includes(m)?state.searchModes.filter(x=>x!==m):[...state.searchModes,m];syncControls();loadReach();});
 $('atlas-home').addEventListener('click',()=>{clearSelection();state.search=null;state.basin='all';state.query='';state.mode='all';state.transferOnly=false;syncControls();update();fitOverview();});
 document.querySelectorAll('[data-tab]').forEach(b=>b.addEventListener('click',()=>switchTab(b.dataset.tab)));
 $('atlas-basin').addEventListener('change',()=>{state.basin=$('atlas-basin').value;clearSelection();filterChanged();fitOverview();});
 $('atlas-search').addEventListener('input',()=>{state.query=$('atlas-search').value;filterChanged();});
 $('transfer-filter').addEventListener('change',()=>{state.transferOnly=$('transfer-filter').checked;filterChanged();});
 $('transport-filters').addEventListener('click',e=>{const b=e.target.closest('[data-mode]');if(!b)return;state.mode=b.dataset.mode;syncControls();filterChanged();});
 $('atlas-list').addEventListener('click',e=>{const r=e.target.closest('[data-route]'),g=e.target.closest('[data-gauge]'),p=e.target.closest('[data-point]');if(r)selectRoute(r.dataset.route);else if(g)selectGauge(g.dataset.gauge);else if(p)selectPoint(p.dataset.point);});
 $('atlas-detail').addEventListener('click',async e=>{
  const r=e.target.closest('[data-route]'),g=e.target.closest('[data-gauge]'),l=e.target.closest('[data-leg]'),c=e.target.closest('[data-crossing]');
  if(r)selectRoute(r.dataset.route);else if(g)selectGauge(g.dataset.gauge);else if(l)selectLeg(Number(l.dataset.leg));else if(c)selectCrossing(c.dataset.crossing);
  else if(e.target.closest('[data-clear]')){clearSelection();update();fitOverview();}
  else if(e.target.closest('[data-fit]')){state.leg=null;renderDetail();renderPathLayer();fitSelected();}
  else if(e.target.closest('[data-return-route]'))selectRoute(state.lastJourneyId);
  else if(e.target.closest('#atlas-download')){
   const route=selected();if(!route)return;const b=$('atlas-download');b.disabled=true;
   try{const id=route.known_journey_id||route.id;const response=await fetch(`/api/atlas/journeys/${encodeURIComponent(id)}.geojson`);if(!response.ok)throw Error(response.status);const url=URL.createObjectURL(await response.blob());const a=document.createElement('a');a.href=url;a.download=id+'.geojson';a.click();setTimeout(()=>URL.revokeObjectURL(url),2000);}catch(error){status('Не удалось скачать путь. Повторите попытку.');}finally{if(b.isConnected)b.disabled=false;}
  }
 });
 $('atlas-fit').addEventListener('click',()=>{state.leg=null;renderDetail();renderPathLayer();fitSelected();});
  $('atlas-overview').addEventListener('click',()=>{clearSelection();update();fitOverview();});
  $('layer-boundary').addEventListener('change',e=>{
   if(e.target.checked)boundaryLayer.addTo(map);else boundaryLayer.remove();
  });
 for(const id of ['layer-rivers','layer-points','layer-gauges','layer-winter'])$(id).addEventListener('change',renderMap);
 $('atlas-tiles').addEventListener('click',()=>{
  const b=$('atlas-tiles');if(tileLayer){map.removeLayer(tileLayer);tileLayer=null;b.setAttribute('aria-pressed','false');b.setAttribute('aria-label','Включить подробную карту OpenStreetMap');status('');return;}
  tileLayer=L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png',{maxZoom:12,attribution:'© <a href="https://www.openstreetmap.org/copyright">OpenStreetMap contributors</a>'}).addTo(map);b.setAttribute('aria-pressed','true');b.setAttribute('aria-label','Выключить подробную карту OpenStreetMap');tileLayer.on('tileerror',()=>status('Подробная карта недоступна. Речная сеть и пути сохранены.'));
 });
 $('winter-load').addEventListener('change',()=>{const value=Number($('winter-load').value);if(!Number.isFinite(value)||value<=0||value>100){$('winter-load').value=winterLayer.load;return;}winterLayer.load=value;winterLayer.degraded=true;renderForecast();winterLayer.repaintCards();renderCrossingLayer();renderPathLayer();winterLayer.refresh();});
 $('winter-refresh').addEventListener('click',async()=>{const b=$('winter-refresh');b.disabled=true;try{const responses=await Promise.all([fetch('/api/winter/refresh',{method:'POST'}),fetch('/api/gauge-water/refresh',{method:'POST'})]);if(responses.some(r=>!r.ok))throw Error('refresh failed');await Promise.all([winterLayer.refresh(),forecastLayer.refresh()]);setTimeout(()=>{winterLayer.refresh();forecastLayer.refresh();},5000);}catch(error){winterLayer.degraded=true;forecastLayer.degraded=true;winterLayer.paintStatus();winterLayer.onChange();}finally{b.disabled=Boolean(winterLayer.data?.updating||forecastLayer.data?.updating);}});
 $('winter-southwest').addEventListener('click',()=>{clearSelection();state.tab='gauges';state.query='';state.basin='lena';syncControls();update();fitBounds(data.gauges.filter(g=>g.basin_id==='lena'&&g.lat<64).map(g=>[g.lat,g.lon]));mobileMap();});
 $('winter-crossings').addEventListener('click',()=>{const c=data.crossings?.[0];if(c)selectCrossing(c.id);});
 $('atlas-sources').addEventListener('click',()=>$('atlas-source-dialog').showModal());$('atlas-close-dialog').addEventListener('click',()=>$('atlas-source-dialog').close());
 $('atlas-source-dialog').addEventListener('click',e=>{if(e.target===e.currentTarget){const r=e.target.getBoundingClientRect();if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom)e.target.close();}});
}
async function startAtlas(){
 document.querySelectorAll('[data-icon]').forEach(e=>e.innerHTML=icon(e.dataset.icon));initMap();
 try{
  const response=await fetch('/api/atlas');if(!response.ok)throw Error(response.status);data=await response.json();
  winterLayer=new WinterAtlas.Layer({catalogue:()=>data,onChange:()=>{winterLayer.repaintCards();renderForecast();renderCrossingLayer();renderPathLayer();}});
  forecastLayer=new GaugeForecast.Layer({catalogue:()=>data,winter:winterLayer,onChange:renderForecast});
  const settings=new URLSearchParams(location.search),days=Number(settings.get('days'));
  if(Number.isInteger(days)&&days>=1&&days<=30)forecastLayer.days=winterLayer.days=days;
  if(settings.get('forecast')==='water')forecastLayer.mode='water';
  $('gauge-forecast-days').value=forecastLayer.days;$('gauge-forecast-mode').value=forecastLayer.mode;
  points=Object.fromEntries(data.points.map(p=>[p.id,p]));sources=Object.fromEntries(data.sources.map(s=>[s.id,s]));basins=Object.fromEntries(data.basins.map(b=>[b.id,b]));
  $('routes-total').textContent=data.journeys.length;$('points-total').textContent=data.points.length;$('gauges-total').textContent=data.gauges.length;
  $('atlas-basin').innerHTML='<option value="all">Вся Якутия</option>'+data.basins.map(b=>`<option value="${esc(b.id)}">${esc(b.name)}</option>`).join('');
  $('transport-filters').innerHTML=[['all','Все'],['road','Авто'],['rail','Ж/д'],['river','Река'],['air','Авиация']].map(([id,label])=>`<button data-mode="${id}" aria-pressed="${id==='all'}">${id==='all'?'':icon(id)}${label}</button>`).join('');
  $('atlas-source-list').innerHTML=sourceItems(data.sources.map(s=>s.id));
  const options=searchPoints(data).map(p=>`<option value="${esc(p.id)}">${esc(p.name)}</option>`).join('');
  $('path-from').innerHTML=options;$('path-to').innerHTML=options;
  $('path-modes').innerHTML=SEARCH_MODES.map(([id,label])=>`<button type="button" data-search-mode="${id}" aria-pressed="true">${icon(id)}${label}</button>`).join('');
  installEvents();const query=new URLSearchParams(location.search);if(basins[query.get('basin')])state.basin=query.get('basin');syncControls();update();
   const [land,rivers,boundary]=await Promise.allSettled([
    fetch('/assets/land.geojson').then(r=>r.json()),
    fetch('/assets/yakutia-rivers.geojson').then(r=>r.json()),
    fetch('/assets/yakutia-boundary.geojson').then(r=>{if(!r.ok)throw Error(r.status);return r.json();})
   ]);
   if(land.status==='fulfilled')L.geoJSON(land.value,{pane:'base',interactive:false,style:{fillColor:'#f2f5e9',fillOpacity:1,color:'#b9cbb9',weight:1}}).addTo(map);
   if(rivers.status==='fulfilled')riversData=rivers.value;
   if(boundary.status==='fulfilled'){
    boundaryLayer.addData(boundary.value);
    $('layer-boundary').disabled=false;
    if($('layer-boundary').checked)boundaryLayer.addTo(map);
   }
   const missing=[rivers.status==='rejected'?'реки':null,boundary.status==='rejected'?'граница Якутии':null].filter(Boolean);
   if(missing.length)status(`Не загрузились слои: ${missing.join(', ')}. Схемы путей доступны.`);
  renderRiverLayer();
  const r=query.get('route'),g=query.get('gauge'),p=query.get('point'),c=query.get('crossing'),from=query.get('from'),to=query.get('to');
  const via=(query.get('via')||'').split(',').filter(m=>SEARCH_MODES.some(([id])=>id===m));if(via.length)state.searchModes=via;
  await loadReach();if(!points[from]&&points.berkakit){$('path-from').value='berkakit';renderSearchOptions('olenek');}
  if(points[from]&&points[to]){$('path-from').value=from;renderSearchOptions(to);if($('path-from').value===from&&$('path-to').value===to)await runSearch(from,to);}
  else if(data.journeys.some(x=>x.id===r))selectRoute(r);else if(data.gauges.some(x=>x.id===g))selectGauge(g);else if((data.crossings||[]).some(x=>x.id===c))selectCrossing(c);else if(points[p])selectPoint(p);else fitOverview();
  winterLayer.refresh();forecastLayer.refresh();setInterval(()=>{if(!document.hidden){winterLayer.refresh();forecastLayer.refresh();}},60000);
 }catch(error){console.error(error);$('atlas-list').innerHTML='<div class="empty"><strong>Не удалось загрузить пути</strong>Обновите страницу после запуска сервера карты.</div>';$('atlas-detail').innerHTML='<div class="empty">Каталог путей недоступен.</div>';status('Данные карты недоступны. Обновите страницу.');}
}
startAtlas();
}
