#!/usr/bin/env python3
"""Behavioral acceptance using only temporary FIFO-backed virtual EEM nodes."""
from pathlib import Path
import copy
import shlex
import subprocess
import sys
import unittest
from mock_nodes import ALL_ROLES, Mock, ROLES, node, declaration_only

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
        for role in roles: self.assertEqual(m.state[role], {'offset': 0, 'margins': TARGET[role]})

    def assert_original(self, m, roles):
        for role in roles: self.assertEqual(m.state[role], m.initial[role])

    def test_source_is_inert_and_shell_syntax_valid(self):
        declaration_only(LIB)
        r = subprocess.run(['sh', '-n', str(LIB)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        m = self.mock(); r = m.run(source_only=True)
        self.assertEqual(r.stdout, 'SOURCE_ONLY_OK'); self.assertEqual(m.events, [])

    def test_shipped_defaults_zero_delay60(self):
        m = self.mock()
        for file in ('cpu.conf', 'gpu.conf', 'module.conf'):
            (m.module / file).write_bytes((ROOT / 'module' / file).read_bytes())
        self.run_case(m)
        self.assertEqual(m.clock, 60); self.assertEqual(m.writes, [])
        for role in ALL_ROLES: self.assertEqual(m.state[role]['margins'], [0] * 16)
        self.assertIn('APPLIED group=cci ', m.log)
        self.assertIn('G90T_OPP_Undervolt v1.0.0 service started', m.log)

    def test_all48_independent_absolute_targets_and_global0(self):
        m = self.mock(offsets=OFFSETS); self.targets(m); self.run_case(m)
        self.assert_targets(m)
        writes = [e for e in m.writes if e['kind'] == 'margin']
        self.assertEqual(len(writes), 48)
        self.assertEqual({(e['role'], e['index'], int(e['value'].split()[2])) for e in writes},
                         {(r, i, TARGET[r][i]) for r in ROLES for i in range(16)})
        for roles in (('B', 'L'), ('GPU',)):
            first = min(e['seq'] for e in m.writes if e['role'] in roles)
            before = {(e.get('role'), e.get('kind')) for e in m.events if e['seq'] < first and e['op'] == 'read'}
            for role in roles:
                self.assertIn((role, 'margin'), before); self.assertIn((role, 'offset'), before)
            first_margin = min(e['seq'] for e in writes if e['role'] in roles)
            for role in roles:
                self.assertTrue(any(e['role'] == role and e['kind'] == 'offset' and e['value'] == '0'
                                    and e['seq'] < first_margin for e in m.writes))

    def test_repeat_is_idempotent_and_logs_append(self):
        m = self.mock(offsets=OFFSETS, margins=MARGINS); self.targets(m); self.run_case(m)
        old = len(m.writes); log = m.log; self.run_case(m)
        self.assertEqual(len(m.writes), old); self.assert_targets(m)
        self.assertTrue(m.log.startswith(log)); self.assertEqual(m.log.count('COMPLETE exit=0'), 2)

    def test_bom_crlf_spaces_comments_no_final_newline(self):
        m = self.mock(module_name='module directory with spaces'); self.targets(m)
        for name in ('cpu.conf', 'gpu.conf', 'module.conf'):
            rows = (m.module / name).read_text().splitlines()
            (m.module / name).write_bytes(('\ufeff# comment\r\n' + '\r\n'.join(' '+r.replace('=', ' = ')+' # value' for r in rows)).encode())
        self.run_case(m); self.assert_targets(m); self.assertEqual(m.clock, 20)

    def test_no_boot_property_or_extra60_gate(self):
        m = self.mock(); self.targets(m); self.run_case(m)
        self.assertEqual(m.clock, 20); self.assertFalse(any(e['op'] == 'ready' for e in m.events))
        self.assertEqual(m.writes[0]['time'], 20)

    def test_log_failure_reports_but_does_not_gate_writes(self):
        m = self.mock(log_fail=True); self.targets(m); r = self.run_case(m, False)
        self.assert_targets(m); self.assertIn('LOG_UNAVAILABLE', r.stderr)

    def test_transient_log_failure_buffers_and_flushes(self):
        m = self.mock(log_fail_count=1); self.targets(m); self.run_case(m)
        self.assertEqual(m.log.count('service started; no legacy DEX'), 1)
        self.assert_targets(m)

    def test_empty_cpu_config_is_no_op(self):
        m = self.mock(offsets=OFFSETS, margins=MARGINS); self.targets(m)
        (m.module / 'cpu.conf').write_text('# intentionally no CPU settings\n')
        self.run_case(m); self.assert_original(m, ('B', 'L')); self.assert_targets(m, ('GPU',))

    def test_busy_lock_never_writes(self):
        m = self.mock(lock_busy=True); self.targets(m); self.run_case(m, False)
        self.assertEqual(m.writes, []); self.assertEqual(m.clock, 0)

    def test_disable_during_delay(self):
        m = self.mock(disable_at=7); self.targets(m); self.run_case(m, False)
        self.assertEqual(m.clock, 7); self.assertEqual(m.writes, [])

    def test_incomplete_cpu_recovery_stops_gpu(self):
        m = self.mock(offsets=OFFSETS, margins=MARGINS, faults=[
            {'op':'write','role':'L','kind':'margin','index':7,'mode':'fail'},
            {'op':'write','role':'B','kind':'margin','index':0,'value':'setopp 0 -7','mode':'fail'}])
        self.targets(m); self.run_case(m, False)
        self.assertIn('ROLLBACK_INCOMPLETE', m.log)
        self.assertFalse(any(e.get('role') == 'GPU' for e in m.events))
        self.assertEqual(m.state['B']['offset'], 0); self.assertEqual(m.state['L']['offset'], 0)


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
        old = {r: [-7-j] * count for j, r in enumerate(ROLES)}
        m = self.mock(count=count, offsets=OFFSETS, margins=old)
        changes = {'B': {0:17, count-1:-51}, 'L': {count//2:100000000}, 'GPU': {0:-123456789,count-1:5}}
        for name, roles in (('cpu.conf',('B','L')), ('gpu.conf',('GPU',))):
            (m.module/name).write_text(''.join(f'{r}_OPP_{i}={v}\n' for r in roles for i,v in changes[r].items()))
        self.run_case(m)
        for r in ROLES:
            expected = old[r].copy()
            for i,v in changes[r].items(): expected[i]=min(v, 0)
            self.assertEqual(m.state[r], {'offset':0,'margins':expected})
        self.assertEqual(len([e for e in m.writes if e['kind']=='margin']), 5)
    return test
for count in (8, 20): register(f'dynamic_{count}_opps_partial_nonpositive_targets', partial_case(count))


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


def fault_case(group, kind, mode):
    def test(self):
        role = 'L' if group=='cpu' else 'GPU'
        fault = {'op':'write','role':role,'kind':kind,'mode':mode}
        if kind=='margin': fault['index']=7
        m = self.mock(offsets=OFFSETS,margins=MARGINS,faults=[fault]); self.targets(m); self.run_case(m,False)
        bad = ('B','L') if group=='cpu' else ('GPU',)
        good = ('GPU',) if group=='cpu' else ('B','L')
        self.assert_original(m,bad); self.assert_targets(m,good)
        self.assertIn(f'ROLLED_BACK group={group}',m.log); self.assertNotIn('ROLLBACK_INCOMPLETE',m.log)
        self.assertTrue(all(f['remaining']==0 for f in m.faults))
    return test
for group in ('cpu','gpu'):
    for kind in ('offset','margin'):
        for mode in ('fail','silent','corrupt'): register(f'{group}_{kind}_{mode}_restored',fault_case(group,kind,mode))


def missing_node_case(group, kind):
    def test(self):
        role='L' if group=='cpu' else 'GPU'
        m=self.mock(offsets=OFFSETS,margins=MARGINS); self.targets(m); m.missing.add(node(role,kind)); self.run_case(m,False)
        bad=('B','L') if group=='cpu' else ('GPU',); good=('GPU',) if group=='cpu' else ('B','L')
        self.assert_original(m,bad); self.assert_targets(m,good)
        self.assertFalse(any(e['role'] in bad for e in m.writes))
    return test
for group in ('cpu','gpu'):
    for kind in ('offset','margin'): register(f'{group}_{kind}_missing_no_partial_write',missing_node_case(group,kind))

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
