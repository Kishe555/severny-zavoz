"""Модель входных данных планировщика: шаблоны CSV/XLSX, чтение, проверка по строкам, сборка сценария.

Заголовки — на русском, с единицами. Внутренние поля — те же, что в сценарии М3 (okno/northern_supply.py).
Ошибки собираются списком «лист, строка, поле: что не так», чтобы пользователь исправил всё за один раз.

Цены: у каждой стоимости — единица. Перевозку можно задать в руб./т или в руб./т·км вместе с расстоянием,
но не обоими способами сразу (иначе одна услуга посчитается дважды). Общая цена закупки в тариф не
превращается: она хранится на листе «Цены» как справка с источником, датой, НДС и составом услуг.
"""
from __future__ import annotations

from copy import deepcopy
import csv
import io
import math

import pandas as pd

from .northern_supply import validate

MAX_UPLOAD_MB = 5
LIST = 'list'
# лист: (часть сценария, [(заголовок, поле, тип, обязательное)])
SHEETS = {
    'План': ('_plan', [
        ('Код плана', 'id', str, True), ('Название плана', 'title', str, True),
        ('Дата исходных запасов', 'base_date', 'date', True), ('Дата решения', 'as_of', 'date', True),
        ('Горизонт, сут', 'horizon_days', int, True), ('Синтетические данные (да/нет)', 'synthetic', bool, True),
        ('Описание и допущения', 'description', str, False)]),
    'Поставки': ('orders', [
        ('Заказ', 'id', str, True), ('Груз (код)', 'cargo', str, True), ('Груз', 'cargo_name', str, False),
        ('Ограничения груза', 'cargo_constraints', str, False),
        ('Отправление (узел)', 'origin', str, True), ('Назначение (узел)', 'destination', str, True),
        ('Масса, т', 'quantity_t', float, True), ('Готовность', 'release_on', 'date', True),
        ('Крайний срок', 'due_on', 'date', True), ('Приоритет (1/2)', 'priority', int, True),
        ('Допустимые виды транспорта (через |)', 'allowed_modes', LIST, False),
        ('Плановая отправка', 'planned_departure', 'date', True),
        ('Плановый маршрут (плечи через |)', 'planned_route', LIST, True),
        ('Резервные плечи (через |)', 'emergency_routes', LIST, False),
        ('Изменение/отмена согласованного рейса, руб./т', 'change_rub_t', float, True),
        ('Договор / закупка (справка)', 'contract_ref', str, False),
        ('Основание', 'basis', str, False)]),
    'Получатели': ('inventory', [
        ('Узел', 'node', str, True), ('Груз (код)', 'cargo', str, True), ('Запас на начальную дату, т', 'initial_t', float, True),
        ('Потребление, т/сут', 'daily_consumption_t', float, False), ('Потребление, т/нед', 'weekly_consumption_t', float, False),
        ('Страховой запас, т', 'safety_stock_t', float, True), ('Приоритет (1/2)', 'priority', int, True),
        ('Объект (код)', 'facility_id', str, False), ('Объект снабжения', 'facility_name', str, False),
        ('Тип объекта (diesel_station/boiler/warehouse/other)', 'facility_kind', str, False),
        ('Организация-получатель', 'receiver_organization', str, False),
        ('Основание', 'basis', str, False)]),
    'Узлы': ('nodes', [
        ('Узел', 'id', str, True), ('Название', 'name', str, True), ('Широта', 'lat', float, True), ('Долгота', 'lon', float, True),
        ('Вместимость склада, т', 'storage_capacity_t', float, True), ('Перевалка, т/сут', 'handling_capacity_t_day', float, True),
        ('Хранение, руб./т·сутки', 'holding_rub_t_day', float, True), ('Простой, руб./т·сутки', 'idle_rub_t_day', float, True),
        ('Основание', 'basis', str, False)]),
    'Плечи': ('routes', [
        ('Плечо', 'id', str, True), ('Название', 'name', str, True), ('Откуда (узел)', 'origin', str, True),
        ('Куда (узел)', 'destination', str, True), ('Вид транспорта (river/road/road_ferry/rail/air)', 'mode', str, True),
        ('Движение и перегрузка, сут', 'duration_days', int, True), ('Пропускная способность, т/сут', 'capacity_t_day', float, True),
        ('Перевозка, руб./т', 'transport_rub_t', float, False), ('Перевозка, руб./т·км', 'rate_rub_tkm', float, False),
        ('Расстояние, км', 'distance_km', float, False),
        ('Погрузка, выгрузка, перевалка, руб./т', 'transfer_rub_t', float, True),
        ('Обработка уже включена в перевозку (да/нет)', 'handling_included', bool, False),
        ('Договор / закупка (справка)', 'contract_ref', str, False), ('Исполнитель', 'contractor', str, False),
        ('Грузоподъёмность рейса, т', 'trip_capacity_t', float, False), ('Фиксированная стоимость рейса, руб./рейс', 'trip_fixed_rub', float, False),
        ('Осадка порожнём, м', 'empty_draft_m', float, False), ('Осадка в грузу, м', 'loaded_draft_m', float, False),
        ('Запас под килем, м', 'under_keel_m', float, False), ('Допустимые грузы (через |)', 'allowed_cargo', LIST, True),
        ('Основание', 'basis', str, False)]),
    'Календарь': ('calendar', [
        ('Плечо', 'route_id', str, True), ('Дата', 'date', 'date', True), ('Опубликовано', 'published_on', 'date', True),
        ('Вид (official/forecast/observed/synthetic)', 'kind', str, False), ('Подтверждено (да/нет)', 'confirmed', bool, True),
        ('Закрыто (да/нет)', 'closed', bool, True), ('Мощность, т/сут', 'capacity_t', float, True),
        ('Глубина лимитирующего участка, м', 'depth_m', float, False), ('Задержка движения, сут', 'delay_days', int, False),
        ('Источник', 'source', str, True)]),
    'Исполнение': ('execution', [
        ('Партия', 'id', str, True), ('Заказ', 'order_id', str, True), ('Плечо', 'route_id', str, True),
        ('Масса, т', 'quantity_t', float, True), ('Отправлено', 'departed_on', 'date', True),
        ('Ожидаемое прибытие', 'expected_arrival_on', 'date', True), ('Прибыло', 'arrived_on', 'date', False),
        ('Сведения на дату', 'reported_on', 'date', True), ('Затраты, руб.', 'cost_rub', float, True)]),
    'Цены': ('price_sources', [
        ('Что', 'item', str, True), ('Значение', 'value', float, True), ('Единица', 'unit', str, True),
        ('Маршрут', 'route', str, False), ('НДС', 'vat', str, False), ('Состав услуг', 'services', str, False),
        ('Тип (тариф/итог закупки)', 'price_kind', str, True), ('Источник', 'source', str, True), ('Дата', 'date', 'date', False)]),
}
UNITS = ('руб./т', 'руб./т·км', 'руб./рейс', 'руб./сутки', 'руб./т·сутки', 'руб.')
TRUE = {'да', 'true', '1', 'yes'}
FALSE = {'нет', 'false', '0', 'no', ''}


def _rows_of(part, scenario):
    if part == '_plan':
        return [scenario]
    if part == 'price_sources':
        return scenario.get('price_sources', [])
    return scenario.get(part, [])


def frames(scenario):
    """Текущий сценарий в виде листов с русскими заголовками (для формы и для шаблона)."""
    out = {}
    for sheet, (part, cols) in SHEETS.items():
        rows = []
        for r in _rows_of(part, scenario):
            row = {}
            for head, field, kind, _ in cols:
                v = r.get(field)
                if kind == LIST:
                    v = '|'.join(v or [])
                elif kind is bool:
                    v = 'да' if v else 'нет'
                row[head] = v
            rows.append(row)
        out[sheet] = pd.DataFrame(rows, columns=[c[0] for c in cols])
    return out


def template_xlsx(scenario=None):
    data = frames(scenario) if scenario else {k: pd.DataFrame(columns=[c[0] for c in v[1]]) for k, v in SHEETS.items()}
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine='openpyxl') as xl:
        for sheet, df in data.items():
            df.to_excel(xl, sheet_name=sheet, index=False)
    return buf.getvalue()


def template_csv(sheet, scenario=None):
    df = frames(scenario)[sheet] if scenario else pd.DataFrame(columns=[c[0] for c in SHEETS[sheet][1]])
    return df.to_csv(index=False, sep=';').encode('utf-8-sig')


def _read_csv(raw, sheet):
    text = raw.decode('utf-8-sig')
    expected = {title for title, _, _, _ in SHEETS[sheet][1]}
    candidates = []
    for delimiter in (';', ','):
        reader = csv.reader(io.StringIO(text, newline=''), delimiter=delimiter, strict=True)
        try:
            columns = next((row for row in reader if row), [])
        except csv.Error:
            continue
        if columns:
            candidates.append((columns, reader))
    if not candidates:
        raise ValueError('Нет корректной строки заголовков CSV')
    columns, reader = max(candidates, key=lambda candidate: (
        len(expected.intersection(candidate[0])), len(candidate[0]),
    ))
    if len(set(columns)) != len(columns):
        raise ValueError('В CSV повторяются названия столбцов')
    records = []
    for row in reader:
        if not row or (len(row) == 1 and not row[0].strip()):
            continue
        if len(row) != len(columns):
            raise ValueError(f'Строка {reader.line_num}: число полей не совпадает с заголовком '
                             f'(ожидалось {len(columns)}, получено {len(row)})')
        records.append(row)
    return pd.DataFrame(records, columns=columns, dtype=str)


def read_upload(raw, filename, sheet=None):
    """XLSX — все известные листы; CSV — один лист, имя которого передаётся явно."""
    if len(raw) > MAX_UPLOAD_MB * 1024**2:
        raise ValueError(f'Файл больше {MAX_UPLOAD_MB} МБ')
    try:
        if filename.lower().endswith(('.xlsx', '.xlsm')):
            book = pd.read_excel(io.BytesIO(raw), sheet_name=None, dtype=str)
            unknown = set(book) - set(SHEETS)
            if not set(book) & set(SHEETS):
                raise ValueError(f"В книге нет листов {', '.join(SHEETS)}")
            return {k: v for k, v in book.items() if k in SHEETS}, sorted(unknown)
        if sheet not in SHEETS:
            raise ValueError('Для CSV выберите, какой это лист')
        return {sheet: _read_csv(raw, sheet)}, []
    except (ValueError, OSError, UnicodeError, csv.Error) as exc:
        raise ValueError(f'Не удалось прочитать файл: {exc}') from exc
    except Exception as exc:
        # Invalid XLSX containers must become a field error, not crash the page.
        from zipfile import BadZipFile
        from xml.etree.ElementTree import ParseError
        if isinstance(exc, (BadZipFile, ParseError, KeyError, EOFError)):
            raise ValueError('Не удалось прочитать XLSX: файл повреждён или имеет неверный формат') from exc
        raise


def _value(v, kind):
    if v is None or (isinstance(v, float) and math.isnan(v)) or str(v).strip() in ('', 'nan', 'None'):
        return None
    v = str(v).strip()
    if kind is float:
        try:
            number = float(v.replace('\u00a0', '').replace(' ', '').replace(',', '.'))
            if not math.isfinite(number):
                raise ValueError('нужно конечное число')
            return number
        except ValueError:
            raise ValueError(f'нужно число, а не «{v}»') from None
    if kind is int:
        f = float(v.replace(',', '.'))
        if not math.isfinite(f) or f != int(f):
            raise ValueError('нужно целое число')
        return int(f)
    if kind is bool:
        if v.lower() in TRUE:
            return True
        if v.lower() in FALSE:
            return False
        raise ValueError('нужно «да» или «нет»')
    if kind == 'date':
        try:
            stamp = pd.Timestamp(v)
            if pd.isna(stamp):
                raise ValueError('пустая дата')
            return stamp.date().isoformat()
        except ValueError:
            raise ValueError(f'нужна дата ГГГГ-ММ-ДД, а не «{v}»') from None
    if kind == LIST:
        return [p.strip() for p in v.split('|') if p.strip()]
    return v


def parse_sheet(sheet, df):
    part, cols = SHEETS[sheet]
    if sheet == 'Получатели' and 'Текущий запас, т' in df.columns and 'Запас на начальную дату, т' not in df.columns:
        df = df.rename(columns={'Текущий запас, т':'Запас на начальную дату, т'})
    errors, rows = [], []
    heads = {c[0] for c in cols}
    missing = [c[0] for c in cols if c[3] and c[0] not in df.columns]
    if missing:
        return [], [f"{sheet}: нет столбцов {', '.join(missing)}"]
    extra = [c for c in df.columns if c not in heads]
    if extra:
        errors.append(f"{sheet}: неизвестные столбцы пропущены: {', '.join(map(str, extra))}")
    for i, raw in enumerate(df.to_dict('records'), 2):
        if all(_value(v, str) is None for v in raw.values()):
            continue
        row = {}
        for head, field, kind, required in cols:
            try:
                v = _value(raw.get(head), kind)
            except (ValueError, TypeError) as exc:
                errors.append(f"{sheet}, строка {i}, «{head}»: {exc}")
                continue
            if v is None:
                if required:
                    errors.append(f"{sheet}, строка {i}, «{head}»: не заполнено")
                continue
            row[field] = v
        rows.append(row)
    return rows, errors


def _normalize(part, rows, errors):
    out = []
    for i, r in enumerate(rows, 2):
        r = dict(r)
        if part == 'orders':
            r.setdefault('emergency_routes', [])
            r.setdefault('cargo_name', r.get('cargo'))
        elif part == 'inventory':
            d, w = r.pop('daily_consumption_t', None), r.pop('weekly_consumption_t', None)
            if d is not None and w is not None:
                errors.append(f"Получатели, строка {i}: потребление задано и в сутки, и в неделю — оставьте одно")
            r['daily_consumption_t'] = d if d is not None else (w / 7 if w is not None else None)
            if r['daily_consumption_t'] is None:
                errors.append(f"Получатели, строка {i}: нужно потребление в т/сут или т/нед")
        elif part == 'routes':
            per_t, per_tkm, km = r.get('transport_rub_t'), r.pop('rate_rub_tkm', None), r.pop('distance_km', None)
            if per_t is not None and per_tkm is not None:
                errors.append(f"Плечи, строка {i}: перевозка задана и в руб./т, и в руб./т·км — одна услуга посчиталась бы дважды")
            for value, label in ((per_tkm,'Ставка руб./т·км'), (km,'Расстояние, км')):
                if value is not None and (not math.isfinite(value) or value < 0 or (label=='Расстояние, км' and value==0)):
                    errors.append(f'Плечи, строка {i}: {label} должно быть конечным положительным числом (ставка может быть нулевой)')
            if per_t is None:
                if per_tkm is None or km is None:
                    errors.append(f"Плечи, строка {i}: нужна перевозка в руб./т или руб./т·км с расстоянием")
                else:
                    r['transport_rub_t'] = per_tkm * km
                    r['basis'] = (r.get('basis', '') + f'; перевозка {per_tkm:g} руб./т·км × {km:g} км').strip('; ')
            if r.get('mode') == 'river':
                for k in ('empty_draft_m', 'loaded_draft_m', 'under_keel_m'):
                    if r.get(k) is None:
                        errors.append(f"Плечи, строка {i}: для реки нужна «{k}» (осадка и запас под килем)")
        elif part == 'calendar':
            r.setdefault('delay_days', 0)
        elif part == 'price_sources':
            if r.get('unit') not in UNITS:
                errors.append(f"Цены, строка {i}: единица должна быть одной из {', '.join(UNITS)}")
            kind = str(r.get('price_kind', '')).lower()
            if kind not in ('тариф', 'итог закупки'):
                errors.append(f"Цены, строка {i}: тип — «тариф» или «итог закупки»")
        out.append(r)
    return out


def build_scenario(base, tables):
    """Подменяет части сценария загруженными листами. Возвращает (сценарий | None, ошибки, предупреждения)."""
    s = deepcopy(base)
    errors, warnings = [], []
    for sheet, df in tables.items():
        part = SHEETS[sheet][0]
        rows, errs = parse_sheet(sheet, df)
        hard = [e for e in errs if 'пропущены' not in e]
        warnings += [e for e in errs if 'пропущены' in e]
        errors += hard
        if part == '_plan':
            if len(rows) != 1:
                errors.append('План: заполните ровно одну строку с настройками')
            else:
                s.update(rows[0])
        else:
            s[part] = _normalize(part, rows, errors)
    for r in s.get('price_sources', []):
        if str(r.get('price_kind', '')).lower() == 'итог закупки':
            warnings.append(f"Цены: «{r['item']}» — итог закупки; в тариф за тонну не пересчитывается")
    for o in s.get('orders', []):
        bad = set(o.get('allowed_modes') or []) - {'river', 'road', 'road_ferry', 'rail', 'air'}
        if bad:
            errors.append(f"Поставки, заказ {o.get('id')}: неизвестные виды транспорта {', '.join(sorted(bad))}")
    if errors:
        return None, errors, warnings
    try:
        return validate(s), [], warnings
    except (ValueError, KeyError, TypeError) as exc:
        return None, [f'Проверка сценария: {exc}'], warnings
