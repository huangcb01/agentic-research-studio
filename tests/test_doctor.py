import json

import pytest

from superaris import doctor
from superaris.client import OwnerVerificationError, OwnerProcessChanged


def saved(tmp_path, host='herdr'):
    root = tmp_path / '.aris' / 'workbench'
    root.mkdir(parents=True)
    bound = {'project': str(tmp_path), 'host': host, 'session': 'original-session',
             'roles': {'main': {'pane_id': 'pane-1', 'harness': 'claude', 'pid': 10,
                                'native_session_id': 'original-native'}}}
    (root / 'launch.json').write_text(json.dumps(bound))
    return root, bound


def snapshot(path):
    return {str(p.relative_to(path)): p.read_bytes() for p in path.rglob('*') if p.is_file()}


def test_unbound_is_read_only(tmp_path, monkeypatch):
    monkeypatch.setattr(doctor, 'Herdr', lambda *a: pytest.fail('host queried'))
    result = doctor.collect(tmp_path)
    assert result['read_only']
    assert any(f['code'] == 'launch_missing' for f in result['findings'])
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize('host,offline', [('herdr', True), ('orca', False), ('rex', False)])
def test_saved_records_are_not_live(tmp_path, monkeypatch, host, offline):
    root, _ = saved(tmp_path, host)
    (root / 'receiver.json').write_text('{"status":"running","pid":123}')
    before = snapshot(tmp_path)
    monkeypatch.setattr(doctor, 'Herdr', lambda *a: pytest.fail('host queried'))
    result = doctor.collect(tmp_path, offline=offline)
    assert result['roles']['main']['state'] == 'recorded_unverified'
    assert result['receiver']['observation'] == 'recorded_unverified'
    assert snapshot(tmp_path) == before
    assert 'read-only' in doctor.render(result, 'en')
    assert '只读' in doctor.render(result, 'zh')


def test_explicit_session_and_verified_owner(tmp_path, monkeypatch):
    saved(tmp_path)
    calls = []
    class ReadOnlyHerdr:
        def __init__(self, session, binary):
            calls.append((session, binary))
    monkeypatch.setattr(doctor, 'Herdr', ReadOnlyHerdr)
    def verify(client, role, project, **kwargs):
        assert project == tmp_path
        assert role['pane_id'] == 'pane-1'
        return {**role, 'status': 'working'}
    monkeypatch.setattr(doctor, 'verify_owner', verify)
    before = snapshot(tmp_path)
    result = doctor.collect(tmp_path, binary='custom-herdr')
    assert calls == [('original-session', 'custom-herdr')]
    assert result['roles']['main']['state'] == 'verified'
    assert snapshot(tmp_path) == before


def test_rebind_requires_same_native_identity(tmp_path, monkeypatch):
    saved(tmp_path)
    monkeypatch.setattr(doctor, 'Herdr', lambda *a: object())
    def verify(client, role, project, resumed_claude=False):
        if not resumed_claude:
            raise OwnerProcessChanged('Foreground process changed; inspect ownership before rebinding', 'changed')
        return {**role, 'pid': 20}
    monkeypatch.setattr(doctor, 'verify_owner', verify)
    result = doctor.collect(tmp_path)
    assert any(f['code'] == 'rebind_main' for f in result['findings'])
    def different(*a, **k):
        raise OwnerVerificationError('different native session', 'changed')
    monkeypatch.setattr(doctor, 'verify_owner', different)
    result = doctor.collect(tmp_path)
    assert not any(f['code'] in {'rebind_main', 'resume_main'} for f in result['findings'])


def test_unknown_delivery_and_corrupt_receiver(tmp_path):
    root, bound = saved(tmp_path)
    bound['roles']['main']['delivery'] = {'phase': 'unknown'}
    (root / 'launch.json').write_text(json.dumps(bound))
    (root / 'receiver.json').write_text('broken')
    (root / 'bridge.json').write_text('{"attempts":{"handle-1":{"status":"attempted"}}}')
    result = doctor.collect(tmp_path, offline=True)
    assert len(result['unknown_deliveries']) == 2
    assert any(f['code'] == 'invalid_metadata' for f in result['findings'])
    assert 'resolve-delivery' in doctor.render(result, 'en')


@pytest.mark.parametrize('scenario,expected', [('shell', 'resume_main'), ('other_terminal', None),
                                              ('offline', None), ('pid_changed', 'rebind_main'),
                                              ('different_native', None)])
def test_real_owner_verification(tmp_path, monkeypatch, scenario, expected):
    root, bound = saved(tmp_path)
    bound['roles']['main']['terminal_id'] = 'original-terminal'
    (root / 'launch.json').write_text(json.dumps(bound))
    calls = []
    from superaris.client import HerdrError
    class FakeHerdr:
        def __init__(self, session, binary):
            assert session == 'original-session'
        def json(self, *args, **kwargs):
            calls.append(args)
            if args[:2] == ('agent', 'get'):
                if scenario == 'offline':
                    raise HerdrError('server unreachable')
                if scenario in {'shell', 'other_terminal'}:
                    raise HerdrError('{"code":"agent_not_found"}')
                return {'agent': {'pane_id': 'pane-1', 'agent': 'claude',
                                  'terminal_id': 'original-terminal',
                                  'agent_session': {'value': 'other-native' if scenario == 'different_native' else 'original-native'}}}
            if args[:2] == ('pane', 'get'):
                return {'pane': {'pane_id': 'pane-1', 'terminal_id': 'other' if scenario == 'other_terminal' else 'original-terminal'}}
            if args[:2] == ('pane', 'process-info'):
                return {'process_info': {'shell_pid': 3, 'foreground_processes': [
                    {'pid': 3 if scenario == 'shell' else 20, 'argv': ['zsh' if scenario == 'shell' else 'claude'], 'cwd': str(tmp_path)}]}}
            pytest.fail(f'unexpected command {args}')
    monkeypatch.setattr(doctor, 'Herdr', FakeHerdr)
    before = snapshot(tmp_path)
    result = doctor.collect(tmp_path)
    remedies = [f['code'] for f in result['findings'] if f['code'] in {'resume_main', 'rebind_main'}]
    assert remedies == ([expected] if expected else [])
    if scenario in {'offline', 'different_native'}:
        assert sum(c[:2] == ('agent', 'get') for c in calls) == 1
    assert snapshot(tmp_path) == before


def test_diagnostics_summary_excludes_task_payload(tmp_path):
    root, bound = saved(tmp_path)
    bound['pending_start'] = {'prompt': 'PRIVATE TASK'}
    (root / 'launch.json').write_text(json.dumps(bound))
    (root / 'receiver.json').write_text(json.dumps({'status': 'stopped', 'outcome': {
        'reason': 'owner_or_server_unavailable', 'prompt': 'PRIVATE TASK'}}))
    result = doctor.collect(tmp_path, offline=True)
    assert 'PRIVATE TASK' not in json.dumps(result)
    rendered = doctor.render(result, 'en')
    for text in ['stopped', 'owner_or_server_unavailable', 'Pending start', 'pane-1', 'claude']:
        assert text in rendered


def test_running_record_without_managed_receiver(tmp_path):
    from superaris.platform import FileLock
    root, bound = saved(tmp_path, 'orca')
    (root / 'receiver.json').write_text('{"status":"running"}')
    lock = root / 'receiver-owner.lock'
    assert doctor.collect(tmp_path)['receiver']['lock_held'] is False
    assert not lock.exists()
    with FileLock(lock):
        assert doctor.collect(tmp_path)['receiver']['lock_held'] is True
    before = snapshot(tmp_path)
    data = doctor.collect(tmp_path)
    assert any(f['code'] == 'receiver_stale' for f in data['findings'])
    assert snapshot(tmp_path) == before
