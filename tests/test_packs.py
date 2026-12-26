from pathlib import Path

import pytest

from core.contracts import MigrationError, RepoView, Response
from core.repo import read_repo
from packs.java_spring import JavaSpring
from packs.python_fastapi import PythonFastAPI

REPO = Path(__file__).parent.parent / "evals/repos/bookings-api"
PY, JAVA = PythonFastAPI(), JavaSpring()


def test_the_sample_is_recognised_and_other_code_is_not():
    assert PY.detect(read_repo(REPO)) == 1.0
    assert PY.detect(RepoView("x", {"main.py": "print(1)", "requirements.txt": "flask"})) == 0


def test_the_code_map_follows_imports():
    code = PY.map_code(read_repo(REPO))
    assert code.needs(["app/services/pricing.py"]) == set()
    assert code.needs(["app/routers/bookings.py"]) == {
        "app/database.py", "app/models.py", "app/schemas.py", "app/services/bookings.py", "app/services/pricing.py",
    }  # fmt: skip
    assert code.libraries == ("fastapi", "pydantic", "sqlalchemy")


def test_relative_imports_are_followed():
    code = PY.map_code(
        RepoView(
            "x",
            {
                "p/__init__.py": "",
                "p/a.py": "from . import b\nfrom .c import d",
                "p/b.py": "",
                "p/c.py": "d = 1",
            },
        )
    )
    assert next(f.imports for f in code.files if f.path == "p/a.py") == ("p/b.py", "p/c.py")


def test_how_the_original_is_started():
    spec = PY.run_spec(read_repo(REPO))
    assert "uvicorn app.main:app" in spec.start and spec.needs_database
    assert spec.env["DATABASE_URL"].startswith("postgresql+psycopg://")


def test_unreadable_code_gives_a_clear_message():
    with pytest.raises(MigrationError, match=r"bad\.py can't be read as Python"):
        PY.map_code(RepoView("x", {"bad.py": "def ("}))


def test_validation_errors_are_reduced_to_the_failing_fields():
    def error(msg, *fields):
        return Response(422, "j", {"detail": [{"loc": ["body", f], "msg": msg} for f in fields]})

    assert PY.normalise(error("one", "a", "b")) == PY.normalise(error("two", "b", "a"))
    assert PY.normalise(error("one", "a")) != PY.normalise(error("one", "b"))
    plain = Response(422, "j", {"detail": "text"})
    assert PY.normalise(plain) == plain


@pytest.mark.parametrize(
    ("path", "ok"),
    [
        ("src/main/java/com/example/bookingsapi/web/Room.java", True),
        ("src/main/java/com/example/bookingsapi/Config.java", True),
        ("src/main/resources/db/migration/V1__create_tables.sql", True),
        ("src/main/java/com/example/bookingsapi/Application.java", False),
        ("pom.xml", False),
        ("src/main/resources/application.properties", False),
        ("src/main/java/com/example/bookingsapi/../../../../../../x/A.java", False),
        ("/etc/passwd", False),
        ("src/test/java/A.java", False),
    ],
)
def test_where_new_java_files_may_go(path, ok):
    assert JAVA.allows("bookings-api", path) is ok


def test_compiler_errors_are_read_once_with_their_details():
    log = """[ERROR] COMPILATION ERROR :
[ERROR] /work/src/main/java/A.java:[12,5] cannot find symbol
  symbol:   class Foo
  location: class A
[ERROR] /work/src/main/java/A.java:[12,5] cannot find symbol
  symbol:   class Foo
  location: class A
[ERROR] -> [Help 1]"""
    [e] = JAVA.parse_errors(log)
    assert (e.path, e.line, e.message) == (
        "src/main/java/A.java",
        12,
        "cannot find symbol symbol: class Foo location: class A",
    )


def test_code_is_split_into_pieces_that_know_what_they_use():
    repo = RepoView(
        "x",
        {
            "app/models.py": "class Room:\n    pass\n\n\nclass Guest:\n    pass\n",
            "app/services/price.py": "RATE = 2\n\n\ndef total(n):\n    return n * RATE\n",
            "app/api.py": (
                "from app.models import Room\nfrom app.services import price as p\n\n\n"
                "@decorate\ndef show(room: Room):\n    return p.total(room)\n"
            ),
        },
    )
    pieces = {x.id: x for x in PythonFastAPI().pieces(repo)}
    assert set(pieces) == {
        "app/models.py::Room", "app/models.py::Guest", "app/services/price.py::RATE",
        "app/services/price.py::total", "app/api.py::show",
    }  # fmt: skip
    assert pieces["app/api.py::show"].refs == ("app/models.py::Room", "app/services/price.py::total")
    assert pieces["app/api.py::show"].text.startswith("@decorate")
    assert pieces["app/services/price.py::total"].refs == ("app/services/price.py::RATE",)
