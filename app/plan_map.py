"""Two comparable schematic maps: direction, tonnes and added transport."""
from collections import defaultdict
from html import escape
import json
import re

from app.lena_case_map import ASSETS, map_payload
from okno import plan_digest as D

COLORS = {'суда': '#1f3864', 'лихтеры': '#1f8a7a', 'авиация': '#d9822b', 'зимник': '#8a5a2b', 'автомобиль': '#8a5a2b', 'железная дорога':'#7b5999'}


def _totals(rows):
    out = defaultdict(float)
    for row in rows:
        out[row['route_id']] += row['quantity_t']
    return out


def map_data(scenario, result, kind='proposal', other=None):
    """Keep moved tonnes separate from intent, and share both maps' layout."""
    if kind not in ('baseline', 'proposal'):
        raise ValueError('Неизвестный вариант карты')
    empty = dict(movements=[], locked_movements=[])
    baseline, proposal = (result, other or empty) if kind == 'baseline' else (other or empty, result)
    payload = map_payload(scenario, baseline, proposal)
    routes = {r['id']: r for r in payload['routes']}
    nodes = {n['id']: n for n in payload['nodes']}
    before, after, planned = (_totals(payload[key]) for key in ('baseline', 'proposal', 'assigned'))
    current = before if kind == 'baseline' else after
    edges = []
    for rid, r in routes.items():
        q, old = current[rid], before[rid]
        status = 'used'
        if q <= D.EPS:
            if kind == 'proposal' and before[rid] > D.EPS:
                status = 'dropped'
            elif planned[rid] > D.EPS:
                status = 'blocked'
            else:
                continue
        elif kind == 'proposal' and other and old <= D.EPS and planned[rid] <= D.EPS:
            status = 'new'
        tr = r['transport_label']
        changed = kind == 'proposal' and other and status == 'used' and abs(q-old) > max(.01, old*1e-7)
        # Постоянная подпись — только у того, что важно на этой карте: на исходной — плечи с перевозками,
        # на корректировке — добавленные и изменённые плечи. Остальное видно по наведению.
        label = f'{tr.capitalize()} · {D.W.t(q)}'
        if status == 'new':
            label = f'+ {tr} · {D.W.t(q)}'
        elif status in ('blocked', 'dropped'):
            label = f'{tr.capitalize()} · отправок нет'
        elif changed:
            label += f' (было {D.W.t(old)})'
        added = kind == 'proposal' and other and q > D.EPS and old <= D.EPS  # плечо или отправки, которых не было
        if added:
            label = f'+ {tr} · {D.W.t(q)}'
        show = bool(added)  # на карте подписано только добавленное; объёмы остальных плеч — в подсказке
        path = f"{nodes[r['origin']]['name']} → {nodes[r['destination']]['name']}"
        tip = f'<b>{escape(path)}</b><br>{escape(label)}<br>{escape(r["name"])}<br>Транспорт: {escape(tr)}'
        tip += f'<br>Исходный вариант: {escape(D.W.t(before[rid]))}<br>Корректировка: {escape(D.W.t(after[rid]))}'
        if status == 'blocked':
            tip += f'<br>В задании: {escape(D.W.t(planned[rid]))}. Отправок на этом плече в расчёте нет.'
        tip += '<br>Тонны на одном плече; перевалка не увеличивает объём поставки.'
        edges.append(dict(id=rid, a=r['origin'], b=r['destination'], transport=tr,
                          color='#929ca8' if status in ('blocked', 'dropped') else COLORS.get(tr, '#555'),
                          status=status, label=label, show_label=show, added=bool(added), tip=tip, quantity_t=q,
                          before_t=before[rid], after_t=after[rid], air=r['mode']=='air'))

    notes = []
    if kind == 'proposal' and other:
        for edge in edges:
            if edge['status'] != 'new':
                if edge['show_label']:
                    route = escape(nodes[edge['a']]['name'])+' → '+escape(nodes[edge['b']]['name'])
                    notes.append(f'<b>Добавлены отправки: {escape(edge["transport"])}</b> · {route} · '
                                 f'<b>{escape(D.W.t(edge["quantity_t"]))}</b> (в исходном варианте 0 т).')
                continue
            same = [r for rid, r in routes.items() if rid != edge['id'] and before[rid] > D.EPS
                    and r['origin']==edge['a'] and r['destination']==edge['b']]
            route = escape(nodes[edge['a']]['name'])+' → '+escape(nodes[edge['b']]['name'])
            title = 'Добавлен транспорт' if same else 'Добавлено плечо'
            line = f'<b>{title}: {escape(edge["transport"])}</b> · {route} · <b>{escape(D.W.t(edge["quantity_t"]))}</b>.'
            for r in same:
                if after[r['id']] > D.EPS:
                    line += f' Сохранили перевозки «{escape(r["transport_label"])}»: {escape(D.W.t(after[r["id"]]))}.'
                else:
                    line += f' Вместо «{escape(r["transport_label"])}»: было {escape(D.W.t(before[r["id"]]))}, стало 0 т.'
            if same:
                line += ' Пункты этого участка не изменились.'
            notes.append(line)
    if not notes:
        notes = ['<b>Исходный вариант.</b> Наведите на линию — транспорт и объём на плече.'
                 if kind=='baseline' else '<b>Корректировка.</b> Новых плеч и отправок нет; изменения объёмов — по наведению на линию.']
    layout = [dict(id=r['id'], a=r['origin'], b=r['destination']) for r in routes.values()]
    return dict(nodes=list(nodes.values()), edges=edges, layout=layout, notes=notes, kind=kind)


def html(scenario, result, kind='proposal', other=None, height=520):
    data = map_data(scenario, result, kind, other)
    payload = json.dumps(data, ensure_ascii=False, allow_nan=False).replace('<', '\\u003c')
    transports = {edge['transport'] for edge in data['edges']}
    legend = ''.join(f'<span><i style="background:{color}"></i>{label}</span>'
                     for label, color in COLORS.items() if label in transports)
    renderer = (ASSETS.parent/'plan_map.js').read_text()
    renderer = renderer.replace('__LAND__', (ASSETS/'land.geojson').read_text()).replace('__RIVERS__', (ASSETS/'rivers.geojson').read_text())
    replacements = {
        '__LEAFLET_CSS__': (ASSETS/'leaflet.css').read_text(),
        '__LEAFLET_JS__': (ASSETS/'leaflet.js').read_text(),
        '__RENDERER__': renderer, '__PAYLOAD__': payload, '__HEIGHT__': str(height), '__LEGEND__': legend,
        '__NOTES__': '<br>'.join(data['notes']), '__KIND__': kind,
    }
    return re.sub(r'__[A-Z_]+__', lambda m:replacements[m.group()], TEMPLATE)


TEMPLATE = r'''<!doctype html><html lang="ru"><head><meta charset="utf-8"><style>__LEAFLET_CSS__
*{box-sizing:border-box}body{margin:0;font:12px Arial,sans-serif;color:#233c55}
.shell{height:__HEIGHT__px;display:flex;flex-direction:column;border:1px solid #dce5eb;border-radius:8px;overflow:hidden}
.summary{height:92px;flex-shrink:0;overflow:auto;padding:10px 12px;line-height:1.55;background:#f3f8fc;border-bottom:1px solid #dce5eb}
body.proposal .summary{background:#edf8f4;border-left:4px solid #1f8a7a}
#map{flex:1;min-height:0;background:#e3edf5}
.lab{white-space:nowrap;border:0;background:#ffffffed;padding:3px 6px;font-size:12px;font-weight:600;color:#1f3864;box-shadow:none}
.edge{white-space:pre;text-align:center;border:1px solid #dce5eb;padding:4px 7px;font-size:11px;font-weight:600;line-height:1.35;box-shadow:0 1px 5px #253c5520;background:#ffffffef}
.edge.new{background:#1f8a7a;color:#fff;border:0}.edge.changed{background:#fff7e8;color:#7a4d06;border-color:#e3b768}
.arrow{background:none;border:0;pointer-events:none}.leaflet-tooltip{max-width:290px}
.legend{flex-shrink:0;background:white;padding:7px 10px;font-size:10px;line-height:1.6;border-top:1px solid #dce5eb}
.legend span{margin-right:9px;white-space:nowrap}.legend i{display:inline-block;width:15px;height:4px;margin-right:4px;vertical-align:middle}
.note{color:#637589}.leaflet-control-attribution{font-size:9px}
</style></head><body class="__KIND__"><div class="shell"><div class="summary">__NOTES__</div><div id="map" aria-label="Направление, транспорт и объём перевозки"></div>
<div class="legend">__LEGEND__<span>➜ направление перевозки</span><br><span class="note">Подписано только добавленное. Наведите на линию — транспорт и тонны до и после. Пунктир — нет отправок.</span></div></div>
<script>__LEAFLET_JS__</script><script>const data=__PAYLOAD__;__RENDERER__</script></body></html>'''
