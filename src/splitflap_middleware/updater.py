from __future__ import annotations

import asyncio
import contextlib
import importlib.metadata
import importlib.util
import os
import re
import sys
import time
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from pathlib import Path

import httpx

from splitflap_middleware import __version__
from splitflap_middleware.config import Settings
from splitflap_middleware.models import UpdateApplyResponse, UpdateStatusResponse

CommandRunner = Callable[[list[str], Path | None, float], Awaitable[tuple[int, str, str]]]


class UpdateConflictError(Exception):
    """Raised when an update cannot proceed due to an active lock or dirty working tree."""


class UpdateNotAllowedError(Exception):
    """Raised when self-update is not supported or disabled in this deployment."""


class UpdateFailedError(Exception):
    """Raised when git pull or dependency installation fails."""


def get_installed_version() -> str:
    """Return the installed package version with fallback to __version__."""
    try:
        return importlib.metadata.version("splitflap-middleware")
    except importlib.metadata.PackageNotFoundError:
        return __version__


def _parse_version(version_str: str) -> tuple[int, ...]:
    cleaned = version_str.strip().lstrip("vV")
    parts: list[int] = []
    for segment in cleaned.split("."):
        match = re.match(r"^(\d+)", segment)
        if not match:
            break
        parts.append(int(match.group(1)))
    return tuple(parts)


def _is_writable_git_dir(candidate: Path) -> bool:
    git_entry = candidate / ".git"
    if not git_entry.exists():
        return False
    return os.access(candidate, os.W_OK) and os.access(git_entry, os.W_OK)


def _find_writable_git_repo(explicit_dir: Path | None = None) -> Path | None:
    if explicit_dir is not None:
        return explicit_dir if _is_writable_git_dir(explicit_dir) else None

    seen: set[Path] = set()
    for start in (Path(__file__).resolve().parent, Path.cwd().resolve()):
        for candidate in (start, *start.parents):
            if candidate in seen:
                continue
            seen.add(candidate)
            if _is_writable_git_dir(candidate):
                return candidate
    return None


def _git_cmd(repo_path: Path, *args: str) -> list[str]:
    return ["git", "-c", f"safe.directory={repo_path.resolve()}", *args]


async def _default_command_runner(
    args: list[str],
    cwd: Path | None,
    timeout: float,
) -> tuple[int, str, str]:
    proc = await asyncio.create_subprocess_exec(
        *args,
        cwd=str(cwd) if cwd is not None else None,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError as exc:
        with contextlib.suppress(ProcessLookupError):
            proc.kill()
        with contextlib.suppress(Exception):
            await proc.wait()
        raise TimeoutError(f"Command timed out after {timeout:.0f}s: {' '.join(args)}") from exc
    return (
        proc.returncode if proc.returncode is not None else 1,
        stdout_b.decode("utf-8", errors="replace").strip(),
        stderr_b.decode("utf-8", errors="replace").strip(),
    )


def _default_restart() -> None:
    os._exit(75)


class UpdateService:
    """Checks for middleware updates and performs safe git-based self-updates."""

    def __init__(
        self,
        *,
        settings: Settings,
        http_client: httpx.AsyncClient,
        repo_dir: Path | None = None,
        ha_options_path: Path = Path("/data/options.json"),
        dockerenv_path: Path = Path("/.dockerenv"),
        restart_callback: Callable[[], None] | None = None,
        restart_delay_seconds: float = 0.8,
        cache_ttl_seconds: float = 300.0,
        command_runner: CommandRunner | None = None,
    ) -> None:
        self.settings = settings
        self.http_client = http_client
        self._explicit_repo_dir = repo_dir
        self._ha_options_path = ha_options_path
        self._dockerenv_path = dockerenv_path
        self._restart_callback = restart_callback or _default_restart
        self._restart_delay_seconds = restart_delay_seconds
        self._cache_ttl_seconds = cache_ttl_seconds
        self._run_cmd: CommandRunner = command_runner or _default_command_runner

        self._lock = asyncio.Lock()
        self._cached_status: UpdateStatusResponse | None = None
        self._cached_at_monotonic: float = 0.0
        self._restart_task: asyncio.Task[None] | None = None

    def detect_environment(self) -> tuple[str, bool, Path | None]:
        """Return (install_method, can_self_update, repo_dir)."""
        if self.settings.deploy_mode == "cloud":
            return "cloud", False, None
        if self._ha_options_path.exists():
            return "home_assistant", False, None
        if self._dockerenv_path.exists():
            return "docker", False, None

        repo_path = _find_writable_git_repo(self._explicit_repo_dir)
        if repo_path is not None:
            can_update = bool(self.settings.allow_self_update)
            return "git", can_update, repo_path
        return "package", False, None

    async def cancel_pending_restart(self) -> None:
        """Cancel a scheduled restart task during clean app shutdown."""
        if self._restart_task is not None and not self._restart_task.done():
            self._restart_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._restart_task

    async def get_status(self, *, force: bool = False) -> UpdateStatusResponse:
        """Check for updates, caching results for cache_ttl_seconds unless force=True."""
        now_mono = time.monotonic()
        if (
            not force
            and self._cached_status is not None
            and (now_mono - self._cached_at_monotonic) < self._cache_ttl_seconds
        ):
            return self._cached_status

        install_method, can_self_update, repo_path = self.detect_environment()
        current_version = get_installed_version()
        checked_at = datetime.now(timezone.utc).isoformat()

        if install_method == "git" and repo_path is not None:
            status = await self._check_git_status(
                repo_path=repo_path,
                current_version=current_version,
                can_self_update=can_self_update,
                checked_at=checked_at,
            )
        else:
            status = await self._check_github_release_status(
                install_method=install_method,
                current_version=current_version,
                checked_at=checked_at,
            )

        self._cached_status = status
        self._cached_at_monotonic = now_mono
        return status

    async def _check_git_status(
        self,
        *,
        repo_path: Path,
        current_version: str,
        can_self_update: bool,
        checked_at: str,
    ) -> UpdateStatusResponse:
        current_commit: str | None = None
        working_tree_dirty = False

        try:
            rc_head, out_head, _ = await self._run_cmd(
                _git_cmd(repo_path, "rev-parse", "--short", "HEAD"), repo_path, 5.0
            )
            if rc_head == 0 and out_head:
                current_commit = out_head

            rc_dirty, out_dirty, _ = await self._run_cmd(
                _git_cmd(repo_path, "status", "--porcelain"), repo_path, 5.0
            )
            if rc_dirty == 0:
                working_tree_dirty = bool(out_dirty.strip())

            rc_fetch, _, err_fetch = await self._run_cmd(
                _git_cmd(repo_path, "fetch", "origin", "--tags"), repo_path, 15.0
            )
            if rc_fetch != 0:
                return UpdateStatusResponse(
                    current_version=current_version,
                    current_commit=current_commit,
                    latest_version=current_version,
                    install_method="git",
                    can_self_update=can_self_update,
                    working_tree_dirty=working_tree_dirty,
                    checked_at=checked_at,
                    error=err_fetch or "Failed to fetch updates from origin",
                )

            rc_up, out_up, _ = await self._run_cmd(
                _git_cmd(repo_path, "rev-parse", "--short", "origin/main"), repo_path, 5.0
            )
            latest_commit = out_up if rc_up == 0 and out_up else None

            rc_count, out_count, err_count = await self._run_cmd(
                _git_cmd(repo_path, "rev-list", "--count", "HEAD..origin/main"), repo_path, 5.0
            )
            if rc_count != 0:
                return UpdateStatusResponse(
                    current_version=current_version,
                    current_commit=current_commit,
                    latest_commit=latest_commit,
                    install_method="git",
                    can_self_update=can_self_update,
                    working_tree_dirty=working_tree_dirty,
                    checked_at=checked_at,
                    error=err_count or "Unable to compare HEAD with origin/main",
                )

            commits_behind = int(out_count.strip() or "0")

            rc_msg, out_msg, _ = await self._run_cmd(
                _git_cmd(repo_path, "log", "-1", "--pretty=%s", "origin/main"), repo_path, 5.0
            )
            latest_summary = out_msg if rc_msg == 0 and out_msg else None

            latest_version = current_version
            rc_tag, out_tag, _ = await self._run_cmd(
                _git_cmd(repo_path, "describe", "--tags", "--abbrev=0", "origin/main"),
                repo_path,
                5.0,
            )
            if rc_tag == 0 and out_tag:
                latest_version = out_tag.lstrip("vV")

            return UpdateStatusResponse(
                current_version=current_version,
                current_commit=current_commit,
                latest_version=latest_version,
                latest_commit=latest_commit,
                commits_behind=commits_behind,
                latest_summary=latest_summary,
                release_url=f"https://github.com/{self.settings.github_repo}/commits/main",
                update_available=commits_behind > 0,
                can_self_update=can_self_update,
                install_method="git",
                working_tree_dirty=working_tree_dirty,
                checked_at=checked_at,
            )
        except Exception as exc:
            return UpdateStatusResponse(
                current_version=current_version,
                current_commit=current_commit,
                install_method="git",
                can_self_update=can_self_update,
                working_tree_dirty=working_tree_dirty,
                checked_at=checked_at,
                error=str(exc),
            )

    async def _check_github_release_status(
        self,
        *,
        install_method: str,
        current_version: str,
        checked_at: str,
    ) -> UpdateStatusResponse:
        url = f"https://api.github.com/repos/{self.settings.github_repo}/releases/latest"
        try:
            resp = await self.http_client.get(
                url,
                headers={"Accept": "application/vnd.github+json"},
                timeout=5.0,
            )
            resp.raise_for_status()
            data = resp.json()
            tag_name = str(data.get("tag_name") or "").strip()
            latest_version = tag_name.lstrip("vV") or None
            latest_summary = str(data.get("name") or tag_name or "").strip() or None
            release_url = str(data.get("html_url") or "").strip() or None

            update_available = False
            if latest_version:
                update_available = _parse_version(latest_version) > _parse_version(current_version)

            return UpdateStatusResponse(
                current_version=current_version,
                latest_version=latest_version,
                latest_summary=latest_summary,
                release_url=release_url,
                update_available=update_available,
                can_self_update=False,
                install_method=install_method,
                working_tree_dirty=False,
                checked_at=checked_at,
            )
        except (httpx.HTTPError, ValueError, OSError) as exc:
            return UpdateStatusResponse(
                current_version=current_version,
                can_self_update=False,
                install_method=install_method,
                working_tree_dirty=False,
                checked_at=checked_at,
                error=f"Unable to check GitHub releases: {exc}",
            )

    async def apply_update(self) -> UpdateApplyResponse:
        """Fast-forward a clean git checkout, refresh changed Python deps, and schedule restart."""
        if self._lock.locked():
            raise UpdateConflictError("Update already in progress")

        async with self._lock:
            install_method, can_self_update, repo_path = self.detect_environment()
            if not can_self_update or repo_path is None:
                hints = {
                    "home_assistant": "Update via the Home Assistant Apps (Add-ons) panel.",
                    "docker": "Update with `docker compose pull && docker compose up -d`.",
                    "cloud": "Self-update is disabled in cloud deployments; redeploy the container image.",
                    "package": "Not running from a writable git checkout; reinstall via pip or git.",
                }
                detail = hints.get(
                    install_method,
                    "Self-update is disabled in configuration.",
                )
                raise UpdateNotAllowedError(detail)

            rc_dirty, out_dirty, err_dirty = await self._run_cmd(
                _git_cmd(repo_path, "status", "--porcelain"), repo_path, 5.0
            )
            if rc_dirty != 0:
                raise UpdateFailedError(err_dirty or "Failed to inspect git working tree")
            if out_dirty.strip():
                raise UpdateConflictError(
                    "Local uncommitted changes detected; cannot fast-forward safely"
                )

            rc_old_full, old_full, err_old = await self._run_cmd(
                _git_cmd(repo_path, "rev-parse", "HEAD"), repo_path, 5.0
            )
            rc_old_short, old_short, _ = await self._run_cmd(
                _git_cmd(repo_path, "rev-parse", "--short", "HEAD"), repo_path, 5.0
            )
            if rc_old_full != 0 or not old_full:
                raise UpdateFailedError(err_old or "Failed to read current git HEAD")

            rc_pull, _, err_pull = await self._run_cmd(
                _git_cmd(repo_path, "pull", "--ff-only", "origin", "main"), repo_path, 60.0
            )
            if rc_pull != 0:
                raise UpdateFailedError(err_pull or "git pull --ff-only origin main failed")

            rc_new_full, new_full, err_new = await self._run_cmd(
                _git_cmd(repo_path, "rev-parse", "HEAD"), repo_path, 5.0
            )
            rc_new_short, new_short, _ = await self._run_cmd(
                _git_cmd(repo_path, "rev-parse", "--short", "HEAD"), repo_path, 5.0
            )
            if rc_new_full != 0 or not new_full:
                raise UpdateFailedError(err_new or "Failed to read updated git HEAD")

            pip_updated = False
            if old_full != new_full:
                rc_diff, out_diff, _ = await self._run_cmd(
                    _git_cmd(repo_path, "diff", "--name-only", f"{old_full}..{new_full}"),
                    repo_path,
                    5.0,
                )
                changed_files = {
                    line.strip() for line in out_diff.splitlines() if line.strip()
                } if rc_diff == 0 else set()

                if "requirements.txt" in changed_files:
                    rc_req, _, err_req = await self._run_cmd(
                        [sys.executable, "-m", "pip", "install", "-r", "requirements.txt"],
                        repo_path,
                        180.0,
                    )
                    if rc_req != 0:
                        raise UpdateFailedError(
                            err_req or "Failed to install updated requirements.txt"
                        )
                    pip_updated = True

                if "pyproject.toml" in changed_files:
                    if importlib.util.find_spec("setuptools") is None:
                        rc_st, _, err_st = await self._run_cmd(
                            [sys.executable, "-m", "pip", "install", "setuptools"],
                            repo_path,
                            180.0,
                        )
                        if rc_st != 0:
                            raise UpdateFailedError(
                                err_st or "Failed to install setuptools"
                            )
                    rc_pkg, _, err_pkg = await self._run_cmd(
                        [
                            sys.executable,
                            "-m",
                            "pip",
                            "install",
                            "--no-deps",
                            "--no-build-isolation",
                            "-e",
                            ".",
                        ],
                        repo_path,
                        180.0,
                    )
                    if rc_pkg != 0:
                        raise UpdateFailedError(
                            err_pkg or "Failed to refresh editable package metadata"
                        )
                    pip_updated = True

            self._cached_status = None
            self._cached_at_monotonic = 0.0

            async def _delayed_restart() -> None:
                await asyncio.sleep(self._restart_delay_seconds)
                self._restart_callback()

            self._restart_task = asyncio.create_task(_delayed_restart())

            return UpdateApplyResponse(
                status="restarting",
                previous_commit=old_short if rc_old_short == 0 else old_full[:7],
                new_commit=new_short if rc_new_short == 0 else new_full[:7],
                pip_updated=pip_updated,
                message="Update installed. Restarting middleware...",
            )
