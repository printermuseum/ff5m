# Zip Application Deployment implementation
#
# Copyright (C) 2024  Eric Callahan <arksine.code@gmail.com>
#
# This file may be distributed under the terms of the GNU GPLv3 license.

from __future__ import annotations
import asyncio
import ctypes
import errno
import os
import pathlib
import shutil
import zipfile
import logging
from .app_deploy import AppDeploy
from .common import Channel, AppType
from ...utils import source_info
from ...utils import json_wrapper as jsonw

# Annotation imports
from typing import (
    TYPE_CHECKING,
    Any,
    Tuple,
    Optional,
    Dict,
    List,
    Union,
    cast
)
if TYPE_CHECKING:
    from ...confighelper import ConfigHelper
    from .update_manager import CommandHelper
    from ..file_manager.file_manager import FileManager

class ZipDeploy(AppDeploy):
    def __init__(
        self,
        config: ConfigHelper,
        cmd_helper: CommandHelper
    ) -> None:
        super().__init__(config, cmd_helper, "Zip Application")
        self._configure_path(config, False)
        if self.type == AppType.ZIP:
            self._configure_virtualenv(config)
            self._configure_dependencies(config)
            self._configure_managed_services(config)
        elif self.type == AppType.WEB:
            self.prefix = f"Web Client {self.name}: "
        self.repo = config.get('repo').strip().strip("/")
        self._configured_repo = self.repo
        self.owner, self.project_name = self.repo.split("/", 1)
        self.persistent_files: List[str] = []
        self.warnings: List[str] = []
        self.anomalies: List[str] = []
        self.version: str = "?"
        self.remote_version: str = "?"
        self.rollback_version: str = "?"
        self.rollback_repo: str = "?"
        self.last_error: str = "?"
        self._dl_info: Tuple[str, str, int] = ("?", "?", 0)
        self._is_fallback: bool = False
        self._is_prerelease: bool = False
        self._path_writable: bool = False
        self._configure_persistent_files(config)

    def _configure_persistent_files(self, config: ConfigHelper) -> None:
        pfiles = config.getlist('persistent_files', None)
        if pfiles is not None:
            self.persistent_files = [pf.strip("/") for pf in pfiles]
            for fname in (".version", "release_info.json"):
                if fname in self.persistent_files:
                    raise config.error(
                        "Invalid value for option 'persistent_files': "
                        f"'{fname}' can not be persistent."
                    )
        if (
            self.type == AppType.ZIP and
            self.virtualenv is not None and
            self.path in self.virtualenv.parents
        ):
            rel_path = str(self.virtualenv.relative_to(self.path))
            if rel_path not in self.persistent_files:
                self.persistent_files.append(rel_path)
        if self.persistent_files:
            self.log_info(f"Configured persistent files: {self.persistent_files}")

    def _get_path_error(self) -> Optional[str]:
        if not self._path_writable:
            return f"Location at option 'path: {self.path}' is not writable."
        if not self.path.is_dir():
            return f"Location at option 'path: {self.path}' is not a directory."

        repo_parent = source_info.find_git_repo(self.path)
        homedir = pathlib.Path("~").expanduser()
        if repo_parent is not None and repo_parent != homedir:
            return (
                f"Location at option 'path: {self.path}' is within a git repo. Found "
                f".git folder at '{repo_parent.joinpath('.git')}'"
            )
        return None

    def _read_release_info(
        self, path: pathlib.Path
    ) -> Optional[Tuple[str, str, Optional[str], bool]]:
        rinfo = path.joinpath("release_info.json")
        if rinfo.is_file():
            try:
                data = jsonw.loads(rinfo.read_text())
                owner, project, version = (
                    data["project_owner"], data["project_name"], data["version"]
                )
                if not all(isinstance(value, str) and value
                           for value in (owner, project, version)):
                    raise ValueError("Invalid release metadata")
                return owner, project, version, False
            except Exception:
                logging.exception("Failed to load release_info.json.")
                return None
        if self.type != AppType.WEB:
            return None

        # Legacy web packages identify themselves through their manifest.
        fallback_defs = {"mainsail": "mainsail-crew", "fluidd": "fluidd-core"}
        version_path = path.joinpath(".version")
        version = version_path.read_text().strip() if version_path.is_file() else None
        for fname in ("manifest.json", "manifest.webmanifest"):
            manifest = path.joinpath(fname)
            if not manifest.is_file():
                continue
            try:
                project = jsonw.loads(manifest.read_text())["name"].lower()
            except Exception:
                self.log_exc(f"Failed to load json from {manifest}")
                continue
            if project in fallback_defs:
                return fallback_defs[project], project, version, True
        return None

    async def _validate_release_info(self) -> None:
        self._is_valid = False
        self._is_fallback = False
        self.warnings.clear()
        path_error = self._get_path_error()
        if path_error is not None:
            self.warnings.append(path_error)
        else:
            eventloop = self.server.get_event_loop()
            info = await eventloop.run_in_thread(self._read_release_info, self.path)
            if info is not None:
                owner, project, version, self._is_fallback = info
                self._is_valid = True
                if version is not None:
                    self.version = version
                detected_repo = f"{owner}/{project}"
                if self.repo.lower() != detected_repo.lower():
                    self.anomalies.append(
                        f"Value at option 'repo: {self.repo}' does not match "
                        f"detected repo '{detected_repo}', falling back to detected version."
                    )
                    self.repo = detected_repo
                    self.owner = owner
                    self.project_name = project
        if not self._is_valid:
            self.warnings.append("Failed to validate installation")
            if self.server.is_debug_enabled():
                self.log_info("Debug Enabled, overriding validity checks")

    async def initialize(self) -> Dict[str, Any]:
        storage = await super().initialize()
        fm: FileManager = self.server.lookup_component("file_manager")
        self._path_writable = not fm.check_reserved_path(
            self.path, need_write=True, raise_error=False
        )
        if self._path_writable and not self.path.joinpath(".writeable").is_file():
            fm.add_reserved_path(f"update_manager {self.name}", self.path)
        await self._validate_release_info()
        if self._is_valid:
            # An interrupted extraction or completed exchange may leave scratch data.
            await self.server.get_event_loop().run_in_thread(
                self._cleanup_staging, self._staging_path()
            )
        if self.version == "?":
            self.version = storage.get("version", "?")
        # Cached release titles from older versions are not reliable version IDs.
        self.remote_version = storage.get('remote_release_version', "?")
        if 'remote_release_version' not in storage:
            self.last_refresh_time = 0.
        self.rollback_version = storage.get('rollback_version', self.version)
        self.rollback_repo = storage.get(
            'rollback_repo', self.repo if self._is_valid else "?"
        )
        self.last_error = storage.get('last_error', "")
        dl_info: List[Any] = storage.get('dl_info', ["?", "?", 0])
        self.dl_info = cast(Tuple[str, str, int], tuple(dl_info))
        if not self.needs_refresh():
            self._log_zipapp_info()
        return storage

    def get_persistent_data(self) -> Dict[str, Any]:
        storage = super().get_persistent_data()
        storage.update({
            "version": self.version,
            "remote_release_version": self.remote_version,
            "rollback_version": self.rollback_version,
            "rollback_repo": self.rollback_repo,
            "dl_info": list(self.dl_info),
            "last_error": self.last_error
        })
        return storage

    async def refresh(self) -> None:
        try:
            await self._validate_release_info()
            await self._get_remote_version()
        except Exception:
            logging.exception("Error Refreshing Client")
        self._log_zipapp_info()
        self._save_state()

    async def _fetch_github_version(
        self, repo: Optional[str] = None, tag: Optional[str] = None
    ) -> Dict[str, Any]:
        if repo is None:
            if not self._is_valid:
                self.log_info("Invalid Installation, aborting remote refresh")
                return {}
            repo = self.repo
        if tag is not None:
            resource = f"repos/{repo}/releases/tags/{tag}"
        elif self.channel == Channel.STABLE:
            resource = f"repos/{repo}/releases/latest"
        else:
            resource = f"repos/{repo}/releases?per_page=1"
        client = self.cmd_helper.get_http_client()
        resp = await client.github_api_request(
            resource, attempts=3, retry_pause_time=.5
        )
        release: Union[List[Any], Dict[str, Any]] = {}
        if resp.status_code == 304:
            if resp.content:
                # Not modified, however we need to restore state from
                # cached content
                release = resp.json()
            else:
                # Either not necessary or not possible to restore from cache
                return {}
        elif resp.has_error():
            self.log_info(f"Github Request Error - {resp.error}")
            self.last_error = str(resp.error)
            return {}
        else:
            release = resp.json()
        result: Dict[str, Any] = {}
        if isinstance(release, list):
            if release:
                result = release[0]
        else:
            result = release
        self.last_error = ""
        return result

    async def _get_remote_version(self, repo: Optional[str] = None) -> bool:
        result = await self._fetch_github_version(repo)
        assets = result.get('assets', [])
        if not assets:
            return False
        remote_version = result.get('tag_name') or result.get('name')
        release_asset: Dict[str, Any] = assets[0]
        dl_url: str = release_asset.get('browser_download_url', "?")
        if not remote_version or remote_version == "?" or not dl_url or dl_url == "?":
            return False

        content_type: str = release_asset.get('content_type', "?")
        size: int = release_asset.get('size', 0)
        self.remote_version = remote_version
        self.dl_info = (dl_url, content_type, size)
        self._is_prerelease = result.get('prerelease', False)
        return True

    def _log_zipapp_info(self):
        warn_str = ""
        if self.warnings or self.anomalies:
            warn_str = "\nWarnings:\n"
            warn_str += "\n".join(
                [f" {item}" for item in self.warnings + self.anomalies]
            )
        dl_url, content_type, size = self.dl_info
        self.log_info(
            f"Detected\n"
            f"Repo: {self.repo}\n"
            f"Channel: {self.channel}\n"
            f"Path: {self.path}\n"
            f"Local Version: {self.version}\n"
            f"Remote Version: {self.remote_version}\n"
            f"Valid: {self._is_valid}\n"
            f"Fallback Detected: {self._is_fallback}\n"
            f"Pre-release: {self._is_prerelease}\n"
            f"Download Url: {dl_url}\n"
            f"Download Size: {size}\n"
            f"Content Type: {content_type}\n"
            f"Rollback Version: {self.rollback_version}\n"
            f"Rollback Repo: {self.rollback_repo}"
            f"{warn_str}"
        )

    def _staging_path(self) -> pathlib.Path:
        return self.path.with_name(f".{self.path.name}.moonraker-update")

    @staticmethod
    def _cleanup_staging(path: pathlib.Path) -> None:
        try:
            shutil.rmtree(path)
        except FileNotFoundError:
            pass
        except OSError:
            logging.exception("Unable to remove ZIP update staging directory %s", path)

    @staticmethod
    def _sync_directory(path: pathlib.Path) -> None:
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)

    @classmethod
    def _sync_tree(cls, path: pathlib.Path) -> None:
        for entry in path.iterdir():
            if entry.is_symlink():
                continue
            if entry.is_dir():
                cls._sync_tree(entry)
            else:
                with entry.open("rb") as stream:
                    os.fsync(stream.fileno())
        cls._sync_directory(path)

    @staticmethod
    def _exchange_directories(first: pathlib.Path, second: pathlib.Path) -> None:
        # POSIX rename cannot replace a non-empty directory. Linux's atomic
        # exchange keeps both names valid even if power is lost at this point.
        try:
            renameat2 = ctypes.CDLL(None, use_errno=True).renameat2
        except AttributeError as exc:
            raise OSError(errno.ENOSYS, "Atomic directory exchange unavailable") from exc
        renameat2.argtypes = [ctypes.c_int, ctypes.c_char_p,
                              ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
        renameat2.restype = ctypes.c_int
        AT_FDCWD, RENAME_EXCHANGE = -100, 2
        if renameat2(AT_FDCWD, os.fsencode(first), AT_FDCWD,
                     os.fsencode(second), RENAME_EXCHANGE) != 0:
            error = ctypes.get_errno()
            raise OSError(error, os.strerror(error), str(second))

    def _copy_persistent_files(self, stage: pathlib.Path) -> None:
        for fname in self.persistent_files:
            relative = pathlib.Path(fname)
            if relative.is_absolute() or not relative.parts or ".." in relative.parts:
                raise ValueError(f"Invalid persistent path: {fname}")
            source, dest = self.path / relative, stage / relative
            if not source.exists() and not source.is_symlink():
                continue
            if (not source.parent.resolve().is_relative_to(self.path)
                    or not dest.parent.resolve().is_relative_to(stage)):
                raise ValueError(f"Persistent path outside installation: {fname}")
            dest.parent.mkdir(parents=True, exist_ok=True)
            if dest.is_dir() and not dest.is_symlink():
                shutil.rmtree(dest)
            elif dest.exists() or dest.is_symlink():
                dest.unlink()
            if source.is_dir() and not source.is_symlink():
                shutil.copytree(source, dest, symlinks=True)
            else:
                shutil.copy2(source, dest, follow_symlinks=False)

    def _extract_release(self, release_file: pathlib.Path) -> None:
        # Stage on the same filesystem as the live application, not in /tmp.
        stage = self._staging_path()
        if stage.exists():
            shutil.rmtree(stage)
        stage.mkdir()
        cleanup = True
        try:
            with zipfile.ZipFile(release_file) as zf:
                if not zf.infolist():
                    raise zipfile.BadZipFile("Release archive is empty")
                for zip_entry in zf.filelist:
                    dest = pathlib.Path(zf.extract(zip_entry, str(stage)))
                    dest.chmod((zip_entry.external_attr >> 16) & 0o777)
            self._copy_persistent_files(stage)
            if (self._read_release_info(stage) is None
                    or (self.type == AppType.WEB and not (stage / "index.html").is_file())):
                raise ValueError("Downloaded release failed to validate")
            # Flush all staged data, including delayed writes, before publishing.
            self._sync_tree(stage)
            self._exchange_directories(stage, self.path)
            cleanup = False
            try:
                self._sync_directory(self.path.parent)
            except OSError:
                # Restore the old directory if the exchange cannot be confirmed.
                # If rollback itself fails, keep the old directory in staging.
                self._exchange_directories(stage, self.path)
                cleanup = True
                self._sync_directory(self.path.parent)
                raise
            cleanup = True
        finally:
            if cleanup:
                self._cleanup_staging(stage)

    async def update(
        self,
        rollback_info: Optional[Tuple[str, str, int]] = None,
        is_recover: bool = False,
        force_dep_update: bool = False
    ) -> bool:
        if not self._is_valid and not is_recover:
            raise self.server.error(
                f"{self.prefix}Invalid install detected, aborting update"
            )
        if rollback_info is not None:
            dl_url, content_type, size = rollback_info
            start_msg = "Rolling Back..." if not is_recover else "Recovering..."
        else:
            if self.remote_version == "?":
                await self._get_remote_version()
                if self.remote_version == "?":
                    raise self.server.error(
                        f"{self.prefix}Unable to locate update"
                    )
            dl_url, content_type, size = self.dl_info
            if self.version == self.remote_version:
                # Already up to date
                return False
            start_msg = "Updating..."
        if dl_url == "?":
            raise self.server.error(f"{self.prefix}Invalid download url")
        self.notify_status(start_msg)
        self.notify_status("Downloading Release...")
        dep_info: Optional[Dict[str, Any]] = None
        if self.type == AppType.ZIP:
            dep_info = await self._collect_dependency_info()
        td = await self.cmd_helper.create_tempdir(self.name, "app")
        try:
            tempdir = pathlib.Path(td.name)
            temp_download_file = tempdir.joinpath(f"{self.name}.zip")
            client = self.cmd_helper.get_http_client()
            await client.download_file(
                dl_url, content_type, temp_download_file, size,
                self.cmd_helper.on_download_progress
            )
            self.notify_status(
                f"Download Complete, extracting release to '{self.path}'"
            )
            # Once local installation starts, let it finish (including state
            # and service restart) before releasing the full-update lock.
            installation = asyncio.create_task(self._finish_update(
                temp_download_file, dep_info, rollback_info is not None,
                is_recover, force_dep_update
            ))
            cancelled = False
            while True:
                try:
                    result = await asyncio.shield(installation)
                    break
                except asyncio.CancelledError:
                    if installation.cancelled():
                        raise
                    cancelled = True
            if cancelled:
                raise asyncio.CancelledError
            return result
        finally:
            td.cleanup()

    async def _finish_update(
        self, release_file: pathlib.Path, dep_info: Optional[Dict[str, Any]],
        rollback: bool, is_recover: bool, force_dep_update: bool
    ) -> bool:
        current_version = self.version
        event_loop = self.server.get_event_loop()
        await event_loop.run_in_thread(self._extract_release, release_file)
        if dep_info is not None:
            await self._update_dependencies(dep_info, force_dep_update)
        self.version = self.remote_version
        if is_recover:
            self.repo = self._configured_repo
            self.owner, self.project_name = self.repo.split("/", 1)
            self.anomalies.clear()
        await self._validate_release_info()
        if self._is_valid and not rollback:
            self.rollback_version = current_version
            self.rollback_repo = self.repo
        self._log_zipapp_info()
        self._save_state()
        if is_recover and not self._is_valid:
            raise self.server.error(
                f"{self.prefix}Recovery failed to validate installation"
            )
        await self.restart_service()
        if is_recover:
            msg = "Recovery Complete"
        else:
            msg = "Update Finished..." if not rollback else "Rollback Complete"
        self.notify_status(msg, is_complete=True)
        return True

    async def recover(
        self, hard: bool = False, force_dep_update: bool = False
    ) -> None:
        path_error = self._get_path_error()
        if path_error is not None:
            raise self.server.error(f"{self.prefix}{path_error}")

        # Use the configured repository, not metadata from the broken install.
        if not await self._get_remote_version(self._configured_repo):
            raise self.server.error(
                f"{self.prefix}Unable to locate recovery release"
            )

        await self.update(self.dl_info, True, force_dep_update)

    async def rollback(self) -> bool:
        if self.rollback_version == "?" or self.rollback_repo == "?":
            raise self.server.error("Incomplete Rollback Data", False)
        if self.rollback_version == self.version:
            return False
        result = await self._fetch_github_version(
            self.rollback_repo, self.rollback_version
        )
        if not result:
            raise self.server.error("Failed to retrieve release asset data")
        release_asset: Dict[str, Any] = result.get('assets', [{}])[0]
        dl_url: str = release_asset.get('browser_download_url', "?")
        content_type: str = release_asset.get('content_type', "?")
        size: int = release_asset.get('size', 0)
        dl_info = (dl_url, content_type, size)
        return await self.update(dl_info)

    def get_update_status(self) -> Dict[str, Any]:
        status = super().get_update_status()
        status.update({
            'name': self.name,
            'repo_name': self.project_name,
            'owner': self.owner,
            'version': self.version,
            'remote_version': self.remote_version,
            'rollback_version': self.rollback_version,
            'last_error': self.last_error,
            'warnings': self.warnings,
            'anomalies': self.anomalies
        })
        return status
