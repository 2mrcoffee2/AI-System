# Скрининг Image → 3D · 4 декабря 2026

Профиль AgentOS — commercial. Проверены 12 неглубоких клонов с
`--filter=blob:none --no-checkout` в `~/aipipe3d/src`. Содержимое
лицензий и манифестов прочитано через Git. Подмодули не
инициализировались, код не запускался. Веса и датасеты не скачивались.

Размер — сумма опубликованных файлов весов в десятичных GB по
Hugging Face API `?blobs=true`, включая варианты и дубликаты форматов.
Это верхняя граница для перечисленных репозиториев, а не минимальный
инференс-комплект. Для Unique3D использован API дерева Space `ckpt/`.
Жёлтый означает нерешённую проверку, красный — установленный блокер.
«—» означает отсутствие отдельного этапа в проверенном релизе.

| Кандидат | Код | Веса | Блокирующее или непроверенное | GB | Геометрия / текстура / скелет |
|---|---|---|---|---:|---|
| [TripoSR](https://github.com/VAST-AI-Research/TripoSR) | MIT | [MIT](https://huggingface.co/api/models/stabilityai/TripoSR?blobs=true) | Pillow 10.1 HPND вне списка, открытый вопрос о весах удаления фона у штатного rembg и нативном окружении | 1,68 | КРАСНЫЙ / КРАСНЫЙ / — |
| [Direct3D-S2](https://github.com/DreamTechAI/Direct3D-S2) | MIT | [MIT](https://huggingface.co/api/models/wushuang98/Direct3D-S2?blobs=true) | Нет проверенного lock под Blackwell. В инструкции CUDA 12.1, внешние torchsparse, utils3d и нативные зависимости | 8,51 | ЖЁЛТЫЙ / unknown / — |
| [InstantMesh](https://github.com/TencentARC/InstantMesh) | Apache-2.0 | [Apache-2.0](https://huggingface.co/api/models/TencentARC/InstantMesh?blobs=true), [Zero123++ v1.2: license отсутствует](https://huggingface.co/api/models/sudo-ai/zero123plus-v1.2?blobs=true) | Штатный `run.py` загружает мультвидовую модель и заменяет UNet. `nvdiffrast` NC в requirements | 7,27 + 5,58 | КРАСНЫЙ / КРАСНЫЙ / — |
| [Unique3D](https://github.com/AiuniAI/Unique3D) | MIT | unknown для [файлов Space](https://huggingface.co/api/spaces/Wuvin/Unique3D/tree/main/ckpt?recursive=true&expand=true) | `pymeshlab` GPLv3, `nvdiffrast` NC, отдельные checkpoint нормалей и мультивидов | 17,79 для всего ckpt/ | КРАСНЫЙ / КРАСНЫЙ / — |
| [Hi3DGen](https://github.com/Stable-X/Hi3DGen) | MIT | [геометрия MIT](https://huggingface.co/api/models/Stable-X/trellis-normal-v0-1?blobs=true), [YOSO normal Apache-2.0](https://huggingface.co/api/models/Stable-X/yoso-normal-v1-8-1?blobs=true) | В `app.py` незакреплённый torch.hub StableNormal и ветка удалённого кода, не проверен полный lock и вспомогательное удаление фона | 2,65 + 2,63 | ЖЁЛТЫЙ / unknown / — |
| [Stable Fast 3D](https://github.com/Stability-AI/stable-fast-3d) | Stability AI Community | [other](https://huggingface.co/api/models/stabilityai/stable-fast-3d?blobs=true) | Кастомная лицензия, регистрация коммерческого использования и порог годового дохода $1 млн | 4,02 | КРАСНЫЙ / КРАСНЫЙ / — |
| [SPAR3D](https://github.com/Stability-AI/stable-point-aware-3d) | Stability AI Community | [other](https://huggingface.co/api/models/stabilityai/stable-point-aware-3d?blobs=true) | Те же условия. Отдельные CLIP и AlphaCLIP в requirements | 7,33 | КРАСНЫЙ / КРАСНЫЙ / — |
| [TRELLIS.2](https://github.com/microsoft/TRELLIS.2) | MIT | [MIT](https://huggingface.co/api/models/microsoft/TRELLIS.2-4B?blobs=true) | DINOv3 и BRIA RMBG 2.0 в карточке пайплайна, `nvdiffrast` NC в документированном окружении | 16,24 без вспомогательных весов | КРАСНЫЙ / КРАСНЫЙ / — |
| [Pixal3D](https://github.com/TencentARC/Pixal3D) | MIT | [MIT](https://huggingface.co/api/models/TencentARC/Pixal3D?blobs=true) | DINOv3 и наследуемые компоненты TRELLIS.2, wheel `nvdiffrast` NC в HF-демо, BRIA RMBG 2.0 в конфигурации | 46,05 без вспомогательных весов | КРАСНЫЙ / КРАСНЫЙ / — |
| [Hunyuan3D 2.0](https://github.com/Tencent-Hunyuan/Hunyuan3D-2) / [2.1](https://github.com/Tencent-Hunyuan/Hunyuan3D-2.1) | Tencent Community | [2.0 other](https://huggingface.co/api/models/tencent/Hunyuan3D-2?blobs=true) / [2.1 other](https://huggingface.co/api/models/tencent/Hunyuan3D-2.1?blobs=true) | EU, UK и Южная Корея исключены, кастомные условия для остальной территории. В 2.1 PyMeshLab GPLv3 | 74,86 / 14,91 | КРАСНЫЙ / КРАСНЫЙ / — |
| [SAM 3D Objects](https://github.com/facebookresearch/sam-3d-objects) | SAM License | [other](https://huggingface.co/api/models/facebook/sam-3d-objects?blobs=true) | Кастомные условия Meta и санкционные положения. Зависимости CUDA требуют отдельного аудита | 13,11 | КРАСНЫЙ / КРАСНЫЙ / — |

## Источники блокировок и оставшиеся проверки

- [nvdiffrast §3.3](https://github.com/NVlabs/nvdiffrast/blob/v0.4.0/LICENSE.txt) ограничивает третьих лиц некоммерческим использованием. [nvdiffrec](https://github.com/NVlabs/nvdiffrec/blob/main/LICENSE.txt) имеет отдельные условия NVIDIA. Форк `renderutils` содержит `NVIDIA Source Code License for nvdiffrec`. Ревизия wheel не подтверждена.
- [DINOv3](https://github.com/facebookresearch/dinov3/blob/main/LICENSE.md) имеет кастомный текст, включая самостоятельные условия использования. MIT в карточках сборок 3D не распространяется на отдельную зависимость. У TRELLIS.2 и Pixal3D проверяются отдельно [конфигурация TRELLIS.2](https://huggingface.co/microsoft/TRELLIS.2-4B/blob/main/pipeline.json) и [конфигурация Pixal3D](https://huggingface.co/TencentARC/Pixal3D/blob/main/pipeline.json). У `nvdiffrast` подтверждён путь установки. Обязательность растеризатора для каждого возможного режима одной геометрии не доказана.
- [Stability AI Community](https://github.com/Stability-AI/stable-fast-3d/blob/main/LICENSE.md), [Tencent 2.1](https://huggingface.co/tencent/Hunyuan3D-2.1/blob/main/LICENSE), [SAM License](https://huggingface.co/facebook/sam-3d-objects/blob/main/LICENSE). Отсутствие указания территориального ограничения в SPDX-метаданных не является проверкой всех условий.
- [torchmcubes MPL-2.0](https://github.com/tatsy/torchmcubes/blob/main/LICENSE), [utils3d MIT](https://github.com/EasternJournalist/utils3d/blob/main/LICENSE), [CuMesh MIT](https://github.com/JeffreyXiang/CuMesh/blob/main/LICENSE), [FlexGEMM MIT](https://github.com/JeffreyXiang/FlexGEMM/blob/main/LICENSE), [MoGe MIT](https://github.com/microsoft/MoGe/blob/main/LICENSE), [PyTorch3D BSD](https://github.com/facebookresearch/pytorch3d/blob/main/LICENSE), [CLIP MIT](https://github.com/openai/CLIP/blob/main/LICENSE), [AlphaCLIP Apache-2.0](https://github.com/SunzeY/AlphaCLIP/blob/main/LICENSE), [Zero123++ код Apache-2.0](https://github.com/SUDO-AI-3D/zero123plus/blob/main/LICENSE), [TorchSparse](https://github.com/mit-han-lab/torchsparse). Это лицензии исходников. Для каждого wheel и CUDA-расширения остаётся проверка составных бинарных компонентов.
- Gitlink TRELLIS.2: Eigen `21e4582d1739107337a03460c81412981130373e`. [Лицензирование Eigen](https://eigen.tuxfamily.org/index.php?title=Main_Page#License): преимущественно MPL-2.0, отдельные файлы под другими условиями. Точная сборка не допущена. В других проверенных корневых Git-деревьях gitlink не обнаружен.
- [Wuvin/Unique3D API](https://huggingface.co/api/models/Wuvin/Unique3D?blobs=true)
  вернул MIT для модели с README и .gitattributes, без файлов весов.
  MIT-тег Space тоже не устанавливает происхождение сторонних файлов
  ckpt, поэтому их статус остался unknown.
- [StableNormal main с Apache-2.0](https://github.com/hugoycj/StableNormal/blob/main/LICENSE.txt) и YOSO проверены как отдельные источники. Тег Apache-2.0 на checkpoint не закрепляет выбираемую через torch.hub ревизию кода. У Unique3D MIT в GitHub не подтверждает условия всех файлов `ckpt/`.
- Для обучающих данных источники перечисляют прежде всего Objaverse, Objaverse-XL или собственные наборы. [Objaverse-XL](https://huggingface.co/datasets/allenai/objaverse-xl) имеет условия базы и индивидуальные лицензии объектов. [Пайплайн данных Pixal3D](https://github.com/TencentARC/Pixal3D/tree/main/data_toolkit) указывает срез ObjaverseXL/Sketchfab; полный список лицензий использованных объектов не установлен. [Hi3DGen, статья авторов](https://arxiv.org/abs/2503.22236) описывает синтез набора, но не подтверждает условия каждого входного объекта. [SAM 3D Objects](https://huggingface.co/facebook/sam-3d-objects) описывает собственный конвейер данных. У остальных точные лицензии обучающих срезов остаются unknown. Условия обучения фиксируются отдельно от лицензии checkpoint.
- Первичные сведения о Python-пакетах и закреплённых клонах собраны в [ведомости](NEURAL_SCREENING_DEPENDENCIES.md). Требования с диапазонами остаются без lock. Неподтверждённые сборки, вложенные компоненты и транзитивные зависимости не получают автоматического допуска.

## Приоритеты

По минимальному коммерческому риску сначала проверять Direct3D-S2 и
Hi3DGen. У обоих опубликованы разрешительные теги на основных весах,
а блокеры относятся к подтверждению точного стека. Затем имеет смысл
проверить минимальную конфигурацию TripoSR с другим, допущенным
обработчиком входа и отдельно проверенным стеком. Это приоритет аудита.

По ожидаемому качеству для персонажей первой гипотезой для геометрии
служит Hi3DGen: авторы заявляют сохранение мелких деталей благодаря
нормалям. Для сравнения — Direct3D-S2 с высоким заявленным разрешением
и Pixal3D с пиксельным выравниванием. TripoSR подходит как базовая
сравнительная линия по скорости. Это заявления авторов и качественные
гипотезы. Качество персонажей и VRAM на этом ПК не измерялись.
[Hi3DGen](https://arxiv.org/abs/2503.22236) ·
[Direct3D-S2](https://github.com/DreamTechAI/Direct3D-S2) ·
[Pixal3D](https://arxiv.org/abs/2605.10922) ·
[TripoSR](https://github.com/VAST-AI-Research/TripoSR)
