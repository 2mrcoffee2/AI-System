import shlex
import sys

"""Тесты слоя инструментов. Не требуют ни Ollama, ни Docker."""

import os
import subprocess

import pytest
from pydantic import BaseModel

from agentos.core.config import Config
from agentos.tools import (
    DockerExecutor,
    LocalExecutor,
    Snapshots,
    ToolError,
    ToolRegistry,
    Workspace,
    build_registry,
)
from agentos.tools import sandbox as sandbox_mod
from agentos.tools.base import Tool, truncate
from agentos.tools.fs import register_fs_tools


@pytest.fixture
def ws(tmp_path):
    return Workspace(tmp_path / "task")


@pytest.fixture
def reg(ws):
    r = ToolRegistry(max_output_chars=8000)
    register_fs_tools(r, ws)
    return r


# ---------- workspace ----------
def test_workspace_blocks_escape(ws, tmp_path, monkeypatch):
    for bad in ("../x", "/etc/passwd", "a/../../x"):
        with pytest.raises(ToolError, match="за пределы"):
            ws.resolve(bad)
    (tmp_path / "secret.txt").write_text("s")
    try:
        (ws.root / "link").symlink_to(tmp_path / "secret.txt")
    except OSError as error:
        if os.name != "nt" or getattr(error, "winerror", None) != 1314:
            raise
        from pathlib import Path
        original = Path.is_symlink
        monkeypatch.setattr(Path, "is_symlink", lambda path: path == ws.root / "link" or original(path))
    with pytest.raises(ToolError, match="Символические ссылки запрещены"):
        # Символическая ссылка отвергается отдельно от обхода через ..
        ws.resolve("link")                       # симлинк наружу


def test_workspace_protects_git_and_empty_path(ws):
    with pytest.raises(ToolError, match="служебная"):
        ws.resolve(".git/config", writable=True)
    with pytest.raises(ToolError, match="не задан"):
        ws.resolve("  ")


# ---------- реестр ----------
class _A(BaseModel):
    x: int


def test_registry_unknown_validation_and_string_args():
    r = ToolRegistry()
    r.register(Tool("t", "d", _A, lambda a: f"x={a.x}"))
    assert not r.call("nope", {}).ok and "Доступны: t" in r.call("nope", {}).output
    bad = r.call("t", {"x": "abc"})
    assert not bad.ok and "x:" in bad.output
    assert r.call("t", '{"x": 5}').output == "x=5"          # аргументы строкой JSON
    assert not r.call("t", "{не json").ok
    with pytest.raises(ValueError):
        r.register(Tool("t", "d", _A, lambda a: ""))         # дубликат


def test_registry_wraps_errors():
    r = ToolRegistry()

    def boom(a):
        raise RuntimeError("упало")

    r.register(Tool("boom", "d", _A, boom))
    res = r.call("boom", {"x": 1})
    assert not res.ok and "RuntimeError" in res.output


@pytest.mark.security
def test_registry_does_not_expose_unexpected_exception_text():
    registry = ToolRegistry()

    def fail(args):
        raise RuntimeError("SECRET_TOKEN_in_exception")

    registry.register(Tool("fail", "ошибка", _A, fail))
    result = registry.call("fail", {"x": 1})
    assert not result.ok
    assert "RuntimeError" in result.output
    assert "SECRET_TOKEN_in_exception" not in result.output


def test_truncate_keeps_head_and_tail():
    s = "A" * 500 + "B" * 500
    out = truncate(s, 100, smart=False)
    assert out.startswith("A" * 60) and out.endswith("B" * 40) and "обрезано 900" in out
    assert truncate("коротко", 100) == "коротко"


def test_ollama_specs_are_compact(reg):
    specs = reg.ollama_specs()
    names = {s["function"]["name"] for s in specs}
    assert {"read_file", "write_file", "edit_file", "list_dir", "search", "repo_map"} <= names
    edit = next(s for s in specs if s["function"]["name"] == "edit_file")["function"]
    assert set(edit["parameters"]["required"]) == {"path", "old", "new"}
    assert "'title': '" not in str(edit["parameters"])        # служебные заголовки убраны


# ---------- файлы ----------
def test_write_read_roundtrip_and_pagination(reg):
    content = "".join(f"строка {i}\n" for i in range(1, 501))
    r = reg.call("write_file", {"path": "pkg/data.txt", "content": content})
    assert r.ok and "Создан pkg/data.txt: 500 строк" in r.output
    assert "Перезаписан" in reg.call("write_file", {"path": "pkg/data.txt", "content": "x\n"}).output
    reg.call("write_file", {"path": "big.txt", "content": content})
    out = reg.call("read_file", {"path": "big.txt", "offset": 10, "limit": 3}).output
    assert "строки 10-12 из 500" in out and "   10| строка 10" in out and "offset=13" in out
    assert not reg.call("read_file", {"path": "big.txt", "offset": 999}).ok


def test_read_errors(reg, ws):
    assert "не найден" in reg.call("read_file", {"path": "nope.txt"}).output
    (ws.root / "b.bin").write_bytes(b"\x00\x01\x02")
    assert "бинарный" in reg.call("read_file", {"path": "b.bin"}).output
    (ws.root / "e.txt").write_text("")
    assert "пустой" in reg.call("read_file", {"path": "e.txt"}).output
    assert "за пределы" in reg.call("read_file", {"path": "../../etc/passwd"}).output


def test_edit_unique_and_diff(reg, ws):
    reg.call("write_file", {"path": "a.py", "content": "def f():\n    return 1\n"})
    r = reg.call("edit_file", {"path": "a.py", "old": "return 1", "new": "return 2"})
    assert r.ok and "-    return 1" in r.output and "+    return 2" in r.output
    assert (ws.root / "a.py").read_text() == "def f():\n    return 2\n"


def test_edit_not_found_gives_useful_hints(reg):
    reg.call("write_file", {"path": "a.py", "content": "def f():\n    return 1\n"})
    ws_hint = reg.call("edit_file", {"path": "a.py", "old": "def f():\nreturn 1", "new": "x"})
    assert not ws_hint.ok and "отступ" in ws_hint.output
    first = reg.call("edit_file", {"path": "a.py", "old": "def f():\n    return 99", "new": "x"})
    assert "строке 1" in first.output
    nothing = reg.call("edit_file", {"path": "a.py", "old": "совсем другое", "new": "x"})
    assert "read_file" in nothing.output


def test_edit_ambiguous_and_replace_all(reg, ws):
    reg.call("write_file", {"path": "a.txt", "content": "foo\nbar\nfoo\n"})
    amb = reg.call("edit_file", {"path": "a.txt", "old": "foo", "new": "baz"})
    assert not amb.ok and "2 раз" in amb.output and "1, 3" in amb.output
    ok = reg.call("edit_file", {"path": "a.txt", "old": "foo", "new": "baz", "replace_all": True})
    assert ok.ok and (ws.root / "a.txt").read_text() == "baz\nbar\nbaz\n"
    assert not reg.call("edit_file", {"path": "a.txt", "old": "", "new": "x"}).ok
    assert not reg.call("edit_file", {"path": "a.txt", "old": "bar", "new": "bar"}).ok
    assert "write_file" in reg.call("edit_file", {"path": "new.txt", "old": "a", "new": "b"}).output


def test_cannot_write_into_git(reg):
    assert not reg.call("write_file", {"path": ".git/hooks/pre-commit", "content": "x"}).ok


def test_list_dir_skips_noise(reg, ws):
    reg.call("write_file", {"path": "src/main.py", "content": "x"})
    (ws.root / "node_modules").mkdir()
    (ws.root / "node_modules" / "junk.js").write_text("x")
    (ws.root / "__pycache__").mkdir()
    out = reg.call("list_dir", {}).output
    assert "src/" in out and "main.py" in out
    assert "node_modules" not in out and "__pycache__" not in out
    assert not reg.call("list_dir", {"path": "nope"}).ok


def test_search(reg):
    reg.call("write_file", {"path": "a.py", "content": "import os\nTODO fix\n"})
    reg.call("write_file", {"path": "b.txt", "content": "todo later\n"})
    out = reg.call("search", {"pattern": "todo", "ignore_case": True}).output
    assert "a.py:2:" in out and "b.txt:1:" in out
    assert reg.call("search", {"pattern": "todo", "ignore_case": True, "glob": "*.py"}).output.count(":") == 2
    assert reg.call("search", {"pattern": "нет такого"}).output == "Совпадений нет."
    assert "регулярное" in reg.call("search", {"pattern": "("}).output
    many = reg.call("search", {"pattern": ".", "max_results": 1}).output
    assert "лимит" in many


SAMPLE = '''"""Модуль."""
import os


class Calc(Base):
    """Калькулятор."""

    def add(self, a: int, b: int = 2) -> int:
        return a + b

    async def run(self):
        pass


def helper(x, *args, **kw):
    """Помощник для всего."""
    return x
'''


def test_repo_map_signatures(reg):
    reg.call("write_file", {"path": "pkg/calc.py", "content": SAMPLE})
    reg.call("write_file", {"path": "broken.py", "content": "def (:\n"})
    reg.call("write_file", {"path": "README.md", "content": "# hi"})
    out = reg.call("repo_map", {}).output
    assert "class Calc(Base):  # Калькулятор." in out
    assert "def add(self, a: int, b: int=2) -> int" in out
    assert "async def run(self)" in out
    assert "def helper(x, *args, **kw)  # Помощник для всего." in out
    assert "синтаксическая ошибка" in out and "README.md" in out
    assert "import os" not in out                 # тела функций и импорты в карту не попадают


def test_repo_map_budget(reg):
    for i in range(30):
        reg.call("write_file", {"path": f"m{i:02d}.py", "content": "def f():\n    pass\n"})
    out = reg.call("repo_map", {"max_chars": 500}).output
    assert "бюджет 500" in out and len(out) < 700


# ---------- исполнители ----------
def test_local_executor_runs_in_workspace(ws):
    ex = LocalExecutor(ws)
    (ws.root / "marker.txt").write_text("x")
    command = "dir && echo err >&2 && exit /b 3" if os.name == "nt" else "ls && echo err >&2; exit 3"
    res = ex.run(command, 10)
    assert res.exit_code == 3 and "marker.txt" in res.stdout and "err" in res.stderr
    text = res.format(10)
    assert "код возврата: 3" in text and "--- stderr ---" in text


def test_local_executor_timeout_kills_children(ws):
    ex = LocalExecutor(ws)
    command = "powershell -NoProfile -Command Start-Sleep 30" if os.name == "nt" else "sleep 30 & sleep 30"
    res = ex.run(command, 1)
    assert res.timed_out and "ТАЙМ-АУТ" in res.format(1)


def test_docker_command_flags(ws):
    ex = DockerExecutor(ws, "img:1", memory="1g", cpus=1.5, allow_network=False)
    cmd = ex.build_command("pytest -q", "n")
    joined = " ".join(cmd)
    assert cmd[:3] == ["docker", "run", "--rm"]
    assert "--network none" in joined and "--cap-drop ALL" in joined
    assert "--memory 1g" in joined and "--cpus 1.5" in joined and "no-new-privileges" in joined
    expected_user = f"{os.getuid()}:{os.getgid()}" if os.name != "nt" else "1000:1000"
    assert f"{ws.root}:/work" in cmd and expected_user in joined
    assert cmd[-4:] == ["img:1", "bash", "-c", "pytest -q"]
    assert "--network" not in " ".join(DockerExecutor(ws, "i", allow_network=True).build_command("x", "n"))


def test_docker_timeout_kills_container(ws, monkeypatch):
    calls = []

    def fake_run(args, **kw):
        calls.append(args)
        if args[1] == "run":
            raise subprocess.TimeoutExpired(args, kw["timeout"], output="частичный вывод".encode())
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(sandbox_mod.subprocess, "run", fake_run)
    res = DockerExecutor(ws, "img").run("sleep 99", 2)
    assert res.timed_out and "частичный вывод" in res.stdout
    assert calls[1][:2] == ["docker", "kill"] and calls[1][2].startswith("agentos-")


def test_docker_missing_image_message(ws, monkeypatch):
    monkeypatch.setattr(sandbox_mod.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(
        a, 125, "", "Unable to find image 'img:1' locally"))
    with pytest.raises(ToolError, match="sandbox build"):
        DockerExecutor(ws, "img:1").run("x", 5)


# ---------- git-снапшоты ----------
def test_snapshots_and_rollback(ws):
    s = Snapshots(ws)
    (ws.root / "a.txt").write_text("v1\n")
    h1 = s.snapshot("шаг 1")
    assert h1 and s.snapshot("ничего не изменилось") is None
    (ws.root / "a.txt").write_text("v2\n")
    (ws.root / "new.txt").write_text("n\n")
    d = s.diff_since(h1)
    assert "+v2" in d and "new.txt" in d
    h2 = s.snapshot("шаг 2")
    assert s.log().splitlines()[0].endswith("шаг 2") and h2 != h1
    (ws.root / "a.txt").write_text("мусор\n")
    (ws.root / "junk.txt").write_text("j")
    s.rollback(h2)
    assert (ws.root / "a.txt").read_text() == "v2\n" and not (ws.root / "junk.txt").exists()
    s.rollback(h1)
    assert (ws.root / "a.txt").read_text() == "v1\n" and not (ws.root / "new.txt").exists()


def test_snapshot_ref_validation(ws):
    s = Snapshots(ws)
    for bad in ("--hard", "main; rm -rf /", "../x"):
        with pytest.raises(ToolError, match="Недопустимая"):
            s.rollback(bad)


# ---------- критерий этапа 2: агент создаёт файл, запускает его и видит результат ----------
@pytest.mark.slow
def test_stage2_end_to_end(tmp_path):
    cfg = Config.model_validate({"roles": {"fast": {"model": "m"}}, "sandbox": {"mode": "local"}})
    reg, _, snaps = build_registry(cfg, tmp_path / "task")
    assert {"run_command", "git_log", "git_diff", "edit_file"} <= set(reg.names())

    assert reg.call("write_file", {"path": "calc.py", "content": "def add(a, b):\n    return a - b\n"}).ok
    assert reg.call("write_file", {"path": "test_calc.py", "content":
                                   "from calc import add\n\ndef test_add():\n    assert add(2, 3) == 5\n"}).ok
    first = snaps.snapshot("черновик")

    executable = f'"{sys.executable}"' if os.name == "nt" else shlex.quote(sys.executable)
    run = reg.call("run_command", {"cmd": f"{executable} -m pytest -q -p no:cacheprovider"})
    assert run.ok and "assert -1 == 5" in run.output          # модель видит провал теста

    assert reg.call("edit_file", {"path": "calc.py", "old": "a - b", "new": "a + b"}).ok
    run = reg.call("run_command", {"cmd": f"{executable} -m pytest -q -p no:cacheprovider"})
    assert "1 passed" in run.output
    assert "+    return a + b" in reg.call("git_diff", {"ref": first}).output
    assert snaps.snapshot("тест зелёный") and "тест зелёный" in reg.call("git_log", {}).output


def test_build_registry_respects_timeout_cap(tmp_path):
    cfg = Config.model_validate({"roles": {"fast": {"model": "m"}},
                                 "sandbox": {"mode": "local", "max_timeout_s": 1}})
    reg, _, _ = build_registry(cfg, tmp_path / "t")
    command = "powershell -NoProfile -Command Start-Sleep 20" if os.name == "nt" else "sleep 20"
    out = reg.call("run_command", {"cmd": command, "timeout_s": 999}).output
    assert "ТАЙМ-АУТ" in out and "через 1 с" in out


def test_env_templates_and_secrets(ws):
    for path in (".env", ".env.local", "src/.env", ".ENV", "src/.ENV.PRIVATE"):
        with pytest.raises(ToolError):
            ws.resolve(path)
    for path in (".env.example", ".env.sample", ".env.template", "src/.ENV.EXAMPLE"):
        assert ws.resolve(path).is_relative_to(ws.root)


def test_planted_git_hook_and_fsmonitor_are_not_executed(tmp_path):
    ws = Workspace(tmp_path / "task")
    snaps = Snapshots(ws)
    snaps.snapshot("первый")
    marker = tmp_path / "HOST_EXECUTED"
    git = ws.root / ".git"
    hook = git / "hooks" / "pre-commit"
    hook.parent.mkdir(parents=True)
    hook.write_text("#!/bin/sh\ntouch " + str(marker) + "\n")
    hook.chmod(0o755)
    (git / "config").write_text("[core]\nfsmonitor = touch " + str(marker) + "\n")
    (ws.root / "a.txt").write_text("x")
    snaps.snapshot("шаг 1")
    assert not marker.exists()
    assert snaps.git_dir != git
    assert ws.root not in snaps.git_dir.parents
    snaps.rollback("HEAD~1")
    assert git.is_dir()
    assert not marker.exists()


@pytest.mark.security
def test_snapshot_diff_does_not_change_project_git_index(tmp_path):
    ws = Workspace(tmp_path / "task")
    subprocess.run(["git", "init", "-q", str(ws.root)], check=True)
    (ws.root / "tracked.txt").write_text("initial", encoding="utf-8")
    subprocess.run(["git", "-C", str(ws.root), "add", "tracked.txt"], check=True)
    before = subprocess.run(["git", "-C", str(ws.root), "diff", "--cached", "--name-only"],
                            capture_output=True, text=True, check=True).stdout
    snapshots = Snapshots(ws)
    snapshots.diff_since()
    after = subprocess.run(["git", "-C", str(ws.root), "diff", "--cached", "--name-only"],
                           capture_output=True, text=True, check=True).stdout
    assert before == after == "tracked.txt\n"
    assert snapshots.git_dir != ws.root / ".git"


def test_stale_pyc_does_not_hide_same_size_edit(tmp_path):
    ws = Workspace(tmp_path / "task")
    module = ws.root / "value.py"
    module.write_text("X = 1\n")
    ex = LocalExecutor(ws)
    executable = f'"{sys.executable}"' if os.name == "nt" else shlex.quote(sys.executable)
    cmd = executable + " -c " + ('"import value; print(value.X)"' if os.name == "nt" else
                           repr("import value; print(value.X)"))
    assert ex.run(cmd, 10).stdout.strip() == "1"
    stamp = module.stat()
    module.write_text("X = 2\n")
    os.utime(module, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
    assert ex.run(cmd, 10).stdout.strip() == "2"
    assert not (ws.root / "__pycache__").exists()


def test_docker_command_is_read_only_without_bytecode(ws):
    args = DockerExecutor(ws, "agentos-sandbox:py").build_command("true", "sample")
    assert "--read-only" in args
    assert "/tmp:rw,exec,nosuid,size=512m" in args
    assert "nofile=1024" in args
    assert "PYTHONDONTWRITEBYTECODE=1" in args
    assert args[args.index("--network") + 1] == "none"


def test_executor_rejects_workspace_with_env_secret(ws):
    (ws.root / ".env").write_text("KEY=hidden")
    with pytest.raises(ToolError, match="Секретный файл"):
        DockerExecutor(ws, "agentos-sandbox:py").run("true", 1)
