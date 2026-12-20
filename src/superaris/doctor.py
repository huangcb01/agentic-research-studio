"""Read-only project diagnostics; saved receipts are never proof of a live owner."""
from __future__ import annotations

from pathlib import Path

from .client import Herdr, HerdrError, OwnerProcessChanged, herdr_error_body, verify_owner
from .platform import command_line
from .state import directory, read


def collect(project: Path, binary: str = 'herdr', offline: bool = False) -> dict:
    project = project.expanduser().resolve()
    result = {"project": str(project), "offline": offline, "read_only": True,
              "roles": {}, "findings": [], "unknown_deliveries": []}

    def finding(code, status, zh, en, advice_zh='', advice_en=''):
        result['findings'].append({"code": code, "status": status,
                                   "message": {"zh": zh, "en": en},
                                   "advice": {"zh": advice_zh, "en": advice_en}})

    root = directory(project)

    def metadata(name):
        try:
            if not (root / name).resolve().is_relative_to(project):
                raise ValueError("outside project")
            value = read(root / name, {})
            if not isinstance(value, dict):
                raise ValueError('expected a JSON object')
            return value
        except (OSError, ValueError) as exc:
            finding('invalid_metadata', 'unknown', f'{name} 无法读取：{exc}',
                    f'Cannot read {name}: {exc}', '检查原文件，保留现有记录。',
                    'Inspect the original file and preserve existing records.')
            return {}

    bound = metadata('launch.json')
    result['language'] = bound.get('ui_language', 'zh')
    result['host'] = bound.get('host', 'herdr') if bound else None
    result['session'] = bound.get('session')
    record = metadata('receiver.json')
    control = metadata('receiver-control.json')
    outcome = record.get('outcome')
    result['receiver'] = {"status": record.get('status'),
                          "reason": outcome.get('reason') if isinstance(outcome, dict) else None,
                          "enabled": control.get('enabled'),
                          "observation": "recorded_unverified"}
    result['pending_start'] = bool(bound.get('pending_start'))
    if control.get('enabled') is False:
        finding('receiver_disabled', 'disabled', '本项目收件已显式停用。',
                'Receiving is explicitly disabled for this project.')
    if not bound:
        finding('launch_missing', 'unbound', '未找到可用的项目启动绑定。',
                'No usable project launch binding was found.',
                '检查所选项目目录；需要新团队时使用 SuperARIS 启动入口。',
                'Check the selected project; use the SuperARIS start entry if a new team is needed.')
        return result
    if bound.get('project') != str(project):
        finding('project_mismatch', 'unknown', '绑定中的项目目录不匹配，未查询宿主。',
                'The recorded project directory differs; the host was not queried.')
        return result
    if result['pending_start']:
        finding('pending_start', 'pending', '上次启动未完成。', 'Startup was interrupted.',
                '在此项目运行 superaris，沿原选择继续；先核实未知投递。',
                'Run superaris in this project to continue the saved choices. Check uncertain deliveries first.')
    roles = bound.get('roles', {})
    if not isinstance(roles, dict):
        finding('invalid_roles', 'unknown', '启动记录的 roles 格式无效。', 'Launch roles are malformed.')
        return result
    for name, role in roles.items():
        if not isinstance(role, dict):
            finding('invalid_role', 'unknown', f'{name} 角色记录格式无效。', f'Role {name} is malformed.')
            continue
        result['roles'][name] = {"pane_id": role.get('pane_id'), "harness": role.get('harness'),
                                 "state": "recorded_unverified"}
        delivery = role.get('delivery')
        phase = delivery.get('phase') if isinstance(delivery, dict) else None
        if role.get('launch_phase') == 'unknown' or phase in {'attempting', 'unknown'}:
            result['unknown_deliveries'].append({"role": name, "source": "launch.json"})
    bridge = metadata('bridge.json')
    attempts = bridge.get('attempts', {})
    if not isinstance(attempts, dict):
        finding('invalid_attempts', 'unknown', '投递尝试记录格式无效。', 'Delivery attempts are malformed.')
        attempts = {}
    for handle, attempt in attempts.items():
        item = {"handle": handle, "source": "bridge.json"}
        if isinstance(attempt, dict):
            signal = attempt.get('signal')
            if isinstance(signal, dict):
                item['role'] = signal.get('context_role') or signal.get('owner_role')
        result['unknown_deliveries'].append(item)
    if result['unknown_deliveries']:
        finding('unknown_delivery', 'unknown', '存在尚未核实的投递记录。', 'There are unresolved delivery attempts.',
                '先检查实际主控输入和回执，再用 resolve-delivery 指定证据与结果；不要直接重发。',
                'Inspect actual owner input and receipts, then use resolve-delivery with evidence and a resolution; avoid resending.')
    if not offline:
        from .platform import FileLock, LockBusy
        path = root / 'receiver-owner.lock'
        try:
            if not path.resolve().is_relative_to(project):
                raise ValueError('outside project')
            with FileLock(path, blocking=False, observe=True):
                held = False
        except FileNotFoundError:
            held = False
        except LockBusy:
            held = True
        except (OSError, ValueError):
            held = None
        result['receiver']['lock_held'] = held
        if held is False and record.get('status') == 'running':
            finding('receiver_stale', 'stale', '收件器记录为运行中，但当前没有进程持有项目收件器锁。',
                    'The receiver was recorded running, but its project lock is free.',
                    '核实主控后按需启动收件器。', 'Check the lead before restarting the receiver.')
    if offline or result['host'] in {'orca', 'rex'}:
        finding('owner_unverified', 'recorded_unverified', '角色仅为已保存记录，本次未查询宿主。',
                'Roles are saved records only; the host was not queried.')
        return result
    if result['host'] != 'herdr' or not bound.get('session'):
        finding('host_invalid', 'unknown', '宿主或显式会话绑定无效，未查询宿主。',
                'The host or explicit session binding is invalid; the host was not queried.')
        return result
    try:
        client = Herdr(bound['session'], binary)
    except ValueError as exc:
        finding('session_invalid', 'unknown', str(exc), str(exc))
        return result
    for name, role in roles.items():
        if not isinstance(role, dict):
            continue
        observation = result['roles'][name]
        try:
            live = verify_owner(client, role, project)
            observation.update(state='verified', status=live.get('status'), pid=live.get('pid'))
        except (OSError, ValueError, RuntimeError, KeyError) as exc:
            observation.update(state=getattr(exc, 'owner_state', 'unverified'), error=str(exc))
            finding('owner_unavailable', observation['state'], f'{name} 身份未通过核验：{exc}',
                    f'{name} ownership could not be verified: {exc}',
                    '检查原会话和窗格，保留原任务与记录。', 'Inspect the original session and pane; preserve tasks and records.')
            if name != 'main' or role.get('harness') != 'claude' or not role.get('native_session_id'):
                continue
            # Agent records disappear after exit; only a matching original
            # terminal and its foreground shell provide an actionable resume.
            if isinstance(exc, HerdrError) and herdr_error_body(exc).get('code') == 'agent_not_found':
                try:
                    pane = client.json('pane', 'get', role['pane_id'], timeout=3)['pane']
                    terminal = role.get('terminal_id')
                    if not terminal or pane.get('terminal_id') != terminal or pane.get('pane_id') != role['pane_id']:
                        continue
                    info = client.json('pane', 'process-info', '--pane', role['pane_id'], timeout=3)['process_info']
                    shell = info.get('shell_pid')
                    processes = info.get('foreground_processes', [])
                    if type(shell) is int and shell > 0 and len(processes) == 1 and processes[0].get('pid') == shell:
                        observation['state'] = 'shell'
                except (OSError, ValueError, RuntimeError, KeyError):
                    pass
            if observation['state'] == 'shell':
                command = command_line(['claude', '--resume', role['native_session_id']])
                finding('resume_main', 'manual', f'原主控窗格 {role.get("pane_id")} 已回到 shell；可在原窗格恢复：{command}',
                        f'The original main pane {role.get("pane_id")} is a shell; resume in that pane: {command}',
                        '恢复后在另一终端运行：' + command_line(['superaris', 'rebind-main', str(project), '--herdr-bin', binary]),
                        'After resuming, run in another terminal: ' + command_line(['superaris', 'rebind-main', str(project), '--herdr-bin', binary]))
            # Only verify_owner's explicit foreground PID mismatch justifies
            # another identity read with the resumed-Claude continuity checks.
            elif isinstance(exc, OwnerProcessChanged):
                try:
                    verify_owner(client, role, project, resumed_claude=True)
                except (OSError, ValueError, RuntimeError, KeyError):
                    pass
                else:
                    observation['resumed_native_session_verified'] = True
                    command = command_line(['superaris', 'rebind-main', str(project), '--herdr-bin', binary])
                    finding('rebind_main', 'manual', '已核实原 Claude 对话的新前台进程，可显式接回。',
                            'The resumed original Claude conversation is verified; explicitly rebind it.', command, command)
    return result


def render(data: dict, language=None) -> str:
    lang = language or data.get('language', 'zh')
    lang = 'en' if str(lang).startswith('en') else 'zh'
    title = 'SuperARIS diagnosis (read-only)' if lang == 'en' else 'SuperARIS 诊断（只读）'
    lines = [title, data['project']]
    if data.get('session'):
        lines.append(f"Herdr session: {data['session']}" if data.get('host') == 'herdr' else f"Session: {data['session']}")
    receiver = data.get('receiver', {})
    label = 'Receiver (saved, not live verified)' if lang == 'en' else '收件器（保存记录，未核实在线）'
    lines.append(f"{label}: {receiver.get('status') or '-'}; reason={receiver.get('reason') or '-'}")
    if 'lock_held' in receiver:
        label = 'Receiver lock' if lang == 'en' else '收件器锁'
        states = ('free', 'held', 'unknown') if lang == 'en' else ('空闲', '已持有', '未知')
        held = receiver['lock_held']
        lines.append(f"{label}: {states[2 if held is None else int(held)]}")
    if data.get('pending_start'):
        lines.append('Pending start: yes' if lang == 'en' else '待完成启动：是')
    for name, role in data.get('roles', {}).items():
        lines.append(f"{name}: {role['state']} · {role.get('harness') or '-'} · {role.get('pane_id') or '-'}")
    for delivery in data.get('unknown_deliveries', []):
        label = 'Unresolved delivery' if lang == 'en' else '未核实投递'
        identity = ' / '.join(str(delivery[key]) for key in ('handle', 'role') if delivery.get(key)) or '-'
        lines.append(f"{label}: {identity} ({delivery['source']})")
    for item in data.get('findings', []):
        lines.append(f"[{item['status']}] {item['message'][lang]}")
        if item['advice'][lang]:
            lines.append(item['advice'][lang])
    return '\n'.join(lines)
