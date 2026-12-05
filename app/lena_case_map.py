"""Offline Leaflet view of schematic connections, not navigation geometry."""
import json
from pathlib import Path

ASSETS=Path(__file__).resolve().parent/'assets/lena_map'


def html(scenario,baseline,proposal):
    payload=json.dumps(dict(nodes=scenario['nodes'],routes=scenario['routes'],baseline=baseline['movements'],
                            proposal=proposal['movements']),ensure_ascii=False).replace('<','\\u003c')
    css=(ASSETS/'leaflet.css').read_text();js=(ASSETS/'leaflet.js').read_text()
    land=(ASSETS/'land.geojson').read_text();rivers=(ASSETS/'rivers.geojson').read_text()
    return '''<!doctype html><html lang="ru"><head><meta charset="utf-8"><style>'''+css+'''
    body{margin:0;font:14px Arial,sans-serif;color:#20465c}#map{height:400px;background:#dfeef2}.notice{position:absolute;bottom:22px;left:8px;z-index:500;background:#fffE;padding:6px 9px;border-radius:5px;font-size:12px;max-width:80%;pointer-events:none}.label{white-space:nowrap;color:#20465c;font-weight:600;text-shadow:0 1px 3px white,0 -1px 3px white}.leaflet-tooltip{font:13px Arial,sans-serif;white-space:normal;max-width:270px}.leaflet-control-attribution{font-size:10px}.leaflet-tooltip.label{white-space:nowrap;border:0;background:#ffffffdd;padding:3px 6px;font-size:12px}</style></head><body><div id="map" aria-label="Схема исходного и предложенного планов на Лене"></div><div class="notice">Схема связей между населёнными пунктами. Это не фарватеры и не трассы рейсов.</div><script>'''+js+'''</script><script>
    const data='''+payload+''';const nodes=Object.fromEntries(data.nodes.map(n=>[n.id,n]));
    const esc=x=>String(x).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
    const map=L.map('map',{scrollWheelZoom:false}).setView([63,128.8],7);
    L.geoJSON('''+land+''',{style:{fillColor:'#f0f5eb',fillOpacity:1,color:'#c0d3cc',weight:1},interactive:false}).addTo(map);
    L.geoJSON('''+rivers+''',{style:{color:'#9abfd1',weight:2},interactive:false}).addTo(map);
    const base=L.layerGroup().addTo(map),proposal=L.layerGroup().addTo(map);
    for(const [kind,color,layer] of [['baseline','#547dac',base],['proposal','#159581',proposal]]){
      for(const r of data.routes){const flows=data[kind].filter(x=>x.route_id===r.id);if(!flows.length)continue;
        const a=nodes[r.origin],b=nodes[r.destination];
        L.polyline([[a.lat,a.lon],[b.lat,b.lon]],{color,weight:kind==='baseline'?7:3,opacity:kind==='baseline'?.5:1,dashArray:kind==='baseline'?'8 7':null}).addTo(layer)
         .bindTooltip('<b>'+esc(r.name)+'</b><br>'+flows.map(x=>esc(x.departure)+' · '+Number(x.quantity_t).toFixed(1)+' т').join('<br>'));
      }
    }
    for(const n of data.nodes){L.circleMarker([n.lat,n.lon],{radius:6,color:'#fff',weight:2,fillColor:'#174d67',fillOpacity:1}).addTo(map).bindTooltip(esc(n.name),{permanent:true,direction:n.id==='yakutsk'?'left':n.id==='zhatay'?'top':n.id==='nizhny_bestyakh'?'bottom':'right',offset:n.id==='nizhny_bestyakh'?[22,14]:n.id==='zhatay'?[0,-13]:[0,0],className:'label'});}
    L.control.layers(null,{'Без раннего переноса + довоз':base,'Корректировка М3':proposal},{collapsed:false}).addTo(map);
    map.fitBounds(data.nodes.map(n=>[n.lat,n.lon]),{padding:[65,40],maxZoom:8});
    map.attributionControl.setPrefix(false);map.attributionControl.addAttribution('<a href="https://www.naturalearthdata.com/">Natural Earth</a> · Leaflet');
    </script></body></html>'''
