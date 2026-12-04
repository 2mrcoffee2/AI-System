# Предпроверка Step1X-3D и UniRig

Проверено 4 декабря 2026 в основном WSL Ubuntu 24.04.5. Инвентарь
снят без загрузки весов в Python.

| Проверка | Результат |
|---|---|
| CPU и память WSL | Ryzen 7 7700, 16 логических CPU, 15 GiB RAM видны гостю, 4 GiB swap |
| GPU | NVIDIA GeForce RTX 5060 Ti, compute capability 12.0 (`sm_120`), 16311 MiB |
| Драйвер | NVIDIA-SMI 610.57.01, Windows KMD 610.88, CUDA UMD 13.3. На первом снимке занято 1219 MiB |
| Toolkit | `nvcc` отсутствует в PATH и под `/usr/local/cuda*`. Пакеты CUDA Toolkit не найдены. Версия UMD характеризует драйвер |
| Место в WSL | 906 GiB доступно на томе домашнего каталога |
| Python системы | `/usr/bin/python3`, 3.12.3 |
| uv | 0.13.12 в `~/aipipe3d/uv-tool/install`. `uv python find --system --no-python-downloads 3.12` вернул `/usr/bin/python3.12`. Метаданные колеса: MIT OR Apache-2.0, оба текста лицензии в колесе, зависимостей pip нет |
| Docker | 29.1.3, контекст `default`, системный Docker в Ubuntu активен |
| GPU в Docker | Проба с `--network none --pull=never --gpus device=0` и `agentos-sandbox:py` завершилась с кодом 1. Docker не может выбрать драйвер с возможностью `gpu` |

## Весовые файлы и целостность

Пути относительно `~/aipipe3d/models`. Списки HF были в локальном кэше:
`bf7084495b3a72222f36549b7942948aa4d9daa7` (Step1X) и
`36842e2b5947e9e60f89275b83208c8e74071c63` (UniRig). Символических ссылок
в дереве не найдено. Два SHA-256 весов совпали с ETag в локальных
`.metadata`. Для обеих карточек сверены Git blob ID с локальным кэшем.

| Файл | Байт | Идентификатор, сверенный с кэшем |
|---|---:|---|
| `Step1X-3D/README.md` | 5205 | Git blob `170d521b817f32be4957298cafcb286bdc5976b4` |
| `Step1X-3D/Step1X-3D-Texture/step1x-3d-ig2v.safetensors` | 3602537816 | SHA-256 `05cd28096e875712c1f2489bb325a9bc7324a41cd3f367d7a38c63f1bea77964` |
| `UniRig/README.md` | 2947 | Git blob `950561d4fed87c0ce279a516a6f08ef61682087d` |
| `UniRig/skin/articulation-xl/model.ckpt` | 4375464854 | SHA-256 `9d40cf42fb9d4c10d8b373d9f4f557c6fbbc5ebacae7ae6b3dce5a0d8a18bc33` |

Отсутствующие файлы из того же локального кэша. Размеры в правой
колонке ожидаемые.

| Файл | Байт |
|---|---:|
| `Step1X-3D/Step1X-3D-Geometry-1300m/model_index.json` | 670 |
| `…/scheduler/scheduler_config.json` | 414 |
| `…/transformer/config.json` | 457 |
| `…/transformer/diffusion_pytorch_model.safetensors` | 5265243816 |
| `…/vae/config.json` | 770 |
| `…/vae/diffusion_pytorch_model.safetensors` | 766401652 |
| `…/visual_eature_extractor/preprocessor_config.json` | 465 |
| `…/visual_encoder/config.json` | 411 |
| `…/visual_encoder/diffusion_pytorch_model.safetensors` | 1217544216 |
| `UniRig/skeleton/articulation-xl_quantization_256/model.ckpt` | 1439617174 |
| `UniRig/skeleton/rignet/model.ckpt` | 621660032 |

Три отсутствующих safetensors геометрии суммарно занимают 7 249 189 684
байт. Доступные файлы текстуры и скининга не образуют комплект для
геометрии или скелета.

## PyTorch для Blackwell

Step1X рекомендует Python 3.10 и Torch 2.5.1 с CUDA 12.4. UniRig
рекомендует Python 3.11 и Torch от 2.3.1. В WSL найден Python 3.12.3.
Совместимость репозиториев и их расширений с этим интерпретатором,
Torch CUDA 12.8 и `sm_120` не подтверждена.

PyTorch 2.7 с CUDA 12.8 — первая опубликованная серия с колёсами
и заявленной поддержкой Blackwell. `torch==2.7.1+cu128` годится как
кандидат для замера после проверки upstream API, лицензий точных
пакетов и расширений. Драйвер уже видит `sm_120`. Проверка выделения
тензора на GPU и состава CUDA-архитектур колеса ещё не выполнена.
[Анонс PyTorch 2.7](https://pytorch.org/blog/pytorch-2-7/) ·
[Матрица официальных колёс](https://pytorch.org/get-started/previous-versions/#v271)

## Окружение геометрии

Статус — заблокировано. В проверенной ревизии Step1X обязательный
декодер геометрии содержит уведомление Tencent Hunyuan о
некоммерческой лицензии. Также в этом пути есть импорт PyMeshLab.
Лицензии, версии и пути исполнения приведены в
[NEURAL_LICENSE_GATE.md](NEURAL_LICENSE_GATE.md).

`~/aipipe3d/venv-step1x` не создавался. Torch, CUDA-расширения
и иные пакеты геометрии не устанавливались. Lock-файла установленного
окружения и замера по одному референсу нет. Даже при разрешённом
наборе зависимостей запуску мешают отсутствие комплекта геометрии и
отсутствие GPU у контейнера. Шаги владельца — [OWNER_STEPS.md](OWNER_STEPS.md).
