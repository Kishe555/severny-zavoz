// Pixel offsets keep parallel routes attached to their real endpoints.
// Both maps use the same union of routes, scale and lane ordering.
const nodes = Object.fromEntries(data.nodes.map(n => [n.id, n]));
const text = s => { const el = document.createElement('span'); el.textContent = s; return el; };
const map = L.map('map', {scrollWheelZoom:false, zoomSnap:.25, fadeAnimation:false});
L.geoJSON(__LAND__, {style:{fillColor:'#f4f1ea',fillOpacity:1,color:'#c9c2b4',weight:1},interactive:false}).addTo(map);
L.geoJSON(__RIVERS__, {style:{color:'#9cc3df',weight:1.5},interactive:false}).addTo(map);
const paths = L.layerGroup().addTo(map), labels = L.layerGroup().addTo(map);
const pairs = {};
for (const e of data.layout) {
    const key = [e.a,e.b].sort().join('|');
    (pairs[key] = pairs[key] || []).push(e);
}
for (const pair of Object.values(pairs)) pair.sort((a,b) => a.id.localeCompare(b.id));
const active = new Set(data.layout.flatMap(e => [e.a,e.b]));
const bounds = data.nodes.filter(n => active.has(n.id)).map(n => [n.lat,n.lon]);

function bend(edge) {
    const a = map.latLngToLayerPoint([nodes[edge.a].lat,nodes[edge.a].lon]);
    const b = map.latLngToLayerPoint([nodes[edge.b].lat,nodes[edge.b].lon]);
    const pair = pairs[[edge.a,edge.b].sort().join('|')];
    const slot = pair.findIndex(e => e.id === edge.id);
    const sign = edge.a.localeCompare(edge.b) <= 0 ? 1 : -1;
    const shift = (slot - (pair.length-1)/2) * 54 * sign + (edge.air ? 34 : 0);
    const dx=b.x-a.x,dy=b.y-a.y,len=Math.hypot(dx,dy)||1;
    const c=L.point((a.x+b.x)/2-dy/len*shift*2,(a.y+b.y)/2+dx/len*shift*2);
    const at = t => L.point((1-t)**2*a.x+2*(1-t)*t*c.x+t*t*b.x,
                           (1-t)**2*a.y+2*(1-t)*t*c.y+t*t*b.y);
    const points=Array.from({length:31},(_,i)=>map.layerPointToLatLng(at(i/30)));
    // Leaflet rounds layer points to pixels; retain exact coordinates at the joins.
    points[0]=L.latLng(nodes[edge.a].lat,nodes[edge.a].lon);
    points[points.length-1]=L.latLng(nodes[edge.b].lat,nodes[edge.b].lon);
    return {at, slot, count:pair.length, points};
}

function draw() {
    paths.clearLayers(); labels.clearLayers();
    for (const e of data.edges) {
        const curve=bend(e),inactive=e.status==='blocked'||e.status==='dropped';
        const line=L.polyline(curve.points,{color:e.color,weight:e.status==='new'?7:inactive?2:5,
            opacity:inactive?.4:.95,dashArray:inactive?'5 7':null,lineCap:'round'}).addTo(paths);
        line.bindTooltip(e.tip,{sticky:true}).bindPopup(e.tip);
        if(!inactive){
            const p=curve.at(.82),next=curve.at(.84),angle=Math.atan2(next.y-p.y,next.x-p.x)*180/Math.PI;
            const icon=L.divIcon({className:'arrow',iconSize:[20,20],iconAnchor:[10,10],
                html:`<svg width="20" height="20" viewBox="0 0 20 20" style="transform:rotate(${angle}deg)"><path d="M2 2L18 10L2 18L6 10Z" fill="${e.color}" stroke="white" stroke-width="1.3"/></svg>`});
            L.marker(map.layerPointToLatLng(p),{icon,interactive:false,keyboard:false}).addTo(paths);
        }
        if(!e.show_label) continue;  // подписываем только изменения; остальное — во всплывающей подсказке линии
        const fraction=curve.count>1 ? .3+.4*curve.slot/Math.max(1,curve.count-1) : .48;
        L.tooltip({permanent:true,direction:'center',className:'edge '+e.status+(e.added?' new':''),interactive:false})
            .setLatLng(map.layerPointToLatLng(curve.at(fraction))).setContent(text(e.label)).addTo(labels);
    }
    for(const n of data.nodes){
        if(!active.has(n.id))continue;
        L.circleMarker([n.lat,n.lon],{radius:6,color:'#fff',weight:2,fillColor:'#1f3864',fillOpacity:1}).addTo(paths)
            .bindTooltip(text(n.name),{permanent:true,direction:n.id==='tiksi'||n.id==='batagay'?'left':'right',
                offset:n.id==='tiksi'||n.id==='batagay'?[-6,0]:[6,0],className:'lab'});
    }
}
const fit=()=>{
    map.invalidateSize();
    if(bounds.length) map.fitBounds(bounds,{paddingTopLeft:[85,50],paddingBottomRight:[115,50],maxZoom:6});
    else map.setView([67,135],3);
    draw();
};
fit();
map.on('zoomend moveend',draw);
let lastWidth=document.getElementById('map').clientWidth;
new ResizeObserver(()=>{const w=document.getElementById('map').clientWidth;if(w&&w!==lastWidth){lastWidth=w;fit();}}).observe(document.getElementById('map'));
map.attributionControl.setPrefix(false);map.attributionControl.addAttribution('Natural Earth · Leaflet');
