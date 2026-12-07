"""T19.11: проверки 3D по отчётам, записанным в контейнере на эталонных сетках (tests/data/meshes)."""

import json
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

import pytest

from agentos.studios.scene import scene_pipeline
from agentos.studios.scene.scene_pipeline import (
    SceneRequirements,
    _geometry_feedback,
    build_scene,
    unavailable_checks,
)
from agentos.studios.scene.scene_tools import MESH_REPORT, InspectMeshArgs, SceneTools
from agentos.tools import DockerExecutor, Workspace

MESHES = Path(__file__).parent / "data" / "meshes"


def report(name):
    return json.loads((MESHES / f"{name}.report.json").read_text(encoding="utf-8"))


def need(**values):
    return SceneRequirements(description="деталь", **values)


def test_recorded_reports_match_reference_geometry():
    plate = report("plate_two_holes")
    assert plate["watertight"] and plate["normals"] == "outward" and plate["genus"] == 2
    assert [(hole["axis"], hole["diameter_mm"], hole["kind"]) for hole in plate["holes"]] == [
        ("Z", 5.0, "through"), ("Z", 8.0, "through")]
    assert plate["wall"]["min_mm"] == pytest.approx(5.0, abs=0.05)
    blind = report("blind_hole")
    assert [(hole["diameter_mm"], hole["kind"]) for hole in blind["holes"]] == [(6.0, "blind")]
    assert blind["wall"]["min_mm"] == pytest.approx(3.0, abs=0.05) and blind["genus"] == 0
    box = report("hollow_box")
    assert box["holes"] == [] and len(box["cavities"]) == 1 and box["shells"] == 2
    assert box["wall"]["min_mm"] == pytest.approx(2.0, abs=0.05)
    assert report("plate_inverted")["normals"] == "inward"
    opened = report("plate_open")
    assert not opened["watertight"] and opened["checks"]["holes"]["status"] == "unavailable"


def test_feedback_accepts_matching_part():
    requirements = need(dimensions_mm=(40, 20, 5), hole_count=2, hole_diameters_mm=[5, 8], min_wall_mm=2)
    assert _geometry_feedback(report("plate_two_holes"), requirements) == []


def test_feedback_names_wrong_holes_thin_walls_and_normals():
    problems = _geometry_feedback(report("plate_two_holes"), need(hole_count=3, hole_diameters_mm=[5, 10]))
    assert any("Отверстий 2, нужно 3" in item for item in problems)
    assert any("Нет отверстия Ø10" in item and "Ø8.0" in item for item in problems)
    assert not any("Ø5" in item and "Нет отверстия" in item for item in problems)
    thin = _geometry_feedback(report("hollow_box"), need(min_wall_mm=3))
    assert thin == ["Стенка тоньше нужного: 2.0 мм при минимуме 3.0 мм"]
    inverted = _geometry_feedback(report("plate_inverted"), need())
    assert inverted == ["Нормали: нормали направлены внутрь: переверните грани"]


def test_unavailable_check_with_requirement_is_a_problem():
    problems = _geometry_feedback(report("plate_open"), need(hole_count=2, min_wall_mm=1))
    assert "Сетка не замкнута" in problems
    assert any(item.startswith("Отверстия не проверены") for item in problems)
    assert any(item.startswith("Толщина стенок не проверена") for item in problems)
    # Без требований недоступная проверка — только строка отчёта, не замечание.
    assert _geometry_feedback(report("plate_open"), need(watertight=False)) == []
    lines = unavailable_checks(report("plate_open")["checks"])
    assert any(line.startswith("отверстия:") for line in lines) and any(line.startswith("нормали:") for line in lines)


@pytest.mark.security
def test_mesh_analysis_runs_only_in_3d_container(tmp_path, monkeypatch):
    ws = Workspace(tmp_path)
    (tmp_path / "part.stl").write_bytes((MESHES / "blind_hole.stl").read_bytes())
    commands = []

    class Recorder(DockerExecutor):
        def run(self, cmd, timeout_s):
            commands.append(cmd)
            return SimpleNamespace(exit_code=0, stdout=json.dumps(report("blind_hole")) + "\n", stderr="",
                                   format=lambda _t: "")

    scene = SceneTools(ws, Recorder(ws, "agentos-sandbox:3d"))
    data = json.loads(scene.inspect(InspectMeshArgs(path="part.stl")))
    assert data["holes"][0]["kind"] == "blind"
    assert commands[0].startswith("python -c ") and commands[0].endswith(" /work/part.stl")
    assert "import trimesh" in MESH_REPORT
    with pytest.raises(Exception, match="agentos-sandbox:3d"):
        SceneTools(ws, DockerExecutor(ws, "agentos-sandbox:py"))
    with pytest.raises(Exception, match="без сети|agentos-sandbox:3d"):
        SceneTools(ws, DockerExecutor(ws, "agentos-sandbox:3d", allow_network=True))
    # Хост скрипт не импортирует: ни один модуль agentos не ссылается на mesh_report как на модуль.
    package = Path(scene_pipeline.__file__).parent
    for path in package.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert "import mesh_report" not in text and "from .mesh_report" not in text, path


def test_build_scene_reports_checks_and_unavailable_vision(tmp_path, monkeypatch):
    monkeypatch.setattr(scene_pipeline, "vision_available", lambda router: False)

    class Service:
        def __init__(self, router, data_dir):
            self.store = SimpleNamespace(task=lambda _task: {"status": "done"})

        def run(self, *args, workspace, **kwargs):
            (workspace / "model.scad").write_bytes(b"cube(1);\n")
            return "t"

    monkeypatch.setattr(scene_pipeline.SceneTools, "render",
                        lambda self, args: json.dumps({"path": f"_renders/model.{args.format}"}))
    monkeypatch.setattr(scene_pipeline.SceneTools, "inspect",
                        lambda self, args: json.dumps(report("plate_two_holes")))
    monkeypatch.setattr(scene_pipeline.ModelManager, "switch", lambda self, role: None)
    router = SimpleNamespace(cfg=SimpleNamespace(sandbox=SimpleNamespace(memory="1g", cpus=1.0), roles={}))
    result = build_scene(need(hole_count=2, hole_diameters_mm=[5, 8]), router, tmp_path / "d", tmp_path / "w",
                         service_factory=Service)
    assert result.status == "geometry_only" and result.geometry["genus"] == 2
    assert result.checks["holes"]["status"] == "ok" and result.checks["vision"]["status"] == "unavailable"
    assert unavailable_checks(result.checks) == ["визуальная проверка: визуальная модель не установлена: ollama pull qwen3-vl:4b"]


def test_hole_tolerance_is_measured_in_millimetres():
    part = report("plate_two_holes")
    strict = need(hole_count=2, hole_diameters_mm=[5.15, 8.0], hole_tolerance_mm=0.1)
    relaxed = need(hole_count=2, hole_diameters_mm=[5.15, 8.0], hole_tolerance_mm=0.2)
    assert any("допуск ±0.1" in line for line in _geometry_feedback(part, strict))
    assert _geometry_feedback(part, relaxed) == []
    assert _geometry_feedback(part, need(hole_count=2, hole_diameter_mm=5))


def test_blender_checks_generated_script_in_blender_and_keeps_child_id(tmp_path, monkeypatch):
    monkeypatch.setattr(scene_pipeline, "vision_available", lambda router: False)
    monkeypatch.setattr(scene_pipeline.ModelManager, "switch", lambda self, role: None)
    router = SimpleNamespace(cfg=SimpleNamespace(sandbox=SimpleNamespace(memory="1g", cpus=1.0)))

    class Service:
        def __init__(self, router, data_dir):
            self.store = SimpleNamespace(task=lambda _task: {"status": "verify_failed"})

        def run(self, request, *, verify, stack, executor_factory, **options):
            assert "bpy" in request
            assert options["criteria"] == "model.py настраивает объекты и камеру сцены Blender через bpy"
            assert verify.startswith("test -s model.py && blender --background --threads 2 --python-exit-code 1 --python model.py")
            assert "assert bpy.context.scene.camera" in verify
            assert stack.name == "3d" and stack.review == "none"
            executor = executor_factory(Workspace(options["workspace"]))
            assert executor.image == "agentos-sandbox:3d" and not executor.allow_network
            return "child"

    result = build_scene(need(), router, tmp_path / "data", tmp_path / "work",
                         backend="blender", service_factory=Service)
    assert result.status == "agent_failed"
    assert result.failure["child_id"] == "child"
    assert result.failure["stage"] == "model" and result.failure["attempt"] == 1


def test_blender_render_requires_successful_python_exit(tmp_path):
    from agentos.studios.scene.scene_tools import RenderSceneArgs
    from agentos.tools.base import ToolError
    from agentos.tools.sandbox import ExecResult

    ws = Workspace(tmp_path)
    (ws.root / "model.py").write_text("raise RuntimeError()", encoding="utf-8")

    class Recorder(DockerExecutor):
        def run(self, command, timeout_s):
            assert "--python-exit-code 1" in command
            assert "/opt/agentos/render_blender.py -- /work/model.py /work/_renders/model.stl" in command
            (ws.root / "_renders/model.stl").touch()
            return ExecResult(exit_code=1, stdout="", stderr="RuntimeError", timed_out=False)

    scene = SceneTools(ws, Recorder(ws, "agentos-sandbox:3d"))
    with pytest.raises(ToolError, match="RuntimeError"):
        scene.render(RenderSceneArgs(script="model.py", backend="blender", format="stl"))


def test_dark_frame_with_outline_is_assessable(tmp_path):
    from PIL import Image, ImageDraw

    assert not scene_pipeline.preview_has_contrast(b"invalid PNG")
    path = tmp_path / "preview.png"
    frame = Image.new("RGB", (96, 96), (5, 8, 12))
    frame.save(path)
    router = SimpleNamespace(chat=lambda *args, **kwargs: pytest.fail("Нечитаемый кадр отправлен модели"))
    verdict = scene_pipeline.review_image(path, need(), router)
    assert not verdict.assessable and not verdict.missing_features
    assert verdict.explanation == "Объект неразличим на превью"

    ImageDraw.Draw(frame).ellipse((22, 22, 74, 74), fill=(20, 26, 32))
    frame.save(path)
    assert scene_pipeline.preview_has_contrast(path.read_bytes())


@pytest.mark.parametrize("vision_rejects", [False, True])
def test_blender_reframes_before_retrying_geometry(tmp_path, monkeypatch, vision_rejects):
    from hashlib import sha256

    from PIL import Image, ImageDraw

    calls, evidence, stages = [], [], []

    class Service:
        def __init__(self, router, data_dir):
            self.store = SimpleNamespace(task=lambda _task: {"status": "done"})

        def run(self, *args, **kwargs):
            calls.append("generate")
            return "child"

    def write_frame(path, *, contrast):
        frame = Image.new("RGB", (96, 96), (12, 12, 12))
        if contrast:
            ImageDraw.Draw(frame).ellipse((20, 20, 76, 76), fill=(40, 40, 40))
        frame.save(path)

    def render(scene, args):
        path = f"model.{args.format}"
        if args.format == "png":
            write_frame(scene.ws.resolve(path), contrast=vision_rejects)
        return json.dumps({"path": path})

    def reframe(scene, mesh):
        assert mesh == "model.stl"
        calls.append("reframe")
        write_frame(scene.ws.resolve("recovered.png"), contrast=True)
        return "recovered.png"

    def chat(*args, **kwargs):
        calls.append("vision")
        if vision_rejects and calls == ["generate", "vision"]:
            return SimpleNamespace(parsed=scene_pipeline.VisualReview(
                passed=False, assessable=False, missing_features=["догадка"]))
        return SimpleNamespace(parsed=scene_pipeline.VisualReview(passed=True))

    monkeypatch.setattr(scene_pipeline.SceneTools, "render", render)
    monkeypatch.setattr(scene_pipeline.SceneTools, "inspect", lambda *args: json.dumps(report("plate_two_holes")))
    monkeypatch.setattr(scene_pipeline.SceneTools, "preview_mesh", reframe)
    monkeypatch.setattr(scene_pipeline.ModelManager, "switch", lambda *args: None)
    router = SimpleNamespace(cfg=SimpleNamespace(sandbox=SimpleNamespace(memory="1g", cpus=1),
                                                  roles={"vision": object()}), chat=chat)
    result = build_scene(need(), router, tmp_path / "db", tmp_path / "work", backend="blender",
                         service_factory=Service, on_stage=lambda *stage: stages.append(stage),
                         on_preview=lambda *item: evidence.append(item))
    assert result.status == "done" and result.image == "recovered.png"
    assert result.feedback == "" and result.checks["preview"]["status"] == "ok"
    assert calls == ["generate", *(["vision"] if vision_rejects else []), "reframe", "vision"]
    assert ("reframe", 1) in stages
    assert evidence[-1] == (1, "recovered.png", sha256((result.workspace / result.image).read_bytes()).hexdigest())


def test_control_preview_uses_only_exported_mesh_in_docker(tmp_path):
    from shlex import split

    ws = Workspace(tmp_path)
    (tmp_path / "part.stl").touch()

    class Recorder(DockerExecutor):
        def run(self, cmd, timeout_s):
            args = split(cmd)
            assert "--python-exit-code" in args
            assert "wm.stl_import" in args[args.index("--python-expr") + 1]
            assert args[-2:] == ["/work/part.stl", "/work/_renders/mesh-preview.png"]
            (self.ws.root / "_renders/mesh-preview.png").touch()
            return SimpleNamespace(exit_code=0, timed_out=False)

    assert SceneTools(ws, Recorder(ws, "agentos-sandbox:3d")).preview_mesh("part.stl") == "_renders/mesh-preview.png"


@pytest.mark.parametrize("stale_digest", [False, True])
def test_openscad_compilation_is_reused_only_for_matching_source(tmp_path, monkeypatch, stale_digest):
    monkeypatch.setattr(scene_pipeline.ModelManager, "switch", lambda *_: None)
    router = SimpleNamespace(cfg=SimpleNamespace(sandbox=SimpleNamespace(memory="1g", cpus=1), roles={}))
    calls = []
    source = b"// bytes\r\ncube(1);\r\n"

    class Service:
        def __init__(self, *_):
            self.store = SimpleNamespace(task=lambda _: {"status": "done"})

        def run(self, _request, *, workspace, verify, stack, criteria, **options):
            assert "openscad --hardwarnings --export-format binstl -o _renders/model.stl model.scad" in verify
            assert stack.name == "openscad" and criteria
            assert not options["executor_factory"](Workspace(workspace)).allow_network
            (workspace / "_renders/model.stl").write_bytes(b"compiled mesh")
            (workspace / "model.scad").write_bytes(source)
            digest = sha256(b"old" if stale_digest else source).hexdigest()
            (workspace / scene_pipeline.OPENSCAD_DIGEST).write_text(f"{digest}  model.scad\n", encoding="ascii")
            return "test-child"

    def render(scene, args):
        calls.append(args.format)
        assert (scene.ws.root / args.script).read_bytes() == source
        if args.format == "stl":
            (scene.ws.root / "_renders/model.stl").write_bytes(b"recompiled mesh")
        return json.dumps({"path": f"_renders/model.{args.format}"})

    def inspect(scene, args):
        assert scene.ws.resolve(args.path).read_bytes() == (b"recompiled mesh" if stale_digest else b"compiled mesh")
        return json.dumps(report("plate_two_holes"))

    monkeypatch.setattr(scene_pipeline.SceneTools, "render", render)
    monkeypatch.setattr(scene_pipeline.SceneTools, "inspect", inspect)
    result = build_scene(need(), router, tmp_path / "db", tmp_path / "work", service_factory=Service)
    assert result.status == "geometry_only" and result.mesh == "_renders/model.stl"
    assert calls == (["stl", "png"] if stale_digest else ["png"])
    assert result.source == source


def test_photo_review_requires_matching_arrangement_and_proportions(tmp_path):
    from PIL import Image, ImageDraw

    image = Image.new("RGB", (96, 96), "white")
    ImageDraw.Draw(image).rectangle((15, 20, 75, 85), fill="black")
    preview = tmp_path / "preview.png"
    image.save(preview)
    reference = image.copy()
    ImageDraw.Draw(reference).rectangle((15, 20, 75, 85), fill="blue")
    reference_path = tmp_path / "reference.png"
    reference.save(reference_path)
    encoded = []

    def chat(_role, messages, *, schema, **options):
        import base64

        assert schema is scene_pipeline.PhotoVisualReview
        assert len(messages[0]["images"]) == 1
        assert options["num_predict"] == scene_pipeline.PHOTO_REVIEW_TOKEN_BUDGET
        encoded.append(base64.b64decode(messages[0]["images"][0]))
        return SimpleNamespace(parsed=schema(passed=True, arrangement_matches=True, proportions_match=False,
                                             explanation="Высота предметов не совпадает"))

    from hashlib import sha256

    evidence = []
    (tmp_path / "_renders").mkdir()
    router = SimpleNamespace(cfg=SimpleNamespace(roles={"vision": object()}), chat=chat)
    result = scene_pipeline.assess_preview(
        Workspace(tmp_path), preview.name, need(), router, None, True, None,
        lambda *record: evidence.append(record), 1, reference_path.read_bytes(),
    )
    delivered = tmp_path / "_renders/vision-attempt-1.png"
    assert delivered.read_bytes() == encoded[0]
    assert evidence == [(1, "_renders/vision-attempt-1.png", sha256(encoded[0]).hexdigest())]
    with Image.open(delivered) as frame:
        assert frame.size == (656, 272)
        assert frame.getpixel((160, 130)) == (0, 0, 0)
        assert frame.getpixel((496, 130)) == (0, 0, 255)
    assert result.assessable and not result.passed
    assert "Высота" in result.explanation


def test_openscad_keeps_candidate_without_regeneration_on_vision_error(tmp_path, monkeypatch):
    from agentos.core.router import StructuredOutputError

    monkeypatch.setattr(scene_pipeline.ModelManager, "switch", lambda *_: None)
    monkeypatch.setattr(scene_pipeline, "vision_available", lambda _: True)
    router = SimpleNamespace(cfg=SimpleNamespace(sandbox=SimpleNamespace(memory="1g", cpus=1), roles={}))
    attempts = []
    checks = []

    class Service:
        def __init__(self, *_):
            self.store = SimpleNamespace(task=lambda _: {"status": "done"})

        def run(self, _request, *, workspace, **_options):
            attempts.append(workspace)
            (workspace / "model.scad").write_bytes(b"cube(1);\n")
            (workspace / "_renders/model.stl").touch()
            return "test-child"

    def fail_review(*_args):
        raise StructuredOutputError("Модель остановилась до ответа")

    monkeypatch.setattr(scene_pipeline.SceneTools, "render",
                        lambda _, args: json.dumps({"path": f"_renders/model.{args.format}"}))
    monkeypatch.setattr(scene_pipeline.SceneTools, "inspect", lambda *_: json.dumps(report("plate_two_holes")))
    monkeypatch.setattr(scene_pipeline, "assess_preview", fail_review)
    result = build_scene(need(), router, tmp_path / "db", tmp_path / "work", service_factory=Service,
                         reference=b"reference", on_check=lambda *args: checks.append(args))
    assert len(attempts) == 1
    assert (result.status, result.mesh, result.image) == (
        "review_failed", "_renders/model.stl", "_renders/model.png")
    assert result.failure["stage"] == "vision"
    assert result.checks["vision"]["status"] == "unavailable"
    assert result.source is None
    assert checks[-1] == ("visual", 1, result.checks["vision"])
