"""Повторяемая парная калибровка. Запуск из корня с AGENTOS_CC0_BODY_DIR."""

import json
import shutil
import subprocess
from pathlib import Path

import httpx
import yaml

from agentos.core.config import Config
from agentos.core.router import Router
from agentos.studios.scene.cc0_body import stage_cc0
from agentos.studios.scene.character_kit import ASSET_IMAGE, KIT_SCRIPTS, prepare_kit
from agentos.studios.scene.kit_review import KIT_VIEWS, review_kit
from agentos.tools.sandbox import DockerExecutor
from agentos.tools.workspace import Workspace


def metrics(rows, threshold):
    fp, fn, correct, missing = [], [], 0, []
    for row in rows:
        score = row["review"].get("overall")
        good = row["defect"] == "intact"
        if score is None:
            missing.append(row["id"])
        elif (score >= threshold) == good:
            correct += 1
        else:
            (fn if good else fp).append(row["id"])
    return {"accuracy": correct / len(rows), "correct": correct, "total": len(rows),
            "false_positive": fp, "false_negative": fn, "unanswered": missing}


def render(work, cfg, data, defect):
    # Снимок Прогона 10 сохраняет одинаковый генератор при параллельной работе над тканью.
    for name in (*KIT_SCRIPTS, "blender_kit.py"):
        if name != "blender_character_clips.py":
            snapshot = subprocess.check_output(["git", "show", "36c2a7a:agentos/" + name])
            work.resolve(name).write_bytes(snapshot)
    shutil.copyfile("scripts/blender_critic_control.py", work.resolve("control.py"))
    if preset := data["spec"].get("cc0_preset"):
        stage_cc0(work, preset)
    work.resolve("spec.json").write_text(json.dumps(data | {"defect": defect}))
    result = DockerExecutor(work, ASSET_IMAGE, cfg.sandbox.memory, cfg.sandbox.cpus, False).run(
        "blender -b --factory-startup -t 2 --python-exit-code 1 -P /work/control.py", 180)
    if result.exit_code or not all(work.resolve(name).exists() for _, name in KIT_VIEWS):
        raise RuntimeError(result.format(2000))


def main():
    cfg = Config.model_validate(yaml.safe_load(Path("config.yaml").read_text()))
    cfg.cloud.enabled = False
    examples = {r["id"]: r for r in json.loads(Path("evals/3d/run1.json").read_text())["requests"]}
    splits = json.loads(Path("evals/3d/critic11.json").read_text())
    root = Path("runs/3d-run11/critic-final")
    root.mkdir(parents=True, exist_ok=True)
    rows = []
    with httpx.Client(trust_env=False) as client:
        router = Router(cfg, client)
        for split, controls in splits.items():
            for name, preset, failure in controls:
                example = examples[name]
                data = prepare_kit(example["prompt"], example.get("features", []), None, None, lambda *_: None)
                spec = data["spec"]
                if preset != "own":
                    spec.update(cc0_preset=preset, pose="A")
                if failure == "clipping" and not spec["torso"]:
                    spec["torso"] = {"id": "jacket"}
                for defect in ("intact", failure):
                    identifier = f"{name}-{defect}"
                    work = Workspace(root / identifier)
                    report = {"prompt": data["prompt"] + " Required pose: " + spec["pose"],
                              "coverage": [], "grip_sockets": {p["id"]: True for p in spec["accessories"]
                                                               if p["id"] in {"bow", "staff", "sword", "shield"}}}
                    output = work.resolve("review.json")
                    if output.exists():
                        review = json.loads(output.read_text())
                    else:
                        render(work, cfg, data, defect)
                        review = review_kit(work, report, router, client, checklist=True)
                        output.write_text(json.dumps(review, ensure_ascii=False))
                    rows.append({"id": identifier, "split": split, "defect": defect, "base": preset,
                                 "style": spec["body"]["style"], "review": review})
                    print(identifier, review.get("overall"), review["status"], flush=True)
    training = [row for row in rows if row["split"] == "calibration"]
    threshold = max(range(1, 6), key=lambda t: (metrics(training, t)["correct"], -abs(t - 4)))
    heldout = metrics([row for row in rows if row["split"] == "heldout"], threshold)
    (root / "results.json").write_text(json.dumps({"rows": rows, "threshold": threshold,
        "calibration": metrics(training, threshold), "heldout": heldout}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
