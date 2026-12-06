# Географическая основа

`land.geojson` и `rivers.geojson` — Natural Earth, масштаб 1:110m, public domain.
Источник: https://github.com/nvkelso/natural-earth-vector/tree/master/geojson
Условия: https://www.naturalearthdata.com/about/terms-of-use/

`yakutia-rivers.geojson` — выборка Natural Earth **1:10m**:
Лена, Алдан, Вилюй, Яна, Индигирка, Колыма и Оленёк.
Исходник: https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/ne_10m_rivers_lake_centerlines.geojson
Проверено 05.12.2026; SHA-256 исходника записан в GeoJSON.
Сохранены части MultiLineString, координаты округлены до 6 знаков.
Добавлены русские названия и связь с бассейном; геометрия границ водосборов
не строилась. Лицензия Natural Earth — public domain.

`yakutia-boundary.geojson` — регион `RU-SA` из упрощённого слоя
[geoBoundaries gbOpen RUS ADM1](https://www.geoboundaries.org/api/current/gbOpen/RUS/ADM1/).
Граница соответствует исходным данным 2017 года; использован снимок geoBoundaries
от 06.11.2026. Сохранены все части геометрии Республики Саха (Якутия), включая острова.
Источник: © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright)
и Wambacher, лицензия [ODbL 1.0](https://opendatacommons.org/licenses/odbl/1-0/).
Точная ссылка на снимок и SHA-256 исходника записаны в GeoJSON.
Контур обзорный и не используется как транспортное ограничение.

Координаты пунктов: GeoNames через Open-Meteo Geocoding API
(https://open-meteo.com/en/docs/geocoding-api), GeoNames CC BY 4.0.
Тополиное: https://www.openstreetmap.org/way/1308274889,
© OpenStreetMap contributors, ODbL: https://www.openstreetmap.org/copyright.
Точные источники координат указаны у каждой точки в `data/routes/atlas.json`.

Leaflet 1.9.4 поставляется локально в `../vendor/leaflet` вместе с BSD-лицензией.
Источник: https://leafletjs.com/

Эти обзорные слои не подтверждают проходимость судовых ходов и не используются
для вычисления расстояния, срока или разрешения перевозки.
