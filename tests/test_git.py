"""Git connection checks. The fake git below stands in for the network; nothing is contacted."""

import subprocess

import pytest

from apps import git


@pytest.fixture
def fake(monkeypatch):
    answers = {}

    def run(cmd, **_):
        for key, (code, out, err) in answers.items():
            if key in cmd:
                return subprocess.CompletedProcess(cmd, code, out, err)
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(git.subprocess, "run", run)
    return answers


def test_a_good_connection_has_no_problems(fake):
    fake["--heads"] = (0, "abc\trefs/heads/main\n", "")
    assert git.check_connection("https://h/a.git", "main", "https://h/b.git") == []


def test_a_missing_branch_is_the_users_to_fix(fake):
    fake["--heads"] = (0, "", "")
    [p] = git.check_from("https://h/a.git", "dev")
    assert (p.where, p.who_fixes) == ("From", "user") and "dev" in p.message


def test_a_repo_that_can_be_read_but_not_written_is_reported(fake):
    fake["--dry-run"] = (128, "", "remote: Permission to x denied. fatal: ... 403")
    [p] = git.check_to("https://h/b.git")
    assert p.where == "To" and "not push" in p.message and p.who_fixes == "user"


def test_problems_are_split_into_user_and_admin_ones():
    assert git._explain("fatal: repository 'x' not found")[1] == "user"
    assert git._explain("fatal: could not resolve host: h")[1] == "user"
    assert git._explain("fatal: index file corrupt")[1] == "admin"


def test_bad_addresses_and_the_same_repo_twice_are_refused(fake):
    fake["--heads"] = (0, "abc\trefs/heads/main\n", "")
    assert "not a Git address" in git.check_from("not a url", "main")[0].message
    [p] = git.check_connection("https://github.com/o/r.git", "main", "https://github.com/O/r/")
    assert "same repo" in p.message


def test_git_missing_is_for_the_admin(monkeypatch):
    def missing(*a, **k):
        raise FileNotFoundError

    monkeypatch.setattr(git.subprocess, "run", missing)
    assert git.check_to("https://h/b.git")[0].who_fixes == "admin"


def test_problems_the_user_cant_fix_only_say_try_again_later():
    admin = git.GitProblem("To", "git crashed: details", "admin")
    user = git.GitProblem("To", "Check the branch name.", "user")
    assert admin.shown == "Please try again later." and user.shown == "Check the branch name."
    assert "details" not in str(git.GitError([admin]))


def test_the_to_branch_is_chosen_without_ever_writing_to_a_branch_nobody_chose():
    assert git.pick_branch("java", "main", {"main", "java"}) == ("java", False)  # exists: add a commit
    assert git.pick_branch("", "dev", {"main"}) == ("dev", True)  # empty: named after From
    assert git.pick_branch("java", "dev", {"main"}) == ("dev", True)  # missing: named after From
    assert git.pick_branch("", "main", {"main"}) == ("main-migrated", True)
    assert git.pick_branch("", "main", {"main", "main-migrated"}) == ("main-migrated-2", True)


# Real git below, against repos in a temporary folder. Nothing leaves this computer.

ME = ("-c", "user.name=t", "-c", "user.email=t@localhost")


def run(*args):
    return subprocess.run(["git", *args], capture_output=True, text=True, check=True).stdout.strip()


def bare_repo(root, name, branch, files):
    work, bare = root / f"{name}-work", root / f"{name}.git"
    run("init", "-q", "-b", branch, str(work))
    for path, text in files.items():
        (work / path).parent.mkdir(parents=True, exist_ok=True)
        (work / path).write_text(text)
    run("-C", str(work), "add", "-A")
    run("-C", str(work), *ME, "commit", "-q", "-m", "first")
    run("clone", "-q", "--bare", str(work), str(bare))
    return f"file://{bare}"


@pytest.fixture
def repos(tmp_path, monkeypatch):
    monkeypatch.setattr(git, "ADDRESS_STARTS", (*git.ADDRESS_STARTS, "file://"))
    source = bare_repo(tmp_path, "from", "dev", {"main.py": "print('hi')\n"})
    to = bare_repo(tmp_path, "to", "main", {"README.md": "keep me\n"})
    app = tmp_path / "app"
    (app / "src").mkdir(parents=True)
    (app / "src" / "App.java").write_text("class App {}\n")
    return source, to, app, tmp_path


def test_clone_copies_the_from_branch_and_remembers_its_commit(repos):
    source, _, _, tmp = repos
    cloned = git.clone(source, "dev", tmp / "copy")
    assert (tmp / "copy" / "main.py").read_text() == "print('hi')\n"
    assert cloned.commit == run("--git-dir", source.removeprefix("file://"), "rev-parse", "dev")


def test_push_makes_a_new_branch_then_adds_commits_on_top_and_never_touches_main(repos):
    _, to, app, _ = repos
    bare = to.removeprefix("file://")
    main_before = run("--git-dir", bare, "rev-parse", "main")

    first = git.push(app, to, "", "dev", "migrated")
    assert (first.branch, first.new_branch) == ("dev", True)
    assert run("--git-dir", bare, "show", "dev:src/App.java") == "class App {}"

    (app / "src" / "App.java").write_text("class App { int x; }\n")
    second = git.push(app, to, "dev", "dev", "again")
    assert (second.branch, second.new_branch) == ("dev", False)
    assert run("--git-dir", bare, "rev-parse", "dev^") == first.commit  # on top, not forced
    assert run("--git-dir", bare, "rev-parse", "main") == main_before


def test_a_missing_to_branch_named_like_an_existing_one_gets_a_new_name(repos):
    _, to, app, _ = repos
    pushed = git.push(app, to, "nope", "main", "migrated")
    assert (pushed.branch, pushed.new_branch) == ("main-migrated", True)


def test_nothing_is_pushed_when_the_new_code_holds_a_secret(repos):
    _, to, app, _ = repos
    (app / "Config.java").write_text('String key = "AKIAABCDEFGHIJKLMNOP";\n')
    with pytest.raises(git.GitError, match="secret"):
        git.push(app, to, "", "dev", "migrated")
    assert run("ls-remote", "--heads", to).count("refs/heads/") == 1
