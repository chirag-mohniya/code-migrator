"""What code inside the sandbox can and can't do. These run real containers."""

import pytest

import apps.sandbox.docker as sandbox
from core.contracts import File, MigrationError, RunSpec, Step

pytestmark = pytest.mark.docker
IMAGE = "python:3.13-slim"
APP = """
import http.server, json
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        data = json.dumps({'path': self.path, 'items': [{'id': 7}]}).encode()
        self.send_response(200)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.end_headers()
        self.wfile.write(data)
http.server.HTTPServer(('0.0.0.0', 8000), H).serve_forever()
"""


@pytest.fixture(scope="module")
def box():
    box = sandbox.DockerSandboxes().create(IMAGE, database=True)
    yield box
    box.destroy()


def python(code):
    return f'python -c "{code}"'


CONNECT = "import socket; socket.create_connection(('{}', {}), 4)"


def test_running_code_has_no_internet(box):
    assert not box.run(python(CONNECT.format("1.1.1.1", 443))).ok
    assert not box.run(python(CONNECT.format("pypi.org", 443))).ok
    assert not box.run(python(CONNECT.format("proxy", 3128))).ok
    assert not box.run(python(CONNECT.format("host.docker.internal", 22))).ok


def test_installing_reaches_package_sites_only(box):
    fetch = "import urllib.request as u; print(u.urlopen('{}', timeout=20).status)"
    assert box.install(python(fetch.format("https://pypi.org/simple/pip/"))).log.strip() == "200"
    blocked = box.install(python(fetch.format("https://example.com")))
    assert not blocked.ok and "403" in blocked.log
    assert not box.install(python(CONNECT.format("1.1.1.1", 443))).ok
    # and the way out is closed again afterwards
    assert not box.run(python(CONNECT.format("proxy", 3128))).ok


def test_code_is_not_root_and_cannot_change_the_system(box):
    assert box.run("id -u").log.strip() == "1000"
    assert not box.run("touch /usr/x").ok
    assert "NoNewPrivs:\t1" in box.run("cat /proc/self/status").log
    assert "CapEff:\t0000000000000000" in box.run("cat /proc/self/status").log


def test_nothing_from_this_computer_is_visible(box, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "must-not-leak")
    assert "must-not-leak" not in box.run("env").log
    assert not box.run("ls /Users /var/run/docker.sock").ok


def test_limits_are_set(box):
    assert box.run("cat /sys/fs/cgroup/memory.max").log.strip() == str(2 * 1024**3)
    assert box.run("cat /sys/fs/cgroup/pids.max").log.strip() == "256"


def test_a_command_that_never_ends_is_stopped(box, monkeypatch):
    monkeypatch.setattr(sandbox, "COMMAND_SECONDS", 1)
    done = box.run("sleep 30")
    assert not done.ok and "Stopped after 1 seconds" in done.log


@pytest.mark.parametrize("path", ["/etc/x", "../x", "a/../../x", "~/x", "", "a\\b"])
def test_files_cannot_be_written_outside_the_workspace(box, path):
    with pytest.raises(MigrationError, match="Unsafe"):
        box.put_files([File(path, "x")])


def test_unknown_images_are_refused():
    with pytest.raises(MigrationError, match="approved list"):
        sandbox.DockerSandboxes().create("ubuntu")


def test_an_app_that_exits_is_reported_with_its_log(box):
    done = box.start_app(RunSpec(IMAGE, python("print('no config'); raise SystemExit(1)"), 8000, "/"))
    assert not done.ok and "no config" in done.log


def test_requests_and_saved_values(box):
    box.put_files([File("app.py", APP)])
    assert box.start_app(RunSpec(IMAGE, "python app.py", 8000, "/")).ok
    first, second, third = box.request([
        Step("GET", "/a", save={"x": "items.0.id"}), Step("GET", "/b/{{x}}"), Step("GET", "/{{missing}}"),
    ])  # fmt: skip
    assert first.kind == "application/json" and second.body["path"] == "/b/7" and third.status == 0
    # nothing is remembered from one check to the next
    assert box.request([Step("GET", "/{{x}}")])[0].status == 0
    box.stop_app()
    assert box.request([Step("GET", "/")])[0].status == 0


def test_everything_is_removed_afterwards():
    other = sandbox.DockerSandboxes().create(IMAGE)

    def names():
        lists = (
            ["ps", "-a", "--format", "{{.Names}}"],
            ["volume", "ls", "-q"],
            ["network", "ls", "--format", "{{.Name}}"],
        )
        return "".join(sandbox.docker(*command).stdout.decode() for command in lists)

    assert other.id in names()
    other.destroy()
    assert other.id not in names()


def test_an_unreachable_package_site_is_reported(monkeypatch):
    import urllib.error

    from apps.sandbox import docker as d

    def down(*a, **k):
        raise urllib.error.URLError("no network")

    monkeypatch.setattr(d.urllib.request, "urlopen", down)
    with pytest.raises(MigrationError, match="pypi.org"):
        d.package_sites_ready()
