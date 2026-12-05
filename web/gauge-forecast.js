'use strict';
const GaugeForecast=(()=>{
 const escape=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
 const date=v=>v?String(v).slice(0,10).split('-').reverse().join('.'):'нет даты';
 const num=v=>v===null||v===undefined?'нет данных':Number(v).toLocaleString('ru-RU',{maximumFractionDigits:2});
 const colors={favorable:'#328167',closed:'#bd5149',uncertain:'#be8b27',low:'#328167',watch:'#be8b27',high:'#bd5149',unknown:'#7f909a',not_applicable:'#7f909a'};
 const neutral={status:'unknown',label:'Нет свежей оценки',reason:'Ожидаем данные для выбранного горизонта.',can_pass:null};
 function checked(value,valid,now=Date.now()){
  if(!valid||!value)return {...neutral};
  if(value.fetched_at){const age=now-Date.parse(value.fetched_at);if(!Number.isFinite(age)||age<0||age>26*3600000)return {...neutral,reason:'Выпуск устарел или имеет будущую дату.'};}
  return value;
 }
 function sparkline(curve){
  if(!curve?.some(p=>Number.isFinite(p.discharge_m3s)))return '';
  const values=curve.map(p=>p.discharge_m3s).filter(v=>Number.isFinite(v)),lo=Math.min(...values),hi=Math.max(...values);
  let d='',previous=false;
  curve.forEach((p,i)=>{if(!Number.isFinite(p.discharge_m3s)){previous=false;return;}const x=8+i*264/Math.max(1,curve.length-1),y=64-(p.discharge_m3s-lo)*52/(hi-lo||1);d+=(previous?' L':' M')+x.toFixed(1)+' '+y.toFixed(1);previous=true;});
  return `<figure class="water-chart"><svg viewBox="0 0 280 76" role="img" aria-label="Прогноз модельного расхода по дням"><path d="${d}" fill="none" stroke="#36829b" stroke-width="2.5"/></svg><figcaption>${date(curve[0].date)} — ${date(curve.at(-1).date)} · ${num(lo)}–${num(hi)} м³/с</figcaption></figure>`;
 }
 class Layer{
  constructor({catalogue,winter,onChange=()=>{}}){this.catalogue=catalogue;this.winter=winter;this.onChange=onChange;this.days=14;this.mode='ice';this.data=null;this.degraded=false;this.request=0;this.receivedAt=Date.now();}
  now(){return this.data?Date.parse(this.data.as_of)+(Date.now()-this.receivedAt):this.winter.now();}
  ice(g){const p=this.winter.profile(g.id);return checked(p?.window_at,!this.winter.degraded&&this.winter.profileFresh(p)&&Number(this.winter.data?.days)===this.days,this.winter.now());}
  water(g){return checked(this.data?.gauges?.find(row=>row.id===g.id)?.assessment,!this.degraded&&Number(this.data?.days)===this.days,this.now());}
  assessment(g){const a=this.mode==='ice'?this.ice(g):this.water(g);return {...a,target_date:a.target_date||new Date(this.now()+this.days*86400000).toISOString().slice(0,10)};}
  targetProfile(g){const p=this.winter.profile(g.id);return Number(this.winter.data?.days)===this.days&&this.winter.profileFresh(p)?p:null;}
  color(g){return colors[this.assessment(g).status]||colors.unknown;}
  async refresh(){
   const sequence=++this.request;
   try{const r=await fetch('/api/gauge-water?days='+this.days);if(!r.ok)throw Error(r.status);const data=await r.json();if(sequence!==this.request)return;if(Number(data.days)!==this.days)throw Error('wrong horizon');this.data=data;this.receivedAt=Date.now();this.degraded=false;}
   catch(error){if(sequence!==this.request)return;this.degraded=true;}
   this.paintControls();this.onChange();
  }
  paintControls(){
   if(typeof document==='undefined')return;
   const el=document.getElementById('gauge-target-date');if(!el)return;
   const target=this.mode==='ice'?this.winter.data?.target_date:this.data?.target_date;
   const matching=this.mode==='ice'?Number(this.winter.data?.days)===this.days:Number(this.data?.days)===this.days;
   el.textContent=matching&&target?'На '+date(target)+' · UTC':'Пересчитываем дату…';
   const labels=this.mode==='ice'?['В модельном окне','Граница окна','Вне окна','Нет оценки']:['Без сигнала','Пониженная водность','Высокий сигнал','Нет оценки'];
   document.getElementById('gauge-color-legend').innerHTML=labels.map((v,i)=>`<span><i style="background:${[colors.low,colors.watch,colors.high,colors.unknown][i]}"></i>${v}</span>`).join('');
   const errors=this.data?.gauges?.filter(g=>g.assessment.status==='unknown').length||0;
   document.getElementById('water-freshness').textContent=this.degraded?'Расход: источник недоступен':this.data?.updating?'Обновляем расход…':this.data?.checked_at?`Расход: проверено ${date(this.data.checked_at)}${errors?' · без оценки: '+errors:''}`:'Расход: ожидаем первый сбор';
  }
  tooltip(g){
   const a=this.assessment(g),p=this.targetProfile(g);
   const detail=this.mode==='ice'?`Модельная толщина на дату: ${num(p?.target_ice_cm)} см`:`Модельный расход: ${num(a.discharge_m3s)} м³/с${a.threshold_q20_m3s!==undefined?'<br>Сезонный Q20: '+num(a.threshold_q20_m3s)+' м³/с':''}`;
   return `<div class="ice-tooltip"><strong>${escape(g.river)} · ${escape(g.name)}</strong><small>Пост ${escape(g.station_code)} · через ${this.days} дн. · ${date(a.target_date)}</small><p class="forecast-badge" style="--forecast-color:${this.color(g)}">${escape(a.label)}</p><p>${detail}</p><small>${escape(a.reason)}</small><b>${this.mode==='ice'?'Проезд требует статуса конкретной переправы.':'Расход не определяет глубину и проход судна.'}</b><small>Нажмите для графика и источников.</small></div>`;
  }
  card(g){
   const a=this.assessment(g),w=this.water(g),p=this.targetProfile(g);
   const basis=a.basis==='climatology_tail'?'После погодного горизонта используется климатология.':a.basis==='weather_forecast'?'Рост льда использует доступный погодный прогноз; даты событий имеют отдельную неопределённость.':'';
   return `<section class="gauge-forecast-card" data-gauge-forecast="${escape(g.id)}"><div class="eyebrow">${this.mode==='ice'?'ЛЕДОВОЕ ОКНО':'СИГНАЛ МАЛОВОДЬЯ'}</div><h3>Через ${this.days} дней · ${date(a.target_date)}</h3><span class="forecast-badge" style="--forecast-color:${this.color(g)}">${escape(a.label)}</span><p>${escape(a.reason)}</p>${this.mode==='ice'?`<p>Расчётная толщина: <strong>${num(p?.target_ice_cm)} см</strong>.</p><small>${basis} Зелёный цвет означает положение в окне модели, а не разрешение на проезд.</small>`:`<p>Прогноз Q: <strong>${num(w.discharge_m3s)} м³/с</strong>${w.threshold_q20_m3s!==undefined?'<br>Q20 / Q35: '+num(w.threshold_q20_m3s)+' / '+num(w.threshold_q35_m3s)+' м³/с':''}</p>${sparkline(w.curve)}${w.curve?.length?`<details><summary>Расход по дням</summary><table class="water-days"><thead><tr><th>Дата</th><th>Q, м³/с</th></tr></thead><tbody>${w.curve.map(r=>`<tr><td>${date(r.date)}</td><td>${num(r.discharge_m3s)}</td></tr>`).join('')}</tbody></table></details>`:''}<small>Модель GloFAS · ячейка рядом с постом. Сезонные Q20/Q35 — статистические ориентиры, не судоходные ограничения. Соответствие ячейки руслу требует проверки.</small>${w.fetched_at?'<p class="ice-caption">Загрузка: '+date(w.fetched_at)+'</p>':''}${/^https?:\/\//i.test(w.source_url||'')?`<a href="${escape(w.source_url)}" target="_blank" rel="noopener noreferrer">Источник модельного расхода ↗</a>`:''}`}</section>`;
  }
  river(name){
   const normalize=v=>String(v).toLowerCase().replace(/ё/g,'е');
   const gauges=this.catalogue().gauges.filter(g=>normalize(g.river)===normalize(name));
   const states=gauges.map(g=>this.water(g).status),covered=states.filter(s=>['low','watch','high'].includes(s)).length;
   const status=states.includes('high')?'high':states.includes('watch')?'watch':covered&&covered===gauges.length?'low':'unknown';
   return {status,color:colors[status],covered,total:gauges.length};
  }
  riverTooltip(name){const r=this.river(name);return `<strong>${escape(name)}</strong><br>Маловодье через ${this.days} дн.: оценены ${r.covered} из ${r.total} постов.<br>${r.status==='high'?'На части постов высокий сигнал.':r.status==='watch'?'Есть сигнал пониженной водности.':r.status==='low'?'В ячейках постов сигнал не выявлен.':'Недостаточно данных для общей оценки.'}<br>Это не глубины всего фарватера и не допуск судна.`;}
 }
 return {Layer,checked,colors,sparkline};
})();
if(typeof module!=='undefined')module.exports=GaugeForecast;
if(typeof window!=='undefined')window.GaugeForecast=GaugeForecast;
