"""Per-project container settings that only the host's admin can change.

They are read from `project-settings.toml` in the manager's data folder. No MCP tool writes that
file or takes these values as arguments, so an agent can see them (devenv_status) but not change
them. This module parses and validates; it never calls Docker.
"""

from __future__ import annotations

import os
import re
import tomllib
from dataclasses import asdict, dataclass
from pathlib import Path

FILE_NAME = "project-settings.toml"
PROJECT_KEYS = ("memory", "cpus", "pids", "devices", "folders")
FOLDER_KEYS = ("host", "container", "read_only")
PROJECT_NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,40}")
MEMORY = re.compile(r"[1-9][0-9]*[bkmg]?")
# A CDI name (vendor/class=device). Plain device paths such as /dev/sda never match.
CDI_DEVICE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*/[A-Za-z0-9][A-Za-z0-9_.-]*=[A-Za-z0-9][A-Za-z0-9_.:-]*")
# Folders are passed as `--mount key=value,...`, so separators and quotes are refused.
BAD_PATH_CHARACTERS = re.compile(r'[,"\x00-\x1f\x7f]')
# In the container: the home volume (the entrypoint also chowns everything below it), host keys and
# authorized keys, the Docker socket's usual places, and the system's own directories.
PROTECTED_TARGETS = ("/home/agent", "/etc", "/run", "/var/run", "/proc", "/sys", "/dev", "/boot",
                     "/usr", "/bin", "/sbin", "/lib", "/lib64")
# On the host: system directories, and where Docker sockets live. The manager adds its own data
# folder, its socket and Docker's storage (which holds every project's volumes).
PROTECTED_SOURCES = ("/etc", "/run", "/var/run", "/proc", "/sys", "/dev", "/boot", "/root")


class SettingsError(RuntimeError):
    """The settings file, or one project's section in it, is refused."""


@dataclass(frozen=True)
class Folder:
    host: str
    container: str
    read_only: bool = True


@dataclass(frozen=True)
class Settings:
    memory: str
    cpus: str
    pids: str
    devices: tuple[str, ...] = ()
    folders: tuple[Folder, ...] = ()
    from_file: bool = False

    def run_args(self) -> list[str]:
        """The `docker run` arguments. --mount, unlike -v, fails when the host folder is missing."""
        args = ["--memory", self.memory, "--cpus", self.cpus, "--pids-limit", self.pids]
        for device in self.devices:
            args += ["--device", device]
        for folder in self.folders:
            args += ["--mount", f"type=bind,source={folder.host},target={folder.container}"
                                + (",readonly" if folder.read_only else "")]
        return args

    def describe(self) -> dict:
        out = asdict(self)
        out["source"] = FILE_NAME if out.pop("from_file") else "defaults"
        return out


def overlaps(a: str, b: str) -> bool:
    """True if the paths are equal or one contains the other."""
    return os.path.commonpath([a, b]) in (a, b)


def read_file(path: Path) -> dict:
    """The `projects` table; empty when there is no file. Problems that make the whole file
    unreliable are refused for every project."""
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as error:  # ValueError: bad TOML or bad UTF-8
        raise SettingsError(f"{FILE_NAME} cannot be read: {error}") from error
    unknown = sorted(set(data) - {"projects"})
    if unknown:
        raise SettingsError(f"{FILE_NAME}: unknown setting {', '.join(unknown)}; "
                            "each project needs its own [projects.<name>] table")
    projects = data.get("projects", {})
    if not isinstance(projects, dict):
        raise SettingsError(f"{FILE_NAME}: projects must be a table")
    for name, section in projects.items():
        if not PROJECT_NAME.fullmatch(name):
            raise SettingsError(f"{FILE_NAME}: {name!r} is not a project name "
                                "(lowercase letters, digits and hyphens)")
        if not isinstance(section, dict):
            raise SettingsError(f"{FILE_NAME}: projects.{name} must be a table")
    return projects


def _path(value: object, where: str) -> str:
    if not isinstance(value, str) or not value.startswith("/"):
        raise SettingsError(f"{where} must be an absolute path, not {value!r}")
    if ".." in value.split("/") or BAD_PATH_CHARACTERS.search(value):
        raise SettingsError(f"{where} must not contain '..', commas, quotes or control characters: {value!r}")
    return os.path.normpath("/" + value.lstrip("/"))


def _writable_hosts(projects: dict) -> set[str]:
    """Host folders that any project may write to. Lenient: a broken section elsewhere in the
    file must not block this project."""
    found = set()
    for section in projects.values():
        folders = section.get("folders")
        for folder in folders if isinstance(folders, list) else []:
            if isinstance(folder, dict) and folder.get("read_only") is False:
                try:
                    found.add(_path(folder.get("host"), "host"))
                except SettingsError:
                    pass
    return found


def _folder(raw: object, where: str, writable: set[str]) -> Folder:
    if not isinstance(raw, dict):
        raise SettingsError(f"{where} must be a table with host, container and read_only")
    unknown = sorted(set(raw) - set(FOLDER_KEYS))
    if unknown:
        raise SettingsError(f"{where}: unknown setting {', '.join(unknown)} (known: {', '.join(FOLDER_KEYS)})")
    host = _path(raw.get("host"), f"{where}.host")
    container = _path(raw.get("container"), f"{where}.container")
    read_only = raw.get("read_only", True)
    if not isinstance(read_only, bool):
        raise SettingsError(f"{where}.read_only must be true or false")
    for protected in PROTECTED_TARGETS:
        if overlaps(container, protected):
            raise SettingsError(f"{where}.container {container} is refused: it would cover the protected "
                                f"path {protected}. Use a path such as /mnt/<name>")
    if os.path.basename(container) == "docker.sock":
        raise SettingsError(f"{where}.container {container} is refused: a Docker socket is never shared")
    check_source(host, PROTECTED_SOURCES, where)
    for parent in writable:
        if host != parent and overlaps(host, parent) and len(parent) < len(host):
            # An agent could replace the inner folder with a link to anywhere on the host.
            raise SettingsError(f"{where}.host {host} is refused: it is inside {parent}, which a project "
                                "can write to. Share the outer folder, or one next to it")
    return Folder(host, container, read_only)


def check_source(host: str, protected: tuple[str, ...], where: str = "folder") -> None:
    if os.path.basename(host) == "docker.sock":
        raise SettingsError(f"{where}.host {host} is refused: a Docker socket is never shared")
    for path in protected:
        if overlaps(host, path):
            raise SettingsError(f"{where}.host {host} is refused: it overlaps the protected host path {path}")


def _number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def parse(projects: dict, name: str, defaults: tuple[str, str, str]) -> Settings:
    """The validated settings of one project; the defaults when it is not in the file."""
    memory, cpus, pids = defaults
    if name not in projects:
        return Settings(memory, cpus, pids)
    section, where = projects[name], f"{FILE_NAME}: projects.{name}"
    unknown = sorted(set(section) - set(PROJECT_KEYS))
    if unknown:
        raise SettingsError(f"{where}: unknown setting {', '.join(unknown)} (known: {', '.join(PROJECT_KEYS)})")
    if "memory" in section:
        memory = section["memory"]
        if not isinstance(memory, str) or not MEMORY.fullmatch(memory.lower()):
            raise SettingsError(f"{where}.memory must be text such as \"16g\", not {memory!r}")
    if "cpus" in section:
        value = section["cpus"]
        if not _number(value) or not 0.01 <= value < 100000:  # also refuses nan; 0 would mean unlimited
            raise SettingsError(f"{where}.cpus must be a number of at least 0.01, not {value!r}")
        cpus = str(value)
    if "pids" in section:
        value = section["pids"]
        if not _number(value) or not isinstance(value, int) or value < 1:  # 0 and -1 would mean unlimited
            raise SettingsError(f"{where}.pids must be a whole number above 0, not {value!r}")
        pids = str(value)
    devices = section.get("devices", [])
    if not isinstance(devices, list):
        raise SettingsError(f"{where}.devices must be a list")
    for device in devices:
        if not isinstance(device, str) or not CDI_DEVICE.fullmatch(device):
            raise SettingsError(f"{where}.devices: {device!r} is not a CDI device name such as \"nvidia.com/gpu=all\"")
    raw_folders = section.get("folders", [])
    if not isinstance(raw_folders, list):
        raise SettingsError(f"{where}.folders must be a list of tables ([[projects.{name}.folders]])")
    writable = _writable_hosts(projects)
    folders: list[Folder] = []
    for number, raw in enumerate(raw_folders, 1):
        folder = _folder(raw, f"{where}.folders[{number}]", writable)
        for other in folders:
            if overlaps(folder.container, other.container):
                raise SettingsError(f"{where}.folders[{number}].container {folder.container} overlaps {other.container}")
        folders.append(folder)
    return Settings(memory, cpus, pids, tuple(devices), tuple(folders), from_file=True)
