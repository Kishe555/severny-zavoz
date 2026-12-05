const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const context=vm.createContext({window:{},Date,Map,Set,clearTimeout(){},setTimeout(){return 1;},
 document:{getElementById(){return {value:'all',addEventListener(){}};},addEventListener(){}},fetch:async()=>{throw Error('offline');}});
vm.runInContext(fs.readFileSync(require('node:path').join(__dirname,'../web/weather.js'),'utf8'),context);
const Layer=context.WeatherLayer=context.window.WeatherLayer;
function layer(){
 const result=Object.create(Layer.prototype);
 Object.assign(result,{network:{points:[{id:'a'},{id:'b'}],routes:[{id:'ab',origin:'a',destination:'b'}]},
  data:{refresh_interval_minutes:120,points:['a','b'].map(id=>({id,level:'calm',freshness:'fresh',fetched_at:new Date().toISOString()}))},
  degraded:false,enabled:true,onChange(){},renderStatus(){}});
 return result;
}
test('one unknown endpoint cannot make a direction calm',()=>{const l=layer();l.data.points.pop();assert.equal(l.routeLevel('ab'),'unknown');});
test('a known high factor is preserved when the other endpoint is missing',()=>{const l=layer();l.data.points.pop();l.data.points[0].level='high';assert.equal(l.routeLevel('ab'),'high');});
test('client-side expiry never leaves old weather calm',()=>{const l=layer();l.data.points[0].fetched_at=new Date(Date.now()-3*3600000).toISOString();assert.equal(l.routeLevel('ab'),'unknown');});
test('failed polling downgrades cached weather without losing it',async()=>{const l=layer();await l.load();assert.equal(l.degraded,true);assert.equal(l.routeLevel('ab'),'unknown');assert.equal(l.data.points.length,2);});
test('provider strings are escaped before HTML rendering',()=>assert.equal(Layer.escape('<script>'), '&lt;script&gt;'));
test('historical navigation mode excludes current weather from cards and badges',()=>{
 const l=layer();l.historical=true;
 assert.equal(l.point('a').level,'unknown');
 assert.equal(l.badge('ab'),'');
 assert.match(l.detail(l.network.routes[0]),/Текущий прогноз исключён/);
});
test('initial route details render before any forecast has loaded',()=>{
 const network=layer().network;
 const l=new Layer(()=>{},network);
 assert.match(l.detail(network.routes[0]),/Погодные условия направления/);
 assert.equal(l.routeLevel('ab'),'unknown');
});
