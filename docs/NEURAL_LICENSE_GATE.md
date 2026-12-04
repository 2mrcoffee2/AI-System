# Лицензионный допуск Image → 3D · прогон 4

Проверено 4 декабря 2026. Профиль — [commercial](LICENSE_POLICY.md).
В `~/aipipe3d/src` сделаны два неглубоких частичных клона только для чтения
кода. Выбраны исходники, конфигурации и лицензионные тексты. Git LFS и
инициализация подмодулей отключены. В обоих деревьях отсутствуют записи
режима `160000` и файл `.gitmodules`. Сторонние компоненты существуют
как вложенные исходники или зависимости установки. Реестр фиксирует
лицензии самого кода, весов, зависимостей и происхождение обучающих данных
отдельно. Цвет относится к интеграции в AgentOS. ЖЁЛТЫЙ означает, что
до решения владельца и подтверждения условий запуск закрыт.

| Кандидат и этап | Код и заявленная лицензия весов | Вердикт | Причина |
|---|---|---|---|
| Step1X-3D · геометрия 1300m | Apache-2.0, Apache-2.0 | **КРАСНЫЙ** | VAE импортирует `volume_decoders.py` с уведомлением Tencent Hunyuan Non-Commercial. Инференс безусловно импортирует PyMeshLab, GPLv3 как библиотеку. RGB по умолчанию использует BRIA RMBG 1.4, условия для третьей стороны NC. |
| Step1X-3D · текстуры | Apache-2.0, Apache-2.0 | **КРАСНЫЙ** | `custom_rasterizer` и `differentiable_renderer` с уведомлениями Tencent Hunyuan NC, импорт `nvdiffrast` с NC §3.3, базовая модель SDXL с OpenRAIL++. |
| UniRig · скелет | MIT, MIT по карточке Articulation-XL2.0 | **КРАСНЫЙ** | Конфигурации скелета используют встроенный `michelangelo_encoder` с собственным GPLv3 LICENSE. Это библиотека модели. В штатных шагах экспорта есть прямой импорт `bpy`. |
| UniRig · skin | MIT, охват конкретного веса не подтверждён | **КРАСНЫЙ** | `unirig_skin.yaml` также использует GPLv3 Michelangelo. Веса skin опубликованы в дереве, но карточка одновременно относит компонент к будущим релизам. Условия конкретного skin-файла считаются unknown. |

## Закреплённые источники

- [Step1X-3D cb5ac94 · LICENSE](https://github.com/stepfun-ai/Step1X-3D/blob/cb5ac944709c6c913109070c7b90c3447f57f3d4/LICENSE), [локальная ревизия карточки весов bf70844](https://huggingface.co/stepfun-ai/Step1X-3D/blob/bf7084495b3a72222f36549b7942948aa4d9daa7/README.md). Метаданные геометрии перечисляют девять файлов. Самих файлов в локальном каталоге нет. Особенность пути — `visual_eature_extractor`. Файл весов текстуры из этой ревизии присутствует целиком, SHA-256 совпадает. Для полного пути также нужны отдельная базовая модель и вспомогательные компоненты.
- [UniRig 6793c66 · LICENSE](https://github.com/VAST-AI-Research/UniRig/blob/6793c6640ff01c8fb389f3993434124bb43d2933/LICENSE), [локальная ревизия карточки весов 36842e2](https://huggingface.co/VAST-AI/UniRig/blob/36842e2b5947e9e60f89275b83208c8e74071c63/README.md).
- [VAE Step1X](https://github.com/stepfun-ai/Step1X-3D/blob/cb5ac944709c6c913109070c7b90c3447f57f3d4/step1x3d_geometry/models/autoencoders/michelangelo_autoencoder.py), [условия декодеров](https://github.com/stepfun-ai/Step1X-3D/blob/cb5ac944709c6c913109070c7b90c3447f57f3d4/step1x3d_geometry/models/autoencoders/volume_decoders.py), [импорт PyMeshLab и фонового удаления](https://github.com/stepfun-ai/Step1X-3D/blob/cb5ac944709c6c913109070c7b90c3447f57f3d4/step1x3d_geometry/models/pipelines/pipeline_utils.py).
- [UniRig Michelangelo LICENSE](https://github.com/VAST-AI-Research/UniRig/blob/6793c6640ff01c8fb389f3993434124bb43d2933/src/model/michelangelo/LICENSE), [конфигурация скелета](https://github.com/VAST-AI-Research/UniRig/blob/6793c6640ff01c8fb389f3993434124bb43d2933/configs/model/unirig_ar_350m_1024_81920_float32.yaml), [конфигурация skin](https://github.com/VAST-AI-Research/UniRig/blob/6793c6640ff01c8fb389f3993434124bb43d2933/configs/model/unirig_skin.yaml), [Pointcept MIT](https://github.com/VAST-AI-Research/UniRig/blob/6793c6640ff01c8fb389f3993434124bb43d2933/src/model/pointcept/LICENSE).

## Расширения и веса зависимостей

| Компонент | Лицензия и охват |
|---|---|
| nvdiffrast | [NVIDIA Source Code License (1-Way Commercial) §3.3](https://github.com/NVlabs/nvdiffrast/blob/main/LICENSE.txt) ограничивает третьих лиц некоммерческим использованием. Прямой импорт в `step1x3d_texture/utils/render.py` и при подготовке геометрических обучающих данных. В минимальном геометрическом инференсе прямой импорт не найден. Версия в requirements плавающая, установленной копии в созданном окружении нет. |
| nvdiffrec | [NVIDIA Source Code License §3.3](https://github.com/NVlabs/nvdiffrec/blob/main/LICENSE.txt), NC для третьих лиц. Отдельная зависимость с таким именем в проверенных деревьях не найдена. |
| custom_rasterizer | Расширение CUDA 0.1 из Step1X. У Python-обёрток сохранён [Tencent Hunyuan NC](https://github.com/stepfun-ai/Step1X-3D/blob/cb5ac944709c6c913109070c7b90c3447f57f3d4/step1x3d_texture/custom_rasterizer/custom_rasterizer/render.py). `setup.py` использует setuptools и сборщик расширений PyTorch. |
| differentiable_renderer | Вложенная часть Hunyuan NC. [setup.py](https://github.com/stepfun-ai/Step1X-3D/blob/cb5ac944709c6c913109070c7b90c3447f57f3d4/step1x3d_texture/differentiable_renderer/setup.py) собирает `mesh_processor` и объявляет pybind11≥2.6.0. |
| PyMeshLab и plyfile | [PyMeshLab 2023.12.post3](https://pypi.org/project/pymeshlab/2023.12.post3/) GPLv3. [plyfile 1.0.3](https://pypi.org/project/plyfile/1.0.3/) GPL-3.0-or-later. Импорт Python-библиотек подпадает под запрет профиля для такого способа использования. |
| kaolin, PyTorch3D | [kaolin 0.17.0](https://github.com/NVIDIAGameWorks/kaolin/blob/v0.17.0/LICENSE) Apache-2.0 для кода, [PyTorch3D stable](https://github.com/facebookresearch/pytorch3d/blob/stable/LICENSE) BSD-3-Clause. Kaolin указан в README, PyTorch3D в README и requirements, импорты PyTorch3D видны в текстурной синхронизации. Конкретные бинарные сборки и их NVIDIA-компоненты не допущены. |
| spconv/cumm, torch-scatter/cluster, flash-attn | Код spconv Apache-2.0, cumm MIT, scatter и cluster MIT, [flash-attn](https://github.com/Dao-AILab/flash-attention/blob/main/LICENSE) BSD-3-Clause. UniRig использует Pointcept/spconv и torch-scatter для skin, torch-cluster для Michelangelo. Теги CUDA/PyTorch wheel и состав нативных бинарников отдельно требуют проверки. |
| torch, torchvision, torchaudio и CUDA | BSD-3-Clause для кода PyTorch. В Step1X upstream указывает torch/torchvision/torchaudio 2.5.1/0.20.1/2.5.1 с CUDA 12.4. Это неподходящая сборка для sm_120. Лицензии NVIDIA CUDA/cuDNN и других нативных библиотек не следуют из BSD-лицензии кода PyTorch. Конкретный комплект для Blackwell не выбран. |
| DINOv2 | [Apache-2.0](https://github.com/facebookresearch/dinov2/blob/main/LICENSE) у кода Meta. `Dinov2Encoder` — энкодер геометрической модели. Код умеет отдельно читать конфигурации энкодера по HF ID, доступность всех файлов офлайн не подтверждена. |
| DINOv3 | [Кастомная лицензия Meta](https://github.com/facebookresearch/dinov3/blob/main/LICENSE.md), закрыта в профиле. В проверенной геометрии 1300m используется DINOv2. |
| BRIA RMBG 1.4 | [Публичный релиз только для NC](https://huggingface.co/briaai/RMBG-1.4), отдельная коммерческая лицензия. MIT у кода rembg не охватывает встроенные веса. |
| SDXL, VAE и BiRefNet | Текстурная конфигурация указывает [SDXL base 1.0](https://huggingface.co/stabilityai/stable-diffusion-xl-base-1.0) с OpenRAIL++, [sdxl-vae-fp16-fix](https://huggingface.co/madebyollin/sdxl-vae-fp16-fix) и чтение [BiRefNet](https://huggingface.co/ZhengPeng7/BiRefNet) с `trust_remote_code=True`. Точные ревизии VAE и BiRefNet не закреплены. |

## Данные обучения

| Набор | Условия и предел проверки |
|---|---|
| Step1X-3D-obj-data | [Карточка списка UID](https://huggingface.co/datasets/stepfun-ai/Step1X-3D-obj-data) указывает Apache-2.0. Этот тег относится к опубликованному списку. Подтверждение прав на все входящие объекты отсутствует. |
| Objaverse и Objaverse-XL | [Objaverse](https://huggingface.co/datasets/allenai/objaverse), [Objaverse-XL](https://huggingface.co/datasets/allenai/objaverse-xl) — ODC-By для базы, индивидуальные лицензии мешей, включая NC. Точный срез по лицензиям не восстановлен. |
| ABO, 3D-FUTURE, внутренние данные | [Отчёт Step1X, §3.1](https://arxiv.org/html/2505.07747v1) называет их в обучении геометрии. [Текущая страница ABO](https://amazon-berkeley-objects.s3.amazonaws.com/index.html) указывает CC BY 4.0, а статья первого релиза указывала NC. Доступные условия конкретных использованных выпусков 3D-FUTURE, ABO и внутренних данных не подтверждены. Для текстур в §4.2 указан отфильтрованный поднабор Objaverse. |
| Articulation-XL2.0 | [Карточка](https://huggingface.co/datasets/Seed3D/Articulation-XL2.0) указывает CC-BY-4.0 для аннотаций и подготовленных данных. Это вне выбранного перечня AgentOS. Лицензии исходных объектов Objaverse-XL проверяются по отдельности. |
| Rig-XL, VRoid, RigNet | [UniRig README](https://github.com/VAST-AI-Research/UniRig/blob/6793c6640ff01c8fb389f3993434124bb43d2933/README.md) описывает альтернативные наборы и рецепты, в том числе RigNet. Единая лицензия на используемые меши и связь конкретного skin-чекпойнта с рецептом не подтверждены. |

Вердикт на модельные веса по карточке и допуск данных в пайплайн — разные
проверки. Лицензии данных сами по себе не устанавливают лицензию весов.

## Возможные замены

- Геометрия: вынести обработку сетки в уже допущенный внешний Blender,
  приготовить маску из альфа-канала имеющегося рендера. Tencent-декодеры
  всё равно требуют отдельной совместимой реализации и повторного аудита.
- Текстуры: Apache-2.0 код Kaolin или BSD-3-Clause PyTorch3D могут быть
  отправной точкой для замены растеризатора. Нужно сверить API, cu128
  и лицензию реальной сборки, заменить также выпекание Hunyuan и
  подобрать коммерчески допущенный базовый чекпойнт.
- Скелет: собственный риг конструктора AgentOS и внешний Blender доступны
  для персонажей конструктора. Замена Michelangelo внутри UniRig требует
  согласования архитектуры и совместимости с чекпойнтом.

В этом прогоне замены не внедрялись. Условие красного этапа не снимается
булевым разрешением в локальном конфиге.

## Охват манифестов

Проверены все 52 позиции [Step1X requirements](https://github.com/stepfun-ai/Step1X-3D/blob/cb5ac944709c6c913109070c7b90c3447f57f3d4/requirements.txt), 8 позиций [манифеста рендера для обучения](https://github.com/stepfun-ai/Step1X-3D/blob/cb5ac944709c6c913109070c7b90c3447f57f3d4/data/ig2mv/render/requirements.txt) и оба `setup.py`. Манифест обучения содержит запись `numpy=2.2.6` с одним знаком `=`; лицензия самого релиза проверена независимо. Для `bpy==4.0.0` публичные метаданные релиза на PyPI не найдены.

Проверены все 16 позиций [UniRig requirements](https://github.com/VAST-AI-Research/UniRig/blob/6793c6640ff01c8fb389f3993434124bb43d2933/requirements.txt) и дополнительные пакеты из README. Для незакреплённых Python-зависимостей в реестре указана версия проверенных метаданных, которую ещё предстоит закрепить для конкретного окружения. Строки `yes` для исходного кода сообщают об условиях кода указанной версии. Лицензии транзитивных зависимостей и встроенных компонентов wheel нуждаются в проверке по реальному lock и артефактам перед установкой. Ни один заблокированный компонент не понадобилось устанавливать для аудита.

## Машиночитаемый допуск геометрии

Связка из версии кода, ревизии весов и ключей реестра. Она закрывает
провайдера, пока существуют выявленные нарушения или пока комплект не
утверждён по конкретному lock. Состав минимального окружения не подтверждён
загрузкой инференса.

```yaml
step1x_geometry:
  verdict: red
  weights_revision: bf7084495b3a72222f36549b7942948aa4d9daa7
  code_revision: cb5ac944709c6c913109070c7b90c3447f57f3d4
  components:
    - {name: "Step1X-3D Geometry 1300m weights", version: "bf7084495b3a72222f36549b7942948aa4d9daa7", use: model}
    - {name: "Step1X-3D code", version: "cb5ac944709c6c913109070c7b90c3447f57f3d4", use: bundled}
    - {name: "Step1X-3D Hunyuan volume decoders", version: "cb5ac944709c6c913109070c7b90c3447f57f3d4", use: bundled}
    - {name: "pymeshlab", version: "2023.12.post3", use: bundled}
    - {name: "BRIA RMBG", version: "1.4", use: model}
    - {name: "DINOv2 code", version: "upstream main", use: bundled}
    - {name: "Pillow", version: "10.3.0", use: bundled}
    - {name: "PyTorch CUDA wheel dependencies", version: "cu128 (без lock)", use: bundled}
    - {name: "torch code", version: "2.7.1", use: bundled}
    - {name: "rembg", version: "2.0.65", use: bundled}
    - {name: "numpy", version: "1.26.4", use: bundled}
    - {name: "trimesh", version: "4.3.2", use: bundled}
    - {name: "diffusers", version: "0.32.2", use: bundled}
    - {name: "huggingface-hub", version: "0.26.2", use: bundled}
    - {name: "transformers", version: "4.48.0", use: bundled}
    - {name: "pytorch-lightning", version: "2.2.4", use: bundled}
    - {name: "safetensors", version: "0.4.3", use: bundled}
    - {name: "scikit-image", version: "0.23.2", use: bundled}
    - {name: "einops", version: "0.8.0", use: bundled}
    - {name: "omegaconf", version: "2.3.0", use: bundled}
    - {name: "tqdm", version: "4.66.2", use: bundled}
```
