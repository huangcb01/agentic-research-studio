"""One local view of recent reports, outstanding work and ARIS phase records."""
from __future__ import annotations

from datetime import datetime
import math
from pathlib import Path
import unicodedata

from .usage_logs import timestamp


def run_view(state: dict, path: str) -> dict | None:
    """Mirror run_state.resume_point without promoting provisional reviews."""
    phases = state.get("phases")
    if not isinstance(phases, list) or not phases or not state.get("run_id"):
        return None
    if not all(isinstance(p, dict) and isinstance(p.get("phase"), str)
               and isinstance(p.get("status"), str) for p in phases):
        return None
    terminal = {"accepted", "skipped"}
    policy = state.get("policy")
    if isinstance(policy, dict) and policy.get("provisional_advances") is True:
        terminal.add("provisional")
    steps = [{k: p[k] for k in ("phase", "status")} for p in phases]
    gates = state.get("gates") or {}
    return {"id": state["run_id"], "path": path, "updated": state.get("updated"),
            "phases": steps, "resume": next((p for p in steps if p["status"] not in terminal), None),
            "blocked_gates": [name for name, gate in gates.items()
                              if isinstance(gate, dict) and gate.get("verdict") == "BLOCKED"]
            if isinstance(gates, dict) else []}


def summarize(data: dict, hours: float = 24) -> dict:
    if not math.isfinite(hours) or hours <= 0:
        raise ValueError("小时数必须为正有限数 / hours must be positive and finite")
    now = timestamp(data["generated_at"])
    recent, actions = [], []
    for task in data["tasks"]:
        reports = task["reports"]
        for report in reports:
            at = timestamp(report["time"])
            if at is not None and now - hours * 3600 <= at <= now:
                recent.append({"id": task["id"], "from": task["worker_role"], **report})
        latest = reports[-1] if reports else {}
        if task["pending_unknown"]:
            kind = "unknown"
        elif not task["active"]:
            continue
        elif latest.get("question"):
            kind = "question"
        elif latest.get("outcome") in ("blocked", "failed"):
            kind = "blocked"
        elif reports:
            kind = "check"
        else:
            kind = "waiting"
        actions.append({"id": task["id"], "kind": kind, "owner": task["owner_role"],
                        "worker": task["worker_role"], "stage": task["stage"], "outcome": latest.get("outcome"),
                        "message": latest.get("question") or latest.get("message") or task["wait_for"],
                        "next": task["next_authorized"] if kind == "check" else None,
                        "record": task["record"], "at": latest.get("time")})
    priority = ("unknown", "question", "blocked", "check", "waiting")
    actions.sort(key=lambda a: (priority.index(a["kind"]), -(timestamp(a["at"]) or 0)))
    recent.sort(key=lambda r: timestamp(r["time"]), reverse=True)
    return {"hours": hours, "recent": recent, "actions": actions,
            "inspect_roles": [r["id"] for r in data["roles"] if r["pending_unknown"]]}


def collect(project: Path, hours: float = 24, include_usage: bool = False) -> dict:
    from .board import collect as snapshot
    data = snapshot(project, hours=hours)
    result = {"project": data["project"], "generated_at": data["generated_at"],
              "runs": data["runs"], "memory": data["memory"], "warnings": data["warnings"], **data["brief"]}
    if include_usage:
        from .usage import collect as usage
        result["usage"] = usage(project, hours=hours, now=timestamp(result["generated_at"]))
    return result


def clean(value) -> str:
    text = " ".join(str(value or "—").split())
    return "".join(c for c in text if not unicodedata.category(c).startswith("C"))


def render(data: dict, language: str | None = None, *, compact: bool = False) -> str:
    en = (language or data["project"]["ui_language"]) == "en"
    labels = dict(zip(("unknown", "question", "blocked", "check", "waiting"),
                      ("Check delivery", "Decision", "Blocked", "Verify", "Waiting") if en else
                      ("投递待核", "待决定", "受阻", "待核验", "等待中")))
    recent = data["recent"]
    title = (f"Research brief · {len(recent)} reports in {data['hours']:g}h" if en else
             f"科研简报 · 近 {data['hours']:g} 小时收到 {len(recent)} 条报告")
    lines = [title]
    for role in data["inspect_roles"]:
        lines.append(f"! {clean(role)} · {labels['unknown']}")
    phase_labels = {} if en else {"done": "待验收", "accepted": "已验收", "skipped": "已跳过",
        "provisional": "临时评审", "pending": "待开始", "failed": "失败", "running": "进行中"}
    for run in data["runs"][:1 if compact else None]:
        steps = [run["resume"]] if compact and run["resume"] else run["phases"]
        lines.append(f"{clean(run['id'])} · " + " → ".join(
            f"{clean(p['phase'])} [{clean(phase_labels.get(p['status'], p['status']))}]" for p in steps))
        for gate in run["blocked_gates"]:
            lines.append(f"! {labels['blocked']} · {clean(gate)}")
    if not compact and recent:
        for item in recent:
            local_time = datetime.fromtimestamp(timestamp(item["time"])).strftime("%m-%d %H:%M")
            outcome = item["outcome"]
            if not en:
                outcome = {"completed": "已交付", "reply": "回复", "blocked": "受阻", "failed": "失败"}.get(outcome, outcome)
            lines.append(f"  {local_time}  #{clean(item['id'])}  {clean(outcome)} · {clean(item['message'])}")
    if data["actions"]:
        lines.append("Open items" if en else "仍需跟进")
    for item in data["actions"][:1 if compact else None]:
        stage = f" · {clean(item['stage'])}" if item["stage"] else ""
        lines.append(f"  {labels[item['kind']]} · {clean(item['owner'])} · #{clean(item['id'])}{stage}  {clean(item['message'])}")
        if item["next"]:
            lines.append(("  Next: " if en else "  下一步：") + clean(item["next"]))
        if not compact and item["record"]:
            lines.append("  ↳ " + clean(item["record"]))
    if compact:
        if not (recent or data["actions"] or data["inspect_roles"] or data["runs"]):
            return ""
        if recent and not data["actions"]:
            lines.append(clean(recent[0]["message"]))
        remaining = len(data["actions"]) - 1
        if remaining > 0:
            lines.append(f"+{remaining} more open items" if en else f"还有 {remaining} 项待跟进")
        return "\n".join(line[:104] for line in lines) + "\n  superaris brief · superaris doctor"
    if data["memory"]:
        lines.append("Handoff files" if en else "项目交接文件")
        lines.extend("  " + entry["path"] for entry in data["memory"])
    lines.append("Reports require verification against original records." if en else "报告内容需按原任务核验。")
    lines.extend(clean(w) for w in data["warnings"])
    if "usage" in data:
        from .usage import render as render_usage
        lines.append(render_usage(data["usage"], by_role=True, lang="en" if en else "zh"))
    return "\n".join(lines)
