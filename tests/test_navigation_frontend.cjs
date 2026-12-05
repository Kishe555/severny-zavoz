const test=require('node:test');const assert=require('node:assert/strict');const fs=require('node:fs');const vm=require('node:vm');const path=require('node:path');
function fixture(){
 const elements=new Map();const get=id=>{if(!elements.has(id))elements.set(id,{value:'',checked:true,disabled:false,textContent:'',innerHTML:'',addEventListener(){},classList:{toggle(){}}});return elements.get(id);};
 const ctx=vm.createContext({window:{},Date,Intl,Map,Set,URLSearchParams,clearTimeout(){},setTimeout(){return 1;},
  document:{getElementById:get,addEventListener(){},querySelector(){return null;}},fetch:async()=>{throw Error('offline');}});
 vm.runInContext(fs.readFileSync(path.join(__dirname,'../web/weather.js'),'utf8'),ctx);ctx.WeatherLayer=ctx.window.WeatherLayer;
 vm.runInContext(fs.readFileSync(path.join(__dirname,'../web/navigation.js'),'utf8'),ctx);ctx.NavigationLayer=ctx.window.NavigationLayer;
 const network={points:[{id:'a',name:'A'},{id:'b',name:'B'}],routes:[{id:'ab',origin:'a',destination:'b',mode:'water'}]};
 const weather={enabled:true};const nav=new ctx.NavigationLayer(network,()=>{},()=>{},weather);
 get('nav-route').value='ab';get('nav-filter').value='all';
 return {nav,get,ctx,weather};
}
test('initial card never claims a passage before conditions load',()=>{const {nav}=fixture();assert.match(nav.detail(nav.network.routes[0]),/Нет полного допуска/);});
test('unavailable service overrides a previously conditional result',()=>{const {nav}=fixture();nav.result={route_id:'ab',status:'conditional'};nav.degraded=true;assert.equal(nav.row('ab').status,'unknown');});
test('editing inputs invalidates the result and leaves recalculation available',()=>{const {nav,get}=fixture();nav.result={route_id:'ab',status:'conditional'};get('nav-check').disabled=true;nav.invalidate();assert.equal(nav.result,null);assert.equal(get('nav-check').disabled,false);assert.equal(get('nav-export').disabled,true);});
test('historical assessment disables live weather and restores the previous choice',()=>{const {nav,get,weather}=fixture();get('nav-asof').value='2023-08-15';nav.status();assert.equal(weather.enabled,false);assert.equal(get('weather-toggle').disabled,true);get('nav-asof').value=nav.today;nav.data={is_live:true,counts:{}};nav.status();assert.equal(weather.enabled,true);assert.equal(get('weather-toggle').disabled,false);});
test('a different voyage date also excludes current weather',()=>{const {nav,get,weather}=fixture();get('nav-departure').value='2027-07-01T10:00';nav.data={is_live:true,counts:{}};nav.status();assert.equal(weather.enabled,false);});
test('late response cannot revive a result after the draft was edited',async()=>{const {nav,ctx}=fixture();let finish;ctx.fetch=()=>new Promise(resolve=>{finish=resolve;});const pending=nav.check();nav.invalidate();finish({ok:true,json:async()=>({route_id:'ab',label:'old',status:'conditional',risk:'conditional'})});await pending;assert.equal(nav.result,null);});
test('vessel times are serialized with the explicit Yakutsk offset',()=>{const {nav}=fixture();assert.equal(nav.localTime('2026-07-01T09:30'),'2026-07-01T09:30:00+09:00');assert.equal(nav.localTime('2026-07-01T09:30:15'),'2026-07-01T09:30:15+09:00');});
