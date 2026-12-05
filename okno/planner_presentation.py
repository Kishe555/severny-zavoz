"""Compact human tables and one complete offline report; no solver decisions."""
from collections import defaultdict
from datetime import timedelta
import html
import io
import json
from zipfile import ZipFile, ZIP_DEFLATED

import pandas as pd

from . import planner_weekly as W
from .northern_supply import day


def tonnes(value,quantity):
    if abs(value)<=max(1e-6,quantity*1e-7):return 0.
    return round(value,6 if abs(value)<1 else 1)


def orders_table(s, cmp):
    names={n['id']:n['name'] for n in s['nodes']}
    out=[]
    for o in cmp['proposal']['orders']:
        tolerance=max(1e-6,o['quantity_t']*1e-7)
        state=('Выполнен' if o['remaining_t']<=tolerance and o['due_gap_t']<=tolerance else
               'Срок вне горизонта' if not o['deadline_assessed'] else
               'Доставлен с опозданием' if o['remaining_t']<=tolerance else 'Осталась недопоставка')
        out.append({'Заказ':o['order_id'],'Получатель':names[o['destination']],
                    'Нужно, т':tonnes(o['quantity_t'],o['quantity_t']),'Срок':o['due_on'],
                    'Доставлено, т':tonnes(o['delivered_t'],o['quantity_t']),'В срок, т':tonnes(o['on_time_t'],o['quantity_t']),
                    'Осталось, т':tonnes(o['remaining_t'],o['quantity_t']),'Результат':state})
    return pd.DataFrame(out)


def costs_table(cmp):
    return pd.DataFrame([{'Статья':name,'Исходный план, ₽':round(cmp['baseline']['costs'].get(key,0)),
                          'Корректировка, ₽':round(cmp['proposal']['costs'].get(key,0))}
                         for key,name in W.COSTS.items()]+[
                         {'Статья':'ИТОГО','Исходный план, ₽':round(cmp['baseline']['remaining_cost_rub']),
                          'Корректировка, ₽':round(cmp['proposal']['remaining_cost_rub'])}])


def weekly_compact(s, result, order_id=None):
    rows=[]
    orders={o['id']:o for o in s['orders']}
    routes={r['id']:r for r in s['routes']}
    locked=[dict(m,departure=m['departed_on'],arrival=m.get('expected_arrival_on') or m.get('arrival'),
                 origin=routes[m['route_id']]['origin'],destination=routes[m['route_id']]['destination'],cost_rub=0.)
            for m in result.get('locked_movements',[])]
    own=[m for m in result['movements']+locked if order_id is None or m['order_id']==order_id]
    for first,last in W.weeks(s):
        moves=[m for m in own if first<=day(m['departure'])<=last]
        starts=[m for m in moves if orders[m['order_id']]['origin']==m['origin']]
        arrivals=[m for m in own if first<=day(m['arrival'])<=last and orders[m['order_id']]['destination']==m['destination']]
        if not moves and not arrivals:
            continue
        sent=sum(m['quantity_t'] for m in starts)
        received=sum(m['quantity_t'] for m in arrivals)
        rows.append({'Неделя':f'{first:%d.%m}–{last:%d.%m}',
                     'Отправлено со склада отправителя, т':tonnes(sent,sent),
                     'Прибыло получателям, т':tonnes(received,received)})
    return pd.DataFrame(rows,columns=['Неделя','Отправлено со склада отправителя, т','Прибыло получателям, т'])


def actions_table(s, cmp):
    routes={r['id']:r['name'] for r in s['routes']}
    rows=[]
    reasons={c['order_id']:c['reason'] for c in cmp.get('changes',[])}
    for order in s['orders']:
        oid=order['id']
        def summarize(variant):
            own=[m for m in cmp[variant]['movements'] if m['order_id']==oid]
            schedule=defaultdict(float)
            for m in own:schedule[(m['route_id'],m['departure'])]+=m['quantity_t']
            return own,schedule
        old,a=summarize('baseline');new,b=summarize('proposal')
        tolerance=max(1e-6,order['quantity_t']*1e-7)
        if a.keys()==b.keys() and all(abs(a[k]-b[k])<=tolerance for k in a):continue
        def path(moves):return ' → '.join(dict.fromkeys(routes[m['route_id']] for m in sorted(moves,key=lambda m:m['departure']))) or 'Нет отправок'
        rows.append({'Заказ':oid,'Было':path(old),'Стало':path(new),
                     'Первая отправка':min((m['departure'] for m in new),default='Нет отправок'),
                     'Причина':reasons.get(oid,'Перенос отправок или загрузки при соблюдении ограничений')})
    return pd.DataFrame(rows,columns=['Заказ','Было','Стало','Первая отправка','Причина'])


def scenario_row(name,s,cmp):
    b,p=cmp['baseline'],cmp['proposal']
    return {'Сценарий':name,'В срок: было → стало, т':f"{sum(o['on_time_t'] for o in b['orders']):,.0f} → {sum(o['on_time_t'] for o in p['orders']):,.0f}".replace(',',' '),
            'Доставлено, т':round(p['delivered_t'],1),'Осталось, т':round(p['remaining_t'],1),'Расходы, ₽':round(p['remaining_cost_rub']),
            'Результат':'Выполнен' if p['status']=='optimal' else 'Неполный план'}


def full_report(s,cmp,extra=None):
    """One ZIP contains full inputs/results, readable HTML, tables and audit."""
    tables={'orders':orders_table(s,cmp),'costs':costs_table(cmp),'changes':actions_table(s,cmp),
            'weekly_original':W.weekly(s,cmp['baseline']), 'weekly_proposal':W.weekly(s,cmp['proposal'])}
    details=dict(extra or {})
    if s.get('organization_id')=='energotranssnab' or any(r.get('facility_id') for r in s['inventory']):
        from . import organizations as O
        tables.update(energy_supply=O.supply_table(s,cmp),tariffs=O.tariff_table(s))
        details['supply_monitoring']=O.supply_rows(s,cmp)
        if s.get('organization_id')==O.ORG_ID:details['organization']=O.profile()
    body=['<!doctype html><meta charset="utf-8"><title>Полный отчёт планировщика</title>',
          '<style>body{font:14px sans-serif;max-width:1400px;margin:30px auto;padding:16px}table{border-collapse:collapse;font-size:12px}th,td{border:1px solid #ccd;padding:7px;text-align:left}pre{white-space:pre-wrap;overflow-wrap:anywhere}</style>',
          '<h1>'+html.escape(s.get('title','План поставок'))+'</h1>',
          '<p>'+html.escape(W.verdict(s,cmp))+'</p>',
          '<p>Объёмы — тонны; расходы — рубли. Будущий незапланированный довоз не считается выполненным или оплаченным.</p>']
    if s.get('synthetic'):body.append('<p><b>Демонстрационные данные и допущения; не реальный план оператора.</b></p>')
    for name,frame in tables.items():body.extend(['<h2>'+html.escape(name)+'</h2>',frame.to_html(index=False,escape=True,na_rep='—')])
    for name,value in [('Входные данные',s),('Полный результат, причины и ограничения',cmp),('Дополнительные данные',details)]:
        body.extend(['<h2>'+name+'</h2>','<pre>'+html.escape(json.dumps(value,ensure_ascii=False,indent=2,default=str))+'</pre>'])
    out=io.BytesIO()
    with ZipFile(out,'w',ZIP_DEFLATED) as z:
        z.writestr('report.html','\n'.join(body))
        for name,value in [('scenario.json',s),('result.json',cmp),('details.json',details)]:
            z.writestr(name,json.dumps(value,ensure_ascii=False,indent=2,default=str))
        for name,frame in tables.items():z.writestr(name+'.csv',frame.to_csv(index=False,sep=';').encode('utf-8-sig'))
    return out.getvalue()
