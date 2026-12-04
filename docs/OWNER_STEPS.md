# Действия владельца для прогона 4

Геометрия Step1X-3D заблокирована лицензионным допуском и отсутствием
локального комплекта весов. Не включайте её в `config.local.yaml` и
не запускайте установку зависимостей, пока коммерческий допуск не будет
подтверждён по точным версиям. [Лицензионный аудит](NEURAL_LICENSE_GATE.md)

## GPU в Docker под WSL

В Windows драйвер уже виден из WSL. Docker работает как системный сервис
Ubuntu с контекстом `default`, но `--gpus device=0` возвращает
`could not select device driver "" with capabilities: [[gpu]]`.
Следующие команды затрагивают системный Docker. Выполняйте их только
после проверки лицензий версий системных пакетов и в окно, когда можно
перезапустить Docker.

Если официальный APT-источник уже настроен:

```bash
apt-cache policy nvidia-container-toolkit
sudo apt-get update
sudo apt-get install nvidia-container-toolkit
sudo nvidia-ctk runtime configure --runtime=docker
sudo systemctl restart docker
docker run --rm --network none --pull=never --gpus device=0 \
  --entrypoint nvidia-smi agentos-sandbox:py \
  --query-gpu=name,compute_cap,memory.total --format=csv,noheader
```

На момент проверки APT не видит этот пакет. Для подключения подписанного
источника см. команды для Ubuntu в
[инструкции NVIDIA Container Toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/install-guide.html).
Итоговая проверка должна показать RTX 5060 Ti, 12.0 и 16311 MiB.

## CUDA для сборки расширений

Нужен только там, где проверенный компонент собирается из исходников.
Если допущенный образ уже содержит нужный компилятор, используйте его
в песочнице. Для проверки WSL Toolkit после подключения подписанного
репозитория NVIDIA и отдельного решения владельца:

```bash
apt-cache policy cuda-toolkit-12-8
sudo apt-get update
sudo apt-get install cuda-toolkit-12-8
/usr/local/cuda-12.8/bin/nvcc --version
```

В WSL драйвер предоставляет Windows. Метапакеты с Linux-драйвером
(`cuda`, `cuda-12-8`, `cuda-drivers`) для этой установки не подходят.
Подготовка источника описана в
[инструкции CUDA 12.8 для WSL](https://docs.nvidia.com/cuda/archive/12.8.2/cuda-installation-guide-linux/#wsl).

## Перед первым замером

1. Закройте лицензионные блокировки и зафиксируйте точные версии кода,
   зависимостей и весов в коммерческом реестре.
2. Проверьте локальную поставку по [инвентарю](NEURAL_ENV.md).
   Нужны все файлы именно `Step1X-3D-Geometry-1300m`. Сверьте размеры и
   хеши с доверенным манифестом владельца. Кэшированные списки HF сами
   по себе веса не содержат.
3. Сверьте поддержку `sm_120` в колесе PyTorch и его расширениях.
   После допуска выполните одно тензорное вычисление на CUDA внутри
   контейнера без сети, затем live-smoke на одном референсе.
4. Снимите исходное и пиковое потребление VRAM. Для будущего замера
   запустите параллельно следующий опрос с интервалом 500 мс:

```bash
cd ~/agent-os
mkdir -p runs/3d-run4
nvidia-smi --query-gpu=timestamp,memory.used \
  --format=csv,noheader,nounits -lms 500 | tee runs/3d-run4/step1x-vram.csv
```

Фиксируйте общее потребление GPU и отдельно разницу относительно уровня
перед запуском. Логи и артефакты оставляйте локально.

## Подключение APT-источников при отсутствии пакетов

Эти сетевые команды нужны только владельцу, если он отдельно одобрит
указанные системные пакеты. После подключения каждого источника
повторите `apt-get update` и `apt-cache policy` из соответствующего раздела.

Для NVIDIA Container Toolkit:

```bash
set -o pipefail
curl -fsSL https://nvidia.github.io/libnvidia-container/gpgkey \
  | sudo gpg --dearmor -o /usr/share/keyrings/nvidia-container-toolkit-keyring.gpg
printf '%s\n' 'deb [signed-by=/usr/share/keyrings/nvidia-container-toolkit-keyring.gpg] https://nvidia.github.io/libnvidia-container/stable/deb/amd64 /' \
  | sudo tee /etc/apt/sources.list.d/nvidia-container-toolkit.list
```

Для CUDA Toolkit 12.8 в WSL (репозиторий `wsl-ubuntu`):

```bash
cd ~/aipipe3d
curl -fL --output cuda-keyring_1.1-1_all.deb \
  https://developer.download.nvidia.com/compute/cuda/repos/wsl-ubuntu/x86_64/cuda-keyring_1.1-1_all.deb
sudo dpkg -i ./cuda-keyring_1.1-1_all.deb
```
