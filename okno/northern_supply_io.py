"""CSV contracts and auditable exports for the Lena pilot."""
from copy import deepcopy
import csv
from datetime import datetime, timezone
import hashlib
import io
import json
from pathlib import Path
import uuid

from .flood_store import atomic_json
from .northern_supply import ROOT, validate, engine_fingerprint
from .supply_economics import planned_budget

TABLE_FIELDS={
 'orders':['id','cargo','cargo_name','quantity_t','origin','destination','release_on','due_on','priority','planned_departure','planned_route','emergency_routes','change_rub_t'],
 'inventory':['node','cargo','initial_t','daily_consumption_t','priority','safety_stock_t'],
 'execution':['id','order_id','route_id','quantity_t','departed_on','expected_arrival_on','arrived_on','reported_on','cost_rub'],
 'calendar':['route_id','date','published_on','confirmed','closed','capacity_t','depth_m','source'],
}
NUMERIC={'quantity_t','change_rub_t','initial_t','daily_consumption_t','safety_stock_t','cost_rub','capacity_t','depth_m'}


def parse_table(raw,kind):
    if kind not in TABLE_FIELDS:raise ValueError('Неизвестный тип таблицы')
    if len(raw)>2_000_000:raise ValueError('Размер CSV ограничен 2 МБ')
    try:text=raw.decode('utf-8-sig')
    except UnicodeError as exc:raise ValueError('CSV должен быть в UTF-8') from exc
    try:delimiter=csv.Sniffer().sniff(text[:4096],delimiters=',;\t').delimiter
    except csv.Error:delimiter=','
    reader=csv.DictReader(io.StringIO(text),delimiter=delimiter)
    if set(reader.fieldnames or [])!=set(TABLE_FIELDS[kind]):
        raise ValueError(f'Нужны столбцы: {", ".join(TABLE_FIELDS[kind])}')
    result=[]
    for number,row in enumerate(reader,2):
        if None in row or any(v is None for v in row.values()):raise ValueError(f'Строка {number}: число полей не совпадает')
        parsed={k:v.strip() for k,v in row.items()}
        try:
            for k,v in list(parsed.items()):
                if k in NUMERIC:parsed[k]=None if k=='depth_m' and not v else float(v.replace(',','.'))
                elif k=='priority':
                    if v not in ('1','2'):raise ValueError('Приоритет — 1 или 2')
                    parsed[k]=int(v)
                elif k in ('planned_route','emergency_routes'):parsed[k]=[p.strip() for p in v.split('|') if p.strip()]
                elif k in ('confirmed','closed'):
                    if v.lower() not in ('true','false','1','0','да','нет'):raise ValueError('Нужно true/false')
                    parsed[k]=v.lower() in ('true','1','да')
                elif k=='arrived_on':parsed[k]=v or None
        except ValueError as exc:raise ValueError(f'Строка {number}: {exc}') from exc
        result.append(parsed)
    return result


def merge_tables(scenario,tables):
    s=deepcopy(scenario)
    for kind,raw in tables.items():s[kind]=parse_table(raw,kind)
    return validate(s)


def csv_bytes(rows,fields=None):
    fields=fields or (list(rows[0]) if rows else [])
    buffer=io.StringIO();writer=csv.DictWriter(buffer,fieldnames=fields,extrasaction='ignore',lineterminator='\n');writer.writeheader()
    for row in rows:
        writer.writerow({k:'|'.join(v) if isinstance(v,list) else v for k,v in row.items()})
    return buffer.getvalue().encode('utf-8-sig')


def decision_report(scenario,comparison,model_meta=None):
    a,b=comparison['baseline'],comparison['proposal']
    label='СИНТЕТИЧЕСКАЯ демонстрация — не план Росатома и не фактическая экономия' if scenario['synthetic'] else 'Расчёт по введённым данным оператора — фактический эффект не подтверждён'
    budget=planned_budget(scenario)
    lines=['# Северный завоз · Лена: отчёт по решению','',label,'',
           f"Дата решения: {scenario['as_of']}. Горизонт: {scenario['horizon_days']} суток.",
           f"SHA-256 входных данных: `{b['input_hash']}`.",'',
           f"SHA-256 расчёта с политикой и погодой: `{comparison['calculation_hash']}`.",'',
           '## Что сравнивается','',
           f"Справочная смета оставшейся перевозки и перегрузки по исходным плечам: {budget['remaining_transport_handling_rub']:,.2f} руб.",
           budget['notice'],'',
           'Без раннего перепланирования: даты начала не раньше плановых, исходные и заданные резервные плечи; '
           'затем модель выбирает лучший доступный довоз. Это уже реакция на ограничения, а не цена первоначальной сметы.',
           'М3 может перенести ещё не начатые отправки раньше и выбрать другие совместимые плечи. '
           'Тарифы и известные условия одинаковы для двух вариантов.','',
           '| Показатель | Без раннего перепланирования + довоз | Корректировка М3 |',
           '| --- | ---: | ---: |']
    metrics=[('Оставшиеся расходы, руб.','remaining_cost_rub'),('Уже понесённые расходы, руб.','sunk_cost_rub'),
             ('Доставлено с учётом факта, т','delivered_t'),('Не доставлено в срок, т','due_gap_t'),
             ('Накопленный дефицит, т·сут','shortage_ton_days'),('Авиация, т','air_t')]
    lines += [f'| {label} | {a[key]:,.2f} | {b[key]:,.2f} |' for label,key in metrics]
    lines += ['',f"Сервис сопоставим: {'да' if comparison['same_service'] else 'нет'}."]
    if comparison['savings_rub'] is None:
        lines += ['Разница стоимости не называется экономией: сервис отличается или обязательства ещё не выполнены полностью.']
    else:lines += [f"Расчётная разница при сопоставимом сервисе: {comparison['savings_rub']:,.2f} руб."]
    lines += ['','## Состав оставшихся расходов','','| Статья | Исходный | М3 |','| --- | ---: | ---: |']
    names=dict(transport='Перевозка',transfer='Перегрузка',storage='Хранение',idle='Ожидание / простой на тонну',revision='Изменение плана')
    lines += [f'| {names[k]} | {a["costs"][k]:,.2f} | {b["costs"][k]:,.2f} |' for k in names]
    lines += ['','## Рекомендации и согласование','']
    lines += [f"- {r['order_id']}: {r['reason']}. Требуется согласование: {'да' if r['requires_approval'] else 'нет изменений'}." for r in comparison['changes']]
    if model_meta:
        lines += ['','## Переиспользованная М1','',f"Версия: {model_meta.get('version')}; пост 3045, Лена/Якутск.",
                  f"Обучение до {model_meta.get('train_until')}; калибровка {model_meta.get('calibration_year')}.",
                  'Прогноз уровня не равен глубине судового хода. Архивная модель не объявляется текущим прогнозом.']
    lines += ['','## Ограничения','',
              '- М3 переиспользует service-first / HiGHS из okno/economic_planner.py; сеть, запасы и факт добавлены для кейса.',
              '- Делимые тонны и суточные выделенные мощности: целые суда, рейсы и почасовое расписание не оптимизируются.',
              '- Линейная доля загрузки по глубине — допущение; нужна реальная грузовая характеристика судна.',
              '- Источники и время публикации ограничивают доступность данных на дату решения.',
              '- Уже отправленные плечи зафиксированы; рекомендации не становятся исполнением автоматически.',
              '- Схемы на карте не являются фарватерами. Доступ к закрытой ФГИС не требуется.',
              '- Полной версии плана Росатома нет; выбор заказчика остаётся гипотезой пилота.','']
    return '\n'.join(lines)


def save_decision(scenario,comparison,note,*,directory=None):
    """Record an operator's selected proposal; never manufacture execution facts."""
    validate(scenario)
    digest=hashlib.sha256(json.dumps(scenario,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    if digest!=comparison['proposal']['input_hash']:raise ValueError('Данные изменились: пересчитайте план')
    if comparison['conditions']['engine_sha256']!=engine_fingerprint():raise ValueError('Версия расчёта изменилась: пересчитайте план')
    directory=Path(directory or ROOT/'data/northern_supply/decisions')
    identifier=uuid.uuid4().hex
    payload=dict(id=identifier,saved_at=datetime.now(timezone.utc).isoformat(),status='selected_for_coordination',
                 note=note,input_hash=digest,synthetic=scenario['synthetic'],scenario=scenario,result=comparison)
    atomic_json(directory/f'{identifier}.json',payload)
    return identifier
