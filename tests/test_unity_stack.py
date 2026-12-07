"""T18.4: стек unity — источник ссылочных сборок, путь Unity, монтирование, шаблон."""

import json

import pytest

from agentos.agent.engine import TaskService
from agentos.core import stacks, unity
from agentos.core.config import Config
from agentos.core.paths import ProjectPathError, to_wsl_path
from agentos.core.router import ChatResult
from agentos.projects.project import ProjectRegistry
from agentos.tools import DockerExecutor, Workspace
from agentos.tools.sandbox import ExecResult

MANAGED = r"C:\Program Files\Unity\Hub\Editor\2022.3.20f1\Editor\Data\Managed\UnityEngine"
ROOT = r"C:\Program Files\Unity\Hub\Editor"


def config(**unity_cfg):
    return Config.model_validate({"roles": {"coder": {"model": "fake"}, "heavy": {"model": "fake"}},
                                  "sandbox": {"mode": "docker"}, "unity": unity_cfg})


@pytest.mark.security
def test_unity_install_exception_is_narrow(monkeypatch):
    monkeypatch.setattr("agentos.core.paths.Path.is_mount", lambda self: True)
    assert str(to_wsl_path(MANAGED, unity_install=True)).startswith("/mnt/c/Program Files/Unity/Hub/Editor/")
    with pytest.raises(ProjectPathError, match="Системная папка"):
        to_wsl_path(MANAGED)
    for raw in (r"C:\Program Files\Microsoft\Managed", r"C:\Program Files\Unity", r"C:\Windows\System32",
                r"C:\ProgramData\Unity\x", r"C:\Program Files\Unity\Hub\..\..\Windows", r"\\server\share\Unity",
                r"C:\Users\me\AppData\Local\Unity\x"):
        with pytest.raises(ProjectPathError):
            to_wsl_path(raw, unity_install=True)


@pytest.fixture
def fake_drive(tmp_path, monkeypatch):
    """Подменить преобразование C:\\... на папку tmp, сохранив проверки каталога."""
    def convert(raw, **kwargs):
        relative = raw.split(":\\", 1)[1].replace("\\", "/")
        if ".." in relative.split("/"):
            raise ProjectPathError("Недопустимый компонент пути")
        return tmp_path / "c" / relative
    monkeypatch.setattr("agentos.core.unity.to_wsl_path", convert)
    managed = tmp_path / "c" / MANAGED.split(":\\", 1)[1].replace("\\", "/")
    managed.mkdir(parents=True)
    (managed / "UnityEngine.dll").write_bytes(b"MZ")
    (managed / "UnityEngine.CoreModule.dll").write_bytes(b"MZ")
    return managed


@pytest.mark.security
def test_managed_path_must_be_inside_allowed_roots(fake_drive):
    assert unity.validate_managed_path(MANAGED, [ROOT]) == fake_drive
    with pytest.raises(ProjectPathError, match="вне unity.allowed_roots"):
        unity.validate_managed_path(MANAGED, [r"D:\Other"])
    with pytest.raises(ProjectPathError, match="вне unity.allowed_roots"):
        unity.validate_managed_path(MANAGED, [])


@pytest.mark.security
def test_managed_path_requires_unity_dlls_without_symlinks(fake_drive, tmp_path):
    (fake_drive / "UnityEngine.dll").unlink()
    (fake_drive / "UnityEngine.CoreModule.dll").unlink()
    with pytest.raises(ProjectPathError, match="UnityEngine"):
        unity.validate_managed_path(MANAGED, [ROOT])
    secret = tmp_path / "secret.dll"
    secret.write_bytes(b"x")
    (fake_drive / "UnityEngine.dll").symlink_to(secret)
    with pytest.raises(ProjectPathError, match="символические"):
        unity.validate_managed_path(MANAGED, [ROOT])


def test_resolve_falls_back_to_stubs_unless_explicitly_allowed(fake_drive):
    assert unity.resolve(config()).source == "stubs"
    assert "не задан" in unity.resolve(config()).detail
    blocked = unity.resolve(config(managed_path=MANAGED, allowed_roots=[ROOT]))
    assert blocked.source == "stubs" and "allow_mount: false" in blocked.detail and blocked.configured
    outside = unity.resolve(config(managed_path=MANAGED, allow_mount=True, allowed_roots=[r"D:\x"]))
    assert outside.source == "stubs" and "отклонён" in outside.detail
    allowed = unity.resolve(config(managed_path=MANAGED, allow_mount=True, allowed_roots=[ROOT]))
    assert allowed.source == "unity" and allowed.path == fake_drive
    status = allowed.status()
    assert status["game_behavior_checked"] is False and str(fake_drive) not in json.dumps(status)
    assert unity.mounts(allowed) == [(fake_drive, "/unity-managed")]
    assert unity.mounts(blocked) == []


@pytest.mark.security
def test_managed_dir_is_mounted_read_only(tmp_path, fake_drive):
    refs = unity.resolve(config(managed_path=MANAGED, allow_mount=True, allowed_roots=[ROOT]))
    executor = DockerExecutor(Workspace(tmp_path / "w"), "agentos-sandbox:dotnet", read_only_workspace=True,
                              readonly_mounts=unity.mounts(refs))
    args = executor.build_command("agentos-unity-check", "agentos-test")
    mounts = [args[index + 1] for index, value in enumerate(args) if value == "-v"]
    assert f"{fake_drive}:/unity-managed:ro" in mounts
    assert all(mount.endswith(":ro") for mount in mounts)
    assert args[args.index("--network") + 1] == "none"


def test_unity_registry_and_template(tmp_path):
    stack = stacks.require("unity")
    assert stack.verify == "agentos-unity-check" and stack.image == "agentos-sandbox:dotnet"
    assert stack.tests == "none" and stack.review == "none"
    assert stacks.for_text("Unity C# скрипт игрока").name == "unity"
    assert stacks.for_text("C# библиотека").name == "csharp"
    assert dict(stacks.image_checks())["agentos-sandbox:dotnet"] == (
        "agentos-unity-check /opt/agentos/unity/sample && dotnet --version && agentos-dotnet selftest")
    ProjectRegistry._create_template(tmp_path, "unity", "space game", "2022.3.20f1")
    files = sorted(path.relative_to(tmp_path).as_posix() for path in tmp_path.rglob("*") if path.is_file())
    assert files == ["Assets/Scripts/Player/PlayerMover.cs", "Assets/Scripts/SpaceGame.Scripts.asmdef",
                     "Packages/manifest.json", "README.md"]
    asmdef = json.loads((tmp_path / "Assets/Scripts/SpaceGame.Scripts.asmdef").read_text(encoding="utf-8"))
    assert asmdef["name"] == "SpaceGame.Scripts"
    assert "unity_version: \"2022.3.20f1\"" in unity.project_settings("2022.3.20f1")
    assert not any(path.suffix == ".meta" for path in tmp_path.rglob("*"))


class Model:
    def __init__(self):
        self.cfg = config()
        self.calls = 0

    def role(self, _name):
        return self.cfg.roles["coder"]

    def chat(self, role, messages, tools=None, schema=None, **_kwargs):
        if schema is not None:
            return ChatResult(role, "fake", "{}", parsed=schema.model_validate({"pass": True, "issues": []}))
        self.calls += 1
        message = {"role": "assistant", "content": ""}
        if self.calls == 2:
            message["tool_calls"] = [{"function": {"name": "write_file", "arguments": {
                "path": "Assets/Scripts/Spin.cs", "content": "using UnityEngine;\npublic class Spin : MonoBehaviour {}\n"}}}]
        elif self.calls > 2:
            message["tool_calls"] = [{"function": {"name": "finish", "arguments": {"success": True, "summary": "ok"}}}]
        return ChatResult(role, "fake", "", raw={"message": message})


UNITY_OK = ("AGENTOS-UNITY: references=stubs\nAGENTOS-UNITY: Источник ссылок: упрощённые заглушки UnityEngine "
            "Agent-OS. Поведение в игре не проверялось.\nAGENTOS-UNITY: compile=ok\n")
UNITY_FAIL = ("AGENTOS-UNITY: references=stubs\nAGENTOS-UNITY: Источник ссылок: упрощённые заглушки UnityEngine "
              "Agent-OS. Поведение в игре не проверялось.\n/tmp/agentos-unity-src/Assets/Scripts/Spin.cs(3,9): "
              "error CS0246: The type or namespace name 'Rigidbdy' could not be found [/tmp/agentos-unity-build/"
              "UnityScripts.csproj]\nAGENTOS-UNITY: compile=failed\n")


def test_engine_compiles_unity_without_tests_and_records_source(tmp_path):
    outputs = [ExecResult(1, UNITY_FAIL, ""), ExecResult(0, UNITY_OK, "")]
    runs = []

    class Executor(DockerExecutor):
        def __init__(self, ws):
            super().__init__(ws, "agentos-sandbox:dotnet")

        def run(self, cmd, timeout_s):
            runs.append((cmd, list(self.readonly_mounts)))
            return outputs.pop(0) if cmd == "agentos-unity-check" else ExecResult(0, "", "")

    model = Model()
    service = TaskService(model, tmp_path / "data")
    task = service.run("Скрипт вращения", executor_factory=Executor, stack="unity", use_memory=False, max_steps=8)
    assert service.store.task(task)["status"] == "done"
    assert [cmd for cmd, _ in runs] == ["agentos-unity-check", "agentos-unity-check"]
    assert all(mounts == [] for _, mounts in runs)
    events = [json.loads(event["payload"]) for event in service.store.events(task) if event["component"] == "unity_check"]
    assert events == [{"source": "stubs", "title": "упрощённые заглушки UnityEngine Agent-OS",
                       "detail": "unity.managed_path не задан в config.local.yaml", "configured": False,
                       "game_behavior_checked": False}]
    feedback = stacks.failure_feedback(stacks.get("unity"), UNITY_FAIL)
    assert "Assets/Scripts/Spin.cs:3:9 CS0246" in feedback
    assert "Источник ссылок: упрощённые заглушки" in feedback and "Поведение в игре не проверялось" in feedback
    assert "Тестов пройдено" not in feedback


def test_engine_mounts_configured_unity_dir(tmp_path, monkeypatch):
    managed = tmp_path / "managed"
    managed.mkdir()
    monkeypatch.setattr("agentos.core.unity.resolve", lambda cfg, data_dir=None: unity.References(
        "unity", "каталог Unity разрешён в конфиге", managed, True))
    runs = []

    class Executor(DockerExecutor):
        def __init__(self, ws):
            super().__init__(ws, "agentos-sandbox:dotnet")

        def run(self, cmd, timeout_s):
            runs.append(self.build_command(cmd, "x"))
            return ExecResult(0, UNITY_OK.replace("stubs", "unity"), "")

    service = TaskService(Model(), tmp_path / "data")
    service.run("Скрипт", executor_factory=Executor, stack="unity", use_memory=False, max_steps=6)
    assert any(f"{managed}:/unity-managed:ro" in args for args in runs)


@pytest.mark.security
def test_program_files_exception_only_for_read_only_reference_mount(tmp_path, monkeypatch):
    """Ответ владельца после S18: исключение только для монтирования сборок Unity, не для проектов."""
    import re as regex
    from pathlib import Path

    from agentos.core.state import Store

    monkeypatch.setattr("agentos.core.paths.Path.is_mount", lambda self: True)
    registry = ProjectRegistry(Store(tmp_path / "state.sqlite"), tmp_path, config())
    for raw in (MANAGED, ROOT, r"C:\Program Files\Unity\Hub\Editor\2022.3\Editor\Data\Managed",
                r"C:\Program Files\Microsoft Visual Studio\x", r"C:\Program Files (x86)\Steam\games"):
        with pytest.raises(ProjectPathError):
            registry.allow_root(raw)
        with pytest.raises(ProjectPathError):
            registry.add("x", raw)
        with pytest.raises(ProjectPathError):
            to_wsl_path(raw)
    for raw in (r"C:\Program Files\Microsoft Visual Studio\x", r"C:\Program Files (x86)\Steam\games",
                r"C:\Program Files\UnityHelper\x", r"C:\Program Files\Unity"):
        with pytest.raises(ProjectPathError):
            to_wsl_path(raw, unity_install=True)
    callers = [str(path.relative_to(Path(stacks.__file__).parent)) for path in Path(stacks.__file__).parent.rglob("*.py")
               if "unity_install=True" in path.read_text(encoding="utf-8")]
    assert callers == ["unity.py"]
    source = Path(unity.__file__).read_text(encoding="utf-8")
    assert regex.search(r"return \[\(references\.path, MOUNT_TARGET\)\]", source)
    executor = DockerExecutor(Workspace(tmp_path / "w"), "agentos-sandbox:dotnet",
                              readonly_mounts=[(tmp_path, unity.MOUNT_TARGET)])
    args = executor.build_command("x", "n")
    assert f"{tmp_path}:{unity.MOUNT_TARGET}:ro" in args
