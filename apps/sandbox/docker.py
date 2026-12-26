"""Runs code we don't trust in locked-down, temporary Docker containers.

Each sandbox has two private networks. "run" has no way out to the internet. "packages" is joined only
while `install` runs, and only reaches the package proxy. No key, token or host folder is ever passed in.
"""

from __future__ import annotations

import io
import json
import queue
import re
import subprocess
import tarfile
import threading
import time
import urllib.error
import urllib.request
import uuid
from dataclasses import asdict
from pathlib import Path, PurePosixPath

from core.contracts import (
    DB_HOST,
    DB_NAME,
    DB_PASSWORD,
    DB_USER,
    CommandResult,
    File,
    MigrationError,
    Response,
    RunSpec,
    Step,
)  # fmt: skip

HERE = Path(__file__).parent
APPROVED_IMAGES = ("python:3.13-slim", "maven:3.9-eclipse-temurin-21")
HELPER, DATABASE = "python:3.13-slim", "postgres:17-alpine"
PACKAGE_SITES = ("pypi.org", "files.pythonhosted.org", "repo.maven.apache.org")
PROXY = "http://proxy:3128"
COMMAND_SECONDS = 600
DONE = "code-migrator-done"
EMPTY_TABLES = (
    "SET lock_timeout='10s'; DO $x$ DECLARE t text; BEGIN SELECT string_agg(format('%I.%I', schemaname, tablename), ',') "
    "INTO t FROM pg_tables WHERE schemaname='public'; IF t IS NOT NULL THEN EXECUTE 'TRUNCATE '||t||' RESTART IDENTITY "
    "CASCADE'; END IF; END $x$;"
)
LIFETIME_SECONDS = 2 * 60 * 60  # the container removes itself after this, even if we crash
LOG_BYTES = 60_000
LOCKED = [
    "--rm", "--init", "--read-only", "--cap-drop=ALL", "--security-opt=no-new-privileges",
    "--log-opt=max-size=1m", "--label=code-migrator",
]  # fmt: skip


def docker(*args: str, stdin: bytes | None = None, timeout: int = 120, check: bool = True):
    try:
        done = subprocess.run(
            ["docker", *args], input=stdin, capture_output=True, timeout=timeout, check=False
        )
    except FileNotFoundError:
        raise MigrationError("Docker is not installed.") from None
    if check and done.returncode:
        raise MigrationError(f"Docker: {done.stderr.decode(errors='replace').strip()[-500:]}")
    return done


class Helper:
    """A process in a container that stays open and answers one line of input at a time."""

    def __init__(self, *command: str) -> None:
        self.process = subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
        )
        self.lines: queue.Queue[str | None] = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        for line in self.process.stdout:
            self.lines.put(line.rstrip("\n"))
        self.lines.put(None)

    def ask(self, text: str, seconds: float, until: str | None = None) -> list[str]:
        """Send text and read one line, or every line up to the one that equals `until`."""
        got: list[str] = []
        try:
            self.process.stdin.write(text + "\n")
            self.process.stdin.flush()
            while True:
                line = self.lines.get(timeout=seconds)
                if line is None:
                    raise OSError
                if line == until:
                    return got
                got.append(line)
                if until is None:
                    return got
        except (OSError, queue.Empty):
            self.close()
            raise MigrationError(f"A sandbox helper stopped working. {' '.join(got[-3:])[-300:]}") from None

    def close(self) -> None:
        self.process.kill()
        self.process.wait()


def docker_ready() -> None:
    if docker("info", "--format", "{{.ServerVersion}}", check=False).returncode:
        raise MigrationError("Docker is not running. Start Docker Desktop and try again.")


def package_sites_ready() -> None:
    """The sandbox downloads libraries from these sites, so the run would fail midway if one is unreachable."""
    down = []
    for site in PACKAGE_SITES:
        try:
            urllib.request.urlopen(urllib.request.Request(f"https://{site}/", method="HEAD"), timeout=10)
        except urllib.error.HTTPError:
            pass  # the site answered, which is all we need
        except (urllib.error.URLError, OSError):
            down.append(site)
    if down:
        raise MigrationError(
            f"Cannot reach {', '.join(down)}, where libraries are downloaded from. Check the internet connection."
        )


class DockerSandboxes:
    def __init__(self) -> None:
        docker_ready()

    def create(self, image: str, database: bool = False) -> DockerSandbox:
        if image not in APPROVED_IMAGES:
            raise MigrationError(f"The image {image} is not on the approved list.")
        box = DockerSandbox()
        try:
            box._create(image, database)
        except BaseException:
            box.destroy()
            raise
        return box


class DockerSandbox:
    def __init__(self) -> None:
        self.id = f"cm-{uuid.uuid4().hex[:10]}"
        self.box, self.probe, self.proxy, self.db = (
            f"{self.id}-{n}" for n in ("box", "probe", "proxy", "db")
        )
        self.run_net, self.pkg_net, self.volume = f"{self.id}-run", f"{self.id}-packages", f"{self.id}-work"
        self.has_db, self.port = False, 0
        self.sender: Helper | None = None  # both stay open, because starting one per check is slow
        self.resetter: Helper | None = None

    def _create(self, image: str, database: bool) -> None:
        self.has_db = database
        for net in (self.run_net, self.pkg_net):
            docker("network", "create", "--internal", "--label=code-migrator", net)
        docker("volume", "create", "--label=code-migrator", self.volume)
        # nocopy: otherwise Docker gives an empty volume back to root at the next mount
        docker(
            "run",
            "--rm",
            "--network=none",
            "--user=0",
            "-v",
            f"{self.volume}:/work:nocopy",
            image,
            "chown",
            "1000:1000",
            "/work",
        )
        life = str(LIFETIME_SECONDS)
        docker(
            "run", "-d", *LOCKED, "--name", self.box, "--network", self.run_net, "--network-alias", "app",
            "--user=1000:1000", "--cpus=2", "--memory=2g", "--memory-swap=2g", "--pids-limit=256",
            "--tmpfs", "/tmp:size=256m,exec,mode=1777", "-v", f"{self.volume}:/work:nocopy", "-w", "/work",
            "-e", "HOME=/work/.home", "--entrypoint", "sleep", image, life,
        )  # fmt: skip
        small = ["--memory=128m", "--memory-swap=128m", "--pids-limit=64", "--cpus=1"]
        docker(
            "run", "-d", *LOCKED, *small, "--name", self.probe, "--network", self.run_net, "--user=1000:1000",
            "-e", f"PROBE={(HERE / 'probe.py').read_text()}", HELPER, "sleep", life,
        )  # fmt: skip
        docker(
            "run", "-d", *LOCKED, *small, "--name", self.proxy, "--network", self.pkg_net, "--network-alias", "proxy",
            "--user=1000:1000", HELPER, "timeout", life, "python", "-c", (HERE / "proxy.py").read_text(),
            ",".join(PACKAGE_SITES),
        )  # fmt: skip
        docker("network", "connect", "bridge", self.proxy)
        if database:
            docker(
                "run", "-d", *LOCKED, "--name", self.db, "--network", self.run_net, "--network-alias", DB_HOST,
                "--user=postgres", "--cpus=1", "--memory=256m", "--memory-swap=256m", "--pids-limit=100",
                "--tmpfs", "/var/lib/postgresql/data:uid=70,gid=70,mode=0700,size=200m",
                "--tmpfs", "/var/run/postgresql:uid=70,gid=70", "--tmpfs", "/tmp:size=64m",
                "-e", f"POSTGRES_DB={DB_NAME}", "-e", f"POSTGRES_USER={DB_USER}", "-e", f"POSTGRES_PASSWORD={DB_PASSWORD}",
                "--entrypoint", "timeout", DATABASE, life, "docker-entrypoint.sh", "postgres",
            )  # fmt: skip

    # ---------- files ----------
    def put_files(self, files: list[File]) -> None:
        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode="w") as tar:
            for f in files:
                data, info = f.content.encode(), tarfile.TarInfo(safe_path(f.path))
                info.size, info.mode, info.mtime = len(data), 0o644, int(time.time())
                tar.addfile(info, io.BytesIO(data))
        docker("exec", "-i", self.box, "tar", "-x", "-C", "/work", "-f", "-", stdin=buffer.getvalue())

    def remove_files(self, paths: list[str]) -> None:
        if paths:
            docker("exec", self.box, "rm", "-f", "--", *(f"/work/{safe_path(p)}" for p in paths))

    # ---------- commands ----------
    def install(self, command: str) -> CommandResult:
        docker("network", "connect", self.pkg_net, self.box)
        try:
            return self._sh(command, {"HTTPS_PROXY": PROXY, "https_proxy": PROXY})
        finally:
            docker("network", "disconnect", "-f", self.pkg_net, self.box)

    def run(self, command: str) -> CommandResult:
        return self._sh(command, {})

    def _sh(self, command: str, env: dict[str, str]) -> CommandResult:
        script = f'mkdir -p $HOME; timeout -k 5 {COMMAND_SECONDS} sh -c "$CM_COMMAND" >/tmp/cm.log 2>&1; code=$?; tail -c {LOG_BYTES} /tmp/cm.log; exit $code'
        flags = [x for k, v in {**env, "CM_COMMAND": command}.items() for x in ("-e", f"{k}={v}")]
        done = docker("exec", *flags, self.box, "sh", "-c", script, timeout=COMMAND_SECONDS + 60, check=False)
        log = done.stdout.decode(errors="replace")
        if done.returncode == 124:
            log += f"\nStopped after {COMMAND_SECONDS} seconds."
        return CommandResult(done.returncode == 0, log)

    # ---------- the app ----------
    def start_app(self, spec: RunSpec) -> CommandResult:
        self.stop_app()
        self.port = spec.port
        self._close_helpers()
        if self.has_db:
            self._fresh_database()
        flags = [x for k, v in {**spec.env, "CM_COMMAND": spec.start}.items() for x in ("-e", f"{k}={v}")]
        # setsid gives the app its own process group, so stop_app can end all of it
        docker("exec", "-d", *flags, self.box, "setsid", "sh", "-c",
               'echo $$ >/tmp/app.pid; exec sh -c "$CM_COMMAND" >/tmp/app.log 2>&1')  # fmt: skip
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            time.sleep(0.5)
            if self.request([Step("GET", spec.ready_path)])[0].status:  # any answer means it is up
                if self.has_db:
                    self._db_sh(
                        f"pg_dump -U {DB_USER} -d {DB_NAME} --data-only --disable-triggers >/tmp/start.sql"
                    )
                return CommandResult(True, self._app_log())
            if docker("exec", self.box, "sh", "-c", "kill -0 $(cat /tmp/app.pid)", check=False).returncode:
                break  # it has exited
        log = self._app_log()
        self.stop_app()
        return CommandResult(False, log or "The application did not answer within 90 seconds.")

    def stop_app(self) -> None:
        docker("exec", self.box, "sh", "-c",
               "[ -f /tmp/app.pid ] && kill -9 -$(cat /tmp/app.pid) 2>/dev/null; rm -f /tmp/app.pid", check=False)  # fmt: skip

    def _app_log(self) -> str:
        return docker(
            "exec", self.box, "tail", "-c", str(LOG_BYTES), "/tmp/app.log", check=False
        ).stdout.decode(errors="replace")

    def request(self, steps: list[Step]) -> list[Response]:
        if self.sender is None:
            self.sender = Helper("docker", "exec", "-i", self.probe, "sh", "-c", 'exec python -u -c "$PROBE"')
        job = json.dumps({"base": f"http://app:{self.port}", "steps": [asdict(s) for s in steps]})
        return [Response(**r) for r in json.loads(self.sender.ask(job, 30 * len(steps) + 30)[0])]

    # ---------- the app's database ----------
    def _db_sh(self, command: str) -> None:
        docker("exec", self.db, "sh", "-ec", command)

    def _fresh_database(self) -> None:
        # the image starts a temporary server while it sets up, so wait for the real one on TCP
        self._db_sh(f"for i in $(seq 60); do pg_isready -q -h 127.0.0.1 -U {DB_USER} && break; sleep 0.5; done; "
                    f"dropdb -U {DB_USER} --maintenance-db=postgres --if-exists --force {DB_NAME}; "
                    f"createdb -U {DB_USER} --maintenance-db=postgres {DB_NAME}")  # fmt: skip

    def reset_data(self) -> None:
        """Put the data back to how it was just after the app started."""
        if not self.has_db:
            return
        if self.resetter is None:
            self.resetter = Helper(
                "docker", "exec", "-i", self.db, "psql", "-qAtX", "-v", "ON_ERROR_STOP=1", "-U", DB_USER, "-d", DB_NAME
            )  # fmt: skip
        self.resetter.ask(EMPTY_TABLES + "\n\\i /tmp/start.sql\n\\echo " + DONE, 30, DONE)

    def _close_helpers(self) -> None:
        for helper in (self.sender, self.resetter):
            if helper:
                helper.close()
        self.sender = self.resetter = None

    def destroy(self) -> None:
        self._close_helpers()
        docker("rm", "-f", self.box, self.probe, self.proxy, self.db, check=False)
        docker("volume", "rm", "-f", self.volume, check=False)
        docker("network", "rm", self.run_net, self.pkg_net, check=False)


def safe_path(path: str) -> str:
    """Refuse anything that could be written outside the workspace."""
    parts = PurePosixPath(path).parts
    if not parts or path.startswith(("/", "~")) or ".." in parts or re.search(r"[\\\0\n]", path):
        raise MigrationError(f"Unsafe file path: {path!r}")
    return str(PurePosixPath(*parts))
