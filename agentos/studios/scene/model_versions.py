"""Идентификаторы и версии 3D-моделей в пределах проекта."""

import hashlib
import json
import re
import unicodedata
import uuid

import httpx
from pydantic import BaseModel, Field

from ...core.router import AgentOSError, Router

RESERVED = re.compile(r"^(con|prn|aux|nul|com[1-9¹²³]|lpt[1-9¹²³])(?:\.|$)", re.IGNORECASE)


def safe_title(text):
    text = unicodedata.normalize("NFKC", text).strip(" .")
    if RESERVED.match(text):
        return ""
    text = "".join(char if (char.isalnum() or char in " -_") else " " for char in text)
    text = " ".join(text.split())[:52].strip(" .-_")
    return text if text and not RESERVED.match(text) else ""


class ProposedName(BaseModel):
    title: str = Field(min_length=1, max_length=100)


def proposal(router, prompt):
    fallback = safe_title(" ".join(prompt.split()[:5])) or "3D Model"
    try:
        cfg = router.cfg.model_copy(deep=True)
        cfg.cloud.enabled = False
        with httpx.Client(trust_env=False) as client:
            local = Router(cfg, client)
            installed = local.installed_models(timeout=2)
            role = next((name for name in ("small", "fast") if name in cfg.roles
                         and (cfg.roles[name].model in installed or cfg.roles[name].model + ":latest" in installed)), None)
            if role:
                cfg.roles[role].timeout_s = 6
                result = local.chat(role, [{"role":"system","content":"Return a short descriptive 3D model title, 2–4 words, as JSON."},
                                           {"role":"user","content":prompt[:500]}], schema=ProposedName,
                                    think=False, num_predict=120, max_retries=0, keep_alive=0).parsed
                return safe_title(result.title) or fallback
    except (AgentOSError, httpx.HTTPError, ValueError, KeyError):
        pass
    return fallback


def reserve(db, task_id, project, prompt, options, reference):
    inputs = {key:value for key,value in options.items() if key not in {"route", "revision_of", "windows_path", "template",
                 "candidate_group", "candidate_index", "candidate_total", "asset_seed"}}
    if "template" in options:
        inputs["template"] = {key:value for key,value in options["template"].items() if key != "parent_task_id"}
    digest = hashlib.sha256(json.dumps([" ".join(unicodedata.normalize("NFC", prompt).split()),
        inputs, hashlib.sha256(reference).hexdigest() if reference else None], sort_keys=True).encode()).hexdigest()
    parent = options.get("revision_of") or options.get("template", {}).get("parent_task_id")
    if parent:
        original = db.execute("""SELECT t.id,v.model_id FROM tasks t LEFT JOIN scene_versions v ON v.task_id=t.id
            WHERE t.id=? AND t.project_id=? AND t.kind='scene' AND t.status='done'""", (parent, project)).fetchone()
        if original is None:
            raise ValueError("Исходная версия отсутствует в выбранном проекте.")
        model = original["model_id"]
    else:
        original = db.execute("""SELECT v.model_id FROM scene_versions v JOIN scene_models m ON m.id=v.model_id
            WHERE m.project_id=? AND v.fingerprint=? ORDER BY v.rowid DESC LIMIT 1""", (project, digest)).fetchone()
        model = original[0] if original else None
    if not model:
        model = uuid.uuid4().hex
        db.execute("INSERT INTO scene_models(id,project_id) VALUES(?,?)", (model, project))
    version = db.execute("SELECT coalesce(max(version),0)+1 FROM scene_versions WHERE model_id=?", (model,)).fetchone()[0]
    db.execute("INSERT INTO scene_versions VALUES(?,?,?,?,?)", (task_id, model, version, digest, parent))


def details(db, task_id):
    row = db.execute("""SELECT v.model_id,v.version,v.parent_task,m.title,m.folder FROM scene_versions v
        JOIN scene_models m ON m.id=v.model_id WHERE v.task_id=?""", (task_id,)).fetchone()
    return dict(row) if row else None


def assign(db, task_id, title, existing):
    version = details(db, task_id)
    if not version or version["folder"]:
        return version
    occupied = {unicodedata.normalize("NFKC", name).casefold() for name in existing}
    old = db.execute("""SELECT folder FROM scene_models
        WHERE project_id=(SELECT project_id FROM scene_models WHERE id=?) AND folder IS NOT NULL""",
                     (version["model_id"],))
    occupied.update(row[0].casefold() for row in old)
    candidate = title
    index = 2
    while candidate.casefold() in occupied:
        candidate = f"{title} ({index})"
        index += 1
    db.execute("UPDATE scene_models SET title=?,folder=? WHERE id=?", (title,candidate,version["model_id"]))
    return details(db, task_id)
