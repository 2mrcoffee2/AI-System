# Референсы для замера Step1X-3D

Три фронтальных изображения из конструктора CharacterSheet v2. Все PNG имеют
размер 640 × 640, белые непрозрачные углы RGBA и полный рост. Поза A
указана в отчёте Blender. Повторный импорт исходных GLB прошёл для всех сцен.

| Персонаж | Путь относительно репозитория | Треугольники исходной сцены | SHA-256 PNG |
|---|---|---:|---|
| Лесной друид | `runs/3d-run4/references/druid/front.png` | 16964 | `8cf2614a6e888634ca07d32520fb086c70e7df83affcd211dd628d013e2d4bc2` |
| Рыцарь | `runs/3d-run4/references/knight/front.png` | 4364 | `36dc312823898c74537c312842402dc5788dcb6fd47976d3052989f41af0917c` |
| Робот | `runs/3d-run4/references/robot/front.png` | 4592 | `4e4a4de128e65763bd561b5fc4695b846dbb3e1feacb3096bfe6d603f8c4d82a` |

Робот стилизован как панельный гуманоид с металлическими деталями.
В базовом каталоге конструктора отсутствуют слоты антенн и визора.
Все три изображения владельца пропущены по условию задачи: папка
`scripts/spike_image_to_3d/refs/` отсутствовала при проверке. Рендеры
и отчёты лежат в локальном `runs/`. Анкеты хранятся в Git.

## Воспроизведение в WSL

Выполнить из корня AgentOS при наличии установленного локального образа
`agentos-sandbox:3d-assets`. Исходный прогон выполнен в Blender 4.3.2.

```bash
set -e
for id in druid knight robot; do
    work="$PWD/runs/3d-run4/references/$id"
    mkdir -p "$work"
    cp "scripts/spike_image_to_3d/kit_refs/$id.json" "$work/spec.json"
    cp agentos/{blender_kit,blender_asset,character_body,character_finish,character_parts}.py "$work/"
    docker run --rm --pull=never --network none --read-only \
        --tmpfs /tmp:rw,exec,nosuid,size=512m --cap-drop ALL \
        --security-opt no-new-privileges --pids-limit 256 --memory 2g --cpus 2 \
        --user "$(id -u):$(id -g)" -e HOME=/tmp -e PYTHONDONTWRITEBYTECODE=1 \
        -v "$work:/work" -w /work agentos-sandbox:3d-assets \
        blender --background --factory-startup --threads 2 --python-exit-code 1 \
        --python /work/blender_kit.py > "$work/build.log" 2>&1
    file "$work/front.png"
    sha256sum "$work/front.png"
done
```
