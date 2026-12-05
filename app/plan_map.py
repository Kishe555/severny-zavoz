"""Карта одного плана: какими путями идут грузы. Офлайн Leaflet, схема связей, не фарватеры.

Цвет — вид транспорта (суда, лихтеры, авиация, зимник). На карте корректировки новые пути
толще и подписаны «новый путь», отменённые показаны серым пунктиром; на карте исходного плана
красным пунктиром — плановые пути, по которым груз не прошёл.
"""
import json
from html import escape

from app.lena_case_map import ASSETS
from okno import plan_digest as D

COLORS = {'суда': '#1f3864', 'лихтеры': '#1f8a7a', 'авиация': '#d9822b', 'зимник': '#8a5a2b', 'автомобиль': '#8a5a2b', 'железная дорога':'#7b5999'}


def _edges(scenario, result, kind, other=None):
    """Плечи для отрисовки: (route_id, стиль, подпись)."""
    routes = {r['id']: r for r in scenario['routes']}
    names = {n['id']: n['name'] for n in scenario['nodes']}
    cargo = {o['id']: D.SHORT_CARGO.get(o['cargo'], o['cargo']).lower() for o in scenario['orders']}
    by = {}
    for m in result['movements']:
        if m['quantity_t'] > D.EPS:
            by.setdefault(m['route_id'], {}).setdefault(m['order_id'], 0.)
            by[m['route_id']][m['order_id']] += m['quantity_t']
    out = []
    used_other = set(D.used_routes(other)) if other else set()
    planned = {rid for o in scenario['orders'] for rid in o.get('planned_route', [])}
    for rid, per in by.items():
        r = routes[rid]
        tr = D.transport(r)
        # «новое» — плечо, которого не было ни в исполнимой части плана, ни в плановых маршрутах заявок
        status = 'new' if kind == 'proposal' and other and rid not in used_other and rid not in planned else 'used'
        text = ', '.join(f"{escape(cargo[o])} {D.W.t(q)}" for o, q in per.items())
        out.append(dict(id=rid, a=r['origin'], b=r['destination'], color=COLORS.get(tr, '#555'), status=status,
                        label=('★ новое: ' if status == 'new' else '') + f"{tr}", tip=f"<b>{escape(r['name'])}</b><br>{tr}: {text}",
                        air=r['mode'] == 'air'))
    if kind == 'proposal' and other:
        for rid in used_other - set(by):
            r = routes[rid]
            out.append(dict(id=rid, a=r['origin'], b=r['destination'], color='#9aa3ad', status='dropped',
                            label='отменено', tip=f"<b>{escape(r['name'])}</b><br>было в исходном плане, корректировка отказалась",
                            air=r['mode'] == 'air'))
    if kind == 'baseline':
        blocked = set()
        for o in scenario['orders']:
            if not D.used_routes(result, o['id']):
                blocked |= set(o.get('planned_route', []))
        for rid in blocked - set(by):
            r = routes[rid]
            out.append(dict(id=rid, a=r['origin'], b=r['destination'], color='#c0392b', status='blocked',
                            label='✖ не прошёл', tip=f"<b>{escape(r['name'])}</b><br>по плану, но закрыт или не успевает",
                            air=r['mode'] == 'air'))
    return out, names


def html(scenario, result, kind='proposal', other=None, height=430):
    edges, _ = _edges(scenario, result, kind, other)
    payload = json.dumps(dict(nodes=scenario['nodes'], edges=edges), ensure_ascii=False).replace('<', '\\u003c')
    css = (ASSETS / 'leaflet.css').read_text()
    js = (ASSETS / 'leaflet.js').read_text()
    land = (ASSETS / 'land.geojson').read_text()
    rivers = (ASSETS / 'rivers.geojson').read_text()
    legend = ''.join(f'<span><i style="background:{c}"></i>{k}</span>' for k, c in COLORS.items() if k != 'автомобиль')
    return '''<!doctype html><html lang="ru"><head><meta charset="utf-8"><style>''' + css + '''
    body{margin:0;font:13px Arial,sans-serif;color:#1f2d3d}#map{height:''' + str(height - 6) + '''px;background:#e3edf5}
    .lab{white-space:nowrap;border:0;background:#ffffffdd;padding:2px 5px;font-size:12px;font-weight:600;color:#1f3864;box-shadow:none}
    .edge{white-space:nowrap;border:0;padding:1px 5px;font-size:11px;font-weight:600;box-shadow:none;background:#ffffffe6}
    .edge.new{background:#fff3d6;color:#8a4b00;border:1px solid #d9822b}.edge.blocked{color:#c0392b}.edge.dropped{color:#6b7480}
    .legend{position:absolute;bottom:8px;left:8px;z-index:500;background:#fffe;padding:5px 8px;border-radius:5px;font-size:11px;pointer-events:none}
    .legend span{margin-right:10px;white-space:nowrap}.legend i{display:inline-block;width:16px;height:4px;margin-right:4px;vertical-align:middle}
    .leaflet-control-attribution{font-size:9px}</style></head><body><div id="map"></div>
    <div class="legend">''' + legend + '''<span>· схема связей, не фарватер</span></div><script>''' + js + '''</script><script>
    const data=''' + payload + ''';const nodes=Object.fromEntries(data.nodes.map(n=>[n.id,n]));
    const text=s=>{const el=document.createElement('span');el.textContent=s;return el;};
    const map=L.map('map',{scrollWheelZoom:false,zoomSnap:.25});
    L.geoJSON(''' + land + ''',{style:{fillColor:'#f4f1ea',fillOpacity:1,color:'#c9c2b4',weight:1},interactive:false}).addTo(map);
    L.geoJSON(''' + rivers + ''',{style:{color:'#9cc3df',weight:1.5},interactive:false}).addTo(map);
    const used=new Set(data.edges.flatMap(e=>[e.a,e.b]));
    const pts=data.nodes.filter(n=>used.has(n.id)).map(n=>[n.lat,n.lon]);
    const fit=()=>{map.invalidateSize();map.fitBounds(pts.length?pts:data.nodes.map(n=>[n.lat,n.lon]),{paddingTopLeft:[40,60],paddingBottomRight:[60,40],maxZoom:6});};
    fit();
    // Карта во вкладке, которую ещё не открывали, создаётся в скрытом фрейме: подгоняем масштаб, когда фрейм получил размер.
    let lastW=document.getElementById('map').clientWidth;
    new ResizeObserver(()=>{const w=document.getElementById('map').clientWidth;if(w&&w!==lastW){lastW=w;fit();}}).observe(document.getElementById('map'));
    const pairs={};let labelN=0;
    for(const e of data.edges){const k=[e.a,e.b].sort().join('|');(pairs[k]=pairs[k]||[]).push(e);}
    for(const list of Object.values(pairs)){list.forEach((e,i)=>{
      const a=nodes[e.a],b=nodes[e.b];const off=(i-(list.length-1)/2)*0.7;
      const dx=b.lon-a.lon,dy=b.lat-a.lat,len=Math.hypot(dx,dy)||1,nx=-dy/len*off,ny=dx/len*off;
      let pts=[[a.lat+ny,a.lon+nx],[b.lat+ny,b.lon+nx]];
      if(e.air){const m=[(a.lat+b.lat)/2+0.6,(a.lon+b.lon)/2-1.2];pts=[pts[0],m,pts[1]];}
      const w=e.status==='new'?7:e.status==='used'?5:3;
      const dash=e.status==='blocked'||e.status==='dropped'?'4 6':e.air?'10 6':null;
      const line=L.polyline(pts,{color:e.color,weight:w,opacity:e.status==='dropped'?.7:.95,dashArray:dash,lineCap:'round'}).addTo(map).bindTooltip(e.tip,{sticky:true});
      const f=[0.5,0.3,0.7][labelN++%3];const mid=pts.length===3?pts[1]:[pts[0][0]+(pts[1][0]-pts[0][0])*f,pts[0][1]+(pts[1][1]-pts[0][1])*f];
      if(e.status!=='used'||e.label!=='суда')L.tooltip({permanent:true,direction:'center',className:'edge '+e.status,interactive:false}).setLatLng(mid).setContent(e.label).addTo(map);
    });}
    for(const n of data.nodes){if(!used.has(n.id))continue;
      L.circleMarker([n.lat,n.lon],{radius:6,color:'#fff',weight:2,fillColor:'#1f3864',fillOpacity:1}).addTo(map)
       .bindTooltip(text(n.name),{permanent:true,direction:n.id==='tiksi'||n.id==='batagay'?'left':'right',offset:n.id==='tiksi'||n.id==='batagay'?[-6,0]:[6,0],className:'lab'});}
    map.attributionControl.setPrefix(false);map.attributionControl.addAttribution('Natural Earth · Leaflet');
    </script></body></html>'''
