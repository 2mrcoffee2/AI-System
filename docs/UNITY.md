# C# и Unity в Agent-OS

Agent-OS пишет и проверяет C#: библиотеки .NET 8 с тестами xUnit (стек
`csharp`) и скрипты для Unity (стек `unity`). Unity Editor остаётся у вас:
Agent-OS его не запускает и не исполняет Windows-программы, потому что код
агентов на хосте не выполняется. Вся сборка идёт в контейнере
`agentos-sandbox:dotnet` без сети.

## Подготовка образа

Интернет нужен только при сборке образа: пакеты NuGet (xUnit 2.9.2,
Microsoft.NET.Test.Sdk 17.11.1, Microsoft.CodeAnalysis.NetAnalyzers 8.0.0)
кладутся в офлайн-источник `/opt/agentos/nuget`, а заглушки UnityEngine
собираются из `sandbox/dotnet/unity-stubs`.

```bash
cd ~/agent-os && source .venv/bin/activate
agentos sandbox build --all
agentos sandbox check --all
```

`sandbox check` для образа dotnet выполняет `dotnet --version`, собирает
и тестирует эталонный проект без сети, компилирует пример Unity-скрипта на
заглушках и проверяет, что сеть из контейнера закрыта.

## Новый проект

```bash
agentos project allow 'D:\Games'
agentos project add 'D:\Games\Shooter' --name Shooter --template unity
agentos project add 'D:\Code\Calc' --name Calc --template csharp
```

Шаблон `csharp`: `<Имя>.sln`, библиотека `<Имя>/<Имя>.csproj` (net8.0,
предупреждения как ошибки, анализаторы) и `<Имя>.Tests` с xUnit.
Шаблон `unity`: `Assets/Scripts/<Имя>.Scripts.asmdef`, пример
`Assets/Scripts/Player/PlayerMover.cs`, `Packages/manifest.json` и строки
`stack: unity`, `unity_version`, `input_system` в `.agentos/project.yaml`.
Шаблон применяется только к пустой папке. Для существующего Unity-проекта
просто добавьте его папку: профиль Unity определяется по
`ProjectSettings/ProjectVersion.txt` и `Assets/`.

В панели выберите стек «C# (.NET)» или «Unity (C#)». Для Unity появится поле
«Версия Unity» и подсказка, по каким сборкам идёт проверка.

## Как проверяется Unity-код

`agentos-unity-check` копирует `Assets/` во временную папку контейнера и
компилирует все `.cs`, кроме папок `Editor/` и `Tests/`, как одну библиотеку
`netstandard2.1` с C# 9. Затем Agent-OS проверяет правила Unity
(`skills/unity-csharp.md`): поиск компонентов в `Update`, `new` для
MonoBehaviour, API Unity из другого потока, public-поля вместо
`[SerializeField] private`, отписка в `OnDisable`, пул вместо `Instantiate`
в `Update`, `?.`/`??` на объектах Unity. Нарушения возвращаются модели как
замечания проверки.

Каждая проверка пишет строку «Источник ссылок: …» и «Поведение в игре не
проверялось». Источников два:

1. **Заглушки Agent-OS** (по умолчанию): упрощённые типы UnityEngine,
   написанные вручную. Они ловят опечатки, неверные типы и большую часть
   ошибок API, но не все: метод, который есть в заглушке, может отсутствовать
   в вашей версии Unity, и наоборот.
2. **Ваш каталог Unity** (точнее): ссылочные сборки из установленного
   редактора, смонтированные только для чтения.

### Подключение `unity.managed_path`

Найдите каталог `UnityEngine` вашей версии, например
`C:\Program Files\Unity\Hub\Editor\2022.3.20f1\Editor\Data\Managed\UnityEngine`
(в нём лежат `UnityEngine.dll` и `UnityEngine.*Module.dll`). Добавьте в
`config.local.yaml` (не в `config.yaml`):

```yaml
unity:
  managed_path: 'C:\Program Files\Unity\Hub\Editor\2022.3.20f1\Editor\Data\Managed\UnityEngine'
  allowed_roots: ['C:\Program Files\Unity\Hub\Editor']
  allow_mount: true
  version: "2022.3.20f1"
```

Перезапустите панель с этим конфигом
(`AGENTOS_CONFIG="$PWD/config.local.yaml" agentos panel`, как в
`docs/COMFYUI.md`) и откройте раздел «Система»: строка «Ссылки Unity»
должна показать «каталог Unity (только чтение)». Правила проверки пути:
те же, что у проектов (без `..`, сетевых путей, символических ссылок и
junction, вне папок Agent-OS); из системных папок разрешена только
`Program Files\Unity\...`; путь должен лежать внутри `unity.allowed_roots`
и содержать `UnityEngine*.dll`. Любое нарушение — откат на заглушки с
причиной в «Системе». Каталог монтируется в контейнер как `/unity-managed:ro`;
модель и API путь задать не могут. DLL Unity в репозиторий не попадают.

## Перенос в Unity-проект на Windows

Для mirror-проекта Unity в рабочую копию попадают только `Assets/`,
`ProjectSettings/` и `Packages/manifest.json`. Каталоги `Library/`, `Temp/`,
`Logs/`, `obj/`, `Builds/`, `UserSettings/`, `.vs/` не копируются никогда.

Файлы `.meta` создаёт Unity. Agent-OS их не создаёт и не меняет: такие
изменения копии видны в плане переноса как «не переносится» и откатываются
при следующей загрузке. Если агент удалил скрипт, его `.meta` удаляется
вместе с ним: оба файла уходят в один каталог `.agentos-trash/<id>/` папки
Windows. Ничего не переносится без кнопки «Применить» (или
`agentos project sync-out`); конфликты сохраняются рядом как
`*.agentos-conflict-*`, как в S16.

## Что проверить вручную в Unity

Agent-OS **не проверяет**: поведение сцены, физику, анимации, префабы,
ссылки в инспекторе, сериализацию сцен, производительность, работу на
целевой платформе и новый Input System (если он не подключён в проекте).

1. Откройте Unity Hub → «Add project from disk» → папка проекта (для нового
   шаблона выберите версию из `.agentos/project.yaml`).
2. Дождитесь импорта: Unity создаст `.meta` для новых скриптов. Ошибок в
   Console быть не должно.
3. Добавьте компоненты на объекты сцены и заполните поля в инспекторе.
4. EditMode-тесты: Window → General → Test Runner → вкладка EditMode →
   Run All. Тесты лежат в папке `Tests/` с `.asmdef`, ссылающимся на
   `UnityEngine.TestRunner` и `UnityEditor.TestRunner` (пакет
   `com.unity.test-framework` есть в шаблоне `Packages/manifest.json`).
   Agent-OS эти тесты не компилирует и не запускает.
5. Запустите сцену (Play) и проверьте поведение.
6. Отметьте результат ручной проверки в `docs/STATE.md`.

## Evals

```bash
agentos eval --suite csharp --dry-run      # план без модели и Docker
agentos eval --suite unity --dry-run
agentos eval --suite csharp validate       # эталон проходит, пустое решение — нет (Docker)
agentos eval --suite unity validate
agentos eval --suite csharp --role coder   # настоящий прогон с моделью (запускает человек)
```

`evals/csharp/` — 10 задач с решением в проекте `Kata` и скрытыми тестами
xUnit (отдельный проект `hidden_tests/Hidden.Tests.csproj`). `evals/unity/` —
10 задач на скрипты (движение, здоровье, инвентарь, пул объектов, машина
состояний, сохранение в JSON, перезарядка, камера, подбор предмета,
патрулирование); скрытая проверка — файл в `Assets/AgentOSChecks`, который
использует требуемое API и должен скомпилироваться вместе со скриптами.
