const test=require('node:test');
const assert=require('node:assert/strict');
const path=require('node:path');
const fs=require('node:fs');
const Atlas=require('../web/route-map.js');
const data=JSON.parse(fs.readFileSync(path.join(__dirname,'../data/routes/atlas.json'),'utf8'));
const selection=(changes={})=>Atlas.filterRoutes(data,{basin:'all',mode:'all',query:'',transferOnly:false,...changes});

test('four transport groups preserve winter roads and ferries as car transport',()=>{
 assert.equal(Atlas.group('winter'),'road');
 assert.equal(Atlas.group('road_ferry'),'road');
 assert.equal(Atlas.group('sea'),'river');
 for(const mode of ['road','rail','river','air'])assert.ok(selection({mode}).length>0);
});
test('choosing a mode retains the whole multimodal chain',()=>{
 const rail=selection({mode:'rail'}).find(r=>r.id==='rail-yakutsk');
 assert.deepEqual(rail.legs.map(l=>l.mode),['rail','road_ferry']);
 const coal=selection({mode:'road',basin:'yana'}).find(r=>r.id==='yana-water-winter');
 assert.deepEqual(coal.legs.map(l=>l.mode),['river','sea','river','winter']);
});
test('search finds intermediate points, normalizes ё, and combines with basin',()=>{
 assert.ok(selection({query:'Тополиное',basin:'yana'}).some(r=>r.id==='winter-yana-coal'));
 assert.ok(selection({query:'Оленек',mode:'air'}).some(r=>r.id==='air-olenek'));
 assert.equal(selection({query:'Тополиное',basin:'indigirka'}).length,0);
 assert.equal(selection({query:'несуществующий маршрут'}).length,0);
});
test('transport-change filter includes ferry chains without inventing cargo transfer',()=>{
 const rows=selection({transferOnly:true});
 assert.ok(rows.some(r=>r.id==='road-bestyakh'));
 assert.ok(rows.some(r=>r.id==='yana-water-winter'));
 assert.ok(rows.every(r=>!r.id.startsWith('air-')));
 assert.equal(data.journeys.find(r=>r.id==='road-bestyakh').transitions.length,0);
});
test('source strings are escaped and executable URL schemes are refused',()=>{
 assert.equal(Atlas.esc('<img src=x onerror="x">'),'&lt;img src=x onerror=&quot;x&quot;&gt;');
 assert.equal(Atlas.safeUrl('javascript:alert(1)'),'#');
 assert.equal(Atlas.safeUrl('https://example.org/source'),'https://example.org/source');
});
