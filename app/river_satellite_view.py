"""A dated visual observation panel, kept separate from historical planning."""
import os
from pathlib import Path
from zoneinfo import ZoneInfo

import streamlit as st

from app import ui

from okno import river_satellite as S


def ensure_service():
    service=S.service()
    flag=os.environ.get('OKNO_RIVER_SATELLITE_AUTO_REFRESH',os.environ.get('OKNO_DAILY_IMAGERY_AUTO_REFRESH','1'))
    if flag=='1':service.start()
    return service


def when(value):
    if not value:return 'ещё не проверен'
    try:return S.stamp(value).astimezone(ZoneInfo('Europe/Moscow')).strftime('%d.%m.%Y %H:%M МСК')
    except (ValueError,TypeError):return 'дата не подтверждена'


def _toggle(key):
    st.session_state[key]=not st.session_state.get(key,False)


@st.fragment(run_every='30s')
def render(river,plan_date=None):
    service=ensure_service()
    st.markdown('### Спутниковые наблюдения')
    ui.caption('Оперативный обзор для визуальной проверки реки. '+
               (f'Дата выбранного плана — {plan_date:%d.%m.%Y}; ' if plan_date else '')+
               'снимки не подставляются автоматически в исторический расчёт или календарь перевозок.')
    options=[p['id'] for p in S.points().values() if p['river']==river]
    pid=st.selectbox('Участок наблюдения',options,format_func=lambda x:S.points()[x]['name'],key='sat_point_'+river)
    rows=service.observations(pid)
    latest={source:next((row for row in rows if row['source']==source),None) for source in S.SOURCES}
    columns=st.columns(2)
    for column,source in zip(columns,S.SOURCES):
        obs=latest[source]
        ui.caption(S.SOURCES[source], container=column)
        column.write('Съёмка: '+(when(obs['acquired_at']) if obs else 'нет сохранённого снимка'))
    source=st.radio('Показать снимок',list(S.SOURCES),format_func=lambda key:S.SOURCES[key],
                    horizontal=True,key='sat_source_'+river)
    records=[row for row in rows if row['source']==source]
    state=service.state().get('checks',{}).get(pid+'/'+source,{})
    if st.button('Проверить новые снимки',key='sat_refresh_'+river):
        if service.request_refresh(force=True,point_ids=[pid]):st.info('Проверяем источники в фоне. Результат появится здесь автоматически.')
        else:st.info('Проверка снимков уже идёт; сохранённые изображения доступны ниже.')
    ui.caption('Последняя проверка каталога: '+when(state.get('checked_at'))+
               '. Автоматическая проверка — раз в 24 часа, пока сайт запущен.')
    if state.get('state')=='error':st.warning('Источник временно недоступен. Показываем последний сохранённый снимок, если он есть.')
    elif state.get('state')=='no_scene':st.info('В проверенном периоде каталог не вернул новых подходящих сцен.')
    if not records:
        st.info('Изображение пока не загружено. Можно проверить источник кнопкой выше. Отсутствие снимка не означает отсутствие льда.')
    else:
        by_id={row['item_id']:row for row in records}
        preferred=next((i for i,row in enumerate(records) if source=='optical' and row.get('cloud_fraction',1)<.5
                        and row.get('coverage_fraction',0)>=.9),0)
        scene=st.selectbox('Съёмки участка',list(by_id),
            index=preferred,format_func=lambda key:when(by_id[key]['acquired_at'])+' · '+by_id[key]['platform']+
                (f" · облака {by_id[key]['cloud_fraction']:.0%}" if 'cloud_fraction' in by_id[key] else ''),
            key='sat_scene_'+river+'_'+pid+'_'+source)
        obs=by_id[scene];status=S.assessment(obs)
        if status['level'] in ['stale','obscured','partial']:st.warning(status['title'])
        else:ui.caption(status['title'])
        if source=='optical' and obs.get('cloud_fraction',0)>.5 and status['level']!='obscured':
            st.warning('Облака и тени закрывают большую часть окна; состояние русла может быть неразличимо.')
        if source=='optical' and obs['item_id']!=records[0]['item_id']:
            ui.caption('Показан более ранний кадр. Более новые съёмки, в том числе облачные, доступны в списке выше.')
        # Снимок крупный и тяжёлый: по умолчанию скрыт, открывается кнопкой (состояние живёт в сессии,
        # поэтому не сбрасывается при автообновлении фрагмента раз в 30 с).
        shown='sat_show_'+river
        st.button('Скрыть снимок' if st.session_state.get(shown) else 'Показать снимок',
                  icon=':material/visibility_off:' if st.session_state.get(shown) else ':material/satellite_alt:',
                  key='sat_toggle_'+river,on_click=_toggle,args=(shown,))
        if st.session_state.get(shown):
            st.image(obs['preview_path'],caption=obs['image_kind']+' · '+obs['platform']+' · '+when(obs['acquired_at']),
                     width=600 if source=='optical' else 'stretch')
            if source=='optical':
                ui.caption(f"Облака и тени по SCL в окне: {obs.get('cloud_fraction',0):.0%}; "
                           f"покрытие: {obs.get('coverage_fraction',0):.0%}. "
                           f"Класс SCL «снег/лёд»: {obs.get('snow_ice_scl_fraction',0):.0%} площади окна. "
                           'Метка SCL «снег/лёд» включает сушу и сама не определяет состояние русла.')
            else:
                st.info('Это обзор всей радарной сцены, охватывающей точку наблюдения. Он не обрезан до русла и не является обычной цветной фотографией. '
                        'Автоматическое определение льда по этому обзорному изображению не выполняется.')
        with st.expander('Дата, источник и загрузка снимка'):
            point=S.points()[pid]
            st.write(f"Точка наблюдения: {point['lat']:.4f}, {point['lon']:.4f}. Координата приблизительная, не гидропост или причал.")
            st.write('Дата съёмки: '+when(obs['acquired_at']))
            st.write('Впервые сохранён в системе: '+when(obs['first_seen_at']))
            st.write('Изображение обработано: '+when(obs['processed_at']))
            st.link_button('Открыть источник снимка',obs['source_url'])
            st.download_button('Скачать изображение PNG',Path(obs['preview_path']).read_bytes(),
                file_name=pid+'_'+source+'_'+S.stamp(obs['acquired_at']).date().isoformat()+'.png',mime='image/png',
                key='sat_download_'+river+'_'+source)
            ui.caption(obs['attribution'])
    with st.expander('Что показывают спутники и как использовать наблюдения'):
        st.markdown('**Sentinel-2 — оптические изображения:** детали русла, открытые участки воды, ледовый покров и затопленные территории '
                    'можно проверить визуально при достаточном освещении. Облака, тени и полярная ночь ограничивают наблюдения.\n\n'
                    '**Sentinel-1 — радар:** съёмка работает и ночью, и через облачность. В этом разделе доступны обзорные изображения сцен; '
                    'для количественного анализа нужны калиброванные радиолокационные данные.\n\n'
                    '**Для логиста:** сравнивать последовательные кадры, замечать изменения и проверять, согласуется ли прогноз воды/льда '
                    'с наблюдаемой картиной. При расхождении запросить данные на участке и проверить остаток плана.\n\n'
                    '**Границы:** по этим превью нельзя определить глубину судового хода, толщину или грузоподъёмность льда. '
                    'Снимок не открывает навигацию и зимник. Для автоматической оценки льда на Яне и Индигирке ещё нужна региональная '
                    'проверка спутниковой М2 из «Окна завоза», которая обучалась на Лене.')
        ui.caption('Ежедневный поиск новых сцен не гарантирует ежедневный пригодный кадр. Пустые и старые наблюдения не считаются благоприятными условиями.')
