"""3D Studio: сборка сцен и маршруты /scene/*.

Перенесено из panel_media.py без правок логики: 3D заморожено.
"""

import hashlib
import json
import os
import re
from contextlib import suppress
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from pydantic import ValidationError

from ..core.bitmaps import MAX_UPLOAD, decode_bitmap
from ..core.paths import ProjectPathError
from ..core.router import AgentOSError, Router
from ..studios.scene.cc0_body import cc0_available
from ..studios.scene.character_kit import KIT_FILES, edit_sheet, prepare_kit, render_kit
from ..studios.scene.kit_review import rank_kit, review_kit
from ..studios.scene.licenses import load_registry, violation
from ..studios.scene.model_versions import assign as assign_scene_version
from ..studios.scene.model_versions import details as scene_version
from ..studios.scene.model_versions import proposal as scene_name
from ..studios.scene.neural_3d import NEURAL_PROVIDERS, NeuralRequest
from ..studios.scene.neural_rank import neural_score
from ..studios.scene.part_forge import (
    LIBRARY_DIR,
    approve,
    audit_timestamp,
    generate_candidate,
)
from ..studios.scene.photo_scene import describe_photo
from ..studios.scene.print_scene import inspect_print
from ..studios.scene.print_templates import PRINT_DESIGNS
from ..studios.scene.prop_scene import PROP_FILES, prepare_prop, render_prop
from ..studios.scene.scene_asset import (
    ASSET_FILES,
    build_asset_spec,
    quality_state,
    render_asset,
    report_with_quality,
    scene_route,
)
from ..studios.scene.scene_coverage import requested_features
from ..studios.scene.scene_diagnostics import (
    archived_model_failure,
    recorded_blender_failure,
    recorded_openscad_failure,
    scene_failure,
)
from ..studios.scene.scene_pipeline import (
    SceneRequirements,
    build_scene,
    hole_feedback,
    review_image,
    unavailable_checks,
)
from ..studios.scene.scene_source import SCAD_NAME, legacy_scad, source_files
from ..studios.scene.scene_studio import (
    ProductRequest,
    candidate,
    candidate_jobs,
    owner_quality,
    prepare_product,
    variant_rows,
    vary_legacy,
)
from ..studios.scene.scene_templates import (
    PLATE_ID,
    TEMPLATE_VERSION,
    VERSIONS,
    TemplateChanges,
    TemplateStart,
    catalog,
    plate_from_dimensions,
    render_organizer,
    supported,
    template_record,
)
from ..studios.scene.scene_tools import ASSET_IMAGE
from ..tools.base import ToolError
from ..tools.workspace import Workspace
from .media_common import (
    EXPORT_LIMIT,
    SCENE_IMAGE,
    ForgeApproval,
    ForgeRequest,
    NeuralSceneInput,
    SceneInput,
    SceneRating,
    docker_image_available,
    installed_roles,
    local_ollama,
    media_input,
    project_lookup,
    scene_image_available,
)


class SceneMedia:
    """Методы сборки 3D-сцен. Подмешивается в PanelMedia поверх MediaCommon."""

    def prepare_version(self, task, job, artifacts, stage, cancel):
        with self.worker.store.connection() as db:
            version = scene_version(db, task["id"])
        if not version or version["folder"]:
            return
        stage("scene_naming")
        router = self.worker.router
        if local_ollama(router):
            with self.worker.gpu.model_work(cancel=cancel):
                title = scene_name(router, task["request"])
        else:
            from ..studios.scene.model_versions import safe_title
            title = safe_title(" ".join(task["request"].split()[:5])) or "3D Model"
        with self.managed.directory(job["windows_path"], "3d", create=True) as fd:
            existing = os.listdir(fd)
        with self.worker.store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            assign_scene_version(db, task["id"], title, existing)

    def neural_review(self, output, prompt, reference, cancel):
        router = self.worker.router
        role = router.cfg.roles.get("vision")
        if not local_ollama(router) or not role or role.model != "qwen3-vl:4b":
            return {"status": "unavailable"}
        try:
            entry = next((entry for entry in load_registry() if entry.component == "Ollama qwen3-vl"
                          and entry.version == "4b (a1b29c246319)" and entry.use == "model"
                          and not violation(entry, "commercial")), None)
            if entry is None:
                return {"status": "unavailable"}
            cfg = router.cfg.model_copy(deep=True)
            cfg.cloud.enabled = False
            cfg.ollama.timeout_s = min(cfg.ollama.timeout_s, 30)
            with self.worker.gpu.model_work(cancel=cancel), httpx.Client(trust_env=False) as client:
                inventory = client.get(cfg.ollama.base_url.rstrip("/") + "/api/tags", timeout=2)
                inventory.raise_for_status()
                if not any(item.get("name") == role.model and str(item.get("digest")).startswith("a1b29c246319")
                           for item in inventory.json()["models"]):
                    return {"status": "unavailable"}
                review = review_image(output.resolve("front.png"), SceneRequirements(description=prompt),
                                      Router(cfg, client), reference=reference)
            if review.assessable:
                return {"status": "assessed", "score": 5 if review.passed else 1,
                        "detail": review.explanation}
        except (AgentOSError, ToolError, OSError, ValueError, TypeError, KeyError, httpx.HTTPError):
            pass
        return {"status": "unavailable"}

    def scene(self, task, job, reference, artifacts, stage, cancel):
        router = self.worker.router
        if provider := job.get("neural_provider"):
            work = Workspace(artifacts.root.parent / "neural")
            with work.open_file("reference.png", "wb") as stream:
                stream.write(reference)
            request = NeuralRequest(provider=provider, reference="reference.png", seed=job["asset_seed"],
                                    rig=job["rig"])
            report = NEURAL_PROVIDERS.run(
                request, work.root, router.cfg, self.worker.gpu, cancel=cancel,
                progress=lambda name, percent: stage("neural_" + name, percent),
            )
            output = Workspace(work.resolve(request.request_id))
            files = ["model.glb", "model.blend", "front.png", "scene-report.json"]
            for original, target in (("finished.glb", "model.glb"), ("finished.blend", "model.blend")):
                output.resolve(original).rename(output.resolve(target, writable=True))
            after = report["finish"]["after"]
            report["validity"] = {"checks": {"watertight": after["watertight"], "single_shell": after["shells"] == 1}}
            report["validity"]["status"] = "passed" if all(report["validity"]["checks"].values()) else "failed"
            report["critic"] = self.neural_review(output, task["request"], reference, cancel)
            report["ranking"] = neural_score(report)
            with output.open_file("scene-report.json", "w") as stream:
                json.dump(report, stream, ensure_ascii=False)
            usage = {key: report[key] for key in ("profile", "commercial_ok", "license_reasons") if key in report}
            if job.get("personal_only"):
                usage.update(profile="personal", commercial_ok=False,
                             license_reasons=list(dict.fromkeys(usage.get("license_reasons", []) + job["personal_only"])))
            if usage:
                files.append("scene-manifest.json")
                report.update(usage, files=files)
                for filename, data in (("scene-report.json", report), ("scene-manifest.json", usage | {"files": files})):
                    with output.open_file(filename, "w") as stream:
                        json.dump(data, stream, ensure_ascii=False)
            result = self.prepare_asset_result(task, job, reference, artifacts, stage, output, report, files)
            return result | {"ranking": report["ranking"]} | usage
        if product := job.get("product_source"):
            origin = self.worker.store.task(product)
            if origin["project_id"] != task["project_id"] or origin["kind"] != "scene" or origin["status"] != "done":
                raise ToolError("Исходная модель недоступна в этом проекте.")
            if reason := self.sale_restriction(product):
                raise ToolError(reason)
            settings = ProductRequest.model_validate(job["product_settings"])
            artifact = "model.glb" if settings.action == "figurine" else "model.stl"
            self.artifact(product, artifact)
            source = self.read_artifact(product, artifact, EXPORT_LIMIT)
            return prepare_product(artifacts, source, settings.action, settings, router.cfg, stage)
        if "template" in job:
            result = render_organizer(job["template"], artifacts.root.parent / "scene-work", router.cfg.sandbox, stage)
            self.event(task["id"], "scene_geometry", {"status": "ok", "attempt": 1})
            prepared = self.prepare_scene_result(result, artifacts, stage, "openscad")
            if job["template"]["id"] in PRINT_DESIGNS:
                stage("geometry", 1)
                printed = inspect_print(artifacts, "model.stl", router.cfg.sandbox, router.cfg.print)
                prepared["print"] = printed["print"]
                prepared["files"].append("print-report.json")
                if printed["3mf"]:
                    prepared["files"].append(printed["3mf"])
            return {**prepared, "route": job.get("route")}
        kit = job.get("asset") == "character" and job.get("character_engine") == "kit"
        if job.get("prop_catalog"):
            return self.prop_scene(task, job, reference, artifacts, stage, cancel)
        if kit:
            return self.kit_scene(task, job, reference, artifacts, stage, cancel)
        if not local_ollama(router) or not scene_image_available():
            raise RuntimeError("Требуются локальная Ollama и Docker-образ 3D")
        cfg = router.cfg.model_copy(deep=True)
        cfg.cloud.enabled = False
        def on_wait(reason):
            self.event(task["id"], "stage", {"stage": "gpu_wait", "reason": reason})

        with self.worker.gpu.model_work(on_wait=on_wait, cancel=cancel), httpx.Client(trust_env=False) as client:
            routed = Router(cfg, client)
            if not job.get("asset"):
                return self.render_scene(task, job, reference, artifacts, stage, cancel, routed)
            spec, observation, model = build_asset_spec(
                task["request"], job["features"], reference, job["asset"], routed, stage,
                lambda photo: self.event(task["id"], "scene_photo", {
                    "status": "ok", "description": photo.silhouette, "observation": photo.model_dump()}))
            requested = requested_features(task["request"], job["features"], routed)
        spec = vary_legacy(spec, job, task["request"])
        data = {"spec": spec.model_dump(), "prompt": task["request"], "features": job["features"], "provider": "blender-procedural",
                "interpreter": model, "reference": observation.model_dump() if observation else None,
                "requested_features": requested,
                "reference_sha256": hashlib.sha256(reference).hexdigest() if reference else None}
        self.event(task["id"], "scene_spec", data)
        work, report = render_asset(artifacts.root.parent / "scene-work", cfg.sandbox, stage, data, reference)
        files = [*ASSET_FILES, *(["pose.png"] if spec.rigged else [])]
        return self.prepare_asset_result(task, job, reference, artifacts, stage, work, report, files)

    def kit_scene(self, task, job, reference, artifacts, stage, cancel):
        router = self.worker.router
        cfg = router.cfg.model_copy(deep=True)
        cfg.cloud.enabled = False
        if job.get("edited_spec"):
            data = {"provider": "blender-kit", "spec": job["edited_spec"], "prompt": task["request"],
                    "features": [], "requested_features": [], "negative_constraints": [], "reference": None,
                    "reference_sha256": None, "interpreter": "edit-rules", "interpreter_fallback": None}
        elif local_ollama(router):
            with self.worker.gpu.model_work(cancel=cancel), httpx.Client(trust_env=False) as client:
                data = prepare_kit(task["request"], job["features"], reference, Router(cfg, client), stage,
                                   lambda photo: self.event(task["id"], "scene_photo", {
                                       "status": "ok", "description": photo.silhouette,
                                       "observation": photo.model_dump(),
                                   }))
        elif reference:
            raise ToolError("Для анализа референса требуется локальная Ollama и роль vision.")
        else:
            data = prepare_kit(task["request"], job["features"], None, None, stage)
        if not job.get("edited_spec") and job.get("asset_style"):
            data["spec"]["body"]["style"] = job["asset_style"]
        if not job.get("edited_spec") and job.get("body_base") == "makehuman":
            body = data["spec"]["body"]
            data["spec"]["cc0_preset"] = ("child" if body["species"] == "child" else
                                          "female" if body["build"] == "feminine" else "male")
        if not job.get("edited_spec") and (seed := job.get("asset_seed")) is not None:
            data["spec"]["seed"] = seed
            if not data["spec"]["body"].get("chunky") and not re.search(
                    r"head|limb|голов|пропорц", task["request"], re.IGNORECASE):
                data["spec"]["body"]["head_scale"] = .96 + (seed % 13) / 100
        self.event(task["id"], "scene_spec", data)
        work, report = render_kit(artifacts.root.parent / "scene-work", cfg.sandbox, stage, data, reference,
                                  cc0_body_dir=cfg.cc0_body_dir,
                                  parts_library=self.worker.data_dir / "part-forge" / LIBRARY_DIR)
        report["kit_review"] = {"status": "not_configured"}
        if local_ollama(router) and cfg.roles.get("vision") and cfg.roles["vision"].model == "qwen3-vl:4b":
            stage("vision", 1)
            with self.worker.gpu.model_work(cancel=cancel), httpx.Client(trust_env=False) as client:
                report["kit_review"] = review_kit(work, report, Router(cfg, client), client)
        if report["kit_review"]["status"] == "not_configured":
            report["kit_review"]["detail"] = "Не настроено на этой машине: нужна локальная qwen3-vl:4b (a1b29c246319)."
        report["ranking"] = rank_kit(report)
        with work.open_file("scene-report.json", "w") as stream:
            json.dump(report, stream, ensure_ascii=False)
        result = self.prepare_asset_result(task, job, reference, artifacts, stage, work, report, list(KIT_FILES))
        return result | {"ranking": report["ranking"], "kit_review": report["kit_review"]}

    def prop_scene(self, task, job, reference, artifacts, stage, cancel):
        router = self.worker.router
        cfg = router.cfg.model_copy(deep=True)
        cfg.cloud.enabled = False
        options = {"dimensions_mm": job.get("dimensions_mm"), "preset": job["prop_preset"], "reference": reference}
        options.update(style=job.get("asset_style"), seed=job.get("asset_seed"))
        prompt, features = task["request"], job["features"]
        if local_ollama(router):
            with self.worker.gpu.model_work(cancel=cancel), httpx.Client(trust_env=False) as client:
                data = prepare_prop(prompt, features, Router(cfg, client), stage, **options)
        elif reference:
            raise ToolError("Для анализа референса нужна локальная роль vision.")
        else:
            data = prepare_prop(prompt, features, None, stage, **options)
        work, report = render_prop(artifacts.root.parent / "scene-work", cfg.sandbox, stage, data)
        return self.prepare_asset_result(task, job, reference, artifacts, stage, work, report, list(PROP_FILES))

    def prepare_asset_result(self, task, job, reference, artifacts, stage, work, report, files):
        stage("prepare_result", 1)
        for name in files:
            with work.open_file(name, "rb") as stream:
                content = stream.read(EXPORT_LIMIT + 1)
            if not content or len(content) > EXPORT_LIMIT:
                raise ToolError("Файл Blender пуст или превышает лимит экспорта.")
            if name.endswith(".png"):
                content = decode_bitmap(content, "image/png")
            if name == "scene-report.json":
                # F3.2: в сам отчёт рядом с измерениями валидности кладём поле качества.
                content = json.dumps(report_with_quality(json.loads(content)),
                                     ensure_ascii=False).encode("utf-8")
            with artifacts.open_file(name, "wb") as stream:
                stream.write(content)
        if reference:
            with artifacts.open_file("scene-reference.png", "wb") as stream:
                stream.write(reference)
            files.append("scene-reference.png")
        checks = report.get("validity", {}).get("checks", {})
        failed = [key for key, ok in checks.items() if not ok]
        self.event(task["id"], "scene_geometry", {"status": "failed" if failed else "ok", "attempt": 1,
                                                "detail": ", ".join(failed) if failed else ""})
        # F3.2: валидность и качество — разные поля. Сборка и импорт GLB не говорят,
        # что модель хорошая: оценку ставит набор evals/3d и владелец.
        return {"status": "done", "backend": "blender", "files": files, "attempts": 1, "asset": report,
                "coverage": report["coverage"], "route": job.get("route"),
                "character_engine": job.get("character_engine"),
                "visual_review": False, "quality": quality_state()}

    def render_scene(self, task, job, reference, artifacts, stage, cancel, router):
        requirements = SceneRequirements(description=task["request"], features=job["features"],
                                         dimensions_mm=job["dimensions_mm"], hole_count=job.get("hole_count"),
                                         hole_diameters_mm=job.get("hole_diameters_mm") or [],
                                         hole_diameter_mm=job.get("hole_diameter_mm"),
                                         hole_tolerance_mm=job.get("hole_tolerance_mm"),
                                         min_wall_mm=job.get("min_wall_mm"))
        if reference is not None:
            stage("describe_photo", 1)
            photo = describe_photo("reference.png", artifacts.root, router, layout=job["backend"] == "openscad")
            self.event(task["id"], "scene_photo", {"status": "ok", "attempt": 1, "description": photo.description,
                                                  "features": photo.features,
                                                  "scale_confirmed": bool(photo.scale_evidence.strip() and photo.dimensions_mm)})
            requirements.description += "\nОписание референса: " + photo.description
            requirements.features.extend(photo.features)
            if requirements.dimensions_mm is None and photo.scale_evidence.strip():
                requirements.dimensions_mm = photo.dimensions_mm
        run = artifacts.root.parent
        result = build_scene(requirements, router, run / "scene-state", run / "scene-work",
                             backend=job["backend"], cancel_event=cancel,
                             interrupt_event=self.worker.stop_event, on_stage=stage,
                             reference=reference if job["backend"] == "openscad" else None,
                             on_check=lambda name, attempt, value: self.event(
                                 task["id"], "scene_" + name, {"attempt": attempt, **value}),
                             on_preview=lambda attempt, path, digest: self.event(task["id"], "vision_input", {
                                 "attempt": attempt, "path": path, "sha256": digest}))
        return self.prepare_scene_result(result, artifacts, stage, job["backend"], requirements)

    def prepare_scene_result(self, result, artifacts, stage, backend, requirements=None):
        stage("prepare_result", result.attempts)
        files = []
        work = Workspace(result.workspace)
        for name, relative in (("model.stl", result.mesh), ("preview.png", result.image)):
            if relative is None:
                continue
            with work.open_file(relative, "rb") as stream:
                data = stream.read(EXPORT_LIMIT + 1)
            if len(data) > EXPORT_LIMIT:
                raise ValueError("Экспорт превышает лимит")
            if name == "preview.png":
                data = decode_bitmap(data, "image/png")
            with artifacts.open_file(name, "wb") as stream:
                stream.write(data)
            files.append(name)
        source = {}
        if backend == "openscad" and result.status in {"done", "geometry_only"} and result.source:
            source_files(artifacts.root).write(SCAD_NAME, result.source)
            files.append(SCAD_NAME)
            source["source_sha256"] = hashlib.sha256(result.source).hexdigest()
        geometry = result.geometry or {}
        return {"status": result.status, "attempts": result.attempts, "files": files,
                "backend": backend, "visual_review": result.checks.get("vision", {}).get("status") == "ok",
                # T19.11: что измерено в контейнере и какие проверки недоступны (с причиной).
                "geometry": {key: geometry.get(key) for key in (
                    "extents", "watertight", "normals", "shells", "genus", "volume_mm3", "holes", "cavities", "wall")}
                if geometry else None,
                "checks": result.checks, "unavailable": unavailable_checks(result.checks),
                "hole_requirements": hole_feedback(geometry, requirements)
                if requirements and (requirements.hole_count is not None or requirements.hole_diameter_mm is not None
                                     or requirements.hole_diameters_mm) else None,
                "feedback": result.failure["reason"] if result.failure else result.feedback,
                "failure": result.failure, **source}

    def scene_result(self, task):
        result = self._scene_result(task)
        if result is None:
            return None
        files = [name for name in result.get("files", ()) if name != SCAD_NAME]
        reason = "not_openscad" if result.get("backend") != "openscad" else "not_completed"
        source = {"status": "unavailable", "reason": reason}
        if self.completed_openscad(task, result):
            data = self.read_scad(task, result)
            source = {"status": "unavailable", "reason": "source_not_verified"}
            if data:
                url = f'/media/{task["id"]}/{SCAD_NAME}'
                if task["project_id"] is not None:
                    url += "?" + urlencode({"project_id": task["project_id"]})
                files.append(SCAD_NAME)
                source = {"status": "available", "name": SCAD_NAME, "download_url": url,
                          "sha256": hashlib.sha256(data).hexdigest()}
        if result.get("asset") and task["status"] == "done" and "model.blend" in files:
            url = f'/media/{task["id"]}/model.blend'
            if task["project_id"] is not None:
                url += "?" + urlencode({"project_id": task["project_id"]})
            source = {"status": "available", "name": "model.blend", "download_url": url}
        with self.worker.store.connection() as db:
            rated = owner_quality(db, task["id"])
        return {**result, "files": files, "source": source, "sale_restriction": self.sale_restriction(task["id"]), **({"quality": rated} if rated else {})}

    @staticmethod
    def completed_openscad(task, result) -> bool:
        return (task["kind"] == "scene" and task["status"] in {"done", "failed"} and result is not None
                and result.get("status") in {"done", "geometry_only"} and result.get("backend") == "openscad")

    def read_scad(self, task, result):
        if not self.completed_openscad(task, result):
            return None
        task_id = task["id"]
        run = self.worker.data_dir / "runs" / task_id
        digest = result.get("source_sha256")
        if SCAD_NAME not in result.get("files", ()) and digest is None:
            return legacy_scad(run, result, self.latest(task_id, "scene_script") or {})
        if not digest or SCAD_NAME not in result.get("files", ()):
            return None
        with suppress(OSError, ToolError, ValueError):
            data = source_files(run / "media").read(SCAD_NAME)
            if data and hashlib.sha256(data).hexdigest() == digest:
                return data
        with suppress(OSError, ProjectPathError):
            entry = self.managed.entry(task_id, SCAD_NAME)
            if entry and entry["ready"] and entry["digest"] == digest:
                data = self.managed.read(entry, EXPORT_LIMIT)
                if data and hashlib.sha256(data).hexdigest() == digest:
                    return data
        return None

    def _scene_result(self, task):
        """Добавить диагностику архивной задачи при чтении, сохранив исходные события."""
        task_id = task["id"]
        result = self.result(task_id)
        if task["status"] != "failed":
            return result
        if result and result.get("failure"):
            data_dir = self.worker.data_dir / "runs" / task_id / "scene-state"
            diagnose = recorded_openscad_failure if result.get("backend") == "openscad" else recorded_blender_failure
            failure = diagnose(data_dir, result["failure"])
            if failure is result["failure"]:
                return result
            return {**result, "failure": failure, "feedback": failure["reason"]}
        if result and result["status"] == "agent_failed":
            data_dir = self.worker.data_dir / "runs" / task_id / "scene-state"
            failure = archived_model_failure(data_dir, result.get("attempts"), result.get("feedback", ""))
            if result.get("backend") == "blender":
                failure = recorded_blender_failure(data_dir, failure)
        else:
            stage = self.latest(task_id, "stage") or {}
            name = stage.get("stage")
            attempt = stage.get("attempt") or (result or {}).get("attempts") or (1 if name == "describe_photo" else None)
            error = (self.latest(task_id, "error") or {}).get("type", "")
            if result and result["status"] == "review_failed":
                name, error = "review", "review_failed"
            failure = scene_failure(name, attempt, error)
        if result is None:
            with self.worker.store.connection() as db:
                job = db.execute("SELECT options FROM panel_jobs WHERE task_id=?", (task_id,)).fetchone()
            backend = json.loads(job["options"]).get("backend") if job else None
            result = {"status": "failed", "backend": backend, "files": []}
        return {**result, "feedback": failure["reason"], "failure": failure}

    def scene_status(self, task_id):
        with self.worker.store.connection() as db:
            job = db.execute("SELECT options FROM panel_jobs WHERE task_id=?", (task_id,)).fetchone()
            version = scene_version(db, task_id)
        options = json.loads(job["options"]) if job else {}
        return {"backend": options.get("backend"), "has_reference": options.get("has_reference"),
                "route": options.get("route"), "version": version,
                "character_engine": options.get("character_engine"),
                "prop_engine": options.get("prop_engine"), "asset_style": options.get("asset_style"),
                "body_base": options.get("body_base"),
                "candidate": candidate(options),
                **({"template": options["template"]} if "template" in options else {}),
                **{name: self.latest(task_id, "scene_" + name)
                   for name in ("photo", "geometry", "visual", "script")}}

def scene_routes(worker, authorize):
    """Маршруты /scene/*: возможности, варианты, шаблоны, нейро-3D, part-forge."""
    routes = APIRouter(dependencies=[Depends(authorize)])
    media = worker.media
    project = project_lookup(worker)
    forge_root = worker.data_dir / "part-forge"

    @routes.get("/scene/capabilities")
    def scene_capabilities():
        try:
            roles = installed_roles(worker.router)
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            roles = {}
        return {"docker_image": SCENE_IMAGE, "image_available": scene_image_available(),
                "cc0_body": cc0_available(worker.router.cfg.cc0_body_dir), "default_body": worker.router.cfg.default_body,
                "asset_image": docker_image_available(ASSET_IMAGE),
                "asset_model": roles.get("fast", roles.get("coder", False)),
                "coder": roles.get("coder", False), "critic": roles.get("heavy", False),
                "vision": roles.get("vision", False)}

    def project_scene(task_id, project_id):
        project(project_id)
        try:
            scene_task = worker.store.task(task_id)
        except KeyError as error:
            raise HTTPException(404, "Сцена проекта не найдена.") from error
        if (scene_task["project_id"] != project_id or scene_task["kind"] != "scene"
                or scene_task["status"] != "done" or scene_task["archived"]):
            raise HTTPException(404, "Готовая сцена проекта не найдена.")
        return scene_task

    @routes.get("/scene/variants/{group}")
    def scene_variants(group: str, project_id: str):
        project(project_id)
        if not re.fullmatch(r"[a-f0-9]{32}", group):
            raise HTTPException(404, "Группа вариантов не найдена.")
        with worker.store.connection() as db:
            rows = variant_rows(db, project_id, group)
        if not rows:
            raise HTTPException(404, "Группа вариантов не найдена.")
        if rows[0].get("neural") or rows[0].get("kit"):
            for row in rows:
                row["ranking"] = (media.result(row["id"]) or {}).get("ranking") if row["status"] == "done" else None
            rows.sort(key=lambda row: (row["archived"], row["ranking"] is None,
                                       -(row["ranking"] or {}).get("total", 0), row["index"]))
            if rows[0].get("kit") and all(row["archived"] or row["status"] in {"done", "failed", "cancelled"} for row in rows):
                best = next((row for row in rows if not row["archived"] and row["ranking"]), None)
                if best:
                    best["best"] = True
        return rows

    @routes.post("/scene/tasks/{task_id}/rating")
    def rate_scene(task_id: str, value: SceneRating):
        critic = ((media.result(task_id) or {}).get("kit_review") or {}).get("overall")
        critic = ((media.result(task_id) or {}).get("kit_review") or {}).get("overall")
        project_scene(task_id, value.project_id)
        with worker.store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("SELECT 1 FROM tasks WHERE id=? AND project_id=? AND archived=0 AND status='done'",
                              (task_id, value.project_id)).fetchone():
                raise HTTPException(404, "Готовая сцена проекта не найдена.")
            db.execute("INSERT INTO scene_ratings VALUES(?,?,strftime('%Y-%m-%dT%H:%M:%fZ','now')) "
                       "ON CONFLICT(task_id) DO UPDATE SET rating=excluded.rating,updated=excluded.updated",
                       (task_id, value.rating))
            if value.criteria is not None or type(critic) is int:
                delta = value.rating - critic if type(critic) is int else None
                db.execute("INSERT INTO scene_rating_details VALUES(?,?,?) ON CONFLICT(task_id) DO UPDATE SET "
                           "criteria=CASE WHEN excluded.criteria='null' THEN criteria ELSE excluded.criteria END, "
                           "critic_delta=excluded.critic_delta",
                           (task_id, value.criteria.model_dump_json() if value.criteria else "null", delta))
            return owner_quality(db, task_id)

    @routes.post("/scene/tasks/{task_id}/product", status_code=201)
    def start_product(task_id: str, value: ProductRequest):
        origin = project_scene(task_id, value.project_id)
        if reason := media.sale_restriction(task_id):
            raise HTTPException(403, reason)
        selected = project(value.project_id)
        artifact = "model.glb" if value.action == "figurine" else "model.stl"
        try:
            media.artifact(task_id, artifact)
        except KeyError as error:
            raise HTTPException(422, "У исходной задачи нет подходящего экспорта.") from error
        image = ASSET_IMAGE if value.action == "figurine" else SCENE_IMAGE
        if not docker_image_available(image) or not scene_image_available():
            raise HTTPException(503, "Требуются локальные образы для обработки 3D.")
        options = {"backend": "openscad", "product_source": task_id, "product_settings": value.model_dump(),
                   "windows_path": selected["windows_path"], "revision_of": task_id}
        return {"id": worker.enqueue("Подготовка товара · " + origin["request"], "", value.project_id, "scene", options)}

    def forge_record(identifier, project_id):
        project(project_id)
        if not re.fullmatch(r"forge-[a-f0-9]{32}", identifier):
            raise HTTPException(404, "Кандидат не найден.")
        try:
            ws = Workspace(forge_root / identifier, create=False)
            with ws.open_file("candidate.json") as stream:
                record = json.load(stream)
        except (OSError, ToolError) as error:
            raise HTTPException(404, "Кандидат не найден.") from error
        if record["project_id"] != project_id:
            raise HTTPException(404, "Кандидат не найден.")
        return ws, record

    @routes.post("/scene/forge", status_code=201)
    def create_forge(value: ForgeRequest):
        project(value.project_id)
        router = worker.router
        role = router.cfg.roles.get("coder")
        if not local_ollama(router) or not role or role.model != "qwen3-coder:30b":
            raise HTTPException(503, "Не настроено на этой машине: нужна локальная qwen3-coder:30b (06c1097efce0).")
        try:
            licensed = any(entry.component == "Ollama qwen3-coder" and entry.version == "30b (06c1097efce0)"
                           and not violation(entry, "commercial") for entry in load_registry())
            cfg = router.cfg.model_copy(deep=True)
            cfg.cloud.enabled = False
            cfg.roles["coder"].timeout_s = min(role.timeout_s, 120)
            with worker.gpu.model_work(), httpx.Client(trust_env=False) as client:
                inventory = client.get(cfg.ollama.base_url.rstrip("/") + "/api/tags", timeout=2)
                inventory.raise_for_status()
                if not licensed or not any(item.get("name") == role.model and str(item.get("digest")).startswith("06c1097efce0")
                                           for item in inventory.json()["models"]):
                    raise HTTPException(503, "Не настроено на этой машине: нужна допущенная qwen3-coder:30b (06c1097efce0).")
                source = Router(cfg, client).chat("coder", [
                    {"role":"system", "content": "Reply with raw Python only. One function def generate(): with a single "
                     "return list of literal tuples. First operation box/oval, then optional transforms. "
                     "Allowed: (box or oval, centerX,Y,Z,sizeX,Y,Z), (bevel,offset), (mirror,), "
                     "(array,count,dx,dy,dz), (subdivide,1), (displace,value). Sizes in fractions of height. "
                     "Fit entirely in +/-0.09 on each axis. No imports, comments, calls or loops."},
                    {"role":"user", "content": value.slot + ": " + value.prompt},
                ], num_predict=450, max_retries=0).content.strip()
            ws, record = generate_candidate(forge_root, value.project_id, value.prompt, value.slot, source,
                                            role.model, audit_timestamp(), cfg.sandbox)
            record["review"] = media.neural_review(ws, value.prompt, None, None)
            with ws.open_file("candidate.json", "xb") as stream:
                stream.write(json.dumps(record, ensure_ascii=False).encode("utf-8"))
            return record
        except (AgentOSError, httpx.HTTPError) as error:
            raise HTTPException(503, "Не настроено на этой машине: нужна доступная Ollama с qwen3-coder:30b.") from error
        except (SyntaxError, OSError, TypeError, ValueError, ToolError) as error:
            raise HTTPException(422, "Кандидат отклонён генератором, геометрией или окружением.") from error

    @routes.get("/scene/forge/{identifier}/preview")
    def forge_preview(identifier: str, project_id: str):
        ws, _ = forge_record(identifier, project_id)
        with ws.open_file("front.png", "rb") as stream:
            return Response(decode_bitmap(stream.read(MAX_UPLOAD+1), "image/png"), media_type="image/png")

    @routes.post("/scene/forge/{identifier}/approve")
    def approve_forge(identifier: str, value: ForgeApproval):
        _, record = forge_record(identifier, value.project_id)
        try:
            return approve(record, value.confirmed, forge_root / LIBRARY_DIR)
        except RuntimeError as error:
            raise HTTPException(409, "Публикация кандидата недоступна.") from error
        except (PermissionError, ValueError, OSError, ToolError) as error:
            raise HTTPException(409, str(error)) from error

    @routes.get("/scene/neural/status")
    def neural_scene_status():
        return NEURAL_PROVIDERS.status(worker.router.cfg)

    @routes.post("/scene/neural/tasks", status_code=201)
    async def enqueue_neural(request: Request):
        value, reference = await media_input(request, NeuralSceneInput)
        selected = project(value.project_id)
        if not selected or reference is None or not value.prompt.strip():
            raise HTTPException(422, "Выберите проект, название и референс.")
        reasons, _folder, detail = NEURAL_PROVIDERS.provider_state(value.provider, worker.router.cfg)
        if reasons:
            raise HTTPException(503, detail)
        options = {"backend": "blender", "windows_path": selected["windows_path"],
                   "neural_provider": value.provider, "rig": value.rig,
                   "route": {"mode": "neural", "engine": "blender"}}
        usage = NEURAL_PROVIDERS.usage(value.provider, worker.router.cfg)
        if not usage["commercial_ok"]:
            options["personal_only"] = usage["license_reasons"]
        jobs = candidate_jobs(value.prompt, options, reference, value.variants)
        ids = worker.enqueue_many(value.project_id, "scene", jobs)
        return {"id": ids[0], "ids": ids}

    @routes.get("/scene/templates")
    def scene_templates(expanded: bool = False):
        return catalog(expanded=expanded)

    def enqueue_template(project_id, parameters, template_id, parent=None, *, route=None, prompt=None):
        selected_project = project(project_id)
        try:
            schema, template_title, _ = VERSIONS[template_id]
            validated = schema.model_validate(parameters)
        except ValidationError as error:
            issue = error.errors(include_input=False)[0]
            field = ".".join(map(str, issue["loc"]))
            message = issue["msg"].removeprefix("Value error, ") if not field else f"Проверьте параметр {field[:48]}."
            raise HTTPException(422, message) from error
        if not scene_image_available():
            raise HTTPException(503, f"Требуется локальный Docker-образ {SCENE_IMAGE}")
        options = {"backend": "openscad", "template": template_record(validated, parent, template_id)}
        if route:
            options["route"] = route
        if selected_project:
            options["windows_path"] = selected_project["windows_path"]
        title = f"Пересборка · {template_title}" if parent else prompt or template_title
        return {"id": worker.enqueue(title, "", project_id, "scene", options)}

    @routes.post("/scene/template-tasks", status_code=201)
    def start_template(value: TemplateStart):
        if value.template_id not in VERSIONS or value.template_version != TEMPLATE_VERSION:
            raise HTTPException(404, "Версия шаблона недоступна.")
        return enqueue_template(value.project_id, value.parameters, value.template_id)

    @routes.post("/scene/tasks/{task_id}/rebuild", status_code=201)
    def rebuild_template(task_id: str, value: TemplateChanges):
        try:
            task = worker.store.task(task_id)
        except KeyError as error:
            raise HTTPException(404, "Сцена не найдена.") from error
        if task["project_id"] != value.project_id or task["kind"] != "scene":
            raise HTTPException(404, "Сцена не найдена.")
        result = media.result(task_id) or {}
        template = result.get("template")
        if task["status"] != "done" or not media.completed_openscad(task, result) or not supported(template):
            raise HTTPException(409, "Пересборка доступна для готовой сцены поддерживаемого шаблона.")
        return enqueue_template(value.project_id, {**template["parameters"], **value.parameters}, template["id"], task_id)

    @routes.post("/scene/tasks", status_code=201)
    async def enqueue_scene(request: Request):
        from starlette.concurrency import run_in_threadpool

        value, reference = await media_input(request, SceneInput)
        selected_project = project(value.project_id)
        if value.revision_of:
            try:
                previous = worker.store.task(value.revision_of)
            except KeyError as error:
                raise HTTPException(404, "Исходная сцена не найдена.") from error
            if not selected_project or previous["project_id"] != value.project_id or previous["kind"] != "scene":
                raise HTTPException(404, "Исходная сцена не найдена.")
            if previous["status"] != "done":
                raise HTTPException(409, "Исходная сцена ещё не готова.")
        if (not value.prompt.strip() or value.dimensions_mm and not all(0 < size <= 100_000 for size in value.dimensions_mm)
                or any(len(feature) > 200 for feature in value.features)):
            raise HTTPException(422, "Проверьте описание, габариты и список признаков")
        if value.asset and value.backend == "openscad":
            raise HTTPException(422, "Игровые модели требуют Blender.")
        requested = value.backend
        backend, mode, auto = scene_route(requested, value.asset, value.prompt, value.dimensions_mm, value.hole_count)
        if value.general and not value.asset and requested != "auto":
            backend, mode, auto = requested, None, False
        catalog_prop = mode == "prop" and value.prop_engine != "legacy"
        if mode == "prop":
            value.prop_engine = "catalog" if catalog_prop else "legacy"
        elif value.prop_engine is not None:
            raise HTTPException(422, "Движок предметов доступен для игровых объектов.")
        if value.variants > 1 and mode is None:
            raise HTTPException(422, "Варианты доступны для игровых ассетов.")
        route = {"requested": requested, "engine": backend, "mode": mode, "automatic": auto}
        kit = mode == "character" and value.character_engine != "legacy"
        if mode == "character":
            value.character_engine = "kit" if kit else "legacy"
        elif value.character_engine is not None:
            raise HTTPException(422, "Движок персонажа доступен только для персонажей.")
        if (auto and value.variants == 1 and not value.revision_of and backend == "openscad" and reference is None and not value.features
                and value.min_wall_mm is None and not value.hole_diameters_mm):
            plate = plate_from_dimensions(value.prompt, value.dimensions_mm, value.hole_count, value.hole_diameter_mm)
            if plate:
                return await run_in_threadpool(enqueue_template, value.project_id, plate, PLATE_ID,
                                               route=route, prompt=value.prompt)
        if mode and not selected_project:
            raise HTTPException(422, "Выберите проект для сохранения GLB и Blender.")
        if mode and value.dimensions_mm:
            value.features = [*value.features, "Requested XYZ millimeters: " + str(value.dimensions_mm)]
        capabilities = await run_in_threadpool(scene_capabilities)
        if kit:
            value.body_base = value.body_base or worker.router.cfg.default_body
            if value.body_base == "makehuman" and not capabilities["cc0_body"]:
                raise HTTPException(503, "Не настроено на этой машине: нужны проверенные файлы CC0 MakeHuman.")
        elif value.body_base is not None:
            raise HTTPException(422, "Выбор основы доступен в конструкторе персонажа.")
        if not capabilities["image_available"] and not kit and not catalog_prop:
            raise HTTPException(503, f"Требуется локальный Docker-образ {SCENE_IMAGE}")
        if reference is not None and not capabilities["vision"]:
            raise HTTPException(503, "Для анализа референса требуется установленная локальная роль vision.")
        if (kit or catalog_prop) and not capabilities["asset_image"]:
            raise HTTPException(503, f"Для конструктора требуется образ {ASSET_IMAGE}.")
        if mode and not (kit or catalog_prop) and (not capabilities["asset_image"] or not capabilities["asset_model"]):
            raise HTTPException(503, f"Для GLB требуется образ {ASSET_IMAGE} и локальная модель fast или coder.")
        if not mode and (not capabilities["coder"] or backend == "blender" and not capabilities["critic"]):
            raise HTTPException(503, "Нужны роли Ollama coder, heavy для Blender и vision для фото")
        value.backend, value.asset = backend, mode
        options = value.model_dump(exclude={"project_id", "chat_id", "prompt", "reference", "mime", "edit_character"})
        if value.edit_character:
            if not kit or not value.revision_of or reference or value.variants != 1:
                raise HTTPException(422, "Выберите одну готовую версию персонажа.")
            try:
                parent = json.loads(media.read_artifact(value.revision_of, "scene-report.json", 8_000_000))
                if parent.get("provider") != "blender-kit":
                    raise ValueError("У версии отсутствует анкета конструктора.")
                options["edited_spec"] = edit_sheet(parent["spec"], value.prompt)
            except (KeyError, OSError, ValueError, ToolError) as exc:
                raise HTTPException(422, "Ошибка правки анкеты: " + str(exc)) from exc
        options.update(has_reference=reference is not None, route=route, prop_catalog=catalog_prop)
        if selected_project:
            options["windows_path"] = selected_project["windows_path"]
        if mode and not value.edit_character and (value.variants > 1 or value.asset_style):
            ids = worker.enqueue_many(value.project_id, "scene",
                                      candidate_jobs(value.prompt, options, reference, value.variants))
            return {"id": ids[0], "ids": ids}
        return {"id": worker.enqueue(value.prompt, "", value.project_id, "scene", options, reference)}

    @routes.post("/scene/tasks/{task_id}/archive")
    def archive_scene(task_id: str, project_id: str, archived: bool = True):
        project(project_id)
        with worker.store.connection() as db:
            update = db.execute("""UPDATE tasks SET archived=? WHERE id=? AND project_id=?
                AND kind='scene' AND status='done'""", (archived, task_id, project_id))
            if not update.rowcount:
                raise HTTPException(404, "Версия отсутствует в выбранном проекте")
            worker.store._event(db, task_id, "scene_archive", {"archived":archived})
        return {"archived":archived}

    return routes
