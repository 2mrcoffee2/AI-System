# VIDEO-3-PREP · пакет из трёх видеозаданий

Один локальный запуск принимает до трёх заданий и доводит каждое до MP4.
Задания идут строго последовательно. Отказ одного задания не отменяет остальные.

```bash
agentos video batch --jobs задания.yaml
agentos video batch --jobs задания.yaml --continue   # продолжить с подтверждённых результатов
```

## Конфигурация

```yaml
root: /mnt/d/aipipe/video3          # корень результатов, вне Git
source: wan                         # wan | fixtures
asr_model: Systran/faster-whisper-small
export: {fps: 24, crf: 20, audio_bitrate_kbps: 192}
tools:
  ffmpeg: ffmpeg
  ffprobe: ffprobe
  worker_python: /mnt/d/aipipe/venv/Scripts/python.exe   # Kokoro и faster-whisper
  worker_kind: windows                                   # windows | native
  hf_home: D:\aipipe\hf_cache
jobs:
  - id: pilot-one
    text: This is the first pilot clip of the AgentOS video pipeline.
    output: ролик-1
    voice: af_heart
    speech_language: a
    language: en
    wan: {width: 704, height: 1280, frames: 121, fps: 24, steps: 30}
    scenes:
      - prompt: A calm workshop desk at dawn, slow dolly in, soft light.
        seed: 12345
  - id: pilot-two
    text: The second clip repeats the chain with two scenes.
    output: ролик-2
    scenes:
      - prompt: A rain-washed street, neon reflections, slow pan.
      - prompt: A quiet rooftop at night, city lights below.
  - id: pilot-three
    text: The third clip checks the batch report.
    output: ролик-3
    scenes:
      - prompt: A snow field under grey sky, static shot.
```

Вход проверяется целиком до запуска пайплайна: идентификаторы и папки результата
не повторяются, папка результата относительная, заданий не больше трёх, параметры
Wan лежат в допустимых границах. При `source: fixtures` у каждой сцены обязателен
`clip` — готовый файл относительно конфигурации; такие клипы помечаются в манифесте
и в отчёте как синтетические.

`worker_kind: windows` означает, что процесс озвучки запускается интерпретатором
Windows, поэтому пути переводятся из `/mnt/d/...` в `D:\...`. Корень пакета при
этом должен лежать на диске Windows. На полностью Linux-овой машине ставьте
`native` — пути не переводятся.

## Этапы задания

Клипы → WAV (Kokoro) → SRT (faster-whisper) → `assemble_video(...)` → FFprobe → манифест.

Клипы генерирует локальный ComfyUI по фиксированному графу Wan 2.2 TI2V-5B
(`agentos/comfy_video.py`): данные попадают только в значения входов, узлы не
добавляются. Граф каждой сцены и её `prompt_id` сохраняются в `графы/`. Файл
забирается из фактических выходов истории ComfyUI и проверяется FFprobe **до**
передачи в сборщик. Если ответ на `POST /prompt` неоднозначен, задание сверяет
очередь и историю; когда сверка невозможна, задание останавливается с объяснением,
а повтор не отправляется. GPU берётся исключительной блокировкой `agentos/gpu.py`,
поэтому пилот не конкурирует с панелью и чужой очередью.

Процесс Kokoro и faster-whisper запускается один раз на весь пакет и
переиспользуется между заданиями: модели загружаются однократно. Протокол идёт
по отдельному дескриптору, а обычный `stdout` процесса уводится в `stderr`, иначе
предупреждения библиотек ломают разбор ответа. Кодировка `stdin` задаётся явно:
интерпретатор Windows иначе искажает кириллицу в путях. При `worker_kind: windows`
сам скрипт процесса копируется в `<root>/.worker/`, потому что интерпретатор
Windows не читает каталоги WSL.

FFmpeg вызывает пайплайн, а не процесс моделей: моно-WAV 16 кГц готовится рядом
с `голос.wav` и передаётся процессу готовым. Так обходится несовместимость PyAV
с `faster_whisper.audio.decode_audio`, и процессу не нужен FFmpeg своей платформы.
Факт конфликта PyAV записывается в манифест (`распознавание.pyav_conflict`) и не
считается подтверждением совместимости на другом ПК.

## Результаты

```
<root>/<output>/входы/сцена N.mp4, голос.wav, субтитры.srt
<root>/<output>/экспорт/ролик.mp4, ffprobe.json
<root>/<output>/манифест.json     входы, отпечаток входов, статус, причина ошибки, тайминги этапов
<root>/графы/сцена-N-граф.json    API-граф и prompt_id (только source: wan)
<root>/отчёт-пакета.json          сколько готово, с ошибкой, открыто; что заняло дольше всего
```

`--continue` переиспользует результат задания, только если отпечаток входов в
манифесте совпал с текущей конфигурацией, MP4 на месте и FFprobe его читает.
`timeout_s` ограничивает задание целиком, включая сборку.

Секреты в манифест и отчёт не попадают: конфигурация хранит только пути и
параметры, ключи остаются в `.env`.
