'use strict';
const PlanUI = (() => {
 const $=id=>document.getElementById(id);
 const esc=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
 const number=(v,d=0)=>Number(v).toLocaleString('ru-RU',{minimumFractionDigits:d,maximumFractionDigits:d});
 const money=v=>`${number(v)} ₽`;
 const cargo={food:'Продовольствие',diesel:'Дизельное топливо',medicine:'Медицинские грузы'};
 const modes={river:'Река',road_ferry:'Авто и переправа',road:'Автомобиль',air:'Авиация',rail:'Железная дорога'};
 const costs={transport:'Перевозка',transfer:'Перегрузка',storage:'Хранение',idle:'Ожидание / простой',revision:'Изменение плана'};
 const table=(headers,rows,caption='')=>`<table>${caption?`<caption>${esc(caption)}</caption>`:''}<thead><tr>${headers.map(x=>`<th scope="col">${esc(x)}</th>`).join('')}</tr></thead><tbody>${rows.map(row=>`<tr>${row.map(x=>`<td>${esc(x)}</td>`).join('')}</tr>`).join('')}</tbody></table>`;
 let scenario=null,output=null,cases=[],map=null,layers=[],busy=false,version=0;
 const nodes=()=>Object.fromEntries((scenario?.nodes||[]).map(n=>[n.id,n.name]));
 const routes=()=>Object.fromEntries((scenario?.routes||[]).map(r=>[r.id,r.name]));
 function status(message,error=false){$('plan-status').textContent=message;$('plan-status').dataset.state=error?'error':'ok';}
 function invalidate(message='Данные изменились. Нажмите «Рассчитать и сравнить».'){
  version++;output=null;$('plan-results').hidden=true;status(message);
 }
 function controls(disabled){
  busy=disabled;
  for(const id of ['plan-case','plan-upload','plan-asof','plan-horizon','plan-run','plan-download-input','plan-m1'])$(id).disabled=disabled||!scenario;
  $('plan-threshold').disabled=disabled||!$('plan-m1').checked;
  $('plan-basis').disabled=disabled||!$('plan-m1').checked;
  // The selector and upload remain available when an invalid file has cleared the plan.
  if(!disabled){$('plan-case').disabled=false;$('plan-upload').disabled=false;}
 }
 async function request(url,options){
  const response=await fetch(url,options);const value=await response.json();
  if(!response.ok)throw Error(typeof value.detail==='string'?value.detail:'Не удалось обработать запрос');
  return value;
 }
 function download(name,content,type){
  const url=URL.createObjectURL(new Blob([content],{type}));
  const a=document.createElement('a');a.href=url;a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(url),2000);
 }
 function renderInput(){
  const ns=nodes(),rs=routes();$('plan-asof').value=scenario.as_of;$('plan-horizon').value=scenario.horizon_days;
  $('plan-date').textContent=`Решение на ${scenario.as_of} · ${scenario.horizon_days} суток`;
  $('scenario-notice').textContent=scenario.synthetic?'Учебные заявки, тарифы, мощности и глубины. Это не план Росатома и не подтверждённая экономия.':'Данные загруженного сценария. Применимость цен, мощностей и разрешений подтверждает оператор; фактический эффект ещё не измерен.';
  $('orders-input').innerHTML=table(['Заявка / груз','Откуда → куда','Объём, т','Срок','Старт по плану','Исходная схема'],scenario.orders.map(o=>[`${o.id} · ${cargo[o.cargo]||o.cargo}`,`${ns[o.origin]} → ${ns[o.destination]}`,number(o.quantity_t,1),o.due_on,o.planned_departure,o.planned_route.map(r=>rs[r]).join(' → ')]),'Обязательства до расчёта. Уже начатые перемещения учитываются отдельно по таблице исполнения.');
  $('scenario-tariffs').innerHTML=table(['Плечо','Вид','В пути, суток','Лимит, т/сут','Перевозка, ₽/т','Перегрузка, ₽/т'],scenario.routes.map(r=>[r.name,modes[r.mode],r.duration_days,r.capacity_t_day,number(r.transport_rub_t),number(r.transfer_rub_t)]),scenario.synthetic?'Все ставки и мощности в этой таблице — учебные допущения, не действующие прайсы.':'Ставки и мощности из файла оператора.');
 }
 async function loadCase(key){
  if(key==='upload')return;
  invalidate('Загружаем сценарий…');controls(true);
  try{
   scenario=await request(`/api/planning/scenarios/${encodeURIComponent(key)}`);
   $('plan-upload').value='';$('plan-m1').checked=false;$('case-description').textContent=cases.find(c=>c.id===key)?.description||'';
   renderInput();status('План загружен. Условия и цены можно посмотреть перед расчётом.');
  }catch(e){scenario=null;status(e.message,true);}finally{controls(false);}
 }
 function schedule(rows,oid,rs){
  return rows.filter(r=>r.order_id===oid).map(r=>`${r.departure}: ${number(r.quantity_t,1)} т · ${rs[r.route_id]}`).join('; ')||'Нет новых отправок';
 }
 function movementTable(rows){
  const ns=nodes(),rs=routes();
  return table(['Заявка','Плечо','Отправка','Прибытие / ETA','Объём, т'],rows.map(r=>[r.order_id,rs[r.route_id]||`${ns[r.origin]} → ${ns[r.destination]}`,r.departure||r.departed_on,r.arrival||r.arrived_on||r.expected_arrival_on,number(r.quantity_t,3)]));
 }
 function renderStock(){
  const key=$('plan-stock').value,match=r=>JSON.stringify([r.node,r.cargo])===key;
  const before=output.comparison.baseline.inventory.filter(match),after=output.comparison.proposal.inventory.filter(match);
  $('stock-table').innerHTML=table(['Дата','Запас без раннего переноса, т','Запас М3, т','Дефицит без переноса, т','Дефицит М3, т','Страховой запас, т'],after.map((r,i)=>[r.date,number(before[i].stock_t,2),number(r.stock_t,2),number(before[i].backlog_t,2),number(r.backlog_t,2),number(r.safety_stock_t,2)]));
 }
 function renderComparison(){
  const {comparison:c,budget}=output,a=c.baseline,b=c.proposal;
  $('comparison-cards').innerHTML=[
   ['reference','Смета исходных плеч',budget.remaining_transport_handling_rub,'Только перевозка и перегрузка. Не учитывает выполнимость и все расходы.'],
   ['baseline','Без раннего перепланирования',a.remaining_cost_rub,'Полные оставшиеся расходы. Старт не раньше планового, затем доступный довоз.'],
   ['proposal','Корректировка М3',b.remaining_cost_rub,'Полные оставшиеся расходы. Можно менять ещё не начатые отправки.']
  ].map(([style,title,value,note])=>`<article class="comparison-card ${style}"><h3>${title}</h3><div class="comparison-value">${money(value)}</div><p>${note}</p></article>`).join('');
  $('comparison-table').innerHTML=table(['Показатель','Без раннего переноса + довоз','М3'],[
   ['Доставлено в срок, т',number(a.orders.reduce((v,r)=>v+r.on_time_t,0),2),number(b.orders.reduce((v,r)=>v+r.on_time_t,0),2)],
   ['Не доставлено в срок, т',number(a.due_gap_t,2),number(b.due_gap_t,2)],
   ['Осталось доставить, т',number(a.remaining_t,2),number(b.remaining_t,2)],
   ['Дефицит потребления, т·сут',number(a.shortage_ton_days,2),number(b.shortage_ton_days,2)],
   ['Авиация, т',number(a.air_t,2),number(b.air_t,2)]
  ]);
  $('plan-difference').className='plan-notice'+(c.savings_eligible?' good':'');
  $('plan-difference').textContent=c.savings_eligible?`Расчётная разница при одинаковом сервисе: ${money(c.savings_rub)} (${number(c.savings_percent,1)}%). ${c.notice}.`:'Варианты не дают одинакового полного выполнения обязательств. Разница затрат не называется экономией: смотрите недопоставку и дефицит.';
  $('sunk-cost').textContent=`Уже понесено ${money(b.sunk_cost_rub)} в каждом варианте. С учётом этих затрат: ${money(a.total_cost_rub)} и ${money(b.total_cost_rub)}. Начатые перемещения не отменяются.`;
  $('cost-breakdown').innerHTML=table(['Статья','Без раннего переноса + довоз, ₽','М3, ₽','Разница, ₽'],Object.entries(costs).map(([k,label])=>[label,number(a.costs[k],2),number(b.costs[k],2),number(a.costs[k]-b.costs[k],2)]));
  const rs=routes();
  $('cost-audit').innerHTML=table(['Вариант','Плечо','Объём на плече, т','Тариф, ₽/т','Перевозка, ₽','Перегрузка, ₽'],['baseline','proposal'].flatMap(key=>output.audit[key].map(r=>[key==='baseline'?'Без раннего переноса':'М3',rs[r.route_id],number(r.quantity_t,3),number(r.transport_rub_t),number(r.transport_rub,2),number(r.transfer_rub,2)])),'Объёмы разных плеч не суммируются как доставленный груз: одна тонна может пройти несколько плеч.');
  const air=['baseline','proposal'].flatMap(key=>output.audit[key].filter(r=>r.mode==='air').map(r=>`${key==='baseline'?'Без раннего переноса':'М3'}: ${number(r.quantity_t,2)} т × ${number(r.transport_rub_t)} ₽/т = ${money(r.transport_rub)} только за авиационную перевозку`));
  $('air-explanation').textContent=air.length?`Откуда стоимость резерва: ${air.join('; ')}. Перегрузка и другие расходы добавляются отдельно. Для учебного сценария тариф не является подтверждённой рыночной ценой.`:'В обоих вариантах этого примера авиация не требуется. Разница складывается из маршрутов, распределения отправок по дням, хранения и стоимости изменений.';
 }
 function renderResult(){
  const c=output.comparison,ns=nodes(),rs=routes();$('plan-results').hidden=false;renderComparison();
  $('order-results').innerHTML=table(['Заявка','Получатель','Срок','В срок без переноса, т','В срок М3, т','Завершение М3'],c.proposal.orders.map((r,i)=>[r.order_id,ns[r.destination],r.due_on,number(c.baseline.orders[i].on_time_t,2),number(r.on_time_t,2),r.complete_on||'Не завершается в горизонте']));
  $('plan-changes').innerHTML=c.changes.map(r=>`<article class="change-row"><strong>${esc(r.order_id)} · ${r.changed?'Нужно согласование':'Без изменений'}</strong><p>${esc(r.reason)}</p><p class="schedule"><strong>Без раннего переноса:</strong> ${esc(schedule(c.baseline.movements,r.order_id,rs))}</p><p class="schedule"><strong>М3:</strong> ${esc(schedule(c.proposal.movements,r.order_id,rs))}</p></article>`).join('');
  $('movements').innerHTML=movementTable(c.proposal.movements);$('locked-movements').innerHTML=movementTable(c.proposal.locked_movements);
  $('plan-stock').innerHTML=scenario.inventory.map(r=>`<option value="${esc(JSON.stringify([r.node,r.cargo]))}">${esc(ns[r.node])} · ${esc(cargo[r.cargo]||r.cargo)}</option>`).join('');
  renderStock();$('applied-conditions').innerHTML=Object.values(output.applied_conditions).map(x=>`<li>${esc(x)}</li>`).join('');
  renderMap();
 }
 async function calculate(){
  if(busy||!scenario)return;
  invalidate('М3 проверяет снабжение и минимизирует расходы…');const generation=version;controls(true);
  try{
   scenario.as_of=$('plan-asof').value;scenario.horizon_days=Number($('plan-horizon').value);
   const value=await request('/api/planning/compare',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({scenario,use_m1:$('plan-m1').checked,threshold_cm:Number($('plan-threshold').value),threshold_basis:$('plan-basis').value})});
   if(generation!==version)return;
   output=value;scenario=value.scenario;renderInput();renderResult();status('Расчёт готов. Сравните выполнение заявок, затем расходы.');
  }catch(e){status(e.message,true);}finally{controls(false);}
 }
 function renderMap(){
  if(!map){
   map=L.map('plan-map',{scrollWheelZoom:false}).setView([63,129],7);map.createPane('base-geography');map.getPane('base-geography').style.zIndex=150;
   map.attributionControl.setPrefix(false);map.attributionControl.addAttribution('Natural Earth · Leaflet');
   for(const [name,style] of [['land',{fillColor:'#f0f5eb',fillOpacity:1,color:'#c0d3cc',weight:1}],['rivers',{color:'#9abfd1',weight:2}]])
    fetch(`/assets/${name}.geojson`).then(r=>r.json()).then(data=>L.geoJSON(data,{style,interactive:false,pane:'base-geography'}).addTo(map)).catch(()=>{});
   new ResizeObserver(()=>map.invalidateSize()).observe($('plan-map'));
  }
  for(const layer of layers)map.removeLayer(layer);layers=[];
  if(map.planControl)map.removeControl(map.planControl);
  const ns=Object.fromEntries(scenario.nodes.map(n=>[n.id,n])),rs=Object.fromEntries(scenario.routes.map(r=>[r.id,r]));
  const before=L.layerGroup().addTo(map),after=L.layerGroup().addTo(map),markers=L.layerGroup().addTo(map);layers.push(before,after,markers);
  for(const [key,color,group] of [['baseline','#547dac',before],['proposal','#159581',after]]){
   for(const route of scenario.routes){
    const flows=output.comparison[key].movements.filter(r=>r.route_id===route.id);if(!flows.length)continue;
    const a=ns[route.origin],b=ns[route.destination];
    L.polyline([[a.lat,a.lon],[b.lat,b.lon]],{color,weight:key==='baseline'?7:3,dashArray:key==='baseline'?'8 7':null,opacity:key==='baseline'?.6:1}).addTo(group).bindTooltip(`<strong>${esc(rs[route.id].name)}</strong><br>${flows.map(r=>`${esc(r.departure)} → ${esc(r.arrival)} · ${number(r.quantity_t,1)} т`).join('<br>')}`);
   }
  }
  for(const n of scenario.nodes)L.circleMarker([n.lat,n.lon],{radius:6,color:'#fff',weight:2,fillColor:'#174d67',fillOpacity:1}).addTo(markers).bindTooltip(esc(n.name),{permanent:true,direction:n.id==='yakutsk'?'left':n.id==='zhatay'?'top':n.id==='nizhny_bestyakh'?'bottom':'right',offset:n.id==='nizhny_bestyakh'?[20,15]:[0,0],className:'plan-map-label'});
  map.planControl=L.control.layers(null,{'Без раннего переноса + довоз':before,'Корректировка М3':after},{collapsed:false}).addTo(map);
  map.invalidateSize();map.fitBounds(scenario.nodes.map(n=>[n.lat,n.lon]),{padding:[65,40],maxZoom:8});
 }
 async function start(){
  $('plan-run').addEventListener('click',calculate);
  $('plan-case').addEventListener('change',()=>loadCase($('plan-case').value));
  $('plan-upload').addEventListener('change',async()=>{
   const file=$('plan-upload').files[0];if(!file)return;
   invalidate();scenario=null;controls(true);
   try{
    if(file.size>2_000_000)throw Error('Сценарий JSON ограничен 2 МБ');
    const s=JSON.parse((await file.text()).replace(/^\uFEFF/,''));
    if(!s||!Array.isArray(s.orders)||!Array.isArray(s.routes)||!Array.isArray(s.nodes))throw Error('Нужен полный сценарий: скачайте пример JSON как шаблон');
    scenario=s;$('plan-case').querySelector('[value="upload"]').hidden=false;$('plan-case').value='upload';$('case-description').textContent=`Файл ${file.name}. Проверьте происхождение и единицы входных данных.`;renderInput();status('Файл загружен. Нажмите «Рассчитать и сравнить».');
   }catch(e){scenario=null;status('Ошибка файла: '+e.message,true);}finally{controls(false);}
  });
  for(const id of ['plan-asof','plan-horizon','plan-threshold','plan-basis'])$(id).addEventListener('input',()=>{invalidate();});
  $('plan-m1').addEventListener('change',()=>{invalidate();controls(false);});
  $('plan-stock').addEventListener('change',renderStock);
  $('plan-download-input').addEventListener('click',()=>{if(scenario){const s={...scenario,as_of:$('plan-asof').value,horizon_days:Number($('plan-horizon').value)};download('lena-scenario.json',JSON.stringify(s,null,2),'application/json');}});
  $('download-report').addEventListener('click',()=>{if(output)download('lena-decision-report.md',output.report,'text/markdown;charset=utf-8');});
  $('download-movements').addEventListener('click',()=>{if(output)download('lena-movements.csv','\uFEFF'+output.exports.movements,'text/csv;charset=utf-8');});
  $('download-result').addEventListener('click',()=>{if(output)download('lena-result.json',JSON.stringify(output,null,2),'application/json');});
  try{cases=(await request('/api/planning/scenarios')).cases;await loadCase('routine');await calculate();}catch(e){status(e.message,true);}
 }
 return {start,table,esc};
})();
if(typeof module!=='undefined')module.exports=PlanUI;
if(typeof document!=='undefined')PlanUI.start();
