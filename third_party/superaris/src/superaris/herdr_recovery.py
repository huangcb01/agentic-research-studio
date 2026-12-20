"""Explicitly accept a resumed Claude process in the original Herdr pane."""
from __future__ import annotations

from pathlib import Path

from .bridge import quiet_listener
from .client import Herdr, verify_owner
from .hosts import selected_host
from .receiver import ensure_receiver
from .runtime import binding, save_binding
from .state import launch_lock


def resume_instructions(main: dict, language: str) -> str:
    from .platform import command_line
    from .ui import tr
    native = main.get("native_session_id")
    if not native:
        return tr("工作台未记录原 Claude 会话 ID，无法核对并接回主控。可在 Claude 中手动恢复对话；请保留项目记录。", lang=language)
    return tr("如果原主控已退出，在原 Herdr 窗格 {pane} 的项目目录中运行 {command}。等原对话出现后，选择「接回已恢复的 Claude 主控会话」。",
              lang=language, pane=main["pane_id"], command=command_line(["claude", "--resume", native]))


def rebind_main(project: Path, binary: str = "herdr") -> dict:
    """Refresh only the main PID after observing its saved native session.

    Calling this command is consent to that identity refresh, never consent to
    launch a client, replace a native session, or replay outstanding delivery.
    Retrying also repairs a receiver handoff interrupted after the local write.
    """
    project = project.expanduser().resolve()

    def inspect():
        bound = binding(project)
        if selected_host(bound) != "herdr" or bound.get("project") != str(project):
            raise ValueError("Rebind requires an existing Herdr binding for this project")
        main = bound.get("roles", {}).get("main", {})
        if main.get("harness") != "claude" or not main.get("pane_id") or not bound.get("session"):
            raise ValueError("Rebind requires the existing Herdr Claude main pane")
        live = verify_owner(Herdr(bound["session"], binary), main, project,
                            resumed_claude=True)
        return bound, main, live

    # An already healthy receiver owns listen.lock for its entire lifetime.
    # The no-write retry path only needs the launch lock and fresh observations.
    with launch_lock(project):
        initial, original, live = inspect()
        changed = original.get("pid") != live["pid"]
        result = {"action": "unchanged", "main": original}
    if changed:
        # Listen before launch avoids deadlocking a receiver writing its receipt.
        with quiet_listener(project), launch_lock(project):
            bound, main, live = inspect()
            if bound.get("session") != initial.get("session") or main != original:
                raise ValueError("The original main binding changed during recovery. Inspect it and retry rebind.")
            changed = main.get("pid") != live["pid"]
            if changed:
                # Preserve tasks, roles, packets, handles and delivery receipts.
                bound["roles"]["main"] = {**main, "pid": live["pid"]}
                save_binding(project, bound)
            result = {"action": "rebound" if changed else "unchanged", "main": bound["roles"]["main"]}
    result["receiver"] = ensure_receiver(project, binary)
    return result
