'use strict';
const ICONS={map:'<path d="m3 6 6-3 6 3 6-3v15l-6 3-6-3-6 3z"/><path d="M9 3v15m6-12v15"/>',book:'<path d="M3 4h6a4 4 0 0 1 3 2 4 4 0 0 1 3-2h6v15h-6a4 4 0 0 0-3 2 4 4 0 0 0-3-2H3z"/><path d="M12 6v15"/>',download:'<path d="M12 3v12m-5-5 5 5 5-5M4 16v4h16v-4"/>',layers:'<path d="m12 3 10 5-10 5L2 8zM2 12l10 5 10-5M2 16l10 5 10-5"/>',search:'<circle cx="10" cy="10" r="6"/><path d="m15 15 6 6"/>',info:'<circle cx="12" cy="12" r="9"/><path d="M12 11v6m0-10v1"/>',focus:'<path d="M8 3H3v5m13-5h5v5M3 16v5h5m8 0h5v-5"/><circle cx="12" cy="12" r="4"/>',water:'<path d="m5 10 7-3 7 3-2 7H7zM12 7V2m0 1h5v4M2 20q3-4 5 0 3-4 5 0 3-4 5 0 3-4 5 0"/>',winter:'<path d="M3 15V8h12v10H3zm12-5h4l3 5v3h-7M6 4v4m-2-2h4"/><circle cx="7" cy="18" r="2"/><circle cx="18" cy="18" r="2"/>',air:'<path d="m3 10 8 2 8-8q3-2 2 2l-7 9 2 6-3 1-3-6-6-3z"/>',rail:'<rect x="5" y="2" width="14" height="16" rx="4"/><path d="M5 10h14m-7-8v8M7 22l3-4m7 4-3-4"/><circle cx="9" cy="14" r="1"/><circle cx="15" cy="14" r="1"/>',road:'<path d="M4 15V8h11v10H4m11-7h4l3 4v3h-7"/><circle cx="7" cy="18" r="2"/><circle cx="18" cy="18" r="2"/>',external:'<path d="M14 3h7v7m0-7L10 14m0-10H4v16h16v-6"/>'};
const MODES={water:{name:'Вода',color:'#147fa5'},winter:{name:'Зимник',color:'#bd7526'},air:{name:'Авиация',color:'#8860b9'},rail:{name:'Ж/д',color:'#52647e'},road:{name:'Авто и переправа',color:'#3c926a'}};
const EVIDENCE={documented:'Схема опубликована',service:'Направление услуги',candidate:'Требует проверки'};
const $=id=>document.getElementById(id);
const esc=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const icon=name=>`<svg class="icon" viewBox="0 0 24 24" aria-hidden="true">${ICONS[name]||ICONS.map}</svg>`;
const date=value=>value?new Date(`${value}T12:00:00`).toLocaleDateString('ru-RU'):'дата публикации не установлена';
let network,points,sources,map,lineLayers=new Map(),nodeLayers=new Map(),activeMode='all',selectedId=null,visible=[],tileLayer=null;
let weather,navigation;
const showDialog=()=>{$('sources-dialog').showModal();};
function installIcons(){document.querySelectorAll('[data-icon]').forEach(el=>{el.innerHTML=icon(el.dataset.icon);});}
function renderFilters(){
 $('mode-filters').innerHTML=`<button class="filter-chip" data-mode="all" aria-pressed="${activeMode==='all'}">Все</button>`+Object.entries(MODES).map(([id,m])=>`<button class="filter-chip" data-mode="${id}" aria-pressed="${activeMode===id}">${icon(id)}${m.name}</button>`).join('');
 $('mode-filters').querySelectorAll('button').forEach(button=>button.addEventListener('click',()=>{activeMode=button.dataset.mode;$('mode-filters').querySelectorAll('button').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.mode===activeMode)));filterRoutes();}));
}
function filterRoutes(){
 const query=$('search').value.toLocaleLowerCase('ru').trim();
 visible=network.routes.filter(r=>(activeMode==='all'||r.mode===activeMode)&&($('basin').value==='all'||(r.basins||[]).includes($('basin').value))&&(!weather||weather.matches(r.id))&&(!navigation||navigation.matches(r.id))&&($('evidence').value==='all'||r.evidence===$('evidence').value)&&[r.title,r.operator,points[r.origin].name,points[r.destination].name,...r.via].join(' ').toLocaleLowerCase('ru').includes(query));
 if(!visible.some(r=>r.id===selectedId))selectedId=visible[0]?.id??null;
 renderList();renderMap();renderDetail();
}
function renderList(){
 $('visible-count').textContent=visible.length;
 $('route-list').innerHTML=visible.length?visible.map(r=>`<button class="route-card ${r.id===selectedId?'selected':''}" data-route="${r.id}" aria-pressed="${r.id===selectedId}" style="--mode-color:${MODES[r.mode].color}"><span class="route-card-top"><span class="mode-tag">${icon(r.mode)}${MODES[r.mode].name}</span><span class="evidence-tag ${r.evidence}">${r.evidence==='candidate'?'Проверить':r.evidence==='service'?'Услуга':'Есть источник'}</span></span><span class="route-names"><span>${esc(points[r.origin].name)}</span><span class="route-destination"><i class="mini-line"></i>${esc(points[r.destination].name)}</span></span><span class="route-card-sub">${esc(r.title)}</span>${navigation?navigation.badge(r.id):''}${weather?weather.badge(r.id):''}</button>`).join(''):'<div class="empty-state"><strong>Связи не найдены</strong>Измените запрос или сбросьте фильтры.</div>';
 $('route-list').querySelectorAll('[data-route]').forEach(button=>button.addEventListener('click',()=>selectRoute(button.dataset.route,true)));
}
function selectRoute(id,zoom=false){
 if(!visible.some(r=>r.id===id))return;
 selectedId=id;if(navigation)navigation.setRoute(id);renderList();renderMap();renderDetail();
 if(zoom){const route=network.routes.find(r=>r.id===id);map.fitBounds([latlng(route.origin),latlng(route.destination)],{padding:[65,70],maxZoom:7,animate:!matchMedia('(prefers-reduced-motion: reduce)').matches});}
}
function selectNavigationRoute(id){
 if(!visible.some(r=>r.id===id)){
  activeMode='all';$('search').value='';$('basin').value='all';$('evidence').value='all';$('weather-filter').value='all';$('nav-filter').value='all';renderFilters();filterRoutes();
 }
 selectRoute(id,true);
}
function latlng(id){return [points[id].lat,points[id].lon];}
function fitVisible(){const ids=new Set(visible.flatMap(r=>[r.origin,r.destination]));if(ids.size)map.fitBounds([...ids].map(latlng),{padding:[65,70],maxZoom:6,animate:false});}
function renderMap(){
 const shown=new Set(visible.map(r=>r.id));
 for(const r of network.routes){
  const line=lineLayers.get(r.id);if(!line)continue;
  if(shown.has(r.id)){if(!map.hasLayer(line))line.addTo(map);line.setStyle({color:($('route-layer').value==='navigation'?navigation?.color(r.id):$('route-layer').value==='weather'?weather?.color(r.id):null)||(r.evidence==='candidate'?'#899ba6':MODES[r.mode].color),weight:r.id===selectedId?4:2,opacity:r.id===selectedId?1:.55,dashArray:r.evidence==='candidate'?'3 8':'7 5'});if(r.id===selectedId)line.bringToFront();}
  else line.remove();
 }
 const ids=new Set(visible.flatMap(r=>[r.origin,r.destination]));
 const selected=network.routes.find(r=>r.id===selectedId);
 for(const [id,node] of nodeLayers){if(ids.has(id)){if(!map.hasLayer(node))node.addTo(map);const selectedNode=selected&&(id===selected.origin||id===selected.destination);node.getElement()?.classList.toggle('node-selected',Boolean(selectedNode));node.getElement()?.classList.toggle('node-muted-label',map.getZoom()<6&&!selectedNode&&ids.size>8);}else node.remove();}
 if(weather)weather.renderPoints(visible);
 if(navigation){navigation.setRoute(selectedId);$('map-legend').innerHTML=$('route-layer').value==='navigation'?navigation.legend():Object.entries(MODES).map(([,m])=>`<span class="legend-item" style="--mode-color:${m.color}"><i class="legend-line"></i>${m.name}</span>`).join('');}
}
function renderDetail(){
 const r=network.routes.find(r=>r.id===selectedId);
 if(!r){$('route-detail').innerHTML='<div class="detail-placeholder">'+icon('search')+'<div><h2>Нет связей по этому запросу</h2><p>Сбросьте фильтры, чтобы вернуться к сети.</p></div></div>';return;}
 const source=sources[r.source_ids[0]];
 $('route-detail').innerHTML=`<div class="detail-top"><div><span class="mode-tag" style="--mode-color:${MODES[r.mode].color}">${icon(r.mode)}${MODES[r.mode].name}</span><h2>${esc(points[r.origin].name)} / ${esc(points[r.destination].name)}</h2></div><span class="detail-evidence ${r.evidence}">${EVIDENCE[r.evidence]}</span></div><p class="detail-description">${esc(r.description)}</p><div class="detail-grid"><div class="detail-field"><span>Перевозчик / организатор</span><strong>${esc(r.operator)}</strong></div><div class="detail-field"><span>Сезон и доступность</span><strong>${esc(r.season)}</strong></div><div class="detail-field"><span>Сроки, стоимость, ёмкости</span><strong>Данные не загружены</strong></div></div><div class="detail-bottom"><span>Проверено ${date(r.checked_at||network.checked_at)} · Схематичная геометрия</span><a class="source-link" href="${esc(source.url)}" target="_blank" rel="noopener noreferrer">${icon('external')}Открыть источник</a></div>${navigation?navigation.detail(r):''}${weather?weather.detail(r):''}`;
}
function renderSources(){
 $('sources-list').innerHTML=network.sources.map(s=>`<div class="source-item"><a href="${esc(s.url)}" target="_blank" rel="noopener noreferrer">${esc(s.title)}</a><small>${esc(s.publisher)} · ${s.effective_from?'тариф с '+date(s.effective_from):date(s.published_at)}</small></div>`).join('');
}
async function addGeography(){
 for(const [path,style] of [['land',{color:'#bacfce',weight:1,fillColor:'#f1f5ed',fillOpacity:1}],['rivers',{color:'#a7cdd8',weight:1.1,opacity:.8}]]){
  try{const response=await fetch(`/assets/${path}.geojson`);if(!response.ok)throw Error(response.status);L.geoJSON(await response.json(),{style,interactive:false,pane:'geography'}).addTo(map);}catch(error){console.warn('Географический слой недоступен:',path);}
 }
}
function initMap(){
 map=L.map('map',{zoomControl:false,scrollWheelZoom:true,minZoom:3,maxZoom:12,worldCopyJump:true}).setView([65.5,134],4);
 map.createPane('geography');map.getPane('geography').style.zIndex=150;
 L.control.zoom({position:'topright'}).addTo(map);
 map.attributionControl.setPrefix(false);
 map.attributionControl.addAttribution('<a href="https://www.naturalearthdata.com/">Natural Earth</a> · <a href="https://www.geonames.org/">GeoNames</a>');
 addGeography();
 L.marker([66.1,132],{interactive:false,icon:L.divIcon({className:'region-label',html:'РЕСПУБЛИКА САХА<br>(ЯКУТИЯ)',iconSize:[260,45],iconAnchor:[130,22]})}).addTo(map);
 L.marker([73.4,130],{interactive:false,icon:L.divIcon({className:'sea-label',html:'МОРЕ ЛАПТЕВЫХ',iconSize:[200,20],iconAnchor:[100,10]})}).addTo(map);
 for(const r of network.routes){const line=L.polyline([latlng(r.origin),latlng(r.destination)],{color:MODES[r.mode].color,weight:2,dashArray:'7 5'}).bindTooltip(`<strong>${esc(points[r.origin].name)} / ${esc(points[r.destination].name)}</strong><br>${MODES[r.mode].name} · ${EVIDENCE[r.evidence]}<br>Схема связи, не трасса`,{sticky:true});line.on('click',()=>selectRoute(r.id));lineLayers.set(r.id,line);}
 for(const p of network.points){
  const crowded=p.id==='yakutsk';
  const labelStyle=crowded?'style="left:-65px;top:-17px"':p.id==='nizhny_bestyakh'?'style="left:10px;top:5px"':'';
  const marker=L.marker([p.lat,p.lon],{title:p.name,icon:L.divIcon({className:'map-node',html:`<span class="node-dot"></span><span class="map-label" ${labelStyle}>${esc(p.name)}</span>`,iconSize:[9,9],iconAnchor:[4,4]})});
  marker.bindPopup(`<strong>${esc(p.name)}</strong><br>${esc(p.role)}<br><small>Центр населённого пункта.<br>Не координата терминала.</small>`);nodeLayers.set(p.id,marker);
 }
 $('map-legend').innerHTML=Object.entries(MODES).map(([,m])=>`<span class="legend-item" style="--mode-color:${m.color}"><i class="legend-line"></i>${m.name}</span>`).join('');
 $('fit-map').addEventListener('click',fitVisible);
 $('tiles-toggle').addEventListener('click',()=>{
  if(tileLayer){map.removeLayer(tileLayer);tileLayer=null;$('tiles-toggle').setAttribute('aria-pressed','false');$('tiles-toggle').setAttribute('aria-label','Включить подробную карту OpenStreetMap');$('tile-status').hidden=true;return;}
  tileLayer=L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png',{maxZoom:12,attribution:'© <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>'}).addTo(map);
  $('tiles-toggle').setAttribute('aria-pressed','true');$('tiles-toggle').setAttribute('aria-label','Выключить подробную карту OpenStreetMap');
  tileLayer.on('tileerror',()=>{$('tile-status').hidden=false;$('tile-status').textContent='Подробная карта недоступна. Обзорная основа сохранена.';});
 });
 map.on('zoomend',()=>renderMap());
 new ResizeObserver(()=>map.invalidateSize()).observe($('map'));
}
async function downloadGeojson(){
 const button=$('export');button.disabled=true;
 try{const response=await fetch('/api/network.geojson');if(!response.ok)throw Error(response.status);const url=URL.createObjectURL(await response.blob());const a=document.createElement('a');a.href=url;a.download='yakutia-reference-network.geojson';a.click();setTimeout(()=>URL.revokeObjectURL(url),2000);}
 catch(error){$('tile-status').hidden=false;$('tile-status').textContent='Не удалось скачать сеть. Повторите попытку.';}
 finally{button.disabled=false;}
}
async function start(){
 installIcons();
 $('about-data').addEventListener('click',showDialog);$('nav-sources').addEventListener('click',showDialog);$('close-dialog').addEventListener('click',()=>$('sources-dialog').close());
 $('sources-dialog').addEventListener('click',event=>{if(event.target===$('sources-dialog')){const rect=event.target.getBoundingClientRect();if(event.clientX<rect.left||event.clientX>rect.right||event.clientY<rect.top||event.clientY>rect.bottom)event.target.close();}});
 try{
  const response=await fetch('/api/network');if(!response.ok)throw Error(response.status);network=await response.json();
  points=Object.fromEntries(network.points.map(p=>[p.id,p]));sources=Object.fromEntries(network.sources.map(s=>[s.id,s]));
  $('point-count').textContent=network.points.length;$('route-count').textContent=network.routes.length;$('mode-count').textContent=new Set(network.routes.map(r=>r.mode)).size;
  weather=new WeatherLayer(()=>filterRoutes(),network);navigation=new NavigationLayer(network,()=>filterRoutes(),id=>selectNavigationRoute(id),weather);initMap();renderFilters();renderSources();selectedId='lena-yakutsk-zhatay';filterRoutes();fitVisible();weather.start(network,map);navigation.load();
  $('basin').addEventListener('change',()=>{filterRoutes();fitVisible();});
  $('search').addEventListener('input',filterRoutes);$('evidence').addEventListener('change',filterRoutes);
  $('reset-filters').addEventListener('click',()=>{activeMode='all';$('search').value='';$('evidence').value='all';$('basin').value='all';$('weather-filter').value='all';$('nav-filter').value='all';renderFilters();filterRoutes();fitVisible();});
  $('nav-map').addEventListener('click',()=>{$('map').scrollIntoView({block:'center',behavior:matchMedia('(prefers-reduced-motion: reduce)').matches?'auto':'smooth'});fitVisible();});
  $('export').disabled=false;$('export').addEventListener('click',downloadGeojson);
 }catch(error){console.error(error);$('route-list').innerHTML='<div class="empty-state"><strong>Не удалось загрузить карту</strong>Проверьте запуск Python-сервера и обновите страницу.</div>';$('route-detail').innerHTML='<div class="fatal-error">Данные недоступны. Запустите приложение командой python3 map_server.py.</div>';}
}
start();
