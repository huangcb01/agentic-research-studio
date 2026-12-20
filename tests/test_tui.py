"""Exercise the inline picker in real pseudo-terminals against an isolated fake host."""
import json
import os
import signal
import subprocess
import termios

import pytest

from tests.test_superaris_wizard import Terminal, environment, SUPERARIS  # noqa: F401


@pytest.fixture
def open_menu(environment):
    terminals = []

    def open_one(size=(24, 100), *, args=(), **env):
        term = Terminal(list(args), environment["project"], {**environment["env"], "TERM": "xterm-256color",
                        **env}, language=None, size=size)
        terminals.append(term)
        return term

    yield open_one
    for term in terminals:
        term.close()


def send(term, value):
    os.write(term.master, value.encode())


def cancelled(term, environment):
    assert term.finish(timeout=5) == 0, term.text
    assert "Traceback" not in term.text
    assert term.text.count("\033[?25h") == term.text.count("\033[?25l")
    flags = termios.tcgetattr(term.master)[3]
    assert flags & termios.ICANON and flags & termios.ECHO
    assert not (environment["project"] / ".aris").exists()
    assert not json.loads(environment["state"].read_text())["commands"]


@pytest.mark.parametrize("key", ["q", "\x03", "\x04", "\x1b", "\x1b[D", "\x1b[A\x1b[Bq"])
def test_cancel_restores_terminal(open_menu, environment, key):
    term = open_menu()
    term.expect("界面语言 / Language")
    send(term, key)
    cancelled(term, environment)


@pytest.mark.parametrize("size,env", [((5, 30), {}), ((24, 80), {"TERM": "dumb"}), ((0, 0), {})])
def test_unsupported_terminal_exits_without_start(open_menu, environment, size, env):
    term = open_menu(size, **env)
    assert term.finish(5) == 2
    assert "superaris start PROJECT" in term.text
    assert "\033[?25l" not in term.text
    assert not (environment["project"] / ".aris").exists()
    assert not json.loads(environment["state"].read_text())["commands"]


def test_language_arrows_wrap_and_no_color(open_menu, environment):
    term = open_menu((8, 38), NO_COLOR="1")
    term.expect("界面语言 / Language")
    send(term, "\x1b[A\r")
    term.expect("Project directory")
    term.line("q")
    cancelled(term, environment)
    assert "\033[36m" not in term.text


def test_model_filter_chinese_id_and_cancel_summary(open_menu, environment):
    term = open_menu()
    term.expect("界面语言 / Language")
    term.line()
    term.expect("项目目录")
    term.line()
    term.expect("研究模式")
    term.line()
    term.expect("仅 Codex")
    term.line()
    term.expect("输入筛选")
    send(term, "错\r")
    term.expect("无匹配项")
    send(term, "\x7fgpt-6.1-sol\r")
    term.expect("工程：")
    term.expect("输入筛选")
    send(term, "手动\r")
    term.expect("模型 ID：")
    term.line("my-model")
    term.expect("输入筛选")
    term.line()
    term.expect("工作台名称")
    term.line()
    term.expect("本次任务")
    term.line("检查模型选择")
    term.expect("启动摘要")
    term.expect("gpt-6.1-sol")
    term.expect("my-model")
    term.expect("返回修改")
    send(term, "\x1b[A\r")
    cancelled(term, environment)


def test_resume_rejects_bad_input_paste_and_repeated_start(open_menu, environment):
    project = environment["project"]
    subprocess.run([*SUPERARIS, "start", str(project), "--session", "original", "--preset", "codex",
                    "--no-install", "--no-receiver", "--no-attach"], check=True, timeout=25,
                   env=environment["env"], capture_output=True)
    record = project / ".aris/workbench/launch.json"
    before = json.loads(record.read_text())
    def commands():
        return json.loads(environment["state"].read_text())["commands"]

    count = len(commands())
    term = open_menu()
    term.expect("如何继续")
    send(term, "\x1b[200~1\n\n\x1b[201~9\r")
    term.expect("无效输入")
    send(term, "\x1b[B\r")
    term.expect("◇")
    term.expect("项目目录")
    term.line("q")
    assert term.finish(5) == 0
    assert len(commands()) == count and json.loads(record.read_text()) == before
    for _ in range(2):
        term = open_menu()
        term.expect("如何继续")
        send(term, "\r")
        assert term.finish(20) == 0, term.text
        assert "恢复摘要" not in term.text
        assert json.loads(record.read_text())["session"] == "original"
    assert not any(cmd[:2] in (["agent", "start"], ["pane", "split"], ["agent", "prompt"])
                   for cmd in commands()[count:])


def test_sigterm_restores_keyboard(open_menu):
    term = open_menu()
    term.expect("界面语言 / Language")
    os.kill(term.pid, signal.SIGTERM)
    assert term.finish(5) == 128 + signal.SIGTERM
    flags = termios.tcgetattr(term.master)[3]
    assert flags & termios.ICANON and flags & termios.ECHO
    assert "\033[?2004l\033[?25h" in term.text


@pytest.mark.parametrize("keys", ["\x1b[200~broken paste", "\x1b[B" * 51 + "\x1b[A" * 51 + "q",
                                  "999\r\rq", "🐯乱按\r\x03"])
def test_stress_bad_input_and_arrows(open_menu, environment, keys):
    term = open_menu((6, 32))
    term.expect("界面语言 / Language")
    send(term, keys)
    cancelled(term, environment)


@pytest.mark.parametrize("host", ["orca", "rex"])
@pytest.mark.parametrize("pending", [True, False])
def test_bound_gui_menu_retains_recorded_host(open_menu, environment, host, pending):
    project = environment["project"]
    record = project / ".aris/workbench/launch.json"
    record.parent.mkdir(parents=True)
    launcher = environment["bin"] / "original launcher"
    launcher.touch()
    binding = {"host": host, f"{host}_bin": str(launcher), "session": "original",
               "ui_language": "en", "roles": {"main": {"harness": "codex"}}}
    if pending:
        binding["pending_start"] = {"roles": [{"role": "main", "harness": "codex", "model": "kept-model"}],
                                    "arguments": ["start", str(project), "--host", host]}
    record.write_text(json.dumps(binding))
    term = open_menu()
    term.expect("Existing workbench")
    term.expect(host.capitalize())
    if pending:
        term.expect("kept-model")
    term.expect("How to continue")
    send(term, "\x1b[B\x1b[B\r")
    assert term.finish(5) == 0
    assert "Workbench host" not in term.text
    assert json.loads(record.read_text()) == binding
    assert not json.loads(environment["state"].read_text())["commands"]


@pytest.mark.parametrize("changed", [False, True])
def test_missing_engineer_can_open_herdr_without_replay(open_menu, environment, changed):
    project, state = environment["project"], environment["state"]
    binary = environment["bin"] / "herdr"
    binary.write_text(binary.read_text().replace('"no such fake owner"', 'f"agent target {target} not found"'))
    subprocess.run([*SUPERARIS, "start", str(project), "--session", "original", "--preset", "codex",
                    "--no-install", "--no-receiver", "--no-attach"], check=True, timeout=25,
                   env=environment["env"], capture_output=True)
    record = project / ".aris/workbench/launch.json"
    bound = json.loads(record.read_text())
    bound["ui_language"] = "zh"
    host = json.loads(state.read_text())
    for role in bound["roles"].values():
        agent = host["agents"][role["name"]]
        role["terminal_id"] = agent["terminal_id"]
        if changed:
            agent["terminal_id"] += "-restored"
            agent["pid"] += 100
    record.write_text(json.dumps(bound))
    name = bound["roles"]["engineer"]["name"]
    host["agents"].pop(name)
    count = len(host["commands"])
    state.write_text(json.dumps(host))

    term = open_menu()
    term.expect("打开原 Herdr 会话")
    term.expect("界面语言 / Language")
    assert "修复会话" not in term.text
    send(term, "\r")
    assert term.finish(10) == 0, term.text
    assert json.loads(record.read_text()) == bound
    assert json.loads(state.read_text())["commands"][count:] == [[]]


def test_reset_only_removes_confirmed_local_binding(open_menu, environment):
    project = environment["project"]
    root = project / ".aris/workbench"
    term = open_menu(args=["reset"])
    assert term.finish() == 0 and not root.exists()
    root.mkdir(parents=True)
    record = root / "launch.json"
    other = root / "tasks.json"
    other.write_text("keep")
    bound = {"project": str(project), "session": "original", "host": "orca", "ui_language": "zh"}
    record.write_text(json.dumps(bound))
    for action in ("cancel", "changed", "confirm"):
        term = open_menu(args=["reset"])
        term.expect("确认删除绑定")
        if action == "changed":
            bound["session"] = "new"
            record.write_text(json.dumps(bound))
        send(term, "\r" if action == "cancel" else "\x1b[B\r")
        assert term.finish() == int(action == "changed"), term.text
        if action != "confirm":
            assert json.loads(record.read_text()) == bound
    assert not list(root.glob("launch*.json"))
    assert other.read_text() == "keep"
    assert not json.loads(environment["state"].read_text())["commands"]
    term = open_menu()
    term.expect("界面语言 / Language")
    send(term, "\x03")
    assert term.finish() == 0


@pytest.mark.parametrize("mode", ["cancel", "stopped", "running", "failed", "changed"])
def test_reset_herdr_stops_only_confirmed_session(open_menu, environment, mode):
    project = environment["project"]
    record = project / ".aris/workbench/launch.json"
    record.parent.mkdir(parents=True)
    bound = {"project": str(project), "session": "original"}
    record.write_text(json.dumps(bound))
    binary = environment["bin"] / "herdr"
    fake = binary.read_text().replace('assert sys.argv[1] == "--session", sys.argv', '''
if sys.argv[1:3] == ["session", "stop"]:
    state["commands"].append(sys.argv[1:])
    path.write_text(json.dumps(state))
    raise SystemExit(int(os.environ["STOP_FAIL"]))
assert sys.argv[1:3] == ["--session", "original"]
''')
    binary.write_text(fake)
    if mode == "stopped":
        from pathlib import Path
        Path(json.loads(environment["state"].read_text())["socket"]).unlink()
    term = open_menu(args=["reset"], STOP_FAIL=str(int(mode == "failed")))
    term.expect("解除绑定并关闭原 Herdr 会话")
    term.expect("取消")
    assert "仅解除绑定" not in term.text and "original" in term.text
    if mode == "changed":
        bound["session"] = "different"
        record.write_text(json.dumps(bound))
    send(term, "\r" if mode == "cancel" else "\x1b[A\r")
    assert term.finish() == int(mode in ("failed", "changed")), term.text
    commands = json.loads(environment["state"].read_text())["commands"]
    expected = [] if mode in ("cancel", "changed") else [["status"]]
    if mode in ("running", "failed"):
        expected.append(["session", "stop", "original"])
    assert commands == expected
    if mode in ("running", "stopped"):
        assert not record.exists()
    else:
        assert json.loads(record.read_text()) == bound
