const test=require('node:test');
const assert=require('node:assert/strict');
const W=require('../web/winter.js');
const now=Date.parse('2026-12-05T12:00:00Z');
function fixture(){return {crossing:{assessment:{status:'open',can_pass:true,label:'Открыто до 5 т',record:{published_at:'2026-12-05T00:00:00Z',available_at:'2026-12-05T11:00:00Z'}}},data:{sources:{roads:{status:'ok',last_success_at:'2026-12-05T11:00:00Z'}}}};}
test('only fresh dated official state is retained',()=>{const {crossing,data}=fixture();assert.equal(W.currentAssessment(crossing,data,false,now).can_pass,true);});
test('failed polling, source failure, expiry or missing dates cannot leave a green status',()=>{
 for(const change of [
  f=>f.data.sources.roads.status='error',
  f=>f.data.sources.roads.last_success_at='2026-12-01T00:00:00Z',
  f=>f.crossing.assessment.record.published_at='2026-11-25T00:00:00Z',
  f=>f.crossing.assessment.record.available_at='2026-12-06T00:00:00Z',
  f=>delete f.data.sources.roads.last_success_at,
 ]){const f=fixture();change(f);assert.equal(W.currentAssessment(f.crossing,f.data,false,now).can_pass,null);}
 const f=fixture();assert.equal(W.currentAssessment(f.crossing,f.data,true,now).can_pass,null);
});
test('changing vehicle mass invalidates prior status before the response arrives',()=>{
 const f=fixture(),layer=new W.Layer({catalogue:()=>({})});
 layer.data={...f.data,as_of:'2026-12-05T12:00:00Z',load_t:3,crossings:[{id:'one',...f.crossing}]};layer.load=20;
 assert.equal(layer.assessment('one').can_pass,null);
});
test('event methods distinguish ML, climatology and uncalibrated physics scenarios',()=>{
 const event={date:'2027-05-01',earliest:'2027-04-28',latest:'2027-05-10'};
 assert.match(W.eventHTML({...event,method:'historical_quantiles'},'Таяние'),/Многолетний ориентир/);
 assert.match(W.eventHTML({...event,method:'m1_close'},'Таяние'),/М1 · прогноз/);
 assert.match(W.eventHTML({...event,method:'stefan_sensitivity'},'Рост'),/Чувствительность/);
 assert.match(W.eventHTML(null,'Рост'),/Нет оценки/);
});
test('river gauge tooltip never turns modelled ice into permission',()=>{
 const g={id:'g',name:'<test>',river:'Лена',station_code:'3045'};
 const layer=new W.Layer({catalogue:()=>({})});
 const html=layer.gaugeTooltip(g);
 assert.match(html,/Проезд по посту не подтверждается/);
 assert.match(html,/&lt;test&gt;/);
 assert.equal(W.safeUrl('javascript:alert(1)'),'#');
});
