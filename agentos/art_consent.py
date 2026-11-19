"""Подтверждение «вымышленные совершеннолетние» на уровне проекта (S17).

Вместо флажка в каждом запросе человек один раз подтверждает точный текст
для проекта (или для задач без проекта). Подтверждение сбрасывается при смене
режима проекта. Две жёсткие блокировки в comfyui.validate_art_request
действуют всегда и подтверждением не снимаются.
"""

from __future__ import annotations

import hashlib
import json

CONSENT_TEXT = ("Персонажи в запросах изображений этого проекта — вымышленные совершеннолетние. "
                "Сексуальные изображения несовершеннолетних и интимные изображения реальных людей без их "
                "согласия запрещены и не будут созданы.")


class ArtConsent:
    def __init__(self, store):
        self.store = store

    @staticmethod
    def key(project_id: str | None) -> str:
        return "art_consent:" + (project_id or "unassigned")

    def get(self, project_id: str | None) -> dict | None:
        with self.store.connection() as db:
            row = db.execute("SELECT value FROM settings WHERE key=?", (self.key(project_id),)).fetchone()
        if row is None:
            return None
        value = json.loads(row["value"])
        # Подтверждение действительно только для текущей формулировки.
        return value if value.get("text_sha256") == digest(CONSENT_TEXT) else None

    def confirmed(self, project_id: str | None) -> bool:
        return self.get(project_id) is not None

    def confirm(self, project_id: str | None, text: str) -> dict:
        if text != CONSENT_TEXT:
            raise ValueError("Подтвердите точный текст условия")
        value = {"confirmed_at": self.store.now(), "text_sha256": digest(text)}
        with self.store.connection() as db:
            db.execute("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                       (self.key(project_id), json.dumps(value)))
            self.audit(db, project_id, "art_consent_confirmed")
        return value

    def revoke(self, project_id: str | None) -> None:
        with self.store.connection() as db:
            db.execute("DELETE FROM settings WHERE key=?", (self.key(project_id),))
            self.audit(db, project_id, "art_consent_revoked")

    def audit(self, db, project_id, action):
        db.execute("INSERT INTO project_audit(project_id,timestamp,action,details) VALUES(?,?,?,?)",
                   (project_id or "unassigned", self.store.now(), action, "{}"))


def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()
