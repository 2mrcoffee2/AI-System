"""Статические правила Unity для скриптов модели (T18.5).

Анализ только читает текст .cs-файлов: ничего не компилирует и не исполняет.
Это эвристики по тексту, а не полный разбор C#: каждое замечание содержит
файл, строку и способ исправления, чтобы модель могла поправить код.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

FRAME_METHODS = ("Update", "LateUpdate", "FixedUpdate", "OnGUI")
ENABLE_METHODS = ("OnEnable", "Awake", "Start")
DISABLE_METHODS = ("OnDisable", "OnDestroy")
# Типы, наследующие UnityEngine.Object: для них ?. и ?? обходят перегруженное сравнение с null.
UNITY_OBJECT_TYPES = {
    "Object", "GameObject", "Component", "Transform", "RectTransform", "Behaviour", "MonoBehaviour",
    "ScriptableObject", "Rigidbody", "Rigidbody2D", "Collider", "Collider2D", "BoxCollider", "SphereCollider",
    "CapsuleCollider", "CharacterController", "BoxCollider2D", "CircleCollider2D", "Camera", "Renderer",
    "MeshRenderer", "SpriteRenderer", "Sprite", "Material", "Animator", "AudioSource", "AudioClip",
    "Texture", "Texture2D", "Mesh", "Light", "Canvas", "Image", "Text", "Button", "TMP_Text",
}
FIND_CALLS = r"(?:GetComponent(?:InChildren|InParent|s)?\s*[<(]|(?:GameObject\.)?Find(?:WithTag|GameObjectWithTag|GameObjectsWithTag|ObjectOfType|ObjectsOfType|FirstObjectByType|AnyObjectByType|ObjectsByType)?\s*[<(]|Camera\.main\b)"
THREAD_STARTS = re.compile(r"\b(?:Task\.Run|Task\.Factory\.StartNew|ThreadPool\.QueueUserWorkItem|new\s+Thread)\s*\(")
UNITY_API = re.compile(r"\b(?:transform|gameObject|GetComponent\w*|Instantiate|Destroy|SetActive|Time\.\w+|"
                       r"Physics\w*\.|Camera\.main|Input\.\w+|PlayerPrefs\.\w+|SceneManager\.\w+)\b")


@dataclass(frozen=True)
class Violation:
    rule: str
    file: str
    line: int
    message: str

    def text(self) -> str:
        return f"{self.file}:{self.line} [{self.rule}] {self.message}"


def strip_code(text: str) -> str:
    """Заменить комментарии и строки пробелами, сохранив номера строк и позиции."""
    result = []
    index, length = 0, len(text)
    while index < length:
        pair = text[index:index + 2]
        char = text[index]
        if pair == "//":
            end = text.find("\n", index)
            end = length if end < 0 else end
            result.append(" " * (end - index))
            index = end
        elif pair == "/*":
            end = text.find("*/", index + 2)
            end = length if end < 0 else end + 2
            result.append(re.sub(r"[^\n]", " ", text[index:end]))
            index = end
        elif char == '"' or pair in ('@"', '$"') or text[index:index + 3] in ('$@"', '@$"'):
            start = index
            verbatim = "@" in text[index:index + 2]
            index = text.find('"', index) + 1
            while index < length:
                if text[index] == "\\" and not verbatim:
                    index += 2
                    continue
                if text[index] == '"':
                    if verbatim and text[index + 1:index + 2] == '"':
                        index += 2
                        continue
                    index += 1
                    break
                index += 1
            result.append('"' + re.sub(r"[^\n]", " ", text[start + 1:index - 1]) + '"')
        elif char == "'":
            end = index + 1
            while end < length and text[end] != "'":
                end += 2 if text[end] == "\\" else 1
            result.append("'" + " " * max(0, end - index - 1) + "'")
            index = end + 1
        else:
            result.append(char)
            index += 1
    return "".join(result)


def _line(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


def _block(text: str, open_index: int) -> int:
    """Индекс закрывающей скобки для { или ( в позиции open_index."""
    pairs = {"{": "}", "(": ")"}
    opening = text[open_index]
    depth = 0
    for index in range(open_index, len(text)):
        if text[index] == opening:
            depth += 1
        elif text[index] == pairs[opening]:
            depth -= 1
            if depth == 0:
                return index
    return len(text)


def methods(code: str, names) -> list[tuple[str, int, int]]:
    """(имя, начало тела, конец тела) для методов с указанными именами."""
    found = []
    pattern = re.compile(r"\b(?:void|IEnumerator)\s+(" + "|".join(names) + r")\s*\([^)]*\)\s*(\{|=>)")
    for match in pattern.finditer(code):
        if match.group(2) == "{":
            start = match.end() - 1
            found.append((match.group(1), start, _block(code, start)))
        else:
            end = code.find(";", match.end())
            found.append((match.group(1), match.end(), end if end >= 0 else len(code)))
    return found


def classes(code: str) -> list[tuple[str, str, int, int]]:
    """(имя, базовый тип, начало тела, конец тела) для объявлений классов."""
    found = []
    for match in re.finditer(r"\bclass\s+(\w+)\s*(?:<[^>]*>)?\s*(?::\s*([\w.]+))?[^{;]*\{", code):
        start = match.end() - 1
        found.append((match.group(1), (match.group(2) or "").split(".")[-1], start, _block(code, start)))
    return found


def behaviour_types(sources: dict[str, str]) -> set[str]:
    """MonoBehaviour и ScriptableObject проекта, включая наследников через несколько уровней."""
    bases = {}
    for code in sources.values():
        for name, base, _, _ in classes(code):
            bases[name] = base
    known = {"MonoBehaviour", "ScriptableObject", "Behaviour", "Component"}
    changed = True
    while changed:
        changed = False
        for name, base in bases.items():
            if base in known and name not in known:
                known.add(name)
                changed = True
    return known


def check_sources(sources: dict[str, str]) -> list[Violation]:
    """Проверить набор файлов {относительный путь: текст}."""
    stripped = {path: strip_code(text) for path, text in sources.items()}
    behaviours = behaviour_types(stripped)
    unity_types = UNITY_OBJECT_TYPES | behaviours
    violations: list[Violation] = []
    for path, code in sorted(stripped.items()):
        violations += _frame_lookups(path, code)
        violations += _new_behaviour(path, code, behaviours)
        violations += _threads(path, code)
        violations += _public_fields(path, code, behaviours)
        violations += _subscriptions(path, code)
        violations += _instantiate_in_frame(path, code)
        violations += _null_propagation(path, code, unity_types)
    return violations


def _frame_lookups(path, code):
    result = []
    for name, start, end in methods(code, FRAME_METHODS):
        for match in re.finditer(FIND_CALLS, code[start:end]):
            call = match.group(0).rstrip("<( ")
            result.append(Violation(
                "unity-cache-lookups", path, _line(code, start + match.start()),
                f"{call} в {name}: поиск каждый кадр. Найдите компонент один раз в Awake/Start "
                "и сохраните в поле [SerializeField] private или private."))
    return result


def _new_behaviour(path, code, behaviours):
    result = []
    for match in re.finditer(r"\bnew\s+(\w+)\s*\(", code):
        if match.group(1) in behaviours:
            result.append(Violation(
                "unity-new-monobehaviour", path, _line(code, match.start()),
                f"new {match.group(1)}(): MonoBehaviour/ScriptableObject нельзя создавать через new. "
                "Используйте gameObject.AddComponent<T>(), Instantiate(prefab) или ScriptableObject.CreateInstance<T>()."))
    return result


def _threads(path, code):
    result = []
    for match in THREAD_STARTS.finditer(code):
        open_index = match.end() - 1
        body = code[open_index:_block(code, open_index)]
        api = UNITY_API.search(body)
        if api:
            result.append(Violation(
                "unity-main-thread", path, _line(code, open_index + api.start()),
                f"{api.group(0)} вызывается из другого потока ({match.group(0).rstrip('( ')}). API Unity доступно "
                "только в главном потоке: посчитайте данные в потоке, а применяйте их в Update или корутине."))
    return result


def _public_fields(path, code, behaviours):
    result = []
    field = re.compile(r"^[ \t]*(?:\[[^\]]*\]\s*)*public\s+(?!static|const|readonly|event|override|abstract|"
                       r"virtual|class|struct|enum|interface|delegate|void)([\w.<>,\[\] ]+?)\s+(\w+)\s*(=[^;]*)?;",
                       re.MULTILINE)
    for name, base, start, end in classes(code):
        if name not in behaviours or base not in behaviours:
            continue
        body = code[start + 1:end]
        nested = [(s - start - 1, e - start - 1) for _, _, s, e in classes(body)]
        for match in field.finditer(body):
            initializer = match.group(3) or ""
            if (any(s <= match.start() <= e for s, e in nested) or initializer.startswith("=>")
                    or "(" in match.group(0).split("=")[0] or "{" in match.group(0)):
                continue
            result.append(Violation(
                "unity-serialize-field", path, _line(code, start + 1 + match.start(2)),
                f"public-поле {match.group(2)} в {name}: используйте [SerializeField] private "
                f"{match.group(1).strip()} {match.group(2)} и свойство только для чтения, если нужно снаружи."))
    return result


def _subscriptions(path, code):
    result = []
    for name, base, start, end in classes(code):
        body = code[start:end]
        method_names = set(re.findall(r"\b(?:void|bool|int|float|IEnumerator)\s+(\w+)\s*\(", body))
        disable = "".join(body[s - start:e - start] for _, s, e in methods(code[:end], DISABLE_METHODS)
                          if start <= s <= end)
        for method, mstart, mend in methods(code[:end], ENABLE_METHODS):
            if not start <= mstart <= end:
                continue
            segment = code[mstart:mend]
            for match in re.finditer(r"([\w.]+)\s*\+=\s*([^;]+);", segment):
                target, handler = match.group(1), match.group(2).strip()
                line = _line(code, mstart + match.start())
                if "=>" in handler or handler.startswith("delegate"):
                    result.append(Violation(
                        "unity-unsubscribe", path, line,
                        f"Подписка {target} += лямбда в {method}: такую подписку нельзя снять. Подпишите метод и "
                        "отпишитесь в OnDisable."))
                elif (re.fullmatch(r"[\w.]+", handler) and handler.split(".")[-1] in method_names
                      and not re.search(re.escape(target) + r"\s*-=\s*" + re.escape(handler) + r"\s*;", disable)):
                    result.append(Violation(
                        "unity-unsubscribe", path, line,
                        f"{target} += {handler} в {method} без {target} -= {handler} в OnDisable/OnDestroy: "
                        "утечка подписки и вызовы на уничтоженном объекте."))
            if method == "OnEnable" and "StartCoroutine" in segment and not re.search(
                    r"\bStop(?:All)?Coroutines?\s*\(", disable):
                result.append(Violation(
                    "unity-unsubscribe", path, _line(code, mstart + segment.index("StartCoroutine")),
                    "Корутина запускается в OnEnable, но не останавливается в OnDisable: "
                    "сохраните Coroutine и вызовите StopCoroutine (или StopAllCoroutines) в OnDisable."))
    return result


def _instantiate_in_frame(path, code):
    result = []
    for name, start, end in methods(code, FRAME_METHODS):
        for match in re.finditer(r"\bInstantiate\s*[<(]", code[start:end]):
            result.append(Violation(
                "unity-object-pool", path, _line(code, start + match.start()),
                f"Instantiate в {name}: частое создание объектов. Используйте пул (UnityEngine.Pool.ObjectPool<T> "
                "или свой список неактивных объектов) и SetActive вместо Instantiate/Destroy."))
    return result


def _null_propagation(path, code, unity_types):
    result = []
    names = set()
    for match in re.finditer(r"\b([A-Z]\w*)(?:<[^>]*>)?\s+(\w+)\s*(?:[;=,)]|$)", code, re.MULTILINE):
        if match.group(1) in unity_types:
            names.add(match.group(2))
    names |= {"gameObject", "transform"}
    pattern = re.compile(r"(\b(?:" + "|".join(sorted(map(re.escape, names))) + r")\b|GetComponent\w*\s*<[^>]*>\s*\(\s*\)"
                         r"|Camera\.main)\s*(\?\.|\?\?=?)")
    for match in pattern.finditer(code):
        result.append(Violation(
            "unity-null-operators", path, _line(code, match.start()),
            f"{match.group(2)} для UnityEngine.Object ({match.group(1).strip()}): операторы ?. и ?? не учитывают "
            "уничтоженные объекты Unity. Пишите явную проверку: if (obj != null) или if (obj)."))
    return result


def check_project(root: Path, limit: int = 2000) -> list[Violation]:
    """Проверить Assets/ рабочей копии (кроме Editor/ и Tests/), не следуя по ссылкам."""
    assets = root / "Assets"
    sources = {}
    if not assets.is_dir() or assets.is_symlink():
        return []
    for path in sorted(assets.rglob("*.cs"))[:limit]:
        relative = path.relative_to(root)
        if path.is_symlink() or not path.is_file() or {"Editor", "Tests"} & set(relative.parts):
            continue
        if any(parent.is_symlink() for parent in path.parents if root in parent.parents):
            continue
        sources[relative.as_posix()] = path.read_text(encoding="utf-8", errors="replace")
    return check_sources(sources)
