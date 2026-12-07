"""T18.4: компиляция Unity-скриптов в agentos-sandbox:dotnet без Unity (нужен собранный образ)."""

import subprocess

import pytest

from agentos.core import stacks, unity
from agentos.tools import DockerExecutor, Workspace

pytestmark = pytest.mark.docker
IMAGE = "agentos-sandbox:dotnet"

GOOD = """using UnityEngine;

namespace Game
{
    [RequireComponent(typeof(Rigidbody))]
    public sealed class Jumper : MonoBehaviour
    {
        [SerializeField, Min(0f)] private float force = 5f;
        private Rigidbody body;

        private void Awake() => body = GetComponent<Rigidbody>();

        private void Update()
        {
            if (Input.GetKeyDown(KeyCode.Space))
            {
                body.AddForce(Vector3.up * force, ForceMode.Impulse);
                Debug.Log($"Прыжок в {Time.time}");
            }
        }
    }
}
"""
BAD = GOOD.replace("Rigidbody body;", "Rigidbdy body;").replace("ForceMode.Impulse", "ForceMode.Jump")


@pytest.fixture(scope="module", autouse=True)
def image_built():
    if subprocess.run(["docker", "image", "inspect", IMAGE], capture_output=True, check=False).returncode:
        pytest.fail(f"Образ {IMAGE} не собран: agentos sandbox build --all")


def project(tmp_path, source, editor=False):
    ws = Workspace(tmp_path / "work")
    (ws.root / "Assets" / "Scripts" / "Editor").mkdir(parents=True)
    with ws.open_file("Assets/Scripts/Jumper.cs", "w") as stream:
        stream.write(source)
    if editor:
        with ws.open_file("Assets/Scripts/Editor/Tool.cs", "w") as stream:
            stream.write("using UnityEditor;\npublic class Tool : Editor {}\n")
    return ws


def test_correct_script_compiles_on_stubs(tmp_path):
    ws = project(tmp_path, GOOD, editor=True)
    result = DockerExecutor(ws, IMAGE, read_only_workspace=True).run("agentos-unity-check", 300)
    output = result.stdout + result.stderr
    assert result.exit_code == 0, output[-3000:]
    assert "AGENTOS-UNITY: references=stubs" in output and "compile=ok" in output
    assert "Поведение в игре не проверялось" in output and "excluded=1" in output
    assert not (ws.root / "obj").exists() and not list(ws.root.rglob("*.meta"))


def test_incorrect_script_reports_short_errors(tmp_path):
    result = DockerExecutor(project(tmp_path, BAD), IMAGE, read_only_workspace=True).run("agentos-unity-check", 300)
    output = result.stdout + result.stderr
    assert result.exit_code != 0 and "compile=failed" in output
    feedback = stacks.failure_feedback(stacks.get("unity"), output)
    assert "Assets/Scripts/Jumper.cs:9:17 CS0246" in feedback and "Rigidbdy" in feedback
    assert "/tmp/agentos-unity-src" not in feedback


@pytest.mark.security
def test_managed_dir_is_used_read_only(tmp_path):
    managed = tmp_path / "Managed" / "UnityEngine"
    managed.mkdir(parents=True)
    dll = subprocess.run(["docker", "run", "--rm", "--network", "none", IMAGE, "cat",
                          "/opt/agentos/unity/stubs/UnityEngine.dll"], capture_output=True, check=True).stdout
    (managed / "UnityEngine.dll").write_bytes(dll)
    references = unity.References("unity", "test", managed, True)
    executor = DockerExecutor(project(tmp_path, GOOD), IMAGE, read_only_workspace=True,
                              readonly_mounts=unity.mounts(references))
    result = executor.run("agentos-unity-check", 300)
    assert result.exit_code == 0, (result.stdout + result.stderr)[-3000:]
    assert "AGENTOS-UNITY: references=unity" in result.stdout
    write = executor.run("touch /unity-managed/probe.dll", 30)
    assert write.exit_code != 0 and not (managed / "probe.dll").exists()
