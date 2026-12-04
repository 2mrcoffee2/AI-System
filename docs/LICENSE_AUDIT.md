# Локальный аудит лицензий, 3 декабря 2026

Проверены настроенные роли из `config.yaml`, локальная Ollama, WSL FFmpeg,
метаданные локального видео-venv, контейнер 3D и вендорные файлы. Полные
основания и версии хранятся в `licenses/registry.yaml`. Утилиты GPL проверены
для использования как отдельные процессы. Аудит не охватывает транзитивные
зависимости и иные сборки этих инструментов.

| Компонент | Версия | SPDX | Коммерческий | Подтверждено |
|---|---|---|---|---|
| Ollama qwen2.5-coder | 7b (dae161e27b0e) | Apache-2.0 | yes | да |
| Ollama qwen3-coder | 30b (06c1097efce0) | Apache-2.0 | yes | да |
| Ollama qwen3.6 | latest (3899b1c0e7c5) | Apache-2.0 | yes | да |
| Ollama qwen3 | 1.7b (8f68893c685c) | Apache-2.0 | yes | да |
| Ollama qwen3-vl | 4b (a1b29c246319) | Apache-2.0 | yes | да |
| Ollama qwen3-embedding | 0.6b (ac6da0dfba84) | unknown | unknown | нет |
| Pony Diffusion V6 XL | v6StartWithThisOne | unknown | unknown | нет |
| Wan 2.2 TI2V-5B | wan2.2_ti2v_5B_fp16 | unknown | unknown | нет |
| Wan UMT5 | umt5_xxl_fp8_e4m3fn_scaled | unknown | unknown | нет |
| Wan VAE | wan2.2_vae | unknown | unknown | нет |
| Kokoro (пакет) | 0.9.4 | Apache-2.0 | yes | да |
| Kokoro (веса и голос) | f3ff3571791e3 | unknown | unknown | нет |
| Silero Stress (пакет) | 1.5 | MIT | yes | да |
| Silero CIS (веса) | v5_cis_base_nostress.pt | unknown | unknown | нет |
| Silero legacy (веса) | v5_ru.pt | unknown | no | нет |
| faster-whisper (пакет) | 1.2.1 | MIT | yes | да |
| faster-whisper-small (веса) | 536b0662742c | unknown | unknown | нет |
| FFmpeg | 6.1.1-3ubuntu5 | GPL-2.0-or-later | yes | да |
| Blender | 4.3.2+dfsg-2 | GPL-2.0-or-later | yes | да |
| OpenSCAD | 2021.01-8 | GPL-2.0-or-later | yes | да |
| CadQuery | 2.8.0 | Apache-2.0 | yes | да |
| trimesh | 5.2.2 | MIT | yes | да |
| three.js three.module.min.js | r160 | MIT | yes | да |
| three.js gltf-loader.js | r160 | MIT | yes | да |
| three.js buffer-geometry-utils.js | r160 | MIT | yes | да |
| ui1-inter (latin/cyrillic) | вендорный снимок | OFL-1.1 | yes | да |
| ui1-jetbrains-mono (latin/cyrillic) | вендорный снимок | OFL-1.1 | yes | да |

## Требуется решение владельца

- Подтвердить текст и происхождение конкретных весов qwen3-embedding, Pony, Wan,
  UMT5, Wan VAE, Kokoro и faster-whisper-small или исключить их из коммерческого профиля.
- Подтвердить локальным текстом условия Silero CIS для проверенного хеша.
  Для старого `v5_ru.pt` проект указывает некоммерческие условия.
- Определить состав поставки. Записи для Blender, OpenSCAD и FFmpeg предполагают
  использование отдельных установок владельца.

## Дополнение прогона 2, 4 декабря 2026

| Компонент | Версия | SPDX | Коммерческий | Подтверждено |
|---|---|---|---|---|
| VTK | 9.6.2 | BSD-3-Clause | yes | да, локальный `vtk-9.6.2.dist-info/licenses/LICENSE` в `agentos-sandbox:3d-assets` |
