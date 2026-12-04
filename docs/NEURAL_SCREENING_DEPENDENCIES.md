# Ведомость скрининга зависимостей

Версии ниже сверены по PyPI JSON API. Если версия в манифесте не закреплена,
записан релиз, возвращённый API. Это сведения upstream, без установки wheel.
Сложные SPDX-выражения, нативные расширения, транзитивные зависимости
и сборочные ограничения проверяются на целевом lock до допуска.

| Репозиторий | Ревизия | Лицензии и манифесты |
|---|---|---|
| [Direct3D-S2](https://github.com/DreamTechAI/Direct3D-S2/tree/a1cf235b2881cff04a91900060a9546b40e7ee5d) | `a1cf235b2881cff04a91900060a9546b40e7ee5d` | `LICENSE.txt`, `requirements.txt` |
| [Hi3DGen](https://github.com/Stable-X/Hi3DGen/tree/c29f668ecec44b197275e9bf77f823c0c8a21076) | `c29f668ecec44b197275e9bf77f823c0c8a21076` | `LICENSE`, `requirements.txt` |
| [Hunyuan3D-2](https://github.com/Tencent-Hunyuan/Hunyuan3D-2/tree/f8db63096c8282cb27354314d896feba5ba6ff8a) | `f8db63096c8282cb27354314d896feba5ba6ff8a` | `LICENSE`, `NOTICE`, `docs/requirements.txt`, `hy3dgen/texgen/differentiable_renderer/setup.py` |
| [Hunyuan3D-2.1](https://github.com/Tencent-Hunyuan/Hunyuan3D-2.1/tree/82920d643c0dc2f7bfd7255f45f62d386edfe60c) | `82920d643c0dc2f7bfd7255f45f62d386edfe60c` | `LICENSE`, `Notice.txt`, `hy3dpaint/custom_rasterizer/setup.py`, `hy3dshape/LICENSE`, `hy3dshape/NOTICE`, `hy3dshape/requirements.txt` |
| [InstantMesh](https://github.com/TencentARC/InstantMesh/tree/08822c52fdc399b93ea00e4fa9e596344ed52ccc) | `08822c52fdc399b93ea00e4fa9e596344ed52ccc` | `LICENSE`, `requirements.txt` |
| [Pixal3D](https://github.com/TencentARC/Pixal3D/tree/f7cf38429b0bd264f1995f0f8743a88b1c728b94) | `f7cf38429b0bd264f1995f0f8743a88b1c728b94` | `LICENSE`, `NOTICE`, `assets/hdri/license.txt`, `requirements-hfdemo.txt` |
| [TRELLIS.2](https://github.com/microsoft/TRELLIS.2/tree/75fbf0183001ed9876c8dbb35de6b68552ee08bd) | `75fbf0183001ed9876c8dbb35de6b68552ee08bd` | `.gitmodules`, `LICENSE`, `assets/hdri/license.txt`, `o-voxel/pyproject.toml`, `o-voxel/setup.py` |
| [TripoSR](https://github.com/VAST-AI-Research/TripoSR/tree/107cefdc244c39106fa830359024f6a2f1c78871) | `107cefdc244c39106fa830359024f6a2f1c78871` | `LICENSE`, `requirements.txt` |
| [Unique3D](https://github.com/AiuniAI/Unique3D/tree/6311af200ee197544e82e0f2557cd890edd60416) | `6311af200ee197544e82e0f2557cd890edd60416` | `LICENSE`, `requirements-win-py311-cu121.txt`, `requirements.txt` |
| [sam-3d-objects](https://github.com/facebookresearch/sam-3d-objects/tree/f91db411c50efee93d8db7aeb323885650f6f722) | `f91db411c50efee93d8db7aeb323885650f6f722` | `LICENSE`, `pyproject.toml`, `requirements.dev.txt`, `requirements.inference.txt` |
| [stable-fast-3d](https://github.com/Stability-AI/stable-fast-3d/tree/ff21fc491b4dc5314bf6734c7c0dabd86b5f5bb2) | `ff21fc491b4dc5314bf6734c7c0dabd86b5f5bb2` | `LICENSE.md`, `requirements-demo.txt`, `requirements-dev.txt`, `requirements.txt`, `texture_baker/requirements.txt`, `texture_baker/setup.py`, `uv_unwrapper/requirements.txt`, `uv_unwrapper/setup.py` |
| [stable-point-aware-3d](https://github.com/Stability-AI/stable-point-aware-3d/tree/fdc311b16809e6a8adc2f5a3407ebb3db1a95bd1) | `fdc311b16809e6a8adc2f5a3407ebb3db1a95bd1` | `LICENSE.md`, `requirements-demo.txt`, `requirements-dev.txt`, `requirements-remesh.txt`, `requirements.txt`, `texture_baker/requirements.txt`, `texture_baker/setup.py`, `uv_unwrapper/requirements.txt`, `uv_unwrapper/setup.py` |

| PyPI | Pin | Метаданные релиза | Лицензия из API | Кандидаты |
|---|---|---|---|---|
| [Flask](https://pypi.org/pypi/Flask/3.0.3/json) | 3.0.3 | 3.0.3 | BSD License | sam-3d-objects |
| [OpenEXR](https://pypi.org/pypi/OpenEXR/3.3.3/json) | 3.3.3 | 3.3.3 | unknown | sam-3d-objects |
| [Pillow](https://pypi.org/pypi/Pillow/10.1.0/json) | 10.1.0 | 10.1.0 | HPND | TripoSR |
| [Pillow](https://pypi.org/pypi/Pillow/13.0.0/json) | плавающий | 13.0.0 | MIT-CMU | Unique3D |
| [PyMCubes](https://pypi.org/pypi/PyMCubes/0.1.6/json) | плавающий | 0.1.6 | BSD 3-clause | InstantMesh |
| [PySocks](https://pypi.org/pypi/PySocks/1.7.1/json) | 1.7.1 | 1.7.1 | BSD | sam-3d-objects |
| [Rtree](https://pypi.org/pypi/Rtree/1.3.0/json) | 1.3.0 | 1.3.0 | MIT | sam-3d-objects |
| [Werkzeug](https://pypi.org/pypi/Werkzeug/3.0.6/json) | 3.0.6 | 3.0.6 | BSD License | sam-3d-objects |
| [accelerate](https://pypi.org/pypi/accelerate/1.1.1/json) | 1.1.1 | 1.1.1 | Apache | Hunyuan3D-2.1 |
| [accelerate](https://pypi.org/pypi/accelerate/1.13.0/json) | 1.13.0 | 1.13.0 | Apache | Pixal3D |
| [accelerate](https://pypi.org/pypi/accelerate/1.16.0/json) | плавающий | 1.16.0 | Apache | Hi3DGen, Hunyuan3D-2.1, InstantMesh, Unique3D |
| [astor](https://pypi.org/pypi/astor/0.8.1/json) | 0.8.1 | 0.8.1 | BSD-3-Clause | sam-3d-objects |
| [async-timeout](https://pypi.org/pypi/async-timeout/4.0.3/json) | 4.0.3 | 4.0.3 | Apache 2 | sam-3d-objects |
| [auto_gptq](https://pypi.org/pypi/auto_gptq/0.7.1/json) | 0.7.1 | 0.7.1 | MIT License | sam-3d-objects |
| [autoflake](https://pypi.org/pypi/autoflake/2.3.1/json) | 2.3.1 | 2.3.1 | MIT | sam-3d-objects |
| [av](https://pypi.org/pypi/av/12.0.0/json) | 12.0.0 | 12.0.0 | BSD | sam-3d-objects |
| [basicsr](https://pypi.org/pypi/basicsr/1.4.2/json) | 1.4.2 | 1.4.2 | Apache License 2.0 | Hunyuan3D-2.1 |
| [bitsandbytes](https://pypi.org/pypi/bitsandbytes/0.43.0/json) | 0.43.0 | 0.43.0 | MIT | sam-3d-objects |
| [bitsandbytes](https://pypi.org/pypi/bitsandbytes/0.50.2/json) | плавающий | 0.50.2 | MIT | InstantMesh |
| [black](https://pypi.org/pypi/black/24.3.0/json) | 24.3.0 | 24.3.0 | MIT | sam-3d-objects |
| [bpy](https://pypi.org/pypi/bpy/json) | 4.0 | unknown | unknown | Hunyuan3D-2.1 |
| [bpy](https://pypi.org/pypi/bpy/4.3.0/json) | 4.3.0 | 4.3.0 | GPL-3.0 | sam-3d-objects |
| [cmdclass](https://pypi.org/pypi/cmdclass/json) | плавающий | unknown | unknown | Direct3D-S2, Hunyuan3D-2 |
| [colorama](https://pypi.org/pypi/colorama/0.4.6/json) | 0.4.6 | 0.4.6 | BSD License | sam-3d-objects |
| [conda-pack](https://pypi.org/pypi/conda-pack/0.7.1/json) | 0.7.1 | 0.7.1 | BSD | sam-3d-objects |
| [configargparse](https://pypi.org/pypi/configargparse/1.7/json) | 1.7 | 1.7 | MIT | Hunyuan3D-2.1 |
| [crcmod](https://pypi.org/pypi/crcmod/1.7/json) | 1.7 | 1.7 | MIT | sam-3d-objects |
| [cuda-python](https://pypi.org/pypi/cuda-python/12.1.0/json) | 12.1.0 | 12.1.0 | NVIDIA Proprietary License | sam-3d-objects |
| [cupy-cuda12x](https://pypi.org/pypi/cupy-cuda12x/13.4.1/json) | 13.4.1 | 13.4.1 | MIT License | Hunyuan3D-2.1 |
| [custom_rasterizer_module](https://pypi.org/pypi/custom_rasterizer_module/json) | плавающий | unknown | unknown | Hunyuan3D-2 |
| [cvxpy](https://pypi.org/pypi/cvxpy/1.9.4/json) | плавающий | 1.9.4 | Apache-2.0 | Hunyuan3D-2 |
| [dataclasses](https://pypi.org/pypi/dataclasses/0.6/json) | 0.6 | 0.6 | Apache | sam-3d-objects |
| [datasets](https://pypi.org/pypi/datasets/5.2.0/json) | плавающий | 5.2.0 | Apache 2.0 | Unique3D |
| [decord](https://pypi.org/pypi/decord/0.6.0/json) | 0.6.0 | 0.6.0 | APACHE | sam-3d-objects |
| [deepspeed](https://pypi.org/pypi/deepspeed/0.20.2/json) | плавающий | 0.20.2 | Apache Software License 2.0 | Hunyuan3D-2.1 |
| [deprecation](https://pypi.org/pypi/deprecation/2.1.0/json) | 2.1.0 | 2.1.0 | Apache 2 | sam-3d-objects |
| [description](https://pypi.org/pypi/description/json) | плавающий | unknown | unknown | Direct3D-S2 |
| [diffusers](https://pypi.org/pypi/diffusers/0.20.2/json) | 0.20.2 | 0.20.2 | Apache | InstantMesh |
| [diffusers](https://pypi.org/pypi/diffusers/0.30.0/json) | 0.30.0 | 0.30.0 | Apache 2.0 License | Hunyuan3D-2.1 |
| [diffusers](https://pypi.org/pypi/diffusers/0.37.1/json) | 0.37.1 | 0.37.1 | Apache 2.0 License | Pixal3D |
| [diffusers](https://pypi.org/pypi/diffusers/0.43.0/json) | плавающий | 0.43.0 | Apache 2.0 License | Direct3D-S2, Hi3DGen, Hunyuan3D-2.1, Unique3D |
| [easydict](https://pypi.org/pypi/easydict/1.13/json) | 1.13 | 1.13 | LGPL-3.0 | Pixal3D, sam-3d-objects |
| [einops](https://pypi.org/pypi/einops/0.7.0/json) | 0.7.0 | 0.7.0 | MIT | TripoSR, stable-fast-3d, stable-point-aware-3d |
| [einops](https://pypi.org/pypi/einops/0.8.0/json) | 0.8.0 | 0.8.0 | MIT | Hunyuan3D-2.1 |
| [einops](https://pypi.org/pypi/einops/0.8.2/json) | плавающий | 0.8.2 | MIT | Direct3D-S2, Hi3DGen, Hunyuan3D-2.1, InstantMesh |
| [einops-exts](https://pypi.org/pypi/einops-exts/0.0.4/json) | 0.0.4 | 0.0.4 | MIT | sam-3d-objects |
| [exceptiongroup](https://pypi.org/pypi/exceptiongroup/1.2.0/json) | 1.2.0 | 1.2.0 | MIT License | sam-3d-objects |
| [ext_modules](https://pypi.org/pypi/ext_modules/json) | плавающий | unknown | unknown | Direct3D-S2, Hunyuan3D-2 |
| [fastapi](https://pypi.org/pypi/fastapi/0.115.12/json) | 0.115.12 | 0.115.12 | MIT License | Hunyuan3D-2.1 |
| [fastapi](https://pypi.org/pypi/fastapi/0.165.1/json) | плавающий | 0.165.1 | MIT | Hunyuan3D-2.1 |
| [fastavro](https://pypi.org/pypi/fastavro/1.9.4/json) | 1.9.4 | 1.9.4 | MIT | sam-3d-objects |
| [fasteners](https://pypi.org/pypi/fasteners/0.19/json) | 0.19 | 0.19 | Apache-2.0 | sam-3d-objects |
| [findpydeps](https://pypi.org/pypi/findpydeps/0.2.8/json) | плавающий | 0.2.8 | MIT License | sam-3d-objects |
| [fire](https://pypi.org/pypi/fire/0.7.1/json) | плавающий | 0.7.1 | Apache-2.0 | Unique3D |
| [flake8](https://pypi.org/pypi/flake8/7.0.0/json) | 7.0.0 | 7.0.0 | MIT | sam-3d-objects |
| [flash-attn](https://pypi.org/pypi/flash-attn/2.8.3.post2/json) | плавающий | 2.8.3.post2 | BSD License | Direct3D-S2 |
| [flash_attn](https://pypi.org/pypi/flash_attn/2.8.3/json) | 2.8.3 | 2.8.3 | BSD License | sam-3d-objects |
| [fqdn](https://pypi.org/pypi/fqdn/1.5.1/json) | 1.5.1 | 1.5.1 | MPL 2.0 | sam-3d-objects |
| [ftfy](https://pypi.org/pypi/ftfy/6.2.0/json) | 6.2.0 | 6.2.0 | Apache-2.0 | sam-3d-objects |
| [furo](https://pypi.org/pypi/furo/2025.12.19/json) | плавающий | 2025.12.19 | MIT License | Hunyuan3D-2 |
| [fvcore](https://pypi.org/pypi/fvcore/0.1.5.post20221221/json) | 0.1.5.post20221221 | 0.1.5.post20221221 | Apache 2.0 | sam-3d-objects |
| [gdown](https://pypi.org/pypi/gdown/5.2.0/json) | 5.2.0 | 5.2.0 | MIT | sam-3d-objects |
| [gpytoolbox](https://pypi.org/pypi/gpytoolbox/0.2.0/json) | 0.2.0 | 0.2.0 | MIT | stable-fast-3d, stable-point-aware-3d |
| [gradio](https://pypi.org/pypi/gradio/3.41.2/json) | 3.41.2 | 3.41.2 | Apache Software License | InstantMesh |
| [gradio](https://pypi.org/pypi/gradio/4.41.0/json) | 4.41.0 | 4.41.0 | Apache Software License | stable-fast-3d |
| [gradio](https://pypi.org/pypi/gradio/4.43.0/json) | 4.43.0 | 4.43.0 | Apache Software License | stable-point-aware-3d |
| [gradio](https://pypi.org/pypi/gradio/5.33.0/json) | 5.33.0 | 5.33.0 | unknown | Hunyuan3D-2.1 |
| [gradio](https://pypi.org/pypi/gradio/5.49.0/json) | 5.49.0 | 5.49.0 | Apache-2.0 | sam-3d-objects |
| [gradio](https://pypi.org/pypi/gradio/6.33.0/json) | плавающий | 6.33.0 | Apache-2.0 | Hi3DGen, Hunyuan3D-2.1, Pixal3D, TripoSR, Unique3D |
| [gradio-litmodel3d](https://pypi.org/pypi/gradio-litmodel3d/0.0.1/json) | 0.0.1 | 0.0.1 | unknown | stable-fast-3d, stable-point-aware-3d |
| [gradio-pointcloudeditor](https://pypi.org/pypi/gradio-pointcloudeditor/0.0.9/json) | 0.0.9 | 0.0.9 | Apache-2.0 | stable-point-aware-3d |
| [h5py](https://pypi.org/pypi/h5py/3.12.1/json) | 3.12.1 | 3.12.1 | BSD-3-Clause | sam-3d-objects |
| [hdfs](https://pypi.org/pypi/hdfs/2.7.3/json) | 2.7.3 | 2.7.3 | MIT | sam-3d-objects |
| [httplib2](https://pypi.org/pypi/httplib2/0.22.0/json) | 0.22.0 | 0.22.0 | MIT | sam-3d-objects |
| [huggingface-hub](https://pypi.org/pypi/huggingface-hub/0.23.4/json) | 0.23.4 | 0.23.4 | Apache | stable-fast-3d, stable-point-aware-3d |
| [huggingface-hub](https://pypi.org/pypi/huggingface-hub/0.30.2/json) | 0.30.2 | 0.30.2 | Apache | Hunyuan3D-2.1 |
| [huggingface-hub](https://pypi.org/pypi/huggingface-hub/2.5.0/json) | плавающий | 2.5.0 | Apache-2.0 | InstantMesh, TripoSR |
| [huggingface_hub](https://pypi.org/pypi/huggingface_hub/2.5.0/json) | плавающий | 2.5.0 | Apache-2.0 | Direct3D-S2, Hunyuan3D-2 |
| [hydra-core](https://pypi.org/pypi/hydra-core/1.3.2/json) | 1.3.2 | 1.3.2 | MIT | sam-3d-objects |
| [hydra-submitit-launcher](https://pypi.org/pypi/hydra-submitit-launcher/1.2.0/json) | 1.2.0 | 1.2.0 | MIT License | sam-3d-objects |
| [igraph](https://pypi.org/pypi/igraph/0.11.8/json) | 0.11.8 | 0.11.8 | GNU General Public License (GPL) | sam-3d-objects |
| [igraph](https://pypi.org/pypi/igraph/1.0.0/json) | плавающий | 1.0.0 | GNU General Public License (GPL) | Direct3D-S2 |
| [imageio](https://pypi.org/pypi/imageio/2.36.0/json) | 2.36.0 | 2.36.0 | BSD-2-Clause | Hunyuan3D-2.1 |
| [imageio](https://pypi.org/pypi/imageio/2.37.2/json) | 2.37.2 | 2.37.2 | BSD-2-Clause | Pixal3D |
| [imageio](https://pypi.org/pypi/imageio/2.38.2/json) | плавающий | 2.38.2 | BSD-2-Clause | Hunyuan3D-2, InstantMesh, TripoSR |
| [imageio-ffmpeg](https://pypi.org/pypi/imageio-ffmpeg/0.6.0/json) | 0.6.0 | 0.6.0 | BSD-2-Clause | Pixal3D |
| [imath](https://pypi.org/pypi/imath/0.0.2/json) | 0.0.2 | 0.0.2 | MIT License | sam-3d-objects |
| [include_package_data](https://pypi.org/pypi/include_package_data/json) | плавающий | unknown | unknown | Hunyuan3D-2 |
| [install_requires](https://pypi.org/pypi/install_requires/0.3.0/json) | плавающий | 0.3.0 | unknown | Direct3D-S2 |
| [ipython](https://pypi.org/pypi/ipython/9.19.1/json) | плавающий | 9.19.1 | BSD-3-Clause | Hunyuan3D-2 |
| [isoduration](https://pypi.org/pypi/isoduration/20.11.0/json) | 20.11.0 | 20.11.0 | ISC License (ISCL) | sam-3d-objects |
| [jaxtyping](https://pypi.org/pypi/jaxtyping/0.2.31/json) | 0.2.31 | 0.2.31 | MIT License | stable-fast-3d, stable-point-aware-3d |
| [jaxtyping](https://pypi.org/pypi/jaxtyping/0.3.11/json) | плавающий | 0.3.11 | MIT License | Unique3D |
| [jsonlines](https://pypi.org/pypi/jsonlines/4.0.0/json) | 4.0.0 | 4.0.0 | BSD | sam-3d-objects |
| [jsonpickle](https://pypi.org/pypi/jsonpickle/3.0.4/json) | 3.0.4 | 3.0.4 | BSD License | sam-3d-objects |
| [jsonpointer](https://pypi.org/pypi/jsonpointer/2.4/json) | 2.4 | 2.4 | Modified BSD License | sam-3d-objects |
| [jupyter](https://pypi.org/pypi/jupyter/1.1.1/json) | 1.1.1 | 1.1.1 | BSD | sam-3d-objects |
| [kaolin](https://pypi.org/pypi/kaolin/json) | 0.17.0 | unknown | unknown | sam-3d-objects |
| [kornia](https://pypi.org/pypi/kornia/0.8.0/json) | 0.8.0 | 0.8.0 | Apache-2.0 | Hi3DGen |
| [kornia](https://pypi.org/pypi/kornia/0.8.2/json) | 0.8.2 | 0.8.2 | Apache-2.0 | Pixal3D |
| [librosa](https://pypi.org/pypi/librosa/0.10.1/json) | 0.10.1 | 0.10.1 | ISC | sam-3d-objects |
| [lightning](https://pypi.org/pypi/lightning/2.3.3/json) | 2.3.3 | 2.3.3 | Apache-2.0 | sam-3d-objects |
| [linkify](https://pypi.org/pypi/linkify/1.4/json) | плавающий | 1.4 | GNU Library or Lesser General Public License (LGPL) | Hunyuan3D-2 |
| [linkify-it-py](https://pypi.org/pypi/linkify-it-py/2.2.0/json) | плавающий | 2.2.0 | MIT | Hunyuan3D-2 |
| [loguru](https://pypi.org/pypi/loguru/0.7.2/json) | 0.7.2 | 0.7.2 | MIT license | sam-3d-objects |
| [loralib](https://pypi.org/pypi/loralib/0.1.2/json) | 0.1.2 | 0.1.2 | MIT License | stable-point-aware-3d |
| [lovely_tensors](https://pypi.org/pypi/lovely_tensors/0.1.22/json) | плавающий | 0.1.22 | MIT | sam-3d-objects |
| [matplotlib](https://pypi.org/pypi/matplotlib/3.11.2/json) | плавающий | 3.11.2 | Python Software Foundation License | Hunyuan3D-2 |
| [moderngl](https://pypi.org/pypi/moderngl/5.10.0/json) | 5.10.0 | 5.10.0 | MIT | TripoSR |
| [mosaicml-streaming](https://pypi.org/pypi/mosaicml-streaming/0.7.5/json) | 0.7.5 | 0.7.5 | unknown | sam-3d-objects |
| [munch](https://pypi.org/pypi/munch/4.0.0/json) | плавающий | 4.0.0 | MIT | Hunyuan3D-2 |
| [myst-parser](https://pypi.org/pypi/myst-parser/5.2.0/json) | плавающий | 5.2.0 | MIT License | Hunyuan3D-2 |
| [name](https://pypi.org/pypi/name/json) | плавающий | unknown | unknown | Direct3D-S2, Hunyuan3D-2 |
| [nbsphinx](https://pypi.org/pypi/nbsphinx/0.9.8/json) | плавающий | 0.9.8 | MIT | Hunyuan3D-2 |
| [nbsphinx_link](https://pypi.org/pypi/nbsphinx_link/1.4.1/json) | плавающий | 1.4.1 | BSD-3-Clause | Hunyuan3D-2 |
| [ninja](https://pypi.org/pypi/ninja/1.11.1.1/json) | 1.11.1.1 | 1.11.1.1 | Apache 2.0 | Hunyuan3D-2.1 |
| [ninja](https://pypi.org/pypi/ninja/1.13.2/json) | плавающий | 1.13.2 | Apache-2.0 | Hunyuan3D-2.1 |
| [numba](https://pypi.org/pypi/numba/0.68.1/json) | плавающий | 0.68.1 | BSD | Unique3D |
| [numpy](https://pypi.org/pypi/numpy/1.24.4/json) | 1.24.4 | 1.24.4 | BSD-3-Clause | Hunyuan3D-2.1 |
| [numpy](https://pypi.org/pypi/numpy/1.26.4/json) | 1.26.4 | 1.26.4 | BSD License | Hi3DGen, stable-fast-3d, stable-point-aware-3d |
| [numpy](https://pypi.org/pypi/numpy/2.5.5/json) | плавающий | 2.5.5 | BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0 | Direct3D-S2, Hunyuan3D-2.1, Unique3D, stable-fast-3d, stable-point-aware-3d |
| [nvidia-cuda-nvcc-cu12](https://pypi.org/pypi/nvidia-cuda-nvcc-cu12/12.1.105/json) | 12.1.105 | 12.1.105 | NVIDIA Proprietary Software | sam-3d-objects |
| [nvidia-pyindex](https://pypi.org/pypi/nvidia-pyindex/1.0.9/json) | 1.0.9 | 1.0.9 | Apache2 | sam-3d-objects |
| [objsize](https://pypi.org/pypi/objsize/0.7.0/json) | 0.7.0 | 0.7.0 | BSD-3-Clause | sam-3d-objects |
| [omegaconf](https://pypi.org/pypi/omegaconf/2.3.0/json) | 2.3.0 | 2.3.0 | BSD License | Hunyuan3D-2.1, TripoSR, stable-fast-3d, stable-point-aware-3d |
| [omegaconf](https://pypi.org/pypi/omegaconf/2.4.0/json) | плавающий | 2.4.0 | BSD License | Direct3D-S2, Hunyuan3D-2.1, InstantMesh, Unique3D |
| [onnxruntime](https://pypi.org/pypi/onnxruntime/1.16.3/json) | 1.16.3 | 1.16.3 | MIT License | Hunyuan3D-2.1 |
| [onnxruntime](https://pypi.org/pypi/onnxruntime/1.32.0/json) | плавающий | 1.32.0 | MIT License | Hunyuan3D-2.1 |
| [onnxruntime_gpu](https://pypi.org/pypi/onnxruntime_gpu/1.32.0/json) | плавающий | 1.32.0 | MIT License | Unique3D |
| [open3d](https://pypi.org/pypi/open3d/0.18.0/json) | 0.18.0 | 0.18.0 | MIT | Hunyuan3D-2.1, sam-3d-objects |
| [open_clip_torch](https://pypi.org/pypi/open_clip_torch/2.24.0/json) | 2.24.0 | 2.24.0 | Apache Software License | stable-fast-3d |
| [opencv-python](https://pypi.org/pypi/opencv-python/4.10.0.84/json) | 4.10.0.84 | 4.10.0.84 | Apache 2.0 | Hunyuan3D-2.1, stable-point-aware-3d |
| [opencv-python](https://pypi.org/pypi/opencv-python/4.9.0.80/json) | 4.9.0.80 | 4.9.0.80 | Apache 2.0 | sam-3d-objects |
| [opencv-python](https://pypi.org/pypi/opencv-python/5.1.0.95/json) | плавающий | 5.1.0.95 | Apache 2.0 | Hi3DGen, Hunyuan3D-2, Hunyuan3D-2.1 |
| [opencv-python-headless](https://pypi.org/pypi/opencv-python-headless/4.12.0.88/json) | 4.12.0.88 | 4.12.0.88 | Apache 2.0 | Pixal3D |
| [opencv_python](https://pypi.org/pypi/opencv_python/5.1.0.95/json) | плавающий | 5.1.0.95 | Apache 2.0 | Unique3D |
| [opencv_python_headless](https://pypi.org/pypi/opencv_python_headless/5.1.0.95/json) | плавающий | 5.1.0.95 | Apache 2.0 | Unique3D |
| [optimum](https://pypi.org/pypi/optimum/1.18.1/json) | 1.18.1 | 1.18.1 | Apache | sam-3d-objects |
| [optree](https://pypi.org/pypi/optree/0.14.1/json) | 0.14.1 | 0.14.1 | Apache License, Version 2.0 | sam-3d-objects |
| [orjson](https://pypi.org/pypi/orjson/3.10.0/json) | 3.10.0 | 3.10.0 | Apache-2.0 OR MIT | sam-3d-objects |
| [ort_nightly_gpu](https://pypi.org/pypi/ort_nightly_gpu/1.15.0.dev20230502003/json) | плавающий | 1.15.0.dev20230502003 | MIT | Unique3D |
| [package_dir](https://pypi.org/pypi/package_dir/json) | плавающий | unknown | unknown | Hunyuan3D-2 |
| [packages](https://pypi.org/pypi/packages/0.1.1/json) | плавающий | 0.1.1 | MIT | Direct3D-S2, Hunyuan3D-2 |
| [panda3d-gltf](https://pypi.org/pypi/panda3d-gltf/1.2.1/json) | 1.2.1 | 1.2.1 | BSD-3-Clause | sam-3d-objects |
| [pandas](https://pypi.org/pypi/pandas/2.2.2/json) | 2.2.2 | 2.2.2 | BSD License | Hunyuan3D-2.1 |
| [pdoc3](https://pypi.org/pypi/pdoc3/0.10.0/json) | 0.10.0 | 0.10.0 | AGPL-3.0 | sam-3d-objects |
| [peft](https://pypi.org/pypi/peft/0.10.0/json) | 0.10.0 | 0.10.0 | Apache | sam-3d-objects |
| [peft](https://pypi.org/pypi/peft/0.22.0/json) | плавающий | 0.22.0 | Apache | Unique3D |
| [pillow](https://pypi.org/pypi/pillow/12.0.0/json) | 12.0.0 | 12.0.0 | MIT-CMU | Pixal3D |
| [pillow](https://pypi.org/pypi/pillow/13.0.0/json) | плавающий | 13.0.0 | MIT-CMU | Hi3DGen |
| [pip-system-certs](https://pypi.org/pypi/pip-system-certs/4.0/json) | 4.0 | 4.0 | BSD | sam-3d-objects |
| [pipdeptree](https://pypi.org/pypi/pipdeptree/4.2.18/json) | плавающий | 4.2.18 | MIT | sam-3d-objects |
| [plyfile](https://pypi.org/pypi/plyfile/1.1.3/json) | 1.1.3 | 1.1.3 | GNU General Public License v3 or later (GPLv3+) | Pixal3D |
| [plyfile](https://pypi.org/pypi/plyfile/1.1.5/json) | плавающий | 1.1.5 | GNU General Public License v3 or later (GPLv3+) | InstantMesh |
| [point-cloud-utils](https://pypi.org/pypi/point-cloud-utils/0.29.5/json) | 0.29.5 | 0.29.5 | GNU General Public License v3 (GPLv3) | sam-3d-objects |
| [polyscope](https://pypi.org/pypi/polyscope/2.3.0/json) | 2.3.0 | 2.3.0 | MIT | sam-3d-objects |
| [pre-commit](https://pypi.org/pypi/pre-commit/4.7.0/json) | плавающий | 4.7.0 | MIT | stable-fast-3d, stable-point-aware-3d |
| [proximal](https://pypi.org/pypi/proximal/0.1.7/json) | плавающий | 0.1.7 | unknown | Hunyuan3D-2 |
| [psutil](https://pypi.org/pypi/psutil/6.0.0/json) | 6.0.0 | 6.0.0 | BSD-3-Clause | Hunyuan3D-2.1 |
| [pybind11](https://pypi.org/pypi/pybind11/2.13.4/json) | 2.13.4 | 2.13.4 | BSD | Hunyuan3D-2.1 |
| [pybind11](https://pypi.org/pypi/pybind11/3.1.0/json) | плавающий | 3.1.0 | BSD-3-Clause | Hunyuan3D-2.1 |
| [pycocotools](https://pypi.org/pypi/pycocotools/2.0.7/json) | 2.0.7 | 2.0.7 | FreeBSD | sam-3d-objects |
| [pydantic](https://pypi.org/pypi/pydantic/2.10.6/json) | 2.10.6 | 2.10.6 | MIT License | Hunyuan3D-2.1 |
| [pydot](https://pypi.org/pypi/pydot/1.4.2/json) | 1.4.2 | 1.4.2 | MIT | sam-3d-objects |
| [pygltflib](https://pypi.org/pypi/pygltflib/1.16.3/json) | 1.16.3 | 1.16.3 | MIT License | Hunyuan3D-2.1 |
| [pygltflib](https://pypi.org/pypi/pygltflib/1.16.5/json) | плавающий | 1.16.5 | MIT License | Hunyuan3D-2.1, Unique3D |
| [pymeshfix](https://pypi.org/pypi/pymeshfix/0.17.0/json) | 0.17.0 | 0.17.0 | GPLv3 | sam-3d-objects |
| [pymeshfix](https://pypi.org/pypi/pymeshfix/0.18.1/json) | плавающий | 0.18.1 | GNU Affero General Public License v3 | Direct3D-S2 |
| [pymeshlab](https://pypi.org/pypi/pymeshlab/2022.2.post3/json) | 2022.2.post3 | 2022.2.post3 | GPL3 | Hunyuan3D-2.1 |
| [pymeshlab](https://pypi.org/pypi/pymeshlab/2025.7.post1/json) | плавающий | 2025.7.post1 | GPL3 | Hunyuan3D-2.1, Unique3D |
| [pymongo](https://pypi.org/pypi/pymongo/4.6.3/json) | 4.6.3 | 4.6.3 | Apache Software License | sam-3d-objects |
| [pynanoinstantmeshes](https://pypi.org/pypi/pynanoinstantmeshes/0.0.3/json) | 0.0.3 | 0.0.3 | BSD License | stable-fast-3d, stable-point-aware-3d |
| [pyrender](https://pypi.org/pypi/pyrender/0.1.45/json) | 0.1.45 | 0.1.45 | MIT License | sam-3d-objects |
| [pytest](https://pypi.org/pypi/pytest/8.1.1/json) | 8.1.1 | 8.1.1 | MIT | sam-3d-objects |
| [pytest](https://pypi.org/pypi/pytest/9.2.0/json) | плавающий | 9.2.0 | MIT | sam-3d-objects |
| [python-pycg](https://pypi.org/pypi/python-pycg/0.9.2/json) | 0.9.2 | 0.9.2 | MIT License | sam-3d-objects |
| [python_requires](https://pypi.org/pypi/python_requires/json) | плавающий | unknown | unknown | Direct3D-S2 |
| [pythreejs](https://pypi.org/pypi/pythreejs/2.4.2/json) | плавающий | 2.4.2 | BSD-3-Clause | Hunyuan3D-2.1 |
| [pytorch-lightning](https://pypi.org/pypi/pytorch-lightning/1.9.5/json) | 1.9.5 | 1.9.5 | Apache-2.0 | Hunyuan3D-2.1 |
| [pytorch-lightning](https://pypi.org/pypi/pytorch-lightning/2.1.2/json) | 2.1.2 | 2.1.2 | Apache-2.0 | InstantMesh |
| [pyvista](https://pypi.org/pypi/pyvista/0.49.3/json) | плавающий | 0.49.3 | MIT | Direct3D-S2 |
| [pyyaml](https://pypi.org/pypi/pyyaml/6.0.2/json) | 6.0.2 | 6.0.2 | MIT | Hunyuan3D-2.1 |
| [randomname](https://pypi.org/pypi/randomname/0.2.1/json) | 0.2.1 | 0.2.1 | MIT License | sam-3d-objects |
| [realesrgan](https://pypi.org/pypi/realesrgan/0.3.0/json) | 0.3.0 | 0.3.0 | BSD-3-Clause License | Hunyuan3D-2.1 |
| [rembg](https://pypi.org/pypi/rembg/2.0.57/json) | 2.0.57 | 2.0.57 | MIT License | stable-fast-3d |
| [rembg](https://pypi.org/pypi/rembg/2.0.65/json) | 2.0.65 | 2.0.65 | MIT License | Hunyuan3D-2.1 |
| [rembg](https://pypi.org/pypi/rembg/2.0.88/json) | плавающий | 2.0.88 | MIT | Hunyuan3D-2.1, InstantMesh, TripoSR, Unique3D |
| [roma](https://pypi.org/pypi/roma/1.5.1/json) | 1.5.1 | 1.5.1 | BSD License | sam-3d-objects |
| [rootutils](https://pypi.org/pypi/rootutils/1.0.7/json) | 1.0.7 | 1.0.7 | MIT | sam-3d-objects |
| [ruff](https://pypi.org/pypi/ruff/0.17.6/json) | плавающий | 0.17.6 | MIT | stable-fast-3d, stable-point-aware-3d |
| [safetensors](https://pypi.org/pypi/safetensors/0.4.4/json) | 0.4.4 | 0.4.4 | Apache Software License | Hunyuan3D-2.1 |
| [sagemaker](https://pypi.org/pypi/sagemaker/2.242.0/json) | 2.242.0 | 2.242.0 | Apache Software License | sam-3d-objects |
| [scikit-image](https://pypi.org/pypi/scikit-image/0.23.1/json) | 0.23.1 | 0.23.1 | BSD License | sam-3d-objects |
| [scikit-image](https://pypi.org/pypi/scikit-image/0.24.0/json) | 0.24.0 | 0.24.0 | BSD License | Hunyuan3D-2.1 |
| [scikit-image](https://pypi.org/pypi/scikit-image/0.26.0/json) | плавающий | 0.26.0 | BSD License | Direct3D-S2, Hi3DGen |
| [scikit_image](https://pypi.org/pypi/scikit_image/0.26.0/json) | плавающий | 0.26.0 | BSD License | Hunyuan3D-2 |
| [scipy](https://pypi.org/pypi/scipy/1.14.1/json) | 1.14.1 | 1.14.1 | BSD License | Hunyuan3D-2.1 |
| [scipy](https://pypi.org/pypi/scipy/1.18.1/json) | плавающий | 1.18.1 | BSD License | Hi3DGen |
| [seaborn](https://pypi.org/pypi/seaborn/0.13.2/json) | 0.13.2 | 0.13.2 | BSD License | sam-3d-objects |
| [sentence-transformers](https://pypi.org/pypi/sentence-transformers/2.6.1/json) | 2.6.1 | 2.6.1 | Apache License 2.0 | sam-3d-objects |
| [simplejson](https://pypi.org/pypi/simplejson/3.19.2/json) | 3.19.2 | 3.19.2 | MIT License | sam-3d-objects |
| [smplx](https://pypi.org/pypi/smplx/0.1.28/json) | 0.1.28 | 0.1.28 | unknown | sam-3d-objects |
| [spconv-cu121](https://pypi.org/pypi/spconv-cu121/2.3.8/json) | 2.3.8 | 2.3.8 | Apache License 2.0 | sam-3d-objects |
| [sphinx-copybutton](https://pypi.org/pypi/sphinx-copybutton/0.5.2/json) | плавающий | 0.5.2 | MIT License | Hunyuan3D-2 |
| [sphinx-inline-tabs](https://pypi.org/pypi/sphinx-inline-tabs/2025.12.21.14/json) | плавающий | 2025.12.21.14 | MIT | Hunyuan3D-2 |
| [sphinx-rtd-theme](https://pypi.org/pypi/sphinx-rtd-theme/3.1.0/json) | плавающий | 3.1.0 | MIT | Hunyuan3D-2 |
| [tb_nightly](https://pypi.org/pypi/tb_nightly/2.18.0a20240726/json) | 2.18.0a20240726 | 2.18.0a20240726 | Apache 2.0 | Hunyuan3D-2.1 |
| [tensorboard](https://pypi.org/pypi/tensorboard/2.16.2/json) | 2.16.2 | 2.16.2 | Apache 2.0 | sam-3d-objects |
| [tensorboard](https://pypi.org/pypi/tensorboard/2.22.0/json) | плавающий | 2.22.0 | Apache 2.0 | InstantMesh |
| [tensorboardX](https://pypi.org/pypi/tensorboardX/2.6.5/json) | плавающий | 2.6.5 | MIT | Hunyuan3D-2 |
| [termcolor](https://pypi.org/pypi/termcolor/3.3.0/json) | плавающий | 3.3.0 | MIT | Hunyuan3D-2 |
| [tfpnp](https://pypi.org/pypi/tfpnp/0.1.1/json) | плавающий | 0.1.1 | unknown | Hunyuan3D-2 |
| [timm](https://pypi.org/pypi/timm/0.6.7/json) | 0.6.7 | 0.6.7 | Apache Software License | Hi3DGen |
| [timm](https://pypi.org/pypi/timm/0.9.16/json) | 0.9.16 | 0.9.16 | Apache-2.0 | sam-3d-objects |
| [timm](https://pypi.org/pypi/timm/1.0.22/json) | 1.0.22 | 1.0.22 | Apache-2.0 | Pixal3D |
| [timm](https://pypi.org/pypi/timm/1.0.31/json) | плавающий | 1.0.31 | Apache-2.0 | Hunyuan3D-2.1 |
| [tomli](https://pypi.org/pypi/tomli/2.0.1/json) | 2.0.1 | 2.0.1 | MIT License | sam-3d-objects |
| [torch](https://pypi.org/pypi/torch/2.6.0/json) | 2.6.0 | 2.6.0 | BSD-3-Clause | Pixal3D |
| [torch](https://pypi.org/pypi/torch/2.15.0/json) | плавающий | 2.15.0 | Apache-2.0 AND Apache-2.0 WITH LLVM-exception AND BSD-2-Clause AND BSD-3-Clause AND BSL-1.0 AND ISC AND MIT AND Zlib | Hunyuan3D-2, Hunyuan3D-2.1, stable-fast-3d, stable-point-aware-3d |
| [torch_scatter](https://pypi.org/pypi/torch_scatter/2.1.2/json) | плавающий | 2.1.2 | MIT License | Unique3D |
| [torchaudio](https://pypi.org/pypi/torchaudio/json) | 2.5.1+cu121 | unknown | unknown | sam-3d-objects |
| [torchdiffeq](https://pypi.org/pypi/torchdiffeq/0.2.5/json) | плавающий | 0.2.5 | MIT License | Hunyuan3D-2.1 |
| [torchlights](https://pypi.org/pypi/torchlights/0.4.0/json) | плавающий | 0.4.0 | unknown | Hunyuan3D-2 |
| [torchmetrics](https://pypi.org/pypi/torchmetrics/1.6.0/json) | 1.6.0 | 1.6.0 | Apache-2.0 | Hunyuan3D-2.1 |
| [torchmetrics](https://pypi.org/pypi/torchmetrics/1.9.0/json) | плавающий | 1.9.0 | Apache-2.0 | InstantMesh |
| [torchvision](https://pypi.org/pypi/torchvision/0.21.0/json) | 0.21.0 | 0.21.0 | BSD | Pixal3D |
| [torchvision](https://pypi.org/pypi/torchvision/0.29.2/json) | плавающий | 0.29.2 | BSD | Hunyuan3D-2, Hunyuan3D-2.1 |
| [tqdm](https://pypi.org/pypi/tqdm/4.66.5/json) | 4.66.5 | 4.66.5 | MPL-2.0 AND MIT | Hunyuan3D-2.1 |
| [tqdm](https://pypi.org/pypi/tqdm/4.67.1/json) | 4.67.1 | 4.67.1 | MPL-2.0 AND MIT | Pixal3D |
| [tqdm](https://pypi.org/pypi/tqdm/4.70.1/json) | плавающий | 4.70.1 | MPL-2.0 AND MIT | Direct3D-S2, Hi3DGen, Hunyuan3D-2.1, Unique3D |
| [transformers](https://pypi.org/pypi/transformers/4.34.1/json) | 4.34.1 | 4.34.1 | Apache 2.0 License | InstantMesh |
| [transformers](https://pypi.org/pypi/transformers/4.35.0/json) | 4.35.0 | 4.35.0 | Apache 2.0 License | TripoSR |
| [transformers](https://pypi.org/pypi/transformers/4.40.2/json) | 4.40.2 | 4.40.2 | Apache 2.0 License | Direct3D-S2 |
| [transformers](https://pypi.org/pypi/transformers/4.42.3/json) | 4.42.3 | 4.42.3 | Apache 2.0 License | stable-fast-3d, stable-point-aware-3d |
| [transformers](https://pypi.org/pypi/transformers/4.46.0/json) | 4.46.0 | 4.46.0 | Apache 2.0 License | Hunyuan3D-2.1 |
| [transformers](https://pypi.org/pypi/transformers/4.46.3/json) | 4.46.3 | 4.46.3 | Apache 2.0 License | Hi3DGen |
| [transformers](https://pypi.org/pypi/transformers/4.57.3/json) | 4.57.3 | 4.57.3 | Apache 2.0 License | Pixal3D |
| [transformers](https://pypi.org/pypi/transformers/5.26.0/json) | плавающий | 5.26.0 | Apache 2.0 License | Hunyuan3D-2.1, Unique3D |
| [transparent-background](https://pypi.org/pypi/transparent-background/1.3.3/json) | 1.3.3 | 1.3.3 | MIT License | stable-point-aware-3d |
| [trimesh](https://pypi.org/pypi/trimesh/4.0.5/json) | 4.0.5 | 4.0.5 | MIT License | TripoSR |
| [trimesh](https://pypi.org/pypi/trimesh/4.10.1/json) | 4.10.1 | 4.10.1 | MIT License | Pixal3D |
| [trimesh](https://pypi.org/pypi/trimesh/4.4.1/json) | 4.4.1 | 4.4.1 | MIT License | stable-fast-3d, stable-point-aware-3d |
| [trimesh](https://pypi.org/pypi/trimesh/4.4.7/json) | 4.4.7 | 4.4.7 | MIT License | Hunyuan3D-2.1 |
| [trimesh](https://pypi.org/pypi/trimesh/5.2.2/json) | плавающий | 5.2.2 | MIT License | Direct3D-S2, Hi3DGen, Hunyuan3D-2.1, InstantMesh, Unique3D |
| [triton](https://pypi.org/pypi/triton/3.1.0/json) | 3.1.0 | 3.1.0 | MIT License | Direct3D-S2 |
| [triton](https://pypi.org/pypi/triton/3.2.0/json) | 3.2.0 | 3.2.0 | MIT License | Pixal3D |
| [triton](https://pypi.org/pypi/triton/3.9.0/json) | плавающий | 3.9.0 | MIT | Hi3DGen |
| [typeguard](https://pypi.org/pypi/typeguard/4.6.1/json) | плавающий | 4.6.1 | MIT | Unique3D |
| [uri-template](https://pypi.org/pypi/uri-template/1.3.0/json) | 1.3.0 | 1.3.0 | MIT License | sam-3d-objects |
| [usort](https://pypi.org/pypi/usort/1.0.8.post1/json) | 1.0.8.post1 | 1.0.8.post1 | MIT | sam-3d-objects |
| [uvicorn](https://pypi.org/pypi/uvicorn/0.34.3/json) | 0.34.3 | 0.34.3 | BSD-3-Clause | Hunyuan3D-2.1 |
| [uvicorn](https://pypi.org/pypi/uvicorn/0.55.0/json) | плавающий | 0.55.0 | BSD-3-Clause | Hunyuan3D-2.1 |
| [version](https://pypi.org/pypi/version/0.1.1/json) | плавающий | 0.1.1 | MIT | Direct3D-S2, Hunyuan3D-2 |
| [wandb](https://pypi.org/pypi/wandb/0.20.0/json) | 0.20.0 | 0.20.0 | MIT License | sam-3d-objects |
| [wandb](https://pypi.org/pypi/wandb/0.31.3/json) | плавающий | 0.31.3 | MIT License | Unique3D |
| [webcolors](https://pypi.org/pypi/webcolors/1.13/json) | 1.13 | 1.13 | BSD-3-Clause | sam-3d-objects |
| [webdataset](https://pypi.org/pypi/webdataset/0.2.86/json) | 0.2.86 | 0.2.86 | MIT | sam-3d-objects |
| [webdataset](https://pypi.org/pypi/webdataset/1.0.2/json) | плавающий | 1.0.2 | BSD-3-Clause | InstantMesh |
| [xatlas](https://pypi.org/pypi/xatlas/0.0.9/json) | 0.0.9 | 0.0.9 | unknown | Hunyuan3D-2.1, TripoSR, sam-3d-objects |
| [xatlas](https://pypi.org/pypi/xatlas/0.0.11/json) | плавающий | 0.0.11 | unknown | Hunyuan3D-2.1, InstantMesh |
| [xformers](https://pypi.org/pypi/xformers/0.0.28.post3/json) | 0.0.28.post3 | 0.0.28.post3 | BSD License | sam-3d-objects |
| [xformers](https://pypi.org/pypi/xformers/0.0.36/json) | плавающий | 0.0.36 | BSD License | Unique3D |
| [zstandard](https://pypi.org/pypi/zstandard/0.25.0/json) | 0.25.0 | 0.25.0 | BSD-3-Clause | Pixal3D |

Данные о git-зависимостях и лицензиях нативных компонентов приведены в
[основном скрининге](NEURAL_SCREENING.md). Прямые URL wheel, условные ветви
установки и незакреплённые сборки не считаются автоматически проверенными.

## Ручная сверка нестандартных зависимостей

- SAM 3D Objects. Сборка через hatchling и hatch-requirements-txt,
  дополнительный индекс NVIDIA. В PEP 508 ссылках закреплены
  [gsplat Apache-2.0](https://github.com/nerfstudio-project/gsplat/blob/2323de5905d5e90e035f792fe65bad0fedd413e7/LICENSE)
  и [PyTorch3D](https://github.com/facebookresearch/pytorch3d/blob/75ebeeaea0908c5527e7b1e305fbc7681382db47/LICENSE).
  GPL-компонент bpy указан как Python-зависимость. Состав итогового
  окружения и лицензии бинарных зависимостей не подтверждены.
- TRELLIS.2. o-voxel требует setuptools, wheel, torch, numpy,
  plyfile, trimesh, tqdm, zstandard и easydict для сборки. [plyfile](https://pypi.org/pypi/plyfile/)
  распространяется под GPLv3+. Применимость для конкретного способа
  поставки требует отдельного решения. Условные ветви setup.sh
  добавляют CUDA/ROCm wheels, CuMesh, FlexGEMM, NVIDIA и Eigen.
- Direct3D-S2. [TorchSparse](https://github.com/mit-han-lab/torchsparse/blob/master/LICENSE)
  под MIT, CUDA-расширение собирается по README. Проверен LICENSE кода.
- Pixal3D. В релизах демонстрации есть прямые URL бинарников CuMesh,
  FlashAttention, FlexGEMM, nvdiffrast, nvdiffrec_render, o-voxel и NATTEN.
  Самостоятельный аудит этих wheel и точной ревизии зависимого MoGe
  не завершён. Разрешительные лицензии корневых репозиториев не
  подтверждают содержимое бинарных сборок.
- SF3D/SPAR3D. texture_baker и uv_unwrapper собираются из поставляемых
  исходников. Лицензия основного репозитория остаётся кастомной.
- Hi3DGen. [StableNormal hubconf](https://github.com/hugoycj/StableNormal/blob/main/hubconf.py)
  и [YOSO](https://huggingface.co/api/models/Stable-X/yoso-normal-v1-8-1?blobs=true)
  проверены отдельно. Код через torch.hub использует плавающую ревизию.
