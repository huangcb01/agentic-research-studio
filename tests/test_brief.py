"""A report is a time-stamped observation, not a research verdict."""
import json
from datetime import datetime, timezone

import pytest

from superaris import board, brief, cli, usage, wizard
from tests.test_board import project, snapshot, write_json  # noqa: F401
from tests.support import script_wizard


def test_actual_watch_report_and_close(project, capsys):
    def run(*args):
        assert cli.main(list(args)) == 0
        return json.loads(capsys.readouterr().out)

    run("watch", str(project), "--id", "review", "--stage", "审阅", "--worker-role", "engineer",
        "--wait-for", "check the table", "--query", "read existing evidence", "--next", "revise")
    run("report", str(project), "--id", "review", "--outcome", "blocked",
        "--question", "Include the extra cohort?", "--message", "Scope is unclear.")
    before = snapshot(project)
    data = run("brief", str(project), "--json")
    focus = data["actions"][0]
    assert focus["stage"] == "审阅" and focus["kind"] == "question"
    assert focus["message"] == "Include the extra cohort?" and focus["next"] is None
    assert "待决定" in brief.render(data, "zh", compact=True)
    assert "Decision" in brief.render(data, "en")
    assert snapshot(project) == before
    run("report", str(project), "--id", "review", "--outcome", "completed", "--message", "Ready")
    data = run("brief", str(project), "--json")
    assert not any(a["kind"] == "question" for a in data["actions"])
    assert data["recent"][0]["acceptance"] == "not_evaluated"
    run("acknowledge", str(project), "--id", "review", "--evidence", "CURRENT.md")
    data = run("brief", str(project), "--json")
    assert all(a["id"] != "review" for a in data["actions"])
    assert any(r["id"] == "review" for r in data["recent"])


def test_window_keeps_open_work_but_not_stale_or_future_activity(project):
    root = project / ".aris/workbench"
    write_json(root / "reports/experiment/0002.json", {
        "time": "2026-11-15T23:00:00Z", "outcome": "failed", "message": "Out of memory"})
    data = board.collect(project)
    data["generated_at"] = "2026-11-17T01:00:00+00:00"
    assert len(brief.summarize(data, 24)["recent"]) == 1
    info = brief.summarize(data, 12)
    assert not info["recent"] and info["actions"][0]["kind"] == "blocked"
    data["generated_at"] = "2026-11-15T01:00:00+00:00"
    assert not brief.summarize(data)["recent"]
    data["tasks"][0]["pending_unknown"] = True
    assert brief.summarize(data)["actions"][0]["kind"] == "unknown"


@pytest.mark.parametrize("advance,expected", [(False, "pilot"), (True, "baseline")])
def test_real_run_schema_provisional_and_blocked_gate(project, advance, expected):
    write_json(project / ".aris/runs/test.json", {
        "run_id": "test", "policy": {"provisional_advances": advance},
        "phases": [{"phase": "prep", "status": "accepted"},
                   {"phase": "pilot", "status": "provisional"},
                   {"phase": "baseline", "status": "done"},
                   {"phase": "paper", "status": "pending"}],
        "gates": {"review": {"verdict": "BLOCKED", "reasons": ["not public"]}},
    })
    before = snapshot(project)
    run, = brief.collect(project)["runs"]
    assert run["resume"]["phase"] == expected
    assert run["phases"][1]["status"] == "provisional"
    assert run["blocked_gates"] == ["review"]
    assert "not public" not in str(run)
    assert snapshot(project) == before


def test_usage_only_on_explicit_request(project, monkeypatch):
    calls = []
    def collect(*args, **kwargs):
        calls.append(kwargs["hours"])
        return {"coverage": "example"}
    monkeypatch.setattr(usage, "collect", collect)
    board.collect(project)
    assert "usage" not in brief.collect(project) and not calls
    assert brief.collect(project, 8, True)["usage"]["coverage"] == "example"
    assert calls == [8]


def test_wizard_brief_is_read_only_and_cancel_keeps_binding(project, monkeypatch, capsys):
    root = project / ".aris/workbench"
    write_json(root / "reports/experiment/0002.json", {
        "time": datetime.now(timezone.utc).isoformat(), "outcome": "blocked",
        "message": "Need input", "question": "Collect more data?"})
    monkeypatch.chdir(project)
    monkeypatch.setattr(wizard, "capabilities", lambda: {"herdr": "exists"})
    script_wizard(monkeypatch, lambda _: "3")
    before = snapshot(project)
    assert wizard.run() is None
    assert "Collect more data?" in capsys.readouterr().out
    assert before == snapshot(project)


def test_empty_project_no_writes_or_unrequested_log_access(tmp_path):
    data = brief.collect(tmp_path)
    assert not data["runs"] and not data["actions"] and not data["recent"]
    assert not brief.render(data, compact=True)
    assert not list(tmp_path.iterdir())
    for hours in (0, -1, float("nan"), float("inf")):
        with pytest.raises(ValueError):
            brief.collect(tmp_path, hours)


def test_handoff_is_only_a_pointer_and_private_text_stays_out(project):
    (project / "HANDOFF.md").write_text("PRIVATE: not a report")
    data = board.collect(project)
    assert data["memory"][0]["path"] == "HANDOFF.md"
    assert "PRIVATE:" not in json.dumps(data)
    assert "HANDOFF.md" in brief.render(brief.collect(project))
