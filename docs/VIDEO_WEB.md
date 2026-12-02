# Video Studio · контракт панели

Все маршруты требуют штатного Bearer-токена и локального Host/Origin.
Для видео обязателен ID зарегистрированного неархивного проекта.
Маршрут задачи, событий, отмены и файла возвращает 404 при несовпадении
проекта. Токен передаётся заголовком.

## Возможности

`GET /video/capabilities?project_id=<id>`

```json
{
  "ready": false,
  "speech": {
    "en": {"language": "en", "provider": "kokoro", "voice": "af_heart", "ready": false},
    "ru": {"language": "ru", "provider": "silero", "voice": "ru_ekaterina", "model": "v5_cis_base_nostress", "license": "MIT", "ready": false}
  },
  "i2v": {"status": "unavailable", "message": "Для I2V нужен LoadImage и вход start_image в Wan22ImageToVideoLatent"},
  "max_batch": 10,
  "profiles": [{
    "id": "wan-vertical-short", "width": 448, "height": 800,
    "frames": 33, "max_frames": 65, "fps": 24, "steps": 20, "export_width": 1080, "export_height": 1920
  }],
  "checks": {
    "comfyui": {"status": "unavailable", "message": "ComfyUI недоступен"},
    "wan_weights": {"status": "unknown", "message": "Проверка требует подключения к ComfyUI"}
  }
}
```

Полный набор проверок: `comfyui`, `wan_weights`, `wan_nodes`, `ffmpeg`,
`ffprobe`, `worker`, `kokoro`, `silero`, `asr`, `storage`. Статусы: `ready`, `unavailable`,
`unknown`. Проверка смотрит метаданные и локальные зависимости без запуска
генерации или скачивания моделей. Для совместимости верхнее поле `ready`
соответствует `speech.en.ready`. Готовность русского голоса проверяется отдельно.
Первый кадр имеет отдельную диагностику `i2v`. Недоступность этой возможности
оставляет генерацию из текста доступной.

## Серверная конфигурация

Локальные настройки из `config.local.yaml` применяются автоматически при обычном
`agentos panel`. Профили работают с Wan 2.2 TI2V-5B при 24 FPS.

| Профиль | Кадр Wan | Кадров | Шагов |
| --- | --- | --- | --- |
| `wan-vertical-draft` | 320×576 | 17–33 | 8 |
| `wan-vertical-short` | 448×800 | 33–65 | 20 |
| `wan-vertical-quality` | 448×800 | 81–97 | 26 |

Сначала CPU синтезирует WAV. Число кадров округляется вверх до допустимой
для Wan длины `4n+1`. Если WAV длиннее профиля, задача завершается на
этапе озвучки до отправки в ComfyUI. Экспорт 1080×1920 масштабирует кадр
с сохранением пропорций и при необходимости добавляет поля. Последний кадр
не продлевается. Субтитры UTF-8 сохраняют текст реплики, получают таймкоды
из ASR и отображаются шрифтом DejaVu Sans с отступами.

Настройте локальный `comfyui.enabled` и `comfyui.endpoint`. Секция `video`
размещается в конфигурации панели. Пример для Windows Python, запускаемого
из WSL (укажите фактические пути своей машины):

```yaml
video:
  ffmpeg: ffmpeg
  ffprobe: ffprobe
  worker_python: /mnt/d/aipipe/venv/Scripts/python.exe
  worker_kind: windows
  hf_home: 'D:\aipipe\hf_cache'
  staging_root: /mnt/d/aipipe/agentos-video-work
  prompt_writer_role: fast
```

Для `worker_kind: native` используйте нативные пути. Пустой `staging_root`
означает каталог `video-work` рядом с рабочей БД. Windows-процессу нужен
каталог на смонтированном Windows-диске. Озвучка и ASR работают с локальным
кэшем с отключённой загрузкой весов. Английский использует Kokoro v1.0
`af_heart` на CPU. Проверена сборка [Kokoro 0.9.4](https://github.com/hexgrad/kokoro/blob/main/LICENSE)
с [весами](https://huggingface.co/hexgrad/Kokoro-82M/tree/f3ff3571791e39611d31c381e3a41a3af07b4987)
и [af_heart](https://huggingface.co/hexgrad/Kokoro-82M/blob/f3ff3571791e39611d31c381e3a41a3af07b4987/voices/af_heart.pt).
Код Kokoro и указанная сборка модели опубликованы под Apache-2.0.
Контрольная сумма голоса `af_heart.pt` начинается с `0ab5709b` и совпадает
с [каталогом голосов](https://huggingface.co/hexgrad/Kokoro-82M/blob/main/VOICES.md).
Для русского установите PyTorch, num2words и [Silero Stress 1.5](https://github.com/snakers4/silero-stress/blob/master/LICENSE)
в окружении `worker_python`. Положите официальный
[`v5_cis_base_nostress.pt`](https://models.silero.ai/models/tts/ru/v5_cis_base_nostress.pt)
в каталог `silero` внутри `video.hf_home`. Проверяется SHA-256
`0405777e332906f0644e08a680f7cfdc2137ea864090079c1fdd30a43c1b8761`.
Пакет включает `ru_ekaterina` и выпущен под [Silero CIS MIT](https://github.com/snakers4/silero-models/blob/master/LICENSE_CIS).
Прежние задачи сохраняют фактический голос `xenia` из `v5_ru.pt` с
[некоммерческой лицензией](https://github.com/snakers4/silero-models/blob/master/LICENSE).
Временные файлы и API-граф лежат в
отдельной папке для каждого ID. Проверенные файлы публикуются через
`managed_media` в каталог `video` проекта с уникальными именами. SQLite
использует действующие таблицы задач, очереди, событий и управляемых файлов.

## Постановка

Кнопка «Собрать ролик». Одна сцена Wan с обязательной озвучкой. Русское описание
подготавливает роль `video.prompt_writer_role` локальной Ollama (по умолчанию
`fast`). Английское описание передаётся
в Wan без обработки. Язык описания и язык реплики задаются независимо.
Текст реплики передаётся в выбранный TTS без перевода.

`POST /video/tasks`

```json
{"project_id":"project-id","profile":"wan-vertical-short","prompt":"Slow pan across a pottery studio","negative":"","seed":1274,"text":"Тихое утро.","speech_language":"ru"}
```

`prompt` — 1–2000 символов, `text` — 1–4000, `negative` — до 2000 и по
умолчанию пуст, `seed` — целое 0–9007199254740991, необязателен.
`speech_language` принимает `ru` или `en` (значение по умолчанию).
Для I2V добавьте `first_frame: {"mime":"image/png","data":"<base64>"}`.
Принимается PNG или JPEG до 2 МБ и 8 мегапикселей. Первому кадру назначается
снимок внутри задачи выбранного проекта. Пользовательские пути не принимаются.
Необязательное поле `motion` до 1000 символов отдельно хранит инструкцию
о движении и камере. После перевода поля объединяются в текстовый вход Wan.
Без первого кадра сохраняется T2V.
Обязательные строки проверяются после удаления крайних пробелов.
HTTP 201, `{"id":"task-id"}`. При недоступной среде HTTP 503 с `detail`,
при неверных параметрах 422.

`POST /video/batches` принимает `{"project_id":"project-id","jobs":[...]}`,
где каждый элемент содержит те же поля запроса, кроме `project_id`.
Весь запрос проверяется до записи, пакет содержит от одной до десяти задач.
HTTP 201 возвращает `batch_id` и `ids` в порядке отправки. Повтор запроса с
тем же `submission_id` возвращает уже принятую серию.

Вкладка «Пакетное производство» запускает серию сразу либо сохраняет
одноразовое окно `window` с полями `start`, `cutoff` и `zone`.
Начало и отсечка задаются по местному времени в явно выбранной зоне IANA,
например `Europe/Moscow`. Для каждого ролика сохраняются входы, конкретный
голос и seed. Общий исполнитель AgentOS запускает задачи по одной.

Закрытие браузера не останавливает очередь. Во время сна ПК, остановки WSL
или панели новые задачи не запускаются. После возврата служба проверяет
сохранённую отсечку перед выбором работы. Активная задача может закончиться
после отсечки в пределах своего таймаута. Остаток виден как отложенный
до явного продолжения сразу либо в новом окне.

### Сон Windows на время серии (F5.2)

Панель не проверяет и не меняет схему питания Windows — ни автоматического
запроса `powercfg`, ни блокировки сна во время окна серии нет. При планировании
окна («Окно запуска» на вкладке «Пакетное производство») панель только
показывает предупреждение в интерфейсе; само предотвращение сна остаётся
за владельцем:

1. Проверить текущий тайм-аут сна перед запуском: `powercfg /query SCHEME_CURRENT SUB_SLEEP`
   (из PowerShell на Windows, не из WSL).
2. На время серии отключить сон вручную: Параметры → Система → Питание и
   спящий режим → «Никогда», либо `powercfg /change standby-timeout-ac 0`
   (и `standby-timeout-dc 0` на ноутбуке от батареи) — и вернуть обычное
   значение после серии.
3. WSL и панель должны оставаться запущенными весь период окна; сон Windows
   останавливает и WSL.

Автоматическое изменение схемы питания агентами не делается: это побочный
эффект на систему пользователя вне проекта.

## Состояние и результаты

- `GET /tasks?kind=video&project_id=<id>` — история по ранее действующему
  контракту задач, поля `status`, `ui_status` и `project_id`.
- `GET /tasks/{id}?project_id=<id>` — обычное состояние задачи и объект
  `video`. `stage`: `null`, `preflight`, `prepare`, `tts`, `gpu_wait`, `wan`,
  `asr`, `assembly`, `publish` или `done`. `progress`: число от 0 до 1
  для измеримого этапа или `null`. `error`: `null` или
  `{"code":"…","message":"…"}`. `batch_id` и `prompt_id` — строка или
  `null`. `speech` содержит язык, провайдер и голос, `prompt` содержит исходные
  и переданные в Wan значения. `result` содержит готовые артефакты и замеры.
- `GET /tasks/{id}/events?project_id=<id>&after=<cursor>` — штатные SSE
  `update`. События `state` и `video_progress` служат сигналом перечитать
  состояние. В JSON кадра название хранится в `component`, а `payload` —
  JSON-строка с `stage` и `progress` для `video_progress`.
- `POST /tasks/{id}/cancel?project_id=<id>` — штатная отмена отдельной задачи,
  HTTP 200 и `{"ok":true}`. На вкладке пакета есть также отмена серии.
- `GET /video/batches?project_id=<id>` и `GET /video/batches/{id}?project_id=<id>`
  возвращают сохранённые серии и попытки. Сводка хранит предыдущие отсечки
  после продолжения и отдельно считает исходники Wan, технически прошедшие
  экспорты, просмотренные и одобренные ролики. В карточке можно открыть
  ролик, записать решение о просмотре или явно создать попытку с тем же
  снимком параметров. Старые попытки и файлы остаются доступны.
- `GET /video/gallery?project_id=<id>&limit=30&offset=0` возвращает
  `{"items":[{"id":"task-id","created":"…","result":{...}}]}`.
  Только готовые опубликованные ролики текущего проекта.
- `GET /video/batches/{id}/decisions.csv?project_id=<id>` отдаёт CSV-таблицу
  решений ручной приёмки серии (F5.3): по строке на попытку —
  `item,attempt,task_id,status,language,review,reviewed_at,request`. `language`
  берётся из фактической озвучки попытки (`ru`/`en`), `review` —
  `pending`/`approved`/`retry`. Кнопка «Скачать решения приёмки (CSV)» на
  вкладке «Пакетное производство» отдаёт тот же файл.

```json
{
  "generation": {"profile": "wan-vertical-short", "width": 448, "height": 800, "frames": 61, "fps": 24, "steps": 20, "seed": 1274, "duration_s": 2.542},
  "speech": {"language": "ru", "provider": "silero", "voice": "xenia", "duration_s": 2.5},
  "prompt": {"original": "Гончарная мастерская", "wan": "A pottery studio", "original_negative": "", "wan_negative": ""},
  "export": {"width": 1080, "height": 1920, "fps": 24, "duration_s": 2.5},
  "artifacts": {
    "clip": {"name": "wan-clip.mp4", "preview_url": "/video/tasks/ID/files/wan-clip.mp4?project_id=P", "download_url": "/video/tasks/ID/files/wan-clip.mp4?project_id=P&download=true"},
    "video": {"name": "video.mp4", "preview_url": "/video/tasks/ID/files/video.mp4?project_id=P", "download_url": "/video/tasks/ID/files/video.mp4?project_id=P&download=true"},
    "ffprobe": {"name":"ffprobe.json","download_url":"/video/tasks/ID/files/ffprobe.json?project_id=P&download=true"},
    "manifest": {"name":"manifest.json","download_url":"/video/tasks/ID/files/manifest.json?project_id=P&download=true"}
  },
  "timings_s": {"wan": 80.1, "tts": 3.2, "asr": 4.1, "assembly": 2.7, "publish": 0.2}
}
```

В каталоге проекта `video` также сохраняются озвучка `voice.wav` и субтитры
`subtitles.srt`. Их ссылки передаются в `artifacts.voice` и `artifacts.subtitles`.
Для I2V добавляется `artifacts.first_frame`, SHA-256 снимка и `generation.mode`.

Суффикс исходного клипа может быть `.webm`; используйте полученные URL.
Для воспроизведения используйте штатный запрос с токеном, Blob и URL.createObjectURL.
Действующие URL принимают Range для видео, скачивание отдаёт вложение.
Плеер загружает файл целиком перед воспроизведением. Перемотка работает по Blob.
Галерея и файлы доступны после F5; ID выбранной задачи хранит фронтенд
в пределах проекта. Корзина, нарезка, шаблоны и редактор остаются недоступны.

## Возобновление

Очередь переживает перезапуск. Для прерванной задачи серии панель сначала
проверяет записанный результат и опубликованные файлы. Проверенный экспорт
восстанавливается как готовый. Если доступен сохранённый `prompt_id`, панель
сверяет историю и очередь ComfyUI. Сам по себе готовый исходник Wan без
проверенного экспорта оставляет задачу прерванной с описанием состояния.
Повтор при неясном исходе отправки заблокирован. Кнопка «Сверить ComfyUI»
обновляет диагностику без отправки нового графа.

Автоматическая повторная попытка разрешена один раз после подтверждённого
сбоя доступности ComfyUI до отправки графа. Подготовка следующего ролика
может продолжаться в том же окне. Ошибки данных, превышение длительности
озвучки, OOM и оценка изображения требуют решения пользователя.
