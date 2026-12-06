"""Reproducible XLSX -> input adapter -> M3 -> maps, weekly flows and report."""
from pathlib import Path
import sys
import io
import json
import hashlib
from html import escape

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import pandas as pd
from okno.input_examples import CASES,example
from okno import planner_io as I,plan_comparison as PC,plan_digest as D,planner_weekly as W
from okno.northern_supply import load_scenario,compare,engine_fingerprint
from app.lena_case_map import html as map_html

INPUT=ROOT/'data/planner_input_examples'
REPORT=ROOT/'reports/input_validation'


def write_book(tables):
    out=io.BytesIO()
    with pd.ExcelWriter(out,engine='openpyxl') as xl:
        for name,df in tables.items():df.to_excel(xl,sheet_name=name,index=False)
    return out.getvalue()


def main():
    INPUT.mkdir(exist_ok=True);REPORT.mkdir(exist_ok=True)
    (REPORT/'maps').mkdir(exist_ok=True)
    records=[];body=[];texts=[]
    base=load_scenario(ROOT/'data/northern_supply/yana_2026.json')
    for key in CASES:
        original=example(key);raw=I.template_xlsx(original)
        (INPUT/(key+'.xlsx')).write_bytes(raw)
        tables,unknown=I.read_upload(raw,key+'.xlsx')
        s,errors,warnings=I.build_scenario(base,tables)
        if errors:raise ValueError(errors)
        c=compare(s);p=c['proposal'];b=c['baseline']
        (INPUT/(key+'.json')).write_text(json.dumps(s,ensure_ascii=False,indent=2)+'\n')
        (REPORT/(key+'_result.json')).write_text(json.dumps(c,ensure_ascii=False,indent=2,default=str)+'\n')
        record=dict(example=key,xlsx_sha256=hashlib.sha256(raw).hexdigest(),title=s['title'],required_t=sum(o['quantity_t'] for o in s['orders']),
                    baseline_on_time_t=sum(o['on_time_t'] for o in b['orders']),proposal_on_time_t=sum(o['on_time_t'] for o in p['orders']),
                    delivered_t=p['delivered_t'],remaining_t=p['remaining_t'],baseline_cost_rub=b['remaining_cost_rub'],
                    proposal_cost_rub=p['remaining_cost_rub'],savings_rub=c['savings_rub'],savings_eligible=c['savings_eligible'],
                    mass_balance_error_t=p['mass_balance_error_t'],input_hash=p['input_hash'],calculation_hash=c['calculation_hash'])
        records.append(record)
        metric=pd.DataFrame([{'Показатель':label,'Исходный план':round(b[field],2),'Корректировка':round(p[field],2)}
                             for label,field in [('Доставлено, т','delivered_t'),('Недовоз к сроку, т','due_gap_t'),
                                                 ('Осталось на конец горизонта, т','remaining_t'),('Расходы модели, руб.','remaining_cost_rub')]])
        week=PC.weekly_comparison(s,c)
        (REPORT/(key+'_weekly.csv')).write_bytes(week.to_csv(index=False,sep=';').encode('utf-8-sig'))
        changes=D.order_changes(s,c)
        md=D.report_md(s,c)
        (REPORT/(key+'.md')).write_text(md,encoding='utf-8')
        maps=[]
        for o in s['orders']:
            name=key+'_'+o['id']+'.html'
            (REPORT/'maps'/name).write_text(map_html(s,b,p,o['id']),encoding='utf-8')
            maps.append(f'<h3>{escape(o["cargo_name"])}</h3><p>Исходный путь: {escape(D.chain(s,b,o["id"]))}<br>Результат: {escape(D.chain(s,p,o["id"]))}</p><iframe title="Карта заявки {escape(o["id"])}" src="maps/{escape(name)}" loading="lazy"></iframe>')
        section=f'<section id="{key}"><h2>{escape(s["title"])}</h2><p>{escape(s["description"])}</p><p><b>{escape(W.verdict(s,c))}</b></p>'
        section+='<h3>Что загружено из XLSX</h3>'+PC.order_table(s).to_html(index=False,escape=True)
        section+='<h3>Результат</h3>'+metric.to_html(index=False,escape=True)
        section+='<h3>Недельный план: тонны исходного варианта → корректировки</h3>'+week.to_html(index=False,escape=True)
        section+='<h3>Маршрут и причины</h3>'+changes[['ID заявки','Было: путь','Стало: путь','Что сделали','Почему']].to_html(index=False,escape=True)
        section+=''.join(maps)+'<p class="note">Карта — схема связей, не фарватер. Все условия и цены в этих испытаниях синтетические.</p></section>'
        body.append(section)
        texts.append('\n'+s['title']+'\n'+s['description']+'\n'+W.verdict(s,c)+'\n\n'+metric.to_string(index=False)+'\n\nНЕДЕЛЬНЫЙ ПЛАН (было → стало)\n'+week.to_string(index=False)+'\n\nМАРШРУТЫ И ПРИЧИНЫ\n'+changes[['ID заявки','Было: путь','Стало: путь','Что сделали','Почему']].to_string(index=False)+'\n')
    # Partial update after the full workbook: the CSV deliberately carries only supplies.
    edited=I.frames(example('01_save_money'))['Поставки'].astype(object)
    edited.loc[0,'Масса, т']=80
    (INPUT/'supplies_update_80t.csv').write_bytes(edited.to_csv(index=False,sep=';').encode('utf-8-sig'))
    bad=I.frames(example('01_save_money'));bad['Поставки']=bad['Поставки'].astype(object)
    bad['Поставки'].loc[0,'Масса, т']=-5
    (INPUT/'invalid_negative_mass.xlsx').write_bytes(write_book(bad))
    _,errs,_=I.build_scenario(base,bad)
    bad2=I.frames(example('01_save_money'));bad2['Плечи']=bad2['Плечи'].astype(object)
    bad2['Плечи'].loc[0,'Перевозка, руб./т·км']=4
    (INPUT/'invalid_double_tariff.xlsx').write_bytes(write_book(bad2))
    _,errs2,_=I.build_scenario(base,bad2)
    (INPUT/'invalid_corrupt.xlsx').write_bytes(b'PK\x03\x04broken')
    try:I.read_upload(b'PK\x03\x04broken','invalid_corrupt.xlsx')
    except ValueError as exc:bad_file=str(exc)
    else:raise AssertionError('Broken file accepted')
    negatives=[dict(file='invalid_negative_mass.xlsx',errors=errs),dict(file='invalid_double_tariff.xlsx',errors=errs2),dict(file='invalid_corrupt.xlsx',errors=[bad_file])]
    if not errs or not errs2:raise AssertionError('Invalid data accepted')
    metadata=dict(engine_sha256=engine_fingerprint(),examples=records,negative_checks=negatives,
                  method='XLSX generated, parsed by read_upload, built on a different base, validated and compared by M3; UI evidence is separate.')
    (REPORT/'results.json').write_text(json.dumps(metadata,ensure_ascii=False,indent=2)+'\n')
    summary=pd.DataFrame([{'Пример':r['title'],'Нужно, т':r['required_t'],'В срок: было, т':round(r['baseline_on_time_t'],3),
                           'В срок: стало, т':round(r['proposal_on_time_t'],3),'Осталось, т':round(r['remaining_t'],3),
                           'Было, руб.':round(r['baseline_cost_rub']),'Стало, руб.':round(r['proposal_cost_rub']),
                           'Экономия, руб.':None if r['savings_rub'] is None else round(r['savings_rub'])} for r in records])
    summary['Экономия, руб.']=summary['Экономия, руб.'].map(lambda x:'Не заявляется' if pd.isna(x) else f'{x:,.0f}'.replace(',',' '))
    intro='''ПРОВЕРКА ВКЛАДКИ «ВВОД ДАННЫХ» — 06.12.2026

Четыре учебных плана проверены через цепочку XLSX → чтение файла → проверка и нормализация → общий расчёт М3.
Приоритет: закрытие обязательств 1-й категории, затем 2-й, затем расходы. Недоставка не считается экономией.
Цены, мощности, глубины и расписания — синтетические параметры испытания, не действующие тарифы или фактические рейсы.

КАК ВЫБИРАЕТСЯ РЕШЕНИЕ
1. Из введённых узлов и плеч строится сеть перевозок по дням.
2. Для каждого перехода проверяется календарь, известный на дату решения, на всю длительность плеча. Закрытие, отсутствие подтверждения или нужной глубины ограничивают отправку; малая глубина снижает допустимую загрузку.
3. Уже исполненные и начатые перевозки фиксируются; учитываются складские запасы, потребление и общие мощности.
4. М3 распределяет тонны по датам и разрешённым плечам: сначала обязательства первой категории, затем второй, затем расходы. При заданных вместимости и фиксированной стоимости рейса применяется учёт целых рейсов.
5. Базовый вариант рассчитывает исполнение исходных плеч с отправками не раньше плановой даты и с разрешённым резервом. Это модель исполнения исходного плана в тех же условиях, не история фактических рейсов. Корректировка может менять плечи и начало отправок после даты решения.
6. В недельных таблицах отправкой считается выход от исходного поставщика, доставкой — прибытие конечному получателю. Перегрузки не превращают 60 т в 180 т.

ЧТО НУЖНО ВВЕСТИ
Лист «План»: код, название, начальная дата запасов, дата решения, горизонт, признак синтетики.
«Поставки»: груз, тонны, пункты, готовность и срок, приоритет, исходные плечи, допустимые виды транспорта и стоимость изменения плана.
«Получатели»: запас на начальную дату, потребление в сутки ИЛИ в неделю, страховой запас. Нулевое потребление — отдельная задача доставки, а не модель потребности населения.
«Узлы»: координаты, склады, обработка и расходы ожидания.
«Плечи»: направление, транспорт, длительность, мощность, тариф в руб./т ИЛИ руб./т·км с расстоянием; для реки — осадки и запас под килем.
«Календарь»: ежедневная доступность и глубина с датой публикации. Покрытие должно включать весь период прохождения плеча. Неподтверждённые или отсутствующие сведения не дают разрешения на отправку.
«Исполнение»: уже отправленные партии и известные прибытия. Пусто, только если исполнения ещё нет.
«Цены»: справочные источники. Итоговая цена закупки сама не становится тарифом руб./т.
Сайт пока не принимает только два произвольных названия городов и не создаёт для них сеть, тарифы и допуски автоматически. Исходный маршрут — связанные коды плеч; альтернативы выбираются из введённой сети.

КАК ПОВТОРИТЬ В САЙТЕ
1. Открыть «Планирование и корректировка» → «Ввод данных».
Для точного повторения оставьте выключенными подстановку прогноза перекатов, политику М1 и оперативную погоду: примеры используют собственный учебный календарь. Включение внешних условий закономерно меняет результат.
2. В блоке готовых примеров скачать нужный XLSX и загрузить его ниже. Либо взять файл из data/planner_input_examples.
3. Проверить лист «План»: начальная дата запасов, дата решения, горизонт и название. Примеры используют 01.08.2026 и 21 сутки; прежняя дата демо не должна подменять эти настройки.
4. Нажать «Проверить и применить». Общий план пересчитается; при необходимости нажать «Рассчитать риск и корректировку».
5. Открыть «Недельный план и объяснения», выбрать весь план или заявку. Сравнить сроки, остаток, маршруты и расходы. Подтверждение фактической перевозки от применения плана не возникает.
6. Для частичного CSV сначала применить 01_save_money.xlsx, затем выбрать лист «Поставки», загрузить supplies_update_80t.csv и применить. Меняется только масса заявки: 60 → 80 т.
7. «Вернуть исходные данные сценария» восстанавливает таблицы, дату и горизонт базового демо и очищает загруженный файл/правки.

ЧТО ИСПРАВЛЕНО
— В книге добавлен лист «План»: импорт переносит название, код, дату исходных запасов, дату решения, горизонт и признак синтетики. Старые книги без него сохраняют настройки базового плана.
— Применение нового кода плана не разрывает связь с выбранным базовым сценарием; повторное редактирование сохраняется.
— После применения и сброса редакторы получают новое состояние: старые добавленные строки и исправления не накладываются повторно.
— Повреждённый файл выводит понятную ошибку; кнопку применения нельзя использовать для незаметного расчёта старых таблиц вместо него.
— Бесконечность в целочисленных полях отклоняется без падения. Отрицательная ставка × отрицательное расстояние не превращаются в допустимый положительный тариф.
— Одинаковые неполные варианты больше не описываются как разное выполнение; экономия по ним не заявляется.
— Ввод и недельный разбор не отрисовывают все неоткрытые примеры и графики в фоне.
— Заголовок запаса уточнён: он относится к начальной дате; прежнее название столбца принимается для совместимости.

ЧТО ОСТАЁТСЯ ГРАНИЦЕЙ ПРОТОТИПА
Полный XLSX нужен для самостоятельного плана. CSV заменяет один лист и использует остальные данные текущего плана. Система выбирает пути из заданной сети, а не строит новый фарватер или неподтверждённый обход. Неизвестный допуск не открывается погодой. Примеры ниже — функциональные проверки, не доказанный эффект внедрения.

'''
    notes='''
ПОЯСНЕНИЯ К РЕЗУЛЬТАТАМ
01: исходный план задан авиацией при достаточном запасе времени. Экономия относится к этому явно дорогому исходному выбору; она не является оценкой типичного решения реального логиста. Начального запаса и потребления здесь нет: проверяются тонны к сроку, не снабжение населения.
02: лихтер дороже, но приходит до срока. Более дешёвый исходный вариант опаздывает; разницу нельзя объявлять экономией. Запас получателя в этом примере учитывается.
03: доставка равна нулю. Ненулевая сумма — ожидание/хранение и прочие начисления модели, а не стоимость выполненной перевозки.
04: по сроку доступны 250 т. Приоритетная заявка 200 т закрывается, второй категории к сроку достаются 50 т. Модель затем довозит ещё 50 т с опозданием; всего доставлено 300 из 500 т, остаток 200 т. Недовоз к сроку 250 т и остаток за горизонтом 200 т — разные показатели.

ОБЪЯСНЕНИЕ СИНТЕТИКИ
Параметры выбраны для четырёх проверок: экономия при равном сервисе; смена флота ради срока; запрет отправок; общая мощность и приоритет. Объёмы 60, 300 и 500 т обеспечивают несколько отправок и читаемые недельные таблицы. Они не являются статистическими средними региона. Ставки и глубины помечены как учебные; загрузку и ограничения проверяет то же ядро, что используется приложением.

ВОСПРОИЗВЕДЕНИЕ РАСЧЁТНОГО ОТЧЁТА
python scripts/check_input_examples.py
JSON с метриками, отпечатком модели, хешами расчётов и ошибками: results.json.
Подробные отчёты: 01_save_money.md и следующие. Карты каждой заявки: maps/*.html.
Для открытия карт без сети распаковать весь архив и открыть report.html в браузере.
'''
    errors_text='\nПРОВЕРКИ ОШИБОЧНОГО ВВОДА\n'+'\n'.join(r['file']+': '+'; '.join(r['errors']) for r in negatives)+'\n'
    text=intro+'СВОДКА\n'+summary.to_string(index=False,na_rep='Не заявляется')+'\n'+''.join(texts)+errors_text+notes
    (REPORT/'ОТЧЕТ_ВВОД_ПЛАНА.txt').write_text(text,encoding='utf-8')
    md='# Проверка ввода планов\n\nВсе примеры синтетические. [Читаемый отчёт с картами](report.html), [полный текст](ОТЧЕТ_ВВОД_ПЛАНА.txt).\n\n'+D._md_table(summary.fillna('Не заявляется'))+'\n\n'+intro.replace('\n','\n\n')+'\n'+notes
    (REPORT/'README.md').write_text(md,encoding='utf-8')
    html='<!doctype html><html lang="ru"><meta charset="utf-8"><title>Проверка ввода планов</title><style>body{font:15px system-ui;color:#18324b;max-width:1300px;margin:32px auto;padding:16px;background:#f4f8fc}h1,h2{color:#174a7a}section{background:white;border:1px solid #d6e4f0;border-radius:12px;padding:24px;margin:24px 0}table{border-collapse:collapse;display:block;overflow:auto;max-width:100%;font-size:13px}th,td{border:1px solid #ccdbea;padding:8px;vertical-align:top}th{background:#e8f2fc}iframe{width:100%;height:500px;border:1px solid #ccdbea;border-radius:8px}.note{font-size:13px;color:#526b80}pre{white-space:pre-wrap;overflow-wrap:anywhere;line-height:1.55}</style><h1>Проверка ввода планов</h1><p>06.12.2026 · четыре воспроизводимых учебных примера · все цены и ограничения синтетические.</p>'+summary.to_html(index=False,escape=True,na_rep='Не заявляется')+'<section><h2>Как повторить и что исправлено</h2><pre>'+escape(intro)+'</pre></section>'+''.join(body)+'<section><h2>Ошибочный ввод и ограничения</h2><pre>'+escape(errors_text+notes)+'</pre></section></html>'
    (REPORT/'report.html').write_text(html,encoding='utf-8')
    print(summary.to_string(index=False,na_rep='Не заявляется'))


if __name__=='__main__':main()
