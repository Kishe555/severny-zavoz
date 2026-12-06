"""Map labels must describe the calculated split without inventing a detour."""
from copy import deepcopy

from app import plan_map as M
from test_northern_supply import tiny


def example():
    s = tiny()
    base = s['routes'][0]
    base.update(mode='river', name='Судно')
    s['routes'].append(dict(base, id='lighter', name='Лихтеры'))
    s['orders'][0]['quantity_t'] = 50
    return s, base['id']


def flow(rid, amount):
    return dict(order_id='A', route_id=rid, quantity_t=amount,
                departure='2023-08-16', arrival='2023-08-17')


def result(*moves):
    return dict(movements=list(moves), locked_movements=[])


def test_added_lighters_are_additional_transport_between_the_same_points():
    s, rid = example()
    before, after = result(flow(rid, 50)), result(flow(rid, 20), flow('lighter', 30))
    data = M.map_data(s, after, 'proposal', before)
    edges = {e['id']:e for e in data['edges']}
    assert edges['lighter']['status'] == 'new'
    assert edges['lighter']['quantity_t'] == 30
    assert edges[rid]['quantity_t'] == 20 and edges[rid]['before_t'] == 50
    note = ' '.join(data['notes'])
    assert 'Добавлен транспорт: лихтеры' in note
    assert 'Сохранили перевозки «суда»' in note
    assert 'Пункты этого участка не изменились' in note
    assert 'Вместо' not in note
    left = M.map_data(s, before, 'baseline', after)
    assert left['layout'] == data['layout'] and left['nodes'] == data['nodes']


def test_full_replacement_is_distinct_from_splitting_the_cargo():
    s, rid = example()
    data = M.map_data(s, result(flow('lighter',50)), 'proposal', result(flow(rid,50)))
    assert next(e for e in data['edges'] if e['id']==rid)['status']=='dropped'
    assert 'Вместо «суда»' in ' '.join(data['notes'])
    assert 'Сохранили перевозки' not in ' '.join(data['notes'])


def test_committed_cargo_is_not_shown_as_cancelled_or_counted_twice():
    s, rid = example()
    locked = dict(order_id='A',route_id=rid,quantity_t=12,departed_on='2023-08-15',expected_arrival_on='2023-08-17')
    before = dict(movements=[],locked_movements=[locked])
    after = deepcopy(before)
    data = M.map_data(s,after,'proposal',before)
    edge = next(e for e in data['edges'] if e['id']==rid)
    assert edge['status']=='used' and edge['before_t']==edge['after_t']==12


def test_no_departures_are_not_automatically_called_closed_or_delivered():
    s, rid = example()
    data = M.map_data(s,result(),'baseline')
    edge = next(e for e in data['edges'] if e['id']==rid)
    assert edge['quantity_t']==0 and 'отправок нет' in edge['label']
    assert 'В задании:' in edge['tip'] and 'закрыт' not in edge['tip']


def test_untrusted_names_stay_text_in_the_map_summary():
    s, rid = example()
    s['nodes'][0]['name']='<script>alert(1)</script>'
    data=M.map_data(s,result(flow('lighter',50)),'proposal',result(flow(rid,50)))
    assert '<script>' not in ' '.join(data['notes'])
    assert '&lt;script&gt;' in ' '.join(data['notes'])
