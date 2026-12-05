"""Offline comparison of route, date and loading changes; schematic geometry."""
from datetime import timedelta
import json
import re
from pathlib import Path

from okno.northern_supply import day

ASSETS=Path(__file__).resolve().parent/'assets/lena_map'


def map_payload(scenario,baseline,proposal,order_id=None):
    orders=[o for o in scenario['orders'] if order_id is None or o['id']==order_id]
    ids={o['id'] for o in orders}
    threshold={o['id']:max(1e-6,o['quantity_t']*1e-7) for o in orders}
    routes={r['id']:r for r in scenario['routes']}
    assigned=[]
    for o in orders:
        when=day(o['planned_departure'])
        for rid in o['planned_route']:
            assigned.append(dict(order_id=o['id'],route_id=rid,departure=when.isoformat(),quantity_t=o['quantity_t']))
            when+=timedelta(days=routes[rid]['duration_days'])
    start=day(scenario['as_of'])+timedelta(days=1)
    end=start+timedelta(days=scenario['horizon_days']-1)
    weeks=[]
    for k in range(0,scenario['horizon_days'],7):
        a=start+timedelta(days=k);b=min(a+timedelta(days=6),end)
        weeks.append(dict(first=a.isoformat(),last=b.isoformat(),label=f'{a:%d.%m}–{b:%d.%m}'))
    def movements(result):
        rows=[]
        for m in result['movements']+result.get('locked_movements',[]):
            if m['order_id'] in ids and m['quantity_t']>threshold[m['order_id']]:
                rows.append(dict(m, departure=m.get('departure') or m.get('departed_on'),
                                 arrival=m.get('arrival') or m.get('arrived_on') or m.get('expected_arrival_on')))
        return rows
    before,after=movements(baseline),movements(proposal)
    used={m['route_id'] for m in assigned+before+after}
    from okno.plan_digest import transport
    shown_routes=[dict(r,transport_label=transport(r)) for r in scenario['routes'] if r['id'] in used]
    shown_nodes={n for r in shown_routes for n in (r['origin'],r['destination'])}
    return dict(nodes=[n for n in scenario['nodes'] if n['id'] in shown_nodes], routes=shown_routes,
                assigned=assigned,weeks=weeks,baseline=before,proposal=after)



def html(scenario,baseline,proposal,order_id=None):
    payload=json.dumps(map_payload(scenario,baseline,proposal,order_id),ensure_ascii=False,allow_nan=False).replace('<','\\u003c')
    rivers=ASSETS.parents[2]/'web/assets/yakutia-rivers.geojson'
    if not rivers.exists():rivers=ASSETS/'rivers.geojson'
    replacements={'__CSS__':(ASSETS/'leaflet.css').read_text(),'__JS__':(ASSETS/'leaflet.js').read_text(),
                  '__PAYLOAD__':payload,'__LAND__':(ASSETS/'land.geojson').read_text(),'__RIVERS__':rivers.read_text()}
    return re.sub(r'__(?:CSS|JS|PAYLOAD|LAND|RIVERS)__',lambda m:replacements[m.group()],TEMPLATE)


TEMPLATE = r"""<!doctype html><html lang="ru"><head><meta charset="utf-8"><style>__CSS__
body{margin:0;font:12px Arial,sans-serif;color:#20465c}#map{height:418px;background:#dfeef2}.bar{height:43px;display:flex;align-items:center;gap:12px;padding:0 10px;background:#f6faf8;border-bottom:1px solid #d5e0dc}.bar select{padding:5px;border:1px solid #bdcecc;border-radius:4px}.legend{display:flex;gap:10px;font-size:10px;flex-wrap:wrap}.legend span::before{content:'●';color:var(--c);padding-right:4px}.leaflet-tooltip{font:12px Arial,sans-serif;white-space:normal;max-width:310px;line-height:1.55}.leaflet-tooltip:not(.label){width:280px;max-width:75vw;box-sizing:border-box}.map-note{position:absolute;bottom:22px;left:8px;z-index:500;background:#fffe;padding:5px;max-width:70%;font-size:10px;pointer-events:none}.label{background:#ffffffda;border:0;font-weight:600}.leaflet-control-attribution{font-size:9px}@media(max-width:600px){.bar{height:60px;flex-wrap:wrap;gap:5px}.legend{gap:7px}#map{height:400px}}
</style></head><body><div class="bar"><label>Неделя <select id="plan-week"><option value="all">Весь период</option></select></label><div class="legend"><span style="--c:#6685a5">Исходное задание</span><span style="--c:#397991">Без изменений</span><span style="--c:#198c6b">Новый участок</span><span style="--c:#ce8c25">Загрузка / график изменены</span><span style="--c:#ba605a">Без отправок после корректировки</span></div></div><div id="map" aria-label="Изменения маршрутов и загрузки по неделям"></div><div class="map-note">Схема связей, не фарватер. Тонны показаны на участке; перевалки не увеличивают объём поставки.</div><script>__JS__</script><script>
const data=__PAYLOAD__,nodes=Object.fromEntries(data.nodes.map(n=>[n.id,n]));
const esc=x=>String(x??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const num=x=>Number(x).toLocaleString('ru-RU',{maximumFractionDigits:Math.abs(x)<.01?6:2});
const map=L.map('map',{scrollWheelZoom:false});
L.geoJSON(__LAND__,{style:{fillColor:'#f0f5eb',fillOpacity:1,color:'#c0d3cc',weight:1},interactive:false}).addTo(map);
L.geoJSON(__RIVERS__,{style:{color:'#9abfd1',weight:2},interactive:false}).addTo(map);
const assigned=L.layerGroup().addTo(map),adjusted=L.layerGroup().addTo(map),markers=L.layerGroup().addTo(map);
const select=document.getElementById('plan-week');
for(const w of data.weeks){const option=document.createElement('option');option.value=w.first;option.textContent=w.label;select.append(option);}
function render(){
 assigned.clearLayers();adjusted.clearLayers();markers.clearLayers();
 const week=data.weeks.find(w=>w.first===select.value),within=m=>!week||(m.departure>=week.first&&m.departure<=week.last);
 const active=new Set();
 for(const r of data.routes){
  const old=data.baseline.filter(m=>m.route_id===r.id&&within(m)),after=data.proposal.filter(m=>m.route_id===r.id&&within(m)),intent=data.assigned.filter(m=>m.route_id===r.id&&within(m));
  if(!old.length&&!after.length&&!intent.length)continue;
  active.add(r.origin);active.add(r.destination);
  const a=nodes[r.origin],b=nodes[r.destination],similar=data.routes.filter(q=>q.origin===r.origin&&q.destination===r.destination),idx=similar.findIndex(q=>q.id===r.id),shift=similar.length>1?idx-(similar.length-1)/2:0;
  const points=[[a.lat,a.lon],[(a.lat+b.lat)/2+shift*.07,(a.lon+b.lon)/2+shift*.14],[b.lat,b.lon]];
  const sum=rows=>rows.reduce((t,m)=>t+m.quantity_t,0),oldQ=sum(old),newQ=sum(after),intentQ=sum(intent);
  const signature=rows=>rows.map(m=>m.order_id+'|'+m.departure+'|'+m.quantity_t.toFixed(6)).sort().join(';');
  const changed=Math.abs(newQ-oldQ)>.01||signature(old)!==signature(after);
  const color=newQ===0?'#ba605a':oldQ===0?'#198c6b':changed?'#ce8c25':'#397991';
  const schedule=after.slice().sort((x,y)=>x.departure.localeCompare(y.departure));
  const tip='<b>'+esc(r.name)+'</b><br>'+esc(a.name)+' → '+esc(b.name)+'<br>Транспорт: '+esc(r.transport_label)+'<br>Задание: '+num(intentQ)+' т<br>Базовый вариант: '+num(oldQ)+' т<br>Корректировка: <b>'+num(newQ)+' т</b><br>Изменение загрузки: '+(newQ-oldQ>=0?'+':'')+num(newQ-oldQ)+' т<br>'+schedule.slice(0,5).map(m=>esc(m.departure)+' · '+num(m.quantity_t)+' т').join('<br>')+(schedule.length>5?'<br>Полный график — в отчёте':'')+(newQ===0?'<br><b>Отправок нет в выбранном периоде.</b>':'');
  if(intent.length||old.length)L.polyline(points,{color:'#6685a5',weight:7,opacity:.5,dashArray:'8 7'}).bindTooltip(tip).addTo(assigned);
  if(after.length||old.length||intent.length)L.polyline(points,{color,weight:3+Math.min(4,Math.sqrt(newQ/100)),opacity:.95,dashArray:newQ===0?'4 5':null}).bindTooltip(tip).bindPopup(tip).addTo(adjusted);
 }
 for(const id of active){const n=nodes[id];L.circleMarker([n.lat,n.lon],{radius:6,color:'#fff',weight:2,fillColor:'#174d67',fillOpacity:1}).addTo(markers).bindTooltip(esc(n.name),{permanent:true,direction:'top',className:'label'});}
}
select.addEventListener('change',render);render();
const used=new Set([...data.assigned,...data.baseline,...data.proposal].flatMap(m=>{const r=data.routes.find(r=>r.id===m.route_id);return [r.origin,r.destination];}));
const bounds=[...used].map(id=>[nodes[id].lat,nodes[id].lon]);
const fit=()=>{map.invalidateSize();map.fitBounds(bounds.length?bounds:data.nodes.map(n=>[n.lat,n.lon]),{padding:[50,35],maxZoom:8});};
fit();
let lastWidth=document.getElementById('map').clientWidth;
new ResizeObserver(()=>{const w=document.getElementById('map').clientWidth;if(w&&w!==lastWidth){lastWidth=w;fit();}}).observe(document.getElementById('map'));
L.control.layers(null,{'Исходное задание':assigned,'План после корректировки':adjusted},{collapsed:false}).addTo(map);
map.attributionControl.setPrefix(false);map.attributionControl.addAttribution('Natural Earth · Leaflet');
</script></body></html>
"""
