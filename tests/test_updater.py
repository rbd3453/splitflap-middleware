from __future__ import annotations

import asyncio
import importlib.util
import time
from pathlib import Path

import httpx
import pytest
import respx
from fastapi.testclient import TestClient

from splitflap_middleware.config import load_settings
from splitflap_middleware.main import create_app
from splitflap_middleware.storage.sqlite_store import SqliteStateStore
from splitflap_middleware.transport.http_lan import HttpLanTransport
from splitflap_middleware.updater import UpdateService


def _make_git_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True, exist_ok=True)
    return repo


def _strip_safe_git_prefix(args: list[str], repo: Path) -> str:
    expected_prefix = ["git", "-c", f"safe.directory={repo.resolve()}"]
    assert args[:3] == expected_prefix, f"Expected safe.directory prefix {expected_prefix}, got {args}"
    return " ".join(["git", *args[3:]])


def _make_app_with_updater(
    tmp_path: Path,
    *,
    deploy_mode: str = "local",
    api_token: str = "",
    allow_self_update: bool | None = None,
    repo_dir: Path | None = None,
    ha_options_path: Path | None = None,
    dockerenv_path: Path | None = None,
    command_runner=None,
    restart_callback=None,
    cache_ttl_seconds: float = 300.0,
):
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    settings = load_settings(
        options_path=tmp_path / "missing_options.json",
        env_file=tmp_path / "missing.env",
        container_data_dir=tmp_path,
        deploy_mode=deploy_mode,
        api_token=api_token,
        allow_self_update=allow_self_update,
        data_dir=str(data_dir),
    )
    http_client = httpx.AsyncClient()
    updater = UpdateService(
        settings=settings,
        http_client=http_client,
        repo_dir=repo_dir,
        ha_options_path=ha_options_path or (tmp_path / "no_options.json"),
        dockerenv_path=dockerenv_path or (tmp_path / "no_dockerenv"),
        restart_callback=restart_callback or (lambda: None),
        restart_delay_seconds=0.01,
        cache_ttl_seconds=cache_ttl_seconds,
        command_runner=command_runner,
    )
    store = SqliteStateStore(data_dir=str(data_dir))
    transport = HttpLanTransport("http://192.168.0.90", client=httpx.AsyncClient(base_url="http://192.168.0.90"))
    app = create_app(
        settings,
        store=store,
        transport=transport,
        http_client=http_client,
        updater=updater,
        start_scheduler=False,
    )
    return app, updater


def test_updater_git_up_to_date_and_cache(tmp_path: Path) -> None:
    repo = _make_git_repo(tmp_path)
    fetch_calls = 0

    async def fake_runner(args: list[str], cwd: Path | None, timeout: float):
        nonlocal fetch_calls
        cmd = _strip_safe_git_prefix(args, repo)
        if cmd == "git rev-parse --short HEAD":
            return 0, "abc1234", ""
        if cmd == "git status --porcelain":
            return 0, "", ""
        if cmd == "git fetch origin --tags":
            fetch_calls += 1
            return 0, "", ""
        if cmd == "git rev-parse --short origin/main":
            return 0, "abc1234", ""
        if cmd == "git rev-list --count HEAD..origin/main":
            return 0, "0", ""
        if cmd == "git log -1 --pretty=%s origin/main":
            return 0, "Initial release", ""
        if cmd == "git describe --tags --abbrev=0 origin/main":
            return 0, "v0.2.0", ""
        raise AssertionError(f"Unexpected command: {cmd}")

    app, _ = _make_app_with_updater(tmp_path, repo_dir=repo, command_runner=fake_runner)
    with TestClient(app) as client:
        r1 = client.get("/api/v1/system/update/status")
        assert r1.status_code == 200
        body = r1.json()
        assert body["install_method"] == "git"
        assert body["can_self_update"] is True
        assert body["update_available"] is False
        assert body["commits_behind"] == 0
        assert body["current_commit"] == "abc1234"
        assert fetch_calls == 1

        # Cached second call skips git fetch
        r2 = client.get("/api/v1/system/update/status")
        assert r2.status_code == 200
        assert fetch_calls == 1

        # force=true bypasses cache
        r3 = client.get("/api/v1/system/update/status?force=true")
        assert r3.status_code == 200
        assert fetch_calls == 2


def test_updater_git_behind_by_two_commits(tmp_path: Path) -> None:
    repo = _make_git_repo(tmp_path)

    async def fake_runner(args: list[str], cwd: Path | None, timeout: float):
        cmd = _strip_safe_git_prefix(args, repo)
        if cmd == "git rev-parse --short HEAD":
            return 0, "111aaaa", ""
        if cmd == "git status --porcelain":
            return 0, "", ""
        if cmd == "git fetch origin --tags":
            return 0, "", ""
        if cmd == "git rev-parse --short origin/main":
            return 0, "222bbbb", ""
        if cmd == "git rev-list --count HEAD..origin/main":
            return 0, "2", ""
        if cmd == "git log -1 --pretty=%s origin/main":
            return 0, "Add new feature", ""
        if cmd == "git describe --tags --abbrev=0 origin/main":
            return 0, "v0.2.1", ""
        raise AssertionError(f"Unexpected command: {cmd}")

    app, _ = _make_app_with_updater(tmp_path, repo_dir=repo, command_runner=fake_runner)
    with TestClient(app) as client:
        res = client.get("/api/v1/system/update/status")
        assert res.status_code == 200
        data = res.json()
        assert data["update_available"] is True
        assert data["can_self_update"] is True
        assert data["commits_behind"] == 2
        assert data["latest_commit"] == "222bbbb"
        assert data["latest_version"] == "0.2.1"
        assert data["latest_summary"] == "Add new feature"


@respx.mock
def test_updater_docker_and_ha_github_releases_api(tmp_path: Path) -> None:
    dockerenv = tmp_path / ".dockerenv"
    dockerenv.write_text("", encoding="utf-8")

    gh_route = respx.get("https://api.github.com/repos/rbd3453/splitflap-middleware/releases/latest").mock(
        return_value=httpx.Response(
            200,
            json={
                "tag_name": "v9.9.0",
                "name": "v9.9.0 Release",
                "html_url": "https://github.com/rbd3453/splitflap-middleware/releases/tag/v9.9.0",
            },
        )
    )

    app_docker, _ = _make_app_with_updater(tmp_path / "d", dockerenv_path=dockerenv)
    with TestClient(app_docker) as client:
        res = client.get("/api/v1/system/update/status")
        assert res.status_code == 200
        data = res.json()
        assert data["install_method"] == "docker"
        assert data["can_self_update"] is False
        assert data["update_available"] is True
        assert data["latest_version"] == "9.9.0"
        assert data["release_url"].endswith("/v9.9.0")

        # Cannot self-update in Docker -> 403
        apply_res = client.post("/api/v1/system/update/apply")
        assert apply_res.status_code == 403

    # Home Assistant mode + offline fallback
    ha_opts = tmp_path / "options.json"
    ha_opts.write_text("{}", encoding="utf-8")
    gh_route.mock(side_effect=httpx.ConnectError("offline"))
    app_ha, _ = _make_app_with_updater(tmp_path / "h", ha_options_path=ha_opts)
    with TestClient(app_ha) as client:
        res = client.get("/api/v1/system/update/status")
        assert res.status_code == 200
        data = res.json()
        assert data["install_method"] == "home_assistant"
        assert data["can_self_update"] is False
        assert data["update_available"] is False
        assert data["error"] is not None


def test_apply_update_rejects_dirty_tree_and_cloud_mode(tmp_path: Path) -> None:
    repo = _make_git_repo(tmp_path)

    async def dirty_runner(args: list[str], cwd: Path | None, timeout: float):
        cmd = _strip_safe_git_prefix(args, repo)
        if cmd.startswith("git status"):
            return 0, " M src/splitflap_middleware/main.py", ""
        raise AssertionError(f"Unexpected command: {args}")

    app_dirty, _ = _make_app_with_updater(tmp_path / "dirty", repo_dir=repo, command_runner=dirty_runner)
    with TestClient(app_dirty) as client:
        res = client.post("/api/v1/system/update/apply")
        assert res.status_code == 409
        assert "uncommitted" in res.json()["detail"].lower()

    app_cloud, _ = _make_app_with_updater(
        tmp_path / "cloud", deploy_mode="cloud", api_token="cloud-tok", repo_dir=repo
    )
    with TestClient(app_cloud) as client:
        res = client.post(
            "/api/v1/system/update/apply",
            headers={"Authorization": "Bearer cloud-tok"},
        )
        assert res.status_code == 403


def test_apply_update_concurrent_lock_returns_409(tmp_path: Path) -> None:
    repo = _make_git_repo(tmp_path)

    async def noop_runner(args: list[str], cwd: Path | None, timeout: float):
        return 0, "", ""

    app, updater = _make_app_with_updater(tmp_path, repo_dir=repo, command_runner=noop_runner)

    async def _run_locked() -> int:
        async with updater._lock:
            try:
                await updater.apply_update()
                return 200
            except Exception as exc:
                from splitflap_middleware.updater import UpdateConflictError

                assert isinstance(exc, UpdateConflictError)
                return 409

    assert asyncio.run(_run_locked()) == 409

    # Also test via HTTP when lock is held
    with TestClient(app) as client:
        client.portal.call(updater._lock.acquire)
        try:
            resp = client.post("/api/v1/system/update/apply")
            assert resp.status_code == 409
            assert "already in progress" in resp.json()["detail"].lower()
        finally:
            client.portal.call(updater._lock.release)


def test_apply_update_success_with_and_without_pip_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Case 1: Only python source files changed -> pip NOT called
    repo1 = _make_git_repo(tmp_path / "r1")
    commands_1: list[list[str]] = []
    restarts_1 = 0
    rev_calls_1 = 0

    async def runner_no_pip(args: list[str], cwd: Path | None, timeout: float):
        nonlocal rev_calls_1
        commands_1.append(args)
        cmd = _strip_safe_git_prefix(args, repo1)
        if cmd == "git status --porcelain":
            return 0, "", ""
        if cmd == "git rev-parse HEAD":
            rev_calls_1 += 1
            return 0, ("oldfull" if rev_calls_1 == 1 else "newfull"), ""
        if cmd == "git rev-parse --short HEAD":
            return 0, ("1111111" if rev_calls_1 <= 1 else "2222222"), ""
        if cmd == "git pull --ff-only origin main":
            return 0, "Updating 1111111..2222222", ""
        if cmd == "git diff --name-only oldfull..newfull":
            return 0, "src/splitflap_middleware/main.py\n", ""
        raise AssertionError(f"Unexpected command: {cmd}")

    def on_restart_1() -> None:
        nonlocal restarts_1
        restarts_1 += 1

    app1, _ = _make_app_with_updater(
        tmp_path / "a1",
        repo_dir=repo1,
        command_runner=runner_no_pip,
        restart_callback=on_restart_1,
    )
    with TestClient(app1) as client:
        res = client.post("/api/v1/system/update/apply")
        assert res.status_code == 200
        data = res.json()
        assert data["status"] == "restarting"
        assert data["previous_commit"] == "1111111"
        assert data["new_commit"] == "2222222"
        assert data["pip_updated"] is False
        assert not any("pip" in c for c in commands_1)
        time.sleep(0.05)
        assert restarts_1 == 1

    # Case 2: requirements.txt and pyproject.toml changed with setuptools already installed
    repo2 = _make_git_repo(tmp_path / "r2")
    commands_2: list[list[str]] = []
    restarts_2 = 0
    rev_calls_2 = 0

    monkeypatch.setattr(importlib.util, "find_spec", lambda name: object() if name == "setuptools" else None)

    async def runner_with_pip(args: list[str], cwd: Path | None, timeout: float):
        nonlocal rev_calls_2
        commands_2.append(args)
        if args[0] == "git":
            cmd = _strip_safe_git_prefix(args, repo2)
            if cmd == "git status --porcelain":
                return 0, "", ""
            if cmd == "git rev-parse HEAD":
                rev_calls_2 += 1
                return 0, ("oldfull" if rev_calls_2 == 1 else "newfull"), ""
            if cmd == "git rev-parse --short HEAD":
                return 0, ("1111111" if rev_calls_2 <= 1 else "3333333"), ""
            if cmd == "git pull --ff-only origin main":
                return 0, "Updating 1111111..3333333", ""
            if cmd == "git diff --name-only oldfull..newfull":
                return 0, "requirements.txt\npyproject.toml\n", ""
            raise AssertionError(f"Unexpected git command: {cmd}")
        cmd = " ".join(args)
        if "-m pip install -r requirements.txt" in cmd:
            return 0, "Successfully installed", ""
        if "-m pip install --no-deps --no-build-isolation -e ." in cmd:
            return 0, "Successfully installed", ""
        raise AssertionError(f"Unexpected command: {cmd}")

    def on_restart_2() -> None:
        nonlocal restarts_2
        restarts_2 += 1

    app2, _ = _make_app_with_updater(
        tmp_path / "a2",
        repo_dir=repo2,
        command_runner=runner_with_pip,
        restart_callback=on_restart_2,
    )
    with TestClient(app2) as client:
        res = client.post("/api/v1/system/update/apply")
        assert res.status_code == 200
        data = res.json()
        assert data["status"] == "restarting"
        assert data["pip_updated"] is True
        assert any("requirements.txt" in c for c in commands_2)
        assert any("--no-build-isolation" in c for c in commands_2)
        assert not any(c[-2:] == ["install", "setuptools"] for c in commands_2)
        time.sleep(0.05)
        assert restarts_2 == 1

    # Case 3: pyproject.toml changed and setuptools is missing -> installs setuptools first
    repo3 = _make_git_repo(tmp_path / "r3")
    commands_3: list[list[str]] = []
    rev_calls_3 = 0
    monkeypatch.setattr(importlib.util, "find_spec", lambda _name: None)

    async def runner_missing_setuptools(args: list[str], cwd: Path | None, timeout: float):
        nonlocal rev_calls_3
        commands_3.append(args)
        if args[0] == "git":
            cmd = _strip_safe_git_prefix(args, repo3)
            if cmd == "git status --porcelain":
                return 0, "", ""
            if cmd == "git rev-parse HEAD":
                rev_calls_3 += 1
                return 0, ("oldfull" if rev_calls_3 == 1 else "newfull"), ""
            if cmd == "git rev-parse --short HEAD":
                return 0, ("1111111" if rev_calls_3 <= 1 else "4444444"), ""
            if cmd == "git pull --ff-only origin main":
                return 0, "Updating 1111111..4444444", ""
            if cmd == "git diff --name-only oldfull..newfull":
                return 0, "pyproject.toml\n", ""
            raise AssertionError(f"Unexpected git command: {cmd}")
        cmd = " ".join(args)
        if cmd.endswith("-m pip install setuptools"):
            return 0, "Installed setuptools", ""
        if "-m pip install --no-deps --no-build-isolation -e ." in cmd:
            return 0, "Successfully installed", ""
        raise AssertionError(f"Unexpected command: {cmd}")

    app3, _ = _make_app_with_updater(
        tmp_path / "a3",
        repo_dir=repo3,
        command_runner=runner_missing_setuptools,
    )
    with TestClient(app3) as client:
        res = client.post("/api/v1/system/update/apply")
        assert res.status_code == 200
        assert res.json()["pip_updated"] is True
        pip_cmds = [c for c in commands_3 if "-m" in c and "pip" in c]
        assert len(pip_cmds) == 2
        assert pip_cmds[0][-2:] == ["install", "setuptools"]
        assert "--no-build-isolation" in pip_cmds[1]
