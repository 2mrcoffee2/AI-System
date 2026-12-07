"""Интерфейс Video Studio: соответствие контракту docs/VIDEO_WEB.md и инвариантам панели.

Тесты читают исходники панели и сам контракт; браузер и настоящий backend не нужны.
Сквозная проверка в браузере — tests/e2e/video_smoke.cjs на подставном tests/e2e/video_stub.py.
"""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
STATIC = ROOT / "agentos" / "panel" / "static"
VIDEO = (STATIC / "video.js").read_text(encoding="utf-8")
WORKSPACES = (STATIC / "workspaces.js").read_text(encoding="utf-8")
PANEL_JS = (STATIC / "panel.js").read_text(encoding="utf-8")
PANEL_PY = (ROOT / "agentos" / "panel" / "panel.py").read_text(encoding="utf-8")
CSS = (STATIC / "panel-v3.css").read_text(encoding="utf-8")
CONTRACT = (ROOT / "docs" / "VIDEO_WEB.md").read_text(encoding="utf-8")


def test_video_module_is_mounted_in_workspace():
    """Video Studio рисует свой модуль, а не прежнюю заглушку."""
    assert "from './video.js'" in WORKSPACES
    assert "renderVideoTab(title, body, why" in WORKSPACES
    assert "Превью появится после подключения видеоэкспорта" not in WORKSPACES
    # Рабочие вкладки идут первыми, остальные сохраняют причину недоступности.
    tabs = re.search(r"const video = \{(.+?)\n\};", WORKSPACES, re.DOTALL).group(1)
    names = re.findall(r"'([^']+)':", tabs)
    assert names[:3] == ["Генерация видео", "Пакетное производство", "Галерея"]
    for name in ("Умная нарезка", "Видеоредактор", "Тематические ролики", "Шаблоны", "Корзина"):
        assert re.search(r"'" + name + r"':'[^']+'", tabs), name


def test_routes_match_contract():
    """Фронтенд ходит только по маршрутам согласованного контракта."""
    routes = set(re.findall(r"'(/(?:video|tasks)[^'?]*)", VIDEO))
    assert routes == {"/video/capabilities", "/video/tasks", "/video/batches", "/video/batches/", "/video/gallery", "/tasks/"}
    for route in ("/video/capabilities", "/video/tasks", "/video/batches", "/video/gallery"):
        assert route in CONTRACT, route


def test_requests_carry_project_and_drop_late_answers():
    """Каждый запрос несёт project_id, а ответы прежнего проекта и чужой задачи отбрасываются."""
    assert VIDEO.count("projectQuery(new URLSearchParams())") >= 4
    assert "project_id: project" in VIDEO
    assert VIDEO.count("project !== state.projectId") >= 8
    assert "function stale(id, version)" in VIDEO and "taskVersions.get(id) !== version" in VIDEO
    assert "export function resetVideoProject" in VIDEO and "on('project', resetVideoProject)" in WORKSPACES


def test_media_goes_through_authorized_request_without_token_in_url():
    """Воспроизведение и скачивание идут штатным запросом с токеном в заголовке и Blob."""
    assert "apiBlob(file.preview_url)" in VIDEO and "apiBlob(file.download_url)" in VIDEO
    assert "URL.createObjectURL" in VIDEO and "URL.revokeObjectURL" in VIDEO
    assert "token" not in VIDEO.casefold()
    # Плееру нужен blob: в media-src, иначе политика страницы запретит показ MP4.
    assert "media-src 'self' blob:" in PANEL_PY
    assert "/video/tasks/ID/files" in CONTRACT


def test_events_request_includes_project():
    """SSE задачи запрашивается с project_id: иначе контракт отвечает 404."""
    assert "export async function watchEvents(taskId, signal, onBatch, after = 0, extra = null)" in PANEL_JS
    assert "new URLSearchParams(extra || {})" in PANEL_JS
    assert "{project_id: project}" in VIDEO
    assert "['state', 'video_progress', 'recovery'].includes(event.component)" in VIDEO


def test_stage_and_check_names_cover_contract():
    """Этапы и проверки среды из контракта показаны по-русски, без пропусков."""
    stages = set(re.findall(r"`(\w+)`", CONTRACT.split("`stage`:")[1].split("`progress`")[0]))
    stages.discard("null")
    shown = set(re.findall(r"^\s*(\w+): '", VIDEO.split("const STAGES = {")[1].split("};")[0], re.MULTILINE))
    shown |= set(re.findall(r"(\w+): '", VIDEO.split("const STAGES = {")[1].split("};")[0]))
    assert stages <= shown, stages - shown
    checks = set(re.findall(r"`(\w+)`", CONTRACT.split("Полный набор проверок:")[1].split("Статусы")[0]))
    listed = set(re.findall(r"(\w+): '", VIDEO.split("const CHECKS = {")[1].split("};")[0]))
    assert checks == listed, checks ^ listed


def test_submit_is_blocked_until_server_confirms_environment():
    """Пока сервер не подтвердил зависимости, отправка заблокирована и причина показана."""
    assert "export function videoReady()" in VIDEO
    assert "ui.submit.disabled = submitting || !ready" in VIDEO
    assert "export function blockingChecks" in VIDEO
    assert "Отправка недоступна: сервер не подтвердил обязательные зависимости." in VIDEO
    assert "ui.batchSubmit.disabled = batchSubmitting || !ready" in VIDEO
    assert "languages.every(languageReady)" in VIDEO
    assert "readReference(attachment)" in VIDEO
    assert "caps?.speech?.[language]?.ready" in VIDEO


def test_batch_keeps_its_own_identifier_and_limit():
    """Пакет ограничен десятью заданиями, его идентификатор не смешан с задачами."""
    assert "Math.min(data.max_batch, 10)" in VIDEO
    assert "jobRows.length >= maxBatch" in VIDEO
    assert "batch = {id: created.batch_id, ids: created.ids || []}" in VIDEO
    assert "'Идентификатор пакета: '" in VIDEO
    assert "'Задание ' + (index + 1) + ' · задача '" in VIDEO


def test_cancel_uses_confirmation_and_real_state():
    """Отмена подтверждается человеком, уходит по ID задачи и показывает настоящий статус."""
    assert "confirmAction('Отмена ролика'" in VIDEO
    assert "'/tasks/' + encodeURIComponent(item.id) + '/cancel?'" in VIDEO
    assert "cancel_requested" in VIDEO and "cancelled" in VIDEO
    assert "disabled: !ACTIVE.includes(item.status)" in VIDEO


def test_selected_task_survives_reload_inside_project():
    """Выбранная задача хранится в пределах проекта и переживает F5."""
    assert "'agentos-video-' + name + '-' + (state.projectId || 'none')" in VIDEO
    assert "sessionStorage.setItem" in VIDEO and "localStorage" not in VIDEO
    assert "function selectTask(id)" in VIDEO and "remember('task', id)" in VIDEO


def test_layout_follows_prototype_and_folds_on_phone():
    """Форма слева, предпросмотр и состояние справа; на узком экране — одна колонка."""
    assert ".v3-video { display:grid; grid-template-columns:minmax(0,1.05fr) minmax(0,1fr)" in CSS
    assert ".v3-videoframe video" in CSS
    block = CSS.split("/* Video Studio:")[1].split("@media (max-width:1100px) {")[1]
    assert ".v3-video { grid-template-columns:minmax(0,1fr); }" in block
    # Параметры ролика живут в предусмотренной панели «Параметры».
    assert "card('Параметры ролика'" in WORKSPACES and "card('Проверки среды'" in WORKSPACES


@pytest.mark.security
def test_development_fixture_stays_out_of_the_package():
    """Подставной backend и смоук лежат в tests/ и в пакет панели не попадают."""
    assert (ROOT / "tests" / "e2e" / "video_stub.py").is_file()
    assert (ROOT / "tests" / "e2e" / "video_smoke.cjs").is_file()
    assert not list((ROOT / "agentos").rglob("*stub*"))
    packaging = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert 'include = ["agentos*"]' in packaging
    assert "video_stub" not in VIDEO and "18766" not in VIDEO


def test_gallery_context_uses_selected_result_profile():
    """Правая панель берёт параметры выбранного ролика, включая старые результаты."""
    context = VIDEO.split("function publishContext() {")[1].split("function stopWatchers()")[0]
    assert "gallery.find(item => item.id === selected)?.result" in context
    assert "item[key] === generation[key]" in context
    assert "const profile = generation && result.export ?" in context
    assert "export_width: result.export.width" in context
    gallery = VIDEO.split("function renderGallery() {")[1].split("function render()")[0]
    assert "publishContext();" in gallery
