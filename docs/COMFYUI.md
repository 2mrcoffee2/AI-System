# Локальные изображения через ComfyUI

Поставляемый Agent-OS оставляет ComfyUI выключенным. Адаптер обращается
только к `http://127.0.0.1:8188` или другому явно заданному порту этого адреса.
Прокси окружения и HTTP redirect отключены. Модели устанавливает владелец.

## Установка и проверка

Выберите официальный portable-пакет для своего GPU, распакуйте его и запустите
подходящий launcher. Проверьте браузером адрес `http://127.0.0.1:8188`.
Поместите доверенный совместимый checkpoint `.safetensors` в
`ComfyUI/models/checkpoints`. Версия workflow `basic-v1` использует
CheckpointLoaderSimple, CLIPTextEncode, EmptyLatentImage, KSampler,
VAEDecode и SaveImage. Checkpoint должен работать с этим набором nodes.
Память GPU и размер файлов зависят от выбранной модели. Проверьте их
перед загрузкой по фактической конфигурации машины.
[Официальная portable-инструкция](https://docs.comfy.org/installation/comfyui_portable_windows)

Из WSL проверьте только доступность API:

```bash
curl --noproxy '*' --max-time 3 http://127.0.0.1:8188/system_stats
curl --noproxy '*' --max-time 3 http://127.0.0.1:8188/object_info/CheckpointLoaderSimple
```

Ответ `system_stats` может содержать внутренние пути аргументов запуска,
не публикуйте его целиком. Для диагностики достаточно версии, доступности
и названий checkpoints. Если localhost Windows недоступен из WSL, проверьте
существующую сетевую настройку WSL. Запускайте ComfyUI на loopback.

В исключённом из Git `config.local.yaml` сохраните остальные настройки вашего
конфига и добавьте:

```yaml
comfyui:
  enabled: true
  endpoint: http://127.0.0.1:8188
  workflow: basic-v1
  timeout_s: 300
```

Затем запустите основную WSL-копию:

```bash
cd ~/agent-os
source .venv/bin/activate
agentos panel
```

В разделе «Изображения и арт» выберите ComfyUI и checkpoint из фактического
списка backend. Задайте prompt, negative prompt, габариты, steps, sampler,
seed. Поле seed можно оставить пустым. Отдельного подтверждения «персонажи
вымышленные совершеннолетние» на уровне проекта больше нет (G.4, решение
владельца): чекбокса в форме никогда не было, а требовать его через скрытый
вызов API без UI-пути было неработающим режимом для нового проекта. Запрос
сексуализации несовершеннолетних отклоняется. Интимные изображения реальных
людей без согласия запрещены. Эти две проверки остаются fail-closed всегда,
независимо от проекта и подтверждений. Каждая попытка генерации пишется в
журнал проекта (`project_audit`, действие `art_generation_requested`, хеш
запроса, не текст). Проверка содержания не является семантической проверкой
каждого результата. Соблюдайте эти ограничения, лицензию модели и закон.

## Отмена и результат

Адаптер отправляет собственный фиксированный граф в `/prompt`, сохраняет
ID и опрашивает только его history. Картинка скачивается через `/view`,
проверяется декодером и сохраняется новым PNG без метаданных. Данные произвольных
nodes и пути к файлам не принимаются от пользователя.
Видимая карточка сохраняет параметры и время. Подробности API проверены
по исходникам ComfyUI.
[Маршруты ComfyUI](https://github.com/Comfy-Org/ComfyUI/blob/master/server.py)

Кнопка отмены удаляет queued-задание Agent-OS сразу. После отправки в ComfyUI
используется атомарный `/api/jobs/{id}/cancel`. На старом сервере, где маршрут
отсутствует, удаляется только pending ID через `/queue`. Уже начавшийся
рендер такого сервера может закончиться. Для него откройте собственный UI
ComfyUI или обновите backend. Глобальный interrupt из Agent-OS не вызывается.
Тайм-аут отправки с неизвестным результатом автоматически не повторяется.
В журнале сохраняется `unknown`, если исход действия не доказан.

PNG лежит в `AGENTOS_DATA/runs/<id>/media/image.png`. Галерея связана с проектом
задачи. Входной и выходной bitmap ограничены 2 МБ: если backend вернул
слишком большой PNG, уменьшите размеры, начав с 512 × 512.
«Сохранить в проект» создаёт новый PNG в исходном mirror-проекте и
отказывает при занятом проекте или существующем имени. Для Windows подтвердите
sync-out. Удаление из галереи удаляет файл Agent-OS. Исходный экспорт
ComfyUI и копия, уже сохранённая в проект, управляются отдельно.
Референс workflow `basic-v1` не поддерживает. Проверки API, очереди, отмены,
PNG и сохранения выполнены на тестовом HTTP-сервере в `tests/test_comfyui.py`.
Живая генерация ожидает установленного ComfyUI и согласованного запуска.

## Пресеты, история и экспорт (T19.10)

Библиотека пресетов — `default_presets()` в `agentos/core/config.py`: `pony-v6-xl` подставляется
сам для ponyDiffusionV6XL, остальные (`pony-portrait`, `pony-landscape`, `pony-draft`,
`sdxl-basic`, `sdxl-draft`) выбираются в поле «Пресет». Пресет меняет только размер, шаги,
sampler, CFG, negative и текст запроса (префикс качества и стиль). Узлов графа он не добавляет,
hires-проходов нет; это проверяет тест безопасности `test_presets_never_add_graph_nodes`.
Пресет для другой модели отклоняется. Свой список задаётся в `config.local.yaml` (`comfyui.presets`).

«История запросов проекта» под формой показывает последние разные запросы этого проекта
с параметрами (без seed) и подставляет их в форму. Запросы другого проекта не видны.
«Повторить с тем же seed» ставит кадр с теми же параметрами и seed.

«Скачать с параметрами» отдаёт PNG с текстовыми чанками `parameters` (формат AUTOMATIC1111:
запрос, Negative prompt, Steps, Sampler, CFG scale, Seed, Size, Model, Preset) и `agentos` (JSON).
Пиксели не перекодируются. «Параметры JSON» — те же данные отдельным файлом.

## Pony Diffusion V6 XL на GTX 1660 Ti (6 ГБ)

### Какой файл скачать

Скачайте **целиком** один файл `ponyDiffusionV6XL_v6StartWithThisOne.safetensors`
(около 6,9 ГБ; у владельца 6 938 041 050 байт) и положите его в
`ComfyUI\models\checkpoints` (у владельца
`D:\ComfyUI_windows_portable\ComfyUI_windows_portable\ComfyUI\models\checkpoints`).
LoRA не нужна. Отдельный VAE (`sdxl_vae.safetensors`) необязателен: граф берёт
VAE из checkpoint. Источник и лицензия — карточка модели автора:
[Pony Diffusion V6 XL](https://huggingface.co/AstraliteHeart/pony-diffusion-v6)
(лицензия указана в карточке; прочитайте её до использования, метаданные
зеркал её не заменяют).

### Запуск

Для 6 ГБ видеопамяти используйте `scripts/run_pony.bat` с `--lowvram`.
Поместите его в корень переносимой установки ComfyUI или передайте путь к
этому корню первым аргументом. Для сравнения выгрузите Ollama и замерьте
одинаковые кадры с флагом и без него. Запуск без флага допустим, если четыре
кадра подряд проходят без нехватки памяти и время не больше, чем с флагом.

```bat
cd /d D:\ComfyUI_windows_portable\ComfyUI_windows_portable
.\python_embeded\python.exe -s ComfyUI\main.py --windows-standalone-build --lowvram
```

`run_nvidia_gpu.bat` запускает ComfyUI **без** `--lowvram`: Pony XL может не
поместиться в 6 ГБ. Проверить, с какими параметрами запущен сервер, можно так
(в ответе `system_stats` смотрите только `argv`, файл целиком не публикуйте):

```bash
curl --noproxy * -s http://127.0.0.1:8188/system_stats | python3 -c "import json,sys; print(json.load(sys.stdin)[system][argv])"
```

### Чёрные кадры

Если кадр получается полностью чёрным (типично для VAE SDXL в fp16 на
картах GTX 16xx), перезапустите ComfyUI с одним из флагов:

```bat
.\python_embeded\python.exe -s ComfyUI\main.py --windows-standalone-build --lowvram --fp32-vae
.\python_embeded\python.exe -s ComfyUI\main.py --windows-standalone-build --lowvram --force-fp32
```

Сначала пробуйте `--fp32-vae` (влияет только на декодирование), затем
`--force-fp32` (медленнее всего).

### Ожидаемая скорость

Измерено на машине владельца по журналу ComfyUI (`/history`): Pony V6 XL,
832×1216, 20 шагов, `euler_ancestral`, cfg 7, scheduler `normal` —
**180,1 с на кадр**. Пресет Agent-OS использует 25 шагов: при той же
скорости шага это около 225 с на кадр 832×1216 и около 230 с на 1024×1024
(оценка пересчётом, не измерение). Серия из 4 кадров — около 15 минут.
Лимит `comfyui.timeout_s` по умолчанию 900 с на кадр.

### Что делает Agent-OS

- Workflow `sdxl-pony-v1` повторяет эталонный граф
  `evals/comfyui/pony_basic_api.json`: CheckpointLoaderSimple →
  CLIPSetLastLayer (−2) → CLIPTextEncode ×2 → EmptyLatentImage → KSampler →
  VAEDecode → SaveImage. Пресет `pony-v6-xl` (в `config.yaml`) подставляет
  размер 832×1216 (или 1024×1024), 25 шагов, `euler_ancestral`, cfg 7, префикс
  `score_9, score_8_up, score_7_up` и негатив по умолчанию. Узлы не добавляются.
- Перед кадром Agent-OS выгружает модели Ollama (`keep_alive: 0`) и ждёт, пока
  закончится задача с моделью на GPU; после кадра просит ComfyUI освободить
  память (`/free`). Ожидание видно на плитке: «ждёт GPU · причина».
- Прогресс по шагам приходит по WebSocket ComfyUI: «идёт · 14 из 25 шагов».
- Проектное подтверждение «персонажи вымышленные совершеннолетние» убрано
  (G.4): кнопки в разделе «Изображения» нет и не требуется, генерация не
  блокируется её отсутствием. Обе жёсткие блокировки (несовершеннолетние,
  реальные люди без согласия) остаются в силе.

### Порядок проверки

1. Запустите ComfyUI с `--lowvram` и откройте `http://127.0.0.1:8188` в
   браузере Windows.
2. В WSL: `curl --noproxy * -s http://127.0.0.1:8188/object_info/CheckpointLoaderSimple`
   — в списке должен быть `ponyDiffusionV6XL_v6StartWithThisOne.safetensors`.
3. Запустите панель с `comfyui.enabled: true` в `config.local.yaml`.
   «Система» → ComfyUI «работает».
4. «Изображения» → модель Pony, серия 4 → «Сгенерировать серию».
   Ожидайте около 15 минут, следите за шагами на плитках.
5. Отметьте результат и время кадра в `docs/STATE.md`.
