# RoadScan MVP: контракт OpenEgiz

MVP не создает новый цифровой двойник с нуля. Он публикует результаты реального inference дорожного сканирования в уже существующий OpenEgiz-паттерн через MQTT и Eclipse Ditto message envelope.

## Thing

- Namespace: `org.openegiz`
- Thing ID: `org.openegiz:road-scan-mvp`
- MQTT topic: `telemetry/org.openegiz:road-scan-mvp`
- Ditto command topic: `org.openegiz/road-scan-mvp/things/twin/commands/merge`
- Path: `/features`

## Features

`road_scanner_state`

Состояние MVP-сканера: `scanner_id`, `status`, `route_id`, `last_scan_id`, `last_scan_at`.

`road_scan_summary`

Сводка последнего обследования: количество кадров, длина маршрута, количество дефектов, приоритетные дефекты, индекс состояния покрытия, источник данных, название модели и агрегированные метрики `mean_precision`, `mean_recall`, `mean_f1`, `mean_iou`.

`road_defects`

Список найденных кандидатов дефектов. Каждый элемент содержит `id`, `type`, `severity`, `confidence`, `lat`, `lon`, `frame_id`, `segment`, `bbox`, `area_px`, `length_px`, `source_sample`, `annotated_ref`.

`road_segments`

Агрегированная оценка по коротким дорожным сегментам: `from`, `to`, `defects`, `priority`, `condition_score`.

## Граница MVP

Payload уже совместим с OpenEgiz/Ditto, но сам MVP не обещает промышленную точность распознавания. На этом этапе система показывает полный контур: реальные дорожные кадры CrackForest -> локальный baseline detector -> bbox/маска -> метрики против ground truth -> JSON-хранение -> визуализация -> экспорт в цифровой двойник.
