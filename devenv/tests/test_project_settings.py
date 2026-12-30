"""Per-project settings (0010-19): the admin's file, and swaps that never lose the container.

Docker is faked (FakeDocker keeps containers in memory), so real devices and mounts are not
exercised here; the host's admin checks those."""

import asyncio
import json
import subprocess
from pathlib import Path

import pytest

from kbdevenv import project_settings, server

GPU = "nvidia.com/gpu=all"
FULL = """
[projects.demo]
memory = "32g"
cpus = 12
pids = 8192
devices = ["nvidia.com/gpu=all"]
[[projects.demo.folders]]
host = "/srv/example/assets"
container = "/mnt/assets"
read_only = false
[[projects.demo.folders]]
host = "/srv/example/reference"
container = "/mnt/reference"
"""


class FakeDocker:
    """Enough of the docker CLI for a swap: containers by name, their image run and state."""

    def __init__(self):
        self.containers: dict[str, dict] = {}
        self.commands: list[list[str]] = []
        self.missing: set[str] = set()       # host folders and devices that do not exist
        self.fail_real_run = ""              # stderr of a failing start of the project's container
        self.host_key = True
        self.count = 0

    def run(self, cmd, **kw):
        self.commands.append(cmd)
        code, out, err = self._handle(cmd[1:])
        return subprocess.CompletedProcess(cmd, code, out, err)

    def _handle(self, args):
        verb = args[0]
        if verb == "info":
            return 0, "/home/devenv/.local/share/docker\n", ""
        if verb == "inspect":
            if "{{json .Mounts}}" in args:
                return 0, json.dumps([{"Source": "/home/devenv/stack/data"},
                                      {"Source": "/run/user/1001/docker.sock"}]), ""
            box = self.containers.get(args[-1])
            return (0, "true\n" if box["running"] else "false\n", "") if box else (1, "", "No such container")
        if verb == "run":
            return self._run(args)
        if verb == "exec":
            return (0, "ssh-ed25519 AAAA host\n", "") if self.host_key else (1, "", "not ready")
        if verb == "rm":
            for name in args[2:]:
                self.containers.pop(name, None)
            return 0, "", ""
        if verb == "rename":
            if args[1] not in self.containers or args[2] in self.containers:
                return 1, "", "rename failed"
            self.containers[args[2]] = self.containers.pop(args[1])
            return 0, "", ""
        if verb in ("start", "stop"):
            if args[1] not in self.containers:
                return 1, "", "No such container"
            self.containers[args[1]]["running"] = verb == "start"
            return 0, "", ""
        return 0, "", ""

    def _run(self, args):
        name = args[args.index("--name") + 1]
        assert name not in self.containers, "name already in use"
        for i, arg in enumerate(args):
            if arg == "--mount":
                source = args[i + 1].split("source=")[1].split(",")[0]
                if source in self.missing:
                    return 125, "", f"invalid mount config for type \"bind\": bind source path does not exist: {source}"
            if arg == "--device" and args[i + 1] in self.missing:
                return 125, "", f"failed to inject CDI devices: unresolvable CDI devices {args[i + 1]}"
        if "--rm" in args:
            return 0, "", ""
        self.count += 1
        self.containers[name] = {"running": not self.fail_real_run, "id": self.count}
        return (125, "", self.fail_real_run) if self.fail_real_run else (0, "id\n", "")

    def project_run(self) -> list[str]:
        """The last command that started a project's own container."""
        return [c for c in self.commands if c[:3] == ["docker", "run", "-d"]][-1]


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "DATA", tmp_path)
    monkeypatch.setattr(server, "STATE", tmp_path / "state.json")
    monkeypatch.setattr(server, "LOGS", tmp_path / "logs")
    monkeypatch.setattr(server, "LIMITS", ("8g", "6", "4096"))
    monkeypatch.setattr(server.time, "sleep", lambda s: None)
    monkeypatch.setattr(server, "_build", lambda *a: "default image")
    monkeypatch.setattr(server, "_agent_busy", lambda project: False)
    (tmp_path / "logs").mkdir()
    server._save({"projects": {"demo": {"port": 24000, "public_key": "ssh-ed25519 AAAA"}}})
    return tmp_path


@pytest.fixture
def docker(monkeypatch):
    fake = FakeDocker()
    monkeypatch.setattr(server.subprocess, "run", fake.run)
    fake.containers["devenv-demo"] = {"running": True, "id": 0}
    return fake


def write(data_dir, text):
    (data_dir / project_settings.FILE_NAME).write_text(text)


def entry():
    return server._load()["projects"]["demo"]


def call(tool, **arguments):
    result = asyncio.run(server.build_server("127.0.0.1", 0).call_tool(tool, arguments))
    content = result[0] if isinstance(result, tuple) else result
    return content[0].text


def parse(text, name="demo"):
    path = server.DATA / project_settings.FILE_NAME
    path.write_text(text)
    return project_settings.parse(project_settings.read_file(path), name, server.LIMITS)


# ---------------------------------------------------------------- what applies

TODAY = ["docker", "run", "-d", "--name", "devenv-demo", "--restart", "unless-stopped", "--hostname", "devenv-demo",
         "-p", "127.0.0.1:24000:22", "-v", "devenv-demo-home:/home/agent",
         "-v", "devenv-demo-hostkeys:/etc/devenv/hostkeys", "--memory", "8g", "--cpus", "6", "--pids-limit", "4096",
         "--label", "devenv.project=demo", "devenv-demo:latest"]


@pytest.mark.parametrize("text", [None, "", FULL.replace("projects.demo", "projects.other")])
def test_project_without_settings_starts_exactly_as_before(data_dir, docker, monkeypatch, text):
    monkeypatch.setattr(server, "HOST_IP", "127.0.0.1")
    if text is not None:
        write(data_dir, text)
    server._provision("demo")
    assert entry()["status"] == "running"
    assert docker.project_run() == TODAY
    assert not any("--rm" in c for c in docker.commands), "no trial container"


@pytest.mark.parametrize("existing", [True, False], ids=["rebuild", "create"])
def test_settings_apply_on_create_and_rebuild(data_dir, docker, existing):
    if not existing:
        docker.containers.clear()
    write(data_dir, FULL)
    server._provision("demo")
    assert entry()["status"] == "running", entry()
    cmd = " ".join(docker.project_run())
    assert "--memory 32g --cpus 12 --pids-limit 8192" in cmd
    assert f"--device {GPU}" in cmd
    assert "--mount type=bind,source=/srv/example/assets,target=/mnt/assets --mount" in cmd
    assert "--mount type=bind,source=/srv/example/reference,target=/mnt/reference,readonly" in cmd
    assert list(docker.containers) == ["devenv-demo"]
    assert entry()["applied_settings"]["devices"] == [GPU]


def test_left_out_limits_use_the_global_ones():
    got = parse('[projects.demo]\nmemory = "16G"\n')
    assert (got.memory, got.cpus, got.pids, got.devices, got.folders) == ("16G", "6", "4096", (), ())


def test_example_file_is_valid():
    example = Path(server.__file__).resolve().parents[1] / "project-settings.example.toml"
    got = parse(example.read_text(), "example")
    assert got.devices == (GPU,) and [f.read_only for f in got.folders] == [False, True]


# ---------------------------------------------------------------- refused settings

def folder(host="/srv/a", container="/mnt/a", extra=""):
    return f'[[projects.demo.folders]]\nhost = "{host}"\ncontainer = "{container}"\n{extra}\n'


@pytest.mark.parametrize("text, message", [
    ("[projects.demo", "cannot be read"),
    ('[defaults]\nmemory = "1g"', "unknown setting defaults"),
    ("projects = 3", "must be a table"),
    ("[projects]\ndemo = 3", "must be a table"),
    ("[projects.Demo]", "not a project name"),
    ("[projects.demo]\nprivileged = true", "unknown setting privileged"),
    ("[projects.demo]\nmemory = 8", "memory must be"),
    ('[projects.demo]\nmemory = "0"', "memory must be"),
    ('[projects.demo]\ncpus = "4"', "cpus must be"),
    ("[projects.demo]\ncpus = 0", "cpus must be"),
    ("[projects.demo]\ncpus = nan", "cpus must be"),
    ("[projects.demo]\ncpus = true", "cpus must be"),
    ("[projects.demo]\npids = -1", "pids must be"),
    ("[projects.demo]\npids = 1.5", "pids must be"),
    ('[projects.demo]\ndevices = "nvidia.com/gpu=all"', "must be a list"),
    ('[projects.demo]\ndevices = ["/dev/sda"]', "not a CDI device"),
    ('[projects.demo]\nfolders = "/srv/a"', "must be a list"),
    (folder(extra="writable = true"), "unknown setting writable"),
    (folder(extra='read_only = "no"'), "read_only must be"),
    (folder(host="srv/a"), "host must be an absolute path"),
    (folder(container="mnt/a"), "container must be an absolute path"),
    ('[[projects.demo.folders]]\ncontainer = "/mnt/a"', "host must be an absolute path"),
    (folder(host="/srv/../etc"), "must not contain"),
    (folder(host="/srv/a,readonly=false"), "must not contain"),
    (folder() + folder(host="/srv/b", container="/mnt/a/b"), "overlaps /mnt/a"),
])
def test_bad_settings_are_refused(text, message):
    with pytest.raises(project_settings.SettingsError, match=message):
        parse(text)


@pytest.mark.parametrize("target", [
    "/", "/home", "/home/agent", "/home/agent/assets", "//home/agent/", "/home/./agent", "/etc", "/etc/devenv/hostkeys",
    "/var", "/var/run/docker.sock", "/run/docker.sock", "/mnt/docker.sock", "/proc", "/dev/shm", "/usr/local/bin"])
def test_protected_targets_are_refused(target):
    with pytest.raises(project_settings.SettingsError, match="is refused"):
        parse(folder(container=target))


@pytest.mark.parametrize("source", ["/", "/etc", "/var/run/docker.sock", "/run/user/1001/docker.sock", "/run/user",
                                    "/srv/docker.sock", "/proc/1", "/root/.ssh"])
def test_protected_host_paths_are_refused(source):
    with pytest.raises(project_settings.SettingsError, match="is refused"):
        parse(folder(host=source))


@pytest.mark.parametrize("source", [
    "/home/devenv/.local/share/docker/volumes/devenv-other-home/_data", "/home/devenv", "/home/devenv/stack/data",
    "/home/devenv/stack"])
def test_docker_storage_and_manager_folders_are_refused(data_dir, docker, source):
    write(data_dir, folder(host=source))
    with pytest.raises(project_settings.SettingsError, match="protected host path"):
        server._settings("demo")


def test_folders_are_refused_when_the_protected_paths_are_unknown(data_dir, docker, monkeypatch):
    write(data_dir, folder())
    monkeypatch.setattr(server.socket, "gethostname", lambda: "x")
    monkeypatch.setattr(docker, "_handle", lambda args: (1, "", "No such object"))
    with pytest.raises(project_settings.SettingsError, match="cannot check the folders"):
        server._settings("demo")


def test_folder_inside_one_an_agent_can_write_to_is_refused():
    """The agent could swap the inner folder for a link to another place on the host."""
    other = '[[projects.other.folders]]\nhost = "/srv/a"\ncontainer = "/mnt/a"\nread_only = {}\n'
    with pytest.raises(project_settings.SettingsError, match="inside /srv/a"):
        parse(other.format("false") + folder(host="/srv/a/b"))
    assert parse(other.format("true") + folder(host="/srv/a/b")).folders
    assert parse(other.format("false") + folder(host="/srv/a")).folders, "sharing the same folder is fine"


def test_a_bad_section_does_not_block_other_projects():
    text = '[projects.other]\nmemory = 3\nfolders = [1, {host = 2, read_only = false}]\n[projects.demo]\ncpus = 2\n'
    assert parse(text).cpus == "2"


# ---------------------------------------------------------------- the running container survives

@pytest.mark.parametrize("text", ["not toml [", "[projects.demo]\nprivileged = true", folder(container="/home/agent")])
def test_bad_settings_never_touch_the_running_container(data_dir, docker, monkeypatch, text):
    built = []
    monkeypatch.setattr(server, "_build", lambda *a: built.append(a))
    write(data_dir, text)
    server._provision("demo")
    assert entry()["status"] == "failed" and "project-settings.toml" in entry()["error"]
    assert docker.containers == {"devenv-demo": {"running": True, "id": 0}}
    assert built == [] and not any(c[1] in ("stop", "rm", "rename", "run") for c in docker.commands)


def test_settings_broken_during_the_build_never_touch_the_running_container(data_dir, docker, monkeypatch):
    monkeypatch.setattr(server, "_build", lambda *a: write(data_dir, "broken [") or "default image")
    server._provision("demo")
    assert entry()["status"] == "failed"
    assert docker.containers == {"devenv-demo": {"running": True, "id": 0}}


@pytest.mark.parametrize("missing, message", [
    ("/srv/example/assets", "folder /srv/example/assets does not exist on the host"),
    (GPU, f"device {GPU} is not available on the host")])
def test_missing_folder_or_device_is_named_and_the_container_kept(data_dir, docker, missing, message):
    write(data_dir, FULL)
    docker.missing = {missing}
    server._provision("demo")
    assert entry()["status"] == "failed" and message in entry()["error"]
    assert "not touched" in entry()["error"]
    assert docker.containers == {"devenv-demo": {"running": True, "id": 0}}
    assert not any(c[1] in ("stop", "rename") for c in docker.commands)
    assert "applied_settings" not in entry()


@pytest.mark.parametrize("was_running", [True, False])
def test_failed_start_restores_the_previous_container(docker, was_running):
    docker.containers["devenv-demo"]["running"] = was_running
    docker.fail_real_run = "port is already allocated"
    server._provision("demo")
    assert entry()["status"] == "failed"
    assert "port is already allocated" in entry()["error"] and "was restored" in entry()["error"]
    assert docker.containers == {"devenv-demo": {"running": was_running, "id": 0}}


def test_container_that_never_answers_is_replaced_by_the_previous_one(docker):
    docker.host_key = False
    server._provision("demo")
    assert "host key did not appear" in entry()["error"]
    assert docker.containers == {"devenv-demo": {"running": True, "id": 0}}


def test_failed_first_start_does_not_claim_a_restore(docker):
    docker.containers.clear()
    docker.fail_real_run = "boom"
    server._provision("demo")
    assert "boom" in entry()["error"] and "restor" not in entry()["error"]


def test_container_set_aside_by_an_interrupted_swap_is_the_fallback(docker):
    docker.containers = {"devenv-demo.previous": {"running": False, "id": 0}}
    docker.fail_real_run = "boom"
    server._provision("demo")
    assert docker.containers == {"devenv-demo": {"running": True, "id": 0}}


# ---------------------------------------------------------------- MCP tools

def test_status_shows_applied_and_next_settings(data_dir, docker):
    status = json.loads(call("devenv_status", project="demo"))
    assert "not recorded" in status["applied_settings"]
    assert status["settings_on_next_rebuild"] == {"memory": "8g", "cpus": "6", "pids": "4096", "devices": [],
                                                  "folders": [], "source": "defaults"}
    server._provision("demo")
    write(data_dir, FULL)
    status = json.loads(call("devenv_status", project="demo"))
    assert status["applied_settings"]["source"] == "defaults"
    assert status["settings_on_next_rebuild"]["memory"] == "32g"
    assert status["settings_on_next_rebuild"]["folders"][1] == {
        "host": "/srv/example/reference", "container": "/mnt/reference", "read_only": True}
    write(data_dir, "[projects.demo]\nnope = 1")
    assert "unknown setting nope" in json.loads(call("devenv_status", project="demo"))["settings_on_next_rebuild"]["error"]


def test_create_and_rebuild_refuse_bad_settings_at_once(data_dir, docker):
    write(data_dir, "[projects.demo]\nnope = 1\n[projects.fresh]\nnope = 1")
    assert "unknown setting nope" in call("devenv_rebuild", project="demo", default_image=True)
    assert "unknown setting nope" in call("devenv_create", project="fresh", public_key="ssh-ed25519 AAAA")
    assert list(server._load()["projects"]) == ["demo"], "a refused create records nothing"


def test_no_tool_takes_limits_devices_or_folders():
    tools = asyncio.run(server.build_server("127.0.0.1", 0).list_tools())
    arguments = {t.name: set(t.inputSchema.get("properties", {})) for t in tools}
    assert arguments == {
        "devenv_status": {"project"}, "devenv_create": {"project", "public_key", "private_key_secret"},
        "devenv_rebuild": {"project", "workspace", "default_image"},
        "devenv_install": {"project", "packages", "reason"},
        "devenv_expose": {"project", "port"}, "devenv_unexpose": {"project", "port"},
        "devenv_stop": {"project"}, "devenv_delete": {"project", "delete_home"}}


def test_recorded_state_never_grants_settings(docker):
    """state.json holds what tools recorded; only the admin's file decides."""
    server._update("demo", memory="999g", devices=[GPU], applied_settings={"memory": "999g", "devices": [GPU]})
    server._provision("demo")
    cmd = docker.project_run()
    assert "--device" not in cmd and cmd[cmd.index("--memory") + 1] == "8g"
