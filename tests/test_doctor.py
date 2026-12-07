import httpx

from agentos.core.doctor import (
    check_disk,
    check_docker,
    check_ollama,
    check_project_paths,
    check_sandbox_image,
    check_telegram_token,
    format_report,
    run_checks,
)


def transport(status=200):
    return httpx.MockTransport(lambda request: httpx.Response(status, json={}))


def test_check_ollama_ok_and_down():
    assert check_ollama("http://x", transport=transport(200)).ok
    assert not check_ollama("http://x", transport=transport(500)).ok
    assert not check_ollama("http://x", transport=httpx.MockTransport(
        lambda request: (_ for _ in ()).throw(httpx.ConnectError("нет связи")))).ok


def test_check_docker_missing_and_down():
    def not_found(*a, **k):
        raise FileNotFoundError("docker")

    assert not check_docker(not_found).ok

    def down(*a, **k):
        return type("R", (), {"returncode": 1, "stdout": ""})()

    assert not check_docker(down).ok

    def up(*a, **k):
        return type("R", (), {"returncode": 0, "stdout": "27.0\n"})()

    assert check_docker(up).ok


def test_check_sandbox_image():
    assert check_sandbox_image("agentos-sandbox:py", image_present=lambda name: True).ok
    assert not check_sandbox_image("agentos-sandbox:py", image_present=lambda name: False).ok


def test_check_disk_threshold():
    big = type("U", (), {"free": 20 * 2**30})()
    small = type("U", (), {"free": 1 * 2**30})()
    assert check_disk("/", disk_usage=lambda root: big).ok
    assert not check_disk("/", disk_usage=lambda root: small).ok


def test_check_project_paths():
    checks = check_project_paths(["a", "b"], is_dir=lambda p: str(p) == "a")
    assert checks[0].ok and not checks[1].ok


def test_check_telegram_token_disabled_does_not_require_token():
    assert check_telegram_token(enabled=False, env={}).ok


def test_check_telegram_token_enabled_needs_token_without_printing_value():
    missing = check_telegram_token(enabled=True, env={})
    assert not missing.ok
    present = check_telegram_token(enabled=True, env={"TELEGRAM_BOT_TOKEN": "secret-value"})
    assert present.ok
    assert "secret-value" not in present.detail


def test_run_checks_and_format_report(cfg):
    checks = run_checks(cfg, transport=transport(200), docker_run=lambda *a, **k: type(
        "R", (), {"returncode": 0, "stdout": "27.0"})(), image_present=lambda name: True,
        disk_usage=lambda root: type("U", (), {"free": 20 * 2**30})())
    report = format_report(checks)
    assert "Ollama" in report
    assert "Docker" in report
    assert all(check.ok for check in checks)
