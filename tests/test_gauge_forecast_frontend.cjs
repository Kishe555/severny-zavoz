const test=require('node:test');
const assert=require('node:assert/strict');
const G=require('../web/gauge-forecast.js');
const now=Date.parse('2026-12-05T12:00:00Z');
const gauge={id:'g',river:'Лена',name:'<test>',station_code:'3045'};
function layer(){
 const winter={now:()=>now,profile:()=>null,profileFresh:()=>false,data:{days:14},degraded:false};
 const l=new G.Layer({catalogue:()=>({gauges:[gauge]}),winter});
 l.mode='water';l.data={days:14,as_of:'2026-12-05T12:00:00Z',gauges:[{id:'g',assessment:{status:'low',label:'Сигнал не выявлен',target_date:'2026-12-19',fetched_at:'2026-12-05T11:00:00Z',discharge_m3s:100}}]};
 return l;
}
test('horizon change and failed polling invalidate old favorable colors immediately',()=>{
 const l=layer();assert.equal(l.assessment(gauge).status,'low');
 l.days=21;assert.equal(l.assessment(gauge).status,'unknown');
 l.days=14;l.degraded=true;assert.equal(l.assessment(gauge).status,'unknown');
});
test('future and expired responses are neutral',()=>{
 for(const fetched_at of ['2026-12-06T00:00:00Z','2026-12-01T00:00:00Z','invalid'])
  assert.equal(G.checked({status:'low',fetched_at},true,now).status,'unknown');
});
test('tooltip escapes station content and separates water abundance from depth',()=>{
 const l=layer(),html=l.tooltip(gauge);
 assert.match(html,/&lt;test&gt;/);assert.match(html,/через 14/);
 assert.match(html,/Расход не определяет глубину/);
 assert.match(l.card(gauge),/м³\/с/);
});
test('a river with missing posts cannot be entirely green; a high signal is retained',()=>{
 const l=layer();l.catalogue=()=>({gauges:[gauge,{...gauge,id:'uncovered'}]});
 assert.equal(l.river('Лена').status,'unknown');
 l.data.gauges[0].assessment.status='high';
 assert.equal(l.river('Лена').status,'high');
 assert.equal(l.river('Лена').covered,1);
});
test('curve preserves null gaps and accepts a zero discharge',()=>{
 const html=G.sparkline([{date:'2026-08-01',discharge_m3s:0},{date:'2026-08-02',discharge_m3s:null},{date:'2026-08-03',discharge_m3s:10}]);
 assert.equal((html.match(/ M/g)||[]).length,2);
 assert.ok(!html.includes('NaN'));
});
