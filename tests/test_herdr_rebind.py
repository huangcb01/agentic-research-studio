"""Explicit Claude restoration retains task state and repairs real report reception."""
import json

import pytest

from tests.support import script_wizard

from superaris import receiver, state
from tests.test_aris_workbench import invoke, start
from tests.test_windows_runtime import portable_team  # noqa: F401
from tests.test_workbench_receiver import wait_until


@pytest.fixture
def restored_team(portable_team):
    project, fake = portable_team
    (project / "CURRENT.md").write_text("Original approved task\n", encoding="utf-8")
    launched = start(project, fake, "--preset", "cc-codex", "--task", "Original approved task")
    assert launched.returncode == 0, launched.stderr
    path = state.directory(project) / "launch.json"
    bound = state.read(path)
    bound["roles"]["main"]["native_session_id"] = "claude-original-session"
    state.write(path, bound)
    live = state.read(fake["state"])
    main = next(a for a in live["agents"].values() if a["pane_id"] == bound["roles"]["main"]["pane_id"])
    main["agent_session"] = {"value": "claude-original-session"}
    main["pid"] += 2000
    state.write(fake["state"], live)
    state.write(state.directory(project) / "receiver-control.json", {"enabled": True})
    yield project, fake, bound
    receiver.stop(project)
    wait_until(lambda: not receiver.status(project)["managed_process_alive"])


def rebind(project, fake):
    return invoke("rebind-main", project, "--herdr-bin", fake["binary"], env=fake["env"])


def test_restored_claude_receives_report_and_second_rebind_is_idempotent(restored_team):
    project, fake, before = restored_team
    root = state.directory(project)
    handle = root / "handles" / "restored.json"
    watched = invoke("watch", project, "--id", "restored", "--record", "CURRENT.md",
                     "--wait-for", "author report", "--query", "job status", "--next", "Verify result",
                     env=fake["env"])
    assert watched.returncode == 0, watched.stderr
    saved_handle = handle.read_bytes()
    commands = state.read(fake["state"])["commands"]
    original_mutations = [c for c in commands if c[:2] in (["agent", "start"], ["agent", "prompt"])]
    result = rebind(project, fake)
    assert result.returncode == 0, result.stderr
    first = json.loads(result.stdout)
    assert first["action"] == "rebound"
    after = state.read(root / "launch.json")
    expected = json.loads(json.dumps(before))
    expected["roles"]["main"]["pid"] += 2000
    assert after == expected
    assert handle.read_bytes() == saved_handle
    live = wait_until(lambda: receiver.status(project) if receiver.status(project)["receiving"] else None)
    assert live["owner"]["pid"] == after["roles"]["main"]["pid"]
    again = rebind(project, fake)
    assert again.returncode == 0, again.stderr
    second = json.loads(again.stdout)
    assert second["action"] == "unchanged"
    assert second["receiver"]["pid"] == first["receiver"]["pid"]
    assert state.read(root / "launch.json") == after
    reported = invoke("report", project, "--id", "restored", "--outcome", "completed",
                      "--message", "Restored report ready", env=fake["env"])
    assert reported.returncode == 0, reported.stderr
    report = json.loads(reported.stdout)["report"]
    wait_until(lambda: report in state.read(handle).get("reports_seen", []))
    commands = state.read(fake["state"])["commands"]
    assert [c for c in commands if c[:2] in (["agent", "start"], ["agent", "prompt"])] == original_mutations
    assert any(c[:2] == ["notification", "show"] and any("registered task restored" in x for x in c) for c in commands)


@pytest.mark.parametrize("failure", ["saved-missing", "observed-missing", "different-native", "wrong-cwd", "wrong-project"])
def test_rebind_rejects_unproven_identity_without_mutating_binding(restored_team, failure):
    project, fake, bound = restored_team
    path = state.directory(project) / "launch.json"
    live = state.read(fake["state"])
    main = next(a for a in live["agents"].values() if a["pane_id"] == bound["roles"]["main"]["pane_id"])
    if failure == "saved-missing":
        bound["roles"]["main"].pop("native_session_id")
    elif failure == "observed-missing":
        main.pop("agent_session")
    elif failure == "different-native":
        main["agent_session"]["value"] = "unrelated-session"
    elif failure == "wrong-cwd":
        main["cwd"] = str(project.parent)
    else:
        bound["project"] = str(project.parent)
    state.write(path, bound)
    state.write(fake["state"], live)
    before = path.read_bytes()
    result = rebind(project, fake)
    assert result.returncode == 1 and "Traceback" not in result.stderr
    expected_error = "cwd" if failure == "wrong-cwd" else "project" if failure == "wrong-project" else "native session"
    assert expected_error in result.stderr.lower()
    assert path.read_bytes() == before
    assert not receiver.status(project)["managed_process_alive"]
    commands = state.read(fake["state"])["commands"]
    assert not any(c[:2] in (["agent", "start"], ["agent", "prompt"])
                   for c in commands[len(live["commands"]):])


def test_wizard_offers_resumed_conversation_and_requires_confirmation(tmp_path, monkeypatch, capsys):
    from superaris import ui, wizard

    project = tmp_path.resolve()
    state.write(state.directory(project) / "launch.json", {
        "project": str(project), "session": "aris", "ui_language": "en",
        "roles": {"main": {"harness": "claude", "pane_id": "w1:p1", "native_session_id": "saved-session"}},
    })
    monkeypatch.chdir(project)
    monkeypatch.setattr(ui, "language", "en")
    # Go back once after seeing the instructions, then explicitly confirm.
    monkeypatch.setattr(wizard, "capabilities", lambda: {"herdr": "fake"})
    answers = iter(["4", "1", "", "4", "2"])
    script_wizard(monkeypatch, lambda _: next(answers))
    selection = wizard.run()
    output = capsys.readouterr().out
    assert "Reconnect a resumed Claude lead conversation" in output
    assert "saved-session" in output and "--resume" in output and "w1:p1" in output
    assert selection.arguments == ["rebind-main", str(project)]
