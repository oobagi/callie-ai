import importlib.util
import json
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "capture.py"
spec = importlib.util.spec_from_file_location("capture", SCRIPT)
capture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(capture)


def test_defaults_cover_both_widths_and_themes():
    args = capture.parse_args(["--base-url", "http://localhost:8001", "/", "/about/"])
    assert args.widths == [390, 1440]
    assert args.themes == ["light", "dark"]
    assert args.paths == ["/", "/about/"]
    assert args.publish is None


def test_shot_names():
    assert capture.shot_name("/", 390, "dark") == "home-390-dark.png"
    assert capture.shot_name("/plan/week/", 1440, "light") == "plan-week-1440-light.png"


def test_needs_a_path_or_flow():
    with pytest.raises(SystemExit):
        capture.parse_args([])


def test_login_needs_env(monkeypatch):
    monkeypatch.delenv("CAPTURE_EMAIL", raising=False)
    with pytest.raises(SystemExit):
        capture.parse_args(["--login", "/"])


def test_session_reads_env(monkeypatch):
    monkeypatch.setenv("CAPTURE_SESSION", "abc")
    assert capture.parse_args(["--session", "/"]).session == "abc"


def test_flow_and_publish(tmp_path):
    flow = tmp_path / "flow.json"
    flow.write_text(json.dumps([{"goto": "/"}, {"fill": ["#q", "x"]}, {"wait": 100}]))
    args = capture.parse_args(["--flow", str(flow), "--publish", "12"])
    assert len(args.steps) == 3
    assert args.publish == 12


def test_bad_flow_step(tmp_path):
    flow = tmp_path / "flow.json"
    flow.write_text(json.dumps([{"hover": "a"}]))
    with pytest.raises(SystemExit):
        capture.parse_args(["--flow", str(flow)])


def test_session_needs_env(monkeypatch):
    monkeypatch.delenv("CAPTURE_SESSION", raising=False)
    with pytest.raises(SystemExit):
        capture.parse_args(["--session", "/"])
