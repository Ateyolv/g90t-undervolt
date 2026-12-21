#!/usr/bin/env python3
"""Behavioral acceptance using only temporary FIFO-backed virtual EEM nodes."""
from pathlib import Path
import shlex
import subprocess
import sys
import unittest
from mock_nodes import ALL_ROLES, Mock, ROLES, debug_node, node, declaration_only

ROOT = Path(__file__).resolve().parents[1]
LIB = ROOT / 'module/lib/uv.sh'
TARGET = {r: [-(j * 16 + i + 1) for i in range(16)] for j, r in enumerate(ROLES)}
OFFSETS = {'B': -4, 'L': -5, 'GPU': -6}
MARGINS = {'B': [-7] * 16, 'L': [-8] * 16, 'GPU': [-9] * 16}

class Acceptance(unittest.TestCase):
    def mock(self, **kw):
        m = Mock(LIB, **kw)
        self.addCleanup(m.close)
        return m

    def run_case(self, m, ok=True):
        r = m.run()
        self.assertEqual(r.returncode == 0, ok, r.stderr)
        self.assertFalse(m.locked)
        return r

    def targets(self, m, delay='START_DELAY=20\n'):
        m.write_profiles(TARGET, delay)

    def assert_targets(self, m, roles=ROLES):
        for role in roles: self.assertEqual(m.state[role], {'offset': m.initial[role]['offset'], 'margins': TARGET[role]})

    def assert_original(self, m, roles):
        for role in roles: self.assertEqual(m.state[role], m.initial[role])

    def test_source_is_inert_and_shell_syntax_valid(self):
        declaration_only(LIB)
        r = subprocess.run(['sh', '-n', str(LIB)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        m = self.mock(); r = m.run(source_only=True)
        self.assertEqual(r.stdout, 'SOURCE_ONLY_OK'); self.assertEqual(m.events, [])

    def test_shipped_zero_defaults_skip_all_nodes_and_startup_delay(self):
        m = self.mock(offsets={**OFFSETS, 'CCI': -7}, margins={**MARGINS, 'CCI': [-10] * 16})
        m.missing.update(m.paths)
        for file in ('cpu.conf', 'gpu.conf', 'module.conf'):
            (m.module / file).write_bytes((ROOT / 'module' / file).read_bytes())
        self.run_case(m)
        self.assertEqual(m.clock, 0)
        self.assertEqual(m.state, m.initial)
        self.assertFalse([e for e in m.events if e['op'] in ('readable', 'read', 'write', 'pause')])
        for group in ('gpu', 'cpu_b', 'cpu_l', 'cci'):
            self.assertIn(f'SKIPPED_EMPTY group={group}', m.log)
        self.assertIn('NO_TARGETS', m.log)
        self.assertIn('G90T_OPP_Undervolt v', m.log)

    def test_all48_margin_targets_keep_offsets_and_never_access_offset_nodes(self):
        m = self.mock(offsets=OFFSETS); self.targets(m)
        m.missing.update(node(role, 'offset') for role in ALL_ROLES)
        self.run_case(m)
        self.assert_targets(m)
        writes = [e for e in m.writes if e['kind'] == 'margin']
        self.assertEqual(len(writes), 48)
        self.assertEqual({(e['role'], e['index'], int(e['value'].split()[2])) for e in writes},
                         {(r, i, TARGET[r][i]) for r in ROLES for i in range(16)})
        self.assertFalse([e for e in m.events if e.get('kind') == 'offset'])

    def test_active_targets_apply_gpu_cpu_cci_and_each_opp_descending(self):
        m = self.mock()
        m.write_profiles({role: [-100 - i for i in range(16)] for role in ALL_ROLES})
        (m.module / 'module.conf').write_bytes((ROOT / 'module/module.conf').read_bytes())
        self.run_case(m)
        margin_writes = [e for e in m.writes if e['kind'] == 'margin']
        expected = [('GPU', i) for i in range(15, -1, -1)]
        expected += [('B', i) for i in range(15, -1, -1)]
        expected += [('L', i) for i in range(15, -1, -1)]
        expected += [('CCI', i) for i in range(15, -1, -1)]
        self.assertEqual([(e['role'], e['index']) for e in margin_writes], expected)
        self.assertEqual(m.clock, 60)

    def test_temperature_switches_disable_before_any_margin_write(self):
        m = self.mock(); self.targets(m)
        (m.module / 'module.conf').write_text(
            'START_DELAY=20\n'
            'EXTRA_TEMP_OFF_L=1\n'
            'EXTRA_TEMP_OFF_B=1\n'
            'EXTRA_TEMP_OFF_GPU=1\n'
            'EXTRA_LOW_TEMP_OFF_GPU=0\n')
        self.run_case(m)
        debug_writes = [e for e in m.writes if e.get('kind') == 'debug']
        self.assertEqual([e['role'] for e in debug_writes], ['L', 'CCI', 'B', 'B_HI', 'GPU', 'GPU_HI'])
        first_margin = min(e['seq'] for e in m.writes if e.get('kind') == 'margin')
        self.assertTrue(all(e['seq'] < first_margin for e in debug_writes))
        self.assertTrue(all(m.debug_state[role] == 0 for role in ('L', 'CCI', 'B', 'B_HI', 'GPU', 'GPU_HI')))
        self.assertIn('TEMP_COMP_CONFIRMED role=GPU disabled=1', m.log)

    def test_temperature_switch_failure_is_logged_but_margin_writes_continue(self):
        m = self.mock(); self.targets(m)
        m.missing.add(debug_node('GPU'))
        (m.module / 'module.conf').write_text('START_DELAY=20\nEXTRA_TEMP_OFF_GPU=1\n')
        self.run_case(m)
        self.assertTrue([e for e in m.writes if e.get('kind') == 'margin'])
        self.assertIn('TEMP_COMP_WRITE_FAILED role=GPU', m.log)
        self.assertIn('TEMP_COMP_UNCONFIRMED role=GPU', m.log)

    def test_missing_gpu_interface_waits_once_then_applies_when_available(self):
        path = node('GPU', 'margin')
        m = self.mock(offsets=OFFSETS, margins=MARGINS, present_at={path: 43})
        self.targets(m)
        self.run_case(m)
        self.assertEqual(m.clock, 45)
        self.assert_targets(m)
        self.assertIn('INTERFACES_READY group=gpu retry_elapsed=25', m.log)
        first_write = min(e['seq'] for e in m.writes)
        first_probe = next(e['seq'] for e in m.events if e['op'] == 'readable' and e['path'] == path)
        self.assertLess(first_probe, first_write)

    def test_missing_interface_still_missing_after_single_retry_never_writes_that_group(self):
        m = self.mock(offsets=OFFSETS, margins=MARGINS)
        self.targets(m)
        m.missing.add(node('GPU', 'margin'))
        self.run_case(m, False)
        self.assertEqual(m.clock, 45)
        self.assert_original(m, ('GPU',))
        self.assert_targets(m, ('B', 'L'))
        self.assertTrue(any(e['role'] == 'B' and e['kind'] == 'margin' for e in m.writes))
        self.assertIn('INTERFACE_MISSING group=gpu after one 25-second retry', m.log)
        self.assertNotIn('SNAPSHOT_FAILED group=gpu', m.log)
        self.assertFalse([e for e in m.events if e.get('role') == 'GPU' and e['op'] in ('read', 'write')])

    def test_only_one_interface_retry_is_shared_across_groups(self):
        m = self.mock(offsets=OFFSETS, margins=MARGINS)
        self.targets(m)
        for role, kind in (('GPU', 'margin'), ('B', 'margin'), ('CCI', 'margin')):
            m.missing.add(node(role, kind))
        self.run_case(m, False)
        self.assertEqual(m.clock, 45)
        self.assertEqual(m.log.count('delaying=25 seconds once'), 1)
        self.assertFalse([e for e in m.events if e.get('role') in ('GPU', 'B', 'CCI') and e['op'] in ('read', 'write')])
        self.assert_targets(m, ('L',))
        self.assertNotIn('SNAPSHOT_FAILED', m.log)

    def test_interface_wait_stops_when_module_disabled(self):
        m = self.mock(offsets=OFFSETS, margins=MARGINS, disable_at=27)
        self.targets(m)
        m.missing.add(node('GPU', 'margin'))
        self.run_case(m, False)
        self.assertEqual(m.clock, 27)
        self.assertEqual(m.writes, [])
        self.assertIn('DISABLED during interface wait group=gpu', m.log)

    def test_interface_that_appears_after_25_seconds_is_not_retried(self):
        path = node('GPU', 'margin')
        m = self.mock(offsets=OFFSETS, margins=MARGINS, present_at={path: 46})
        self.targets(m)
        self.run_case(m, False)
        self.assertEqual(m.clock, 45)
        self.assert_original(m, ('GPU',))
        self.assertIn('INTERFACE_MISSING group=gpu after one 25-second retry', m.log)
        gpu_writes = [e for e in m.writes if e.get('role') == 'GPU']
        self.assertEqual(gpu_writes, [])

    def test_repeat_is_idempotent_and_rotates_one_previous_log(self):
        m = self.mock(offsets=OFFSETS, margins=MARGINS); self.targets(m); self.run_case(m)
        old = len(m.writes); first_log = m.log
        self.run_case(m)
        second_log = m.log
        self.assertEqual(len(m.writes), old); self.assert_targets(m)
        self.assertEqual(m.backup_log, first_log)
        self.assertEqual(second_log.count('FINAL_EXIT=0'), 1)
        self.assertIn('service started; zero OPP values skipped', second_log)
        self.run_case(m)
        self.assertEqual(m.backup_log, second_log)
        self.assertEqual(m.log.count('FINAL_EXIT=0'), 1)

    def test_bom_crlf_spaces_comments_no_final_newline(self):
        m = self.mock(module_name='module directory with spaces'); self.targets(m)
        for name in ('cpu.conf', 'gpu.conf', 'module.conf'):
            rows = (m.module / name).read_text().splitlines()
            (m.module / name).write_bytes(('\ufeff# comment\r\n' + '\r\n'.join(' '+r.replace('=', ' = ')+' # value' for r in rows)).encode())
        self.run_case(m); self.assert_targets(m); self.assertEqual(m.clock, 20)

    def test_no_boot_property_or_extra60_gate(self):
        m = self.mock(); self.targets(m); self.run_case(m)
        self.assertEqual(m.clock, 20)
        self.assertEqual(m.writes[0]['time'], 20)

    def test_log_failure_reports_once_disables_file_logging_but_does_not_gate_writes(self):
        m = self.mock(log_fail=True); self.targets(m); r = self.run_case(m, False)
        self.assert_targets(m)
        self.assertIn('LOG_UNAVAILABLE', r.stderr)
        self.assertEqual(m.log, '')

    def test_first_log_write_failure_is_not_buffered_or_retried(self):
        m = self.mock(log_fail_count=1); self.targets(m); r = self.run_case(m, False)
        self.assert_targets(m)
        self.assertIn('LOG_UNAVAILABLE', r.stderr)
        self.assertNotIn('service started; zero OPP values skipped', m.log)
        self.assertNotIn('FINAL_EXIT=', m.log)

    def test_rotation_failure_preserves_old_log_and_continues_without_file_log(self):
        m = self.mock(rotate_fail=True); self.targets(m)
        m.log_path.write_text('preserve this prior log\n')
        m.backup_path.write_text('preserve existing backup\n')
        r = self.run_case(m, False)
        self.assertEqual(m.log, 'preserve this prior log\n')
        self.assertEqual(m.backup_log, 'preserve existing backup\n')
        self.assert_targets(m)
        self.assertIn('LOG_ROTATION_FAILED', r.stderr)

    def test_lock_release_failure_is_reported_in_final_status(self):
        m = self.mock(release_fail=True); self.targets(m)
        r = m.run()
        self.assertEqual(r.returncode, 1)
        self.assertTrue(m.locked)
        self.assertIn('LOCK_RELEASE_FAILED', r.stderr)
        self.assertIn('RUN_RESULT exit=0', m.log)
        self.assertIn('FINAL_EXIT=1', m.log)

    def test_signal_exit_writes_terminal_status_and_returns_signal_code(self):
        m = self.mock(signal_at=(3, 15)); self.targets(m)
        r = m.run()
        self.assertEqual(r.returncode, 143, r.stderr)
        self.assertIn('INTERRUPTED signal=15', m.log)
        self.assertIn('FINAL_EXIT=143 signal=15', m.log)

    def test_signal_during_transaction_attempts_rollback_before_exit(self):
        m = self.mock(offsets=OFFSETS, margins=MARGINS,
                      signal_write=('GPU', 'margin', 15, 15)); self.targets(m)
        r = m.run()
        self.assertEqual(r.returncode, 143, r.stderr)
        self.assert_original(m, ('GPU',))
        self.assertIn('INTERRUPTED signal=15', m.log)
        self.assertIn('ROLLED_BACK group=gpu', m.log)
        self.assertIn('FINAL_EXIT=143 signal=15', m.log)
        self.assertFalse(any(e.get('role') in ('B', 'L', 'CCI') for e in m.writes))

    def test_signal_during_log_rotation_is_deferred_until_state_is_consistent(self):
        m = self.mock(signal_rotate=True); self.targets(m)
        r = m.run()
        self.assertEqual(r.returncode, 143, r.stderr)
        self.assertIn('INTERRUPTED signal=15', r.stderr)
        self.assertIn('FINAL_EXIT=143 signal=15', r.stderr)
        self.assertIn('G90T_OPP_Undervolt v', m.log)
        self.assertNotIn('START_DELAY=', m.log)
        self.assertFalse(m.locked)

    def test_busy_lock_never_writes(self):
        m = self.mock(lock_busy=True); self.targets(m); self.run_case(m, False)
        self.assertEqual(m.writes, []); self.assertEqual(m.clock, 0)

    def test_disable_during_delay(self):
        m = self.mock(disable_at=7); self.targets(m); self.run_case(m, False)
        self.assertEqual(m.clock, 7); self.assertEqual(m.writes, [])

    def test_incomplete_cpu_recovery_stops_cci(self):
        m = self.mock(offsets=OFFSETS, margins=MARGINS, faults=[
            {'op':'write','role':'L','kind':'margin','index':7,'mode':'fail'},
            {'op':'write','role':'L','kind':'margin','index':15,'value':'setopp 15 -8','mode':'fail'}])
        self.targets(m); self.run_case(m, False)
        self.assertIn('ROLLBACK_INCOMPLETE', m.log)
        self.assertFalse(any(e.get('role') == 'CCI' for e in m.events))
        self.assertEqual(m.state['B']['offset'], m.initial['B']['offset'])
        self.assertEqual(m.state['L']['offset'], m.initial['L']['offset'])
        self.assertFalse([e for e in m.events if e.get('kind') == 'offset'])
        self.assert_targets(m, ('GPU', 'B'))
        self.assertNotEqual(m.state['L']['margins'], m.initial['L']['margins'])


def register(name, fn):
    fn.__name__ = 'test_' + name; setattr(Acceptance, fn.__name__, fn)

def delay_case(value):
    def test(self):
        m = self.mock(); self.targets(m, f'START_DELAY={value}\n'); self.run_case(m)
        self.assertEqual(m.clock, value); self.assertEqual(m.writes[0]['time'], value)
        self.assert_targets(m)
    return test
for value in (20, 60, 240): register(f'delay_{value}', delay_case(value))

INVALID_DELAYS = {'missing':None, 'empty':'', 'below':'START_DELAY=19', 'above':'START_DELAY=241',
    'text':'START_DELAY=sixty', 'fraction':'START_DELAY=20.1', 'duplicate':'START_DELAY=20\nSTART_DELAY=60',
    'unknown':'START_DELAY=20\nUNKNOWN=1', 'negative':'START_DELAY=-20',
    'huge':'START_DELAY=999999999999999999999999999', 'injection':'INJECTION'}
def invalid_delay_case(kind, text):
    def test(self):
        m = self.mock(); self.targets(m); path = m.module / 'module.conf'; marker = m.root / 'injected'
        if text is None: path.unlink()
        else:
            value = f'START_DELAY=$(printf injected > {shlex.quote(str(marker))})' if text == 'INJECTION' else text
            path.write_text(value + '\n')
        self.run_case(m); self.assertEqual(m.clock, 60); self.assert_targets(m)
        self.assertIn('INVALID_DELAY', m.log); self.assertFalse(marker.exists())
    return test
for kind, value in INVALID_DELAYS.items(): register('delay_fallback_' + kind, invalid_delay_case(kind, value))


def partial_case(count):
    def test(self):
        old = {r: [-7 - j] * count for j, r in enumerate(ROLES)}
        m = self.mock(count=count, offsets=OFFSETS, margins=old)
        changes = {'B': {0: 17, 1: 0, count - 1: -51, count: 0},
                   'L': {0: '-000', count // 2: 100000000},
                   'GPU': {0: -123456789, 1: 0, count - 1: 5}}
        m.missing.update(node(role, 'offset') for role in ALL_ROLES)
        for name, roles in (('cpu.conf', ('B', 'L')), ('gpu.conf', ('GPU',))):
            (m.module / name).write_text(''.join(f'{r}_OPP_{i}={v}\n'
                                                   for r in roles for i, v in changes[r].items()))
        self.run_case(m)
        self.assertEqual(m.clock, 20)
        self.assert_original(m, ('L',))
        self.assertFalse([e for e in m.events if e.get('role') == 'L'])
        for role, index in (('B', count - 1), ('GPU', 0)):
            expected = old[role].copy()
            expected[index] = changes[role][index]
            self.assertEqual(m.state[role], {'offset': m.initial[role]['offset'], 'margins': expected})
        self.assertEqual([(e['role'], e['index']) for e in m.writes if e['kind'] == 'margin'],
                         [('GPU', 0), ('B', count - 1)])
    return test
for count in (8, 20): register(f'dynamic_{count}_opps_partial_negative_targets', partial_case(count))


def invalid_profile_case(group, kind):
    def test(self):
        m = self.mock(offsets=OFFSETS, margins=MARGINS); self.targets(m)
        path = m.module / f'{group}.conf'; rows = path.read_text().splitlines(); marker = m.root/'injected'
        if kind == 'missing': path.unlink()
        elif kind == 'symlink':
            other = m.root/'linked'; other.write_text('\n'.join(rows)); path.unlink(); path.symlink_to(other)
        else:
            if kind == 'duplicate': rows.append(rows[0])
            elif kind == 'fraction': rows[0]=rows[0].split('=')[0]+'=-1.5'
            elif kind == 'unknown': rows.append('UNKNOWN=0')
            elif kind == 'injection': rows[0]=rows[0].split('=')[0]+f'=$(printf injected > {shlex.quote(str(marker))})'
            path.write_text('\n'.join(rows)+'\n')
        self.run_case(m, False)
        bad = ('B','L') if group=='cpu' else ('GPU',)
        good = ('GPU',) if group=='cpu' else ('B','L')
        self.assert_original(m,bad); self.assert_targets(m,good)
        self.assertFalse(any(e['role'] in bad for e in m.writes)); self.assertFalse(marker.exists())
    return test
for group in ('cpu','gpu'):
    for kind in ('missing','symlink','duplicate','fraction','unknown','injection'):
        register(f'{group}_invalid_{kind}_isolated', invalid_profile_case(group,kind))


def fault_case(group, mode):
    def test(self):
        role = 'L' if group=='cpu' else 'GPU'
        fault = {'op':'write','role':role,'kind':'margin','mode':mode,'index':7}
        m = self.mock(offsets=OFFSETS,margins=MARGINS,faults=[fault]); self.targets(m); self.run_case(m,False)
        bad = ('L',) if group=='cpu' else ('GPU',)
        good = ('GPU','B') if group=='cpu' else ('B','L')
        self.assert_original(m,bad); self.assert_targets(m,good)
        self.assertFalse([e for e in m.events if e.get('kind') == 'offset'])
        expected_group = 'cpu_l' if group == 'cpu' else group
        self.assertIn(f'ROLLED_BACK group={expected_group}',m.log); self.assertNotIn('ROLLBACK_INCOMPLETE',m.log)
        self.assertTrue(all(f['remaining']==0 for f in m.faults))
    return test
for group in ('cpu','gpu'):
    for mode in ('fail','silent','corrupt'): register(f'{group}_margin_{mode}_restored',fault_case(group,mode))


def missing_node_case(group):
    def test(self):
        role='L' if group=='cpu' else 'GPU'
        m=self.mock(offsets=OFFSETS,margins=MARGINS); self.targets(m); m.missing.add(node(role,'margin')); self.run_case(m,False)
        bad=('L',) if group=='cpu' else ('GPU',); good=('GPU','B') if group=='cpu' else ('B','L')
        self.assert_original(m,bad); self.assert_targets(m,good)
        self.assertFalse([e for e in m.events if e.get('role') in bad and e['op'] in ('read', 'write')])
        self.assertFalse([e for e in m.events if e.get('kind') == 'offset'])
        expected_group = 'cpu_l' if group == 'cpu' else group
        self.assertNotIn(f'SNAPSHOT_FAILED group={expected_group}', m.log)
    return test
for group in ('cpu','gpu'):
    register(f'{group}_margin_missing_no_partial_write',missing_node_case(group))

class Results(unittest.TextTestResult):
    def addSuccess(self,test):
        super().addSuccess(test); self.stream.writeln('PASS '+test._testMethodName.removeprefix('test_'))
    def addFailure(self,test,err):
        super().addFailure(test,err); self.stream.writeln('FAIL '+test._testMethodName.removeprefix('test_'))
    def addError(self,test,err):
        super().addError(test,err); self.stream.writeln('ERROR '+test._testMethodName.removeprefix('test_'))

if __name__=='__main__':
    suite=unittest.defaultTestLoader.loadTestsFromTestCase(Acceptance)
    result=unittest.TextTestRunner(stream=sys.stdout,verbosity=0,resultclass=Results).run(suite)
    print(f'TOTAL {result.testsRun}: PASS {result.testsRun-len(result.failures)-len(result.errors)}, FAIL {len(result.failures)+len(result.errors)}')
    raise SystemExit(0 if result.wasSuccessful() else 1)
