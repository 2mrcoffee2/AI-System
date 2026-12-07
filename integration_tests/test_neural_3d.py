"""Фикстура провайдера, настоящие доводка и ракурс Blender."""

from pathlib import Path
from threading import Event, Timer

import pytest
from PIL import Image

from agentos.core.config import Config, SandboxCfg
from agentos.core.gpu import GpuCoordinator
from agentos.studios.scene.neural_3d import (
    Image3DProvider,
    NeuralRegistry,
    NeuralRequest,
    ProviderResult,
)
from agentos.studios.scene.neural_runtime import NeuralDocker, RunControl
from agentos.tools.workspace import Workspace

pytestmark = pytest.mark.docker
GLB = Path(__file__).parents[1] / "tests" / "data" / "character_finish" / "character_clean.glb"


class FixtureProvider(Image3DProvider):
    provider_id = "fixture"
    license_component = "Fixture"
    license_version = "1"
    model_files = ("fixture.weights",)

    def run(self, request, *, runtime):
        assert request.reference == "reference.png" and not runtime.allow_network
        with runtime.ws.open_file("raw.glb", "wb") as stream:
            stream.write(GLB.read_bytes())
        return ProviderResult(mesh="raw.glb")


def test_real_finish_and_fidelity(tmp_path):
    weights = tmp_path / "weights"
    weights.mkdir()
    (weights / "fixture.weights").write_bytes(b"fixture")
    local = {"neural_3d": {"providers": {"fixture": {"enabled": True, "model_dir": str(weights)}}}}
    cfg = Config.model_validate({"roles": {}, **local})
    cfg.neural_3d.read_local_enablement(local)
    license_file = tmp_path / "licenses.yaml"
    license_file.write_text("""components:
  - component: Fixture
    version: "1"
    spdx: MIT
    source: fixture
    commercial_ok: "yes"
    verified: true
    checked_on: "2026-12-04"
    notes: fixture
    use: model
""", encoding="utf-8")
    registry = NeuralRegistry([FixtureProvider()], license_path=license_file)
    work = tmp_path / "work"
    work.mkdir()
    Image.new("RGB", (96, 96), "white").save(work / "ref.png")

    request = NeuralRequest(provider="fixture", reference="ref.png", target_triangles=1500)
    report = registry.run(request, work, cfg, GpuCoordinator(tmp_path))
    assert 0 < report["finish"]["after"]["triangles"] <= 1500
    assert 0 <= report["fidelity"]["silhouette_iou"] <= 1
    assert (work / request.request_id / "front.png").is_file()


@pytest.mark.parametrize("user_cancel", [True, False])
def test_cancellable_isolated_docker(tmp_path, user_cancel):
    cancel = Event()
    runtime = NeuralDocker(Workspace(tmp_path), "agentos-sandbox:py", SandboxCfg(), RunControl(12, cancel))
    timer = Timer(.4, cancel.set)
    if user_cancel:
        timer.start()
        try:
            with pytest.raises(InterruptedError):
                runtime.run("sleep 20", 10)
        finally:
            timer.cancel()
    else:
        assert runtime.run("sleep 20", .5).timed_out


def test_vertex_projection_exports_color_and_marks_occlusion(tmp_path):
    import json

    from PIL import ImageDraw

    from agentos.studios.scene.character_finish_tools import (
        CharacterFinishTools,
        FinishSpec,
    )
    from agentos.tools.sandbox import DockerExecutor

    (tmp_path / "mesh.glb").write_bytes(GLB.read_bytes())
    image = Image.new("RGBA", (96, 96))
    ImageDraw.Draw(image).rectangle((18, 3, 78, 92), fill=(210, 60, 20, 255))
    image.save(tmp_path / "reference.png")
    ws = Workspace(tmp_path)
    executor = DockerExecutor(ws, "agentos-sandbox:3d-assets", "2g", 2, False)
    result = CharacterFinishTools(ws, executor).finish(FinishSpec(input="mesh.glb", project_color=True))
    projection = result["color_projection"]
    assert projection["status"] == "approximated"
    assert projection["projected_vertices"] > 0 and projection["filled_vertices"] > 0

    exported = (tmp_path / "finished.glb").read_bytes()
    length = int.from_bytes(exported[12:16], "little")
    document = json.loads(exported[20:20+length])
    assert all("COLOR_0" in primitive["attributes"]
               for mesh in document["meshes"] for primitive in mesh["primitives"])
