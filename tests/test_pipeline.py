"""The sample FastAPI app to Spring Boot, for real, using answers written in advance instead of an AI."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent


@pytest.mark.docker
def test_sample_app_end_to_end(tmp_path):
    source = ROOT / "evals/repos/bookings-api"
    before = {p: p.read_bytes() for p in source.rglob("*") if p.is_file()}
    out = tmp_path / "out"
    command = [
        sys.executable,
        "-m",
        "apps.cli",
        str(source),
        "--to",
        "java-spring",
        "--yes",
        "--out",
        str(out),
    ]
    done = subprocess.run(
        [*command, "--replay", str(ROOT / "evals/replays/bookings-api")],
        cwd=ROOT, env={**os.environ, "PYTHONPATH": str(ROOT)}, capture_output=True, text=True, timeout=600, check=False,
    )  # fmt: skip
    assert done.returncode == 0, done.stdout + done.stderr
    run = json.loads((out / "run.json").read_text())
    assert (run["status"], run["outcome"], run["built"]) == ("completed", "full", True)
    assert len(run["outcomes"]) == 61 and sum(c["held_out"] for c in run["checks"]) == 12
    # the planted mistakes were really found and repaired
    assert run["build_repairs"] == {"Guests": 2} and run["behaviour_rounds"] == 1
    log = [json.loads(x)["message"] for x in (out / "events.jsonl").read_text().splitlines()]
    assert "60 of 61 checks match the original" in log and "61 of 61 checks match the original" in log
    assert (run["approval"]["gate"], run["approval"]["status"]) == ("start", "approved")
    assert (out / "app/pom.xml").exists() and "not an AI" in (out / "app/MIGRATION_REPORT.md").read_text()
    assert before == {
        p: p.read_bytes() for p in source.rglob("*") if p.is_file()
    }  # the source is never changed
    again = subprocess.run(
        command,
        cwd=ROOT,
        env={**os.environ, "PYTHONPATH": str(ROOT)},
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert again.returncode != 0 and "not empty" in again.stderr
