"""T18.2: живой контракт образа agentos-sandbox:dotnet (нужен собранный образ)."""

import subprocess

import pytest

from agentos.core.stacks import NETWORK_PROBE
from agentos.tools import DockerExecutor, Workspace

pytestmark = pytest.mark.docker
IMAGE = "agentos-sandbox:dotnet"


@pytest.fixture(scope="module", autouse=True)
def image_built():
    found = subprocess.run(["docker", "image", "inspect", IMAGE], capture_output=True, check=False)
    if found.returncode:
        pytest.fail(f"Образ {IMAGE} не собран: agentos sandbox build --all")


def test_dotnet_version_offline_and_reference_project(tmp_path):
    executor = DockerExecutor(Workspace(tmp_path / "work"), IMAGE, read_only_workspace=True)
    version = executor.run("dotnet --version", 120)
    assert version.exit_code == 0 and version.stdout.strip().startswith("8.")
    assert executor.run(NETWORK_PROBE, 30).exit_code != 0
    selftest = executor.run("agentos-dotnet selftest", 600)
    output = selftest.stdout + selftest.stderr
    assert selftest.exit_code == 0, output[-3000:]
    assert "AGENTOS-DOTNET: build=ok" in output and "AGENTOS-DOTNET: test=ok" in output
    assert "Passed!" in output


def test_missing_package_fails_without_network(tmp_path):
    ws = Workspace(tmp_path / "work")
    with ws.open_file("Lib.csproj", "w") as stream:
        stream.write('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>net8.0</TargetFramework>'
                     '</PropertyGroup><ItemGroup><PackageReference Include="Newtonsoft.Json" Version="13.0.3" />'
                     '</ItemGroup></Project>')
    result = DockerExecutor(ws, IMAGE, read_only_workspace=True).run("agentos-dotnet build", 300)
    assert result.exit_code != 0
    assert "restore=failed" in result.stdout
    assert not (ws.root / "obj").exists()
