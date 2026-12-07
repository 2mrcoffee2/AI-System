"""T18.2: образ agentos-sandbox:dotnet — офлайн-контракт без запуска Docker."""

import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from agentos import cli
from agentos.core import dotnet, stacks
from agentos.tools import DockerExecutor, Workspace
from agentos.tools.sandbox import ExecResult

SANDBOX = Path(__file__).parents[1] / "sandbox"


def test_dotnet_image_is_in_build_all_and_status():
    assert ("agentos-sandbox:dotnet", "Dockerfile.dotnet") in stacks.build_images("agentos-sandbox:py", True)
    assert "agentos-sandbox:dotnet" in stacks.sandbox_images("agentos-sandbox:py")
    assert "dotnet --version && agentos-dotnet selftest" in dict(stacks.image_checks())["agentos-sandbox:dotnet"]


@pytest.mark.security
def test_dotnet_image_uses_only_offline_nuget_source():
    dockerfile = (SANDBOX / "Dockerfile.dotnet").read_text(encoding="utf-8")
    assert dockerfile.startswith("#") and "FROM mcr.microsoft.com/dotnet/sdk:8.0" in dockerfile
    assert "NUGET_PACKAGES=/opt/agentos/nuget" in dockerfile
    config = (SANDBOX / "dotnet" / "NuGet.Config").read_text(encoding="utf-8")
    assert config == dotnet.NUGET_CONFIG
    assert "<clear />" in config and re.findall(r'value="([^"]+)"', config) == ["/opt/agentos/nuget"]
    wrapper = (SANDBOX / "dotnet" / "agentos-dotnet").read_text(encoding="utf-8")
    assert "--configfile /opt/agentos/NuGet.Config" in wrapper
    assert "-warnaserror" in wrapper and "/tmp/agentos-dotnet-src" in wrapper
    assert "nuget.org" not in wrapper + config


def test_reference_project_matches_helpers_and_pinned_packages():
    reference = SANDBOX / "dotnet" / "reference"
    projects = [("Calc", "Calc/Calc.csproj"), ("Calc.Tests", "Calc.Tests/Calc.Tests.csproj"),
                ("Standard", "Standard/Standard.csproj")]
    assert (reference / "Reference.sln").read_text(encoding="utf-8") == dotnet.solution_text(projects)
    pinned = {}
    for project in reference.rglob("*.csproj"):
        for name, version in re.findall(r'PackageReference Include="([^"]+)" Version="([^"]+)"',
                                        project.read_text(encoding="utf-8")):
            pinned[name] = version
    assert pinned == dotnet.PACKAGES
    standard = (reference / "Standard" / "Standard.csproj").read_text(encoding="utf-8")
    assert "<TargetFramework>netstandard2.1</TargetFramework>" in standard and "<LangVersion>9</LangVersion>" in standard


@pytest.mark.security
def test_sandbox_check_runs_dotnet_in_closed_container(tmp_path, monkeypatch, capsys):
    commands = []

    def fake_run(self, cmd, timeout_s):
        commands.append((self.build_command(cmd, "agentos-check"), cmd))
        if "/dev/tcp" in cmd:
            return ExecResult(1, "", "connection refused", False)
        return ExecResult(0, "8.0.404\nAGENTOS-DOTNET: build=ok\nPassed!  - Failed: 0, Passed: 4", "", False)

    monkeypatch.setattr(DockerExecutor, "run", fake_run)
    sb = SimpleNamespace(memory="2g", cpus=2.0)
    status = cli.check_stack_images(Workspace(tmp_path / "w"), sb, require_all=True,
                                    image_exists=lambda image: True)
    assert status == 0
    (check_args, check_cmd), (net_args, net_cmd) = commands
    assert check_cmd == dict(stacks.image_checks())["agentos-sandbox:dotnet"]
    assert "agentos-dotnet selftest" in check_cmd and "agentos-unity-check" in check_cmd
    assert net_cmd == stacks.NETWORK_PROBE
    for args in (check_args, net_args):
        assert args[args.index("--network") + 1] == "none"
        assert "--cap-drop" in args and "ALL" in args and "no-new-privileges" in args
        assert "--pids-limit" in args and "--memory" in args and "--read-only" in args
        assert "agentos-sandbox:dotnet" in args
        assert not any(".env" in part for part in args)
        mount = args[args.index("-v") + 1]
        assert mount.endswith(":/work:ro")
    assert "сеть закрыта" in capsys.readouterr().out


def test_sandbox_check_reports_missing_or_open_network(tmp_path, monkeypatch, capsys):
    sb = SimpleNamespace(memory="2g", cpus=2.0)
    ws = Workspace(tmp_path / "w")
    assert cli.check_stack_images(ws, sb, require_all=False, image_exists=lambda image: False) == 0
    assert cli.check_stack_images(ws, sb, require_all=True, image_exists=lambda image: False) == 1
    assert "agentos sandbox build --all" in capsys.readouterr().out
    monkeypatch.setattr(DockerExecutor, "run", lambda self, cmd, timeout: ExecResult(0, "ok", "", False))
    assert cli.check_stack_images(ws, sb, require_all=True, image_exists=lambda image: True) == 1
    assert "есть выход в сеть" in capsys.readouterr().err
