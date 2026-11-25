# Скрипты Unity на C#

Когда применять: компоненты MonoBehaviour, ScriptableObject и вспомогательные классы для игры на Unity.

Что проверяет Agent-OS: только компиляцию (`agentos-unity-check`: netstandard2.1, C# 9, против ссылочных сборок Unity или упрощённых заглушек) и правила ниже. Unity Editor не запускается: поведение сцены, физика, анимации и префабы не проверяются. Пиши так, чтобы человек мог проверить это в Unity сам.

Структура: скрипты в `Assets/Scripts/<Группа>/`, сборка задаётся `.asmdef` в `Assets/Scripts`. Файлы `.meta` не создавай и не меняй: их создаёт Unity. Код для редактора — только в папках `Editor/`, тесты — в `Tests/` (они не компилируются проверкой Agent-OS). Один публичный класс MonoBehaviour на файл, имя файла совпадает с именем класса. Пространство имён проекта (`namespace Game.Player`).

Язык: C# 9 (без `record struct`, `required`, file-scoped namespace и других возможностей C# 10+). Без `Nullable`.

Правила (нарушения возвращаются замечаниями проверки):
1. `GetComponent`, `Find*`, `Camera.main` не вызывать в `Update`/`LateUpdate`/`FixedUpdate`: найди один раз в `Awake`/`Start` и сохрани в поле.
2. MonoBehaviour и ScriptableObject не создавать через `new`: `AddComponent<T>()`, `Instantiate(prefab)`, `ScriptableObject.CreateInstance<T>()`.
3. API Unity (`transform`, `gameObject`, `GetComponent`, `Instantiate`, `Destroy`, `Time`, `Physics`, `Input`) только из главного потока. В `Task.Run`/`Thread` считай данные, применяй их в `Update` или корутине.
4. Поля для инспектора: `[SerializeField] private float speed = 5f;`, а не `public float speed;`. Наружу — свойство только для чтения.
5. Подписки на события в `OnEnable`/`Awake`/`Start` снимай в `OnDisable`/`OnDestroy` (`event -= Handler`); лямбды не подписывай. Корутину из `OnEnable` останавливай в `OnDisable` (`StopCoroutine`).
6. Частые объекты (пули, эффекты) — через пул (`UnityEngine.Pool.ObjectPool<T>` или свой список) с `SetActive`, а не `Instantiate`/`Destroy` в `Update`.
7. Для объектов Unity не использовать `?.`, `??`, `??=`: они не видят уничтоженные объекты. Пиши `if (target != null)`.

Физика — в `FixedUpdate` с `Time.fixedDeltaTime`, движение без физики — в `Update` с `Time.deltaTime`. Ввод: старый `Input.GetAxis` по умолчанию; новый Input System — только если в `.agentos/project.yaml` указано `input_system: new` или `both`. Сохранение: `JsonUtility` в `Application.persistentDataPath`.

Проверка: `run_command` с `agentos-unity-check`. В выводе есть строка «Источник ссылок: …»: повтори её в итоговом отчёте вместе с фразой, что поведение в игре не проверялось.
