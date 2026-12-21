#!/usr/bin/env python3
"""CCI acceptance using temporary FIFOs only; /proc paths are protocol keys."""
from pathlib import Path
import os
import re
import shlex
import sys
import unittest

from mock_nodes import ALL_ROLES, Mock, ROLES, node, profile

ROOT = Path(__file__).resolve().parents[1]
LIB = ROOT / 'module/lib/uv.sh'
TARGET = {r: [-(j * 32 + i + 1) for i in range(16)]
          for j, r in enumerate(ALL_ROLES)}
OFFSETS = {'B': -4, 'L': -5, 'CCI': -6, 'GPU': -7}
MARGINS = {r: [-200 - j] * 16 for j, r in enumerate(ALL_ROLES)}


class CciAcceptance(unittest.TestCase):
    def mock(self, **kw):
        m = Mock(LIB, **kw)
        self.addCleanup(m.close)
        return m

    def targets(self, m):
        m.write_profiles(TARGET)

    def cci_only(self, m, text=None):
        (m.module / 'cpu.conf').write_text(
            profile(('CCI',), TARGET) if text is None else text)
        (m.module / 'gpu.conf').write_text('# no GPU targets\n')

    def run_case(self, m, ok=True):
        result = m.run()
        self.assertEqual(result.returncode == 0, ok, result.stderr)
        self.assertFalse(m.locked)
        return result

    def assert_targets(self, m, roles=ALL_ROLES):
        for role in roles:
            self.assertEqual(m.state[role], {'offset': m.initial[role]['offset'], 'margins': TARGET[role]})

    def assert_original(self, m, roles):
        for role in roles:
            self.assertEqual(m.state[role], m.initial[role])

    def assert_untouched(self, m, roles):
        self.assert_original(m, roles)
        self.assertFalse([e for e in m.events if e.get('role') in roles])

    def assert_faults_consumed(self, m):
        self.assertTrue(m.faults, 'The case must actually arm a fault')
        self.assertTrue(all(f['remaining'] == 0 for f in m.faults), m.faults)
        self.assertEqual(sum('fault' in e for e in m.events),
                         sum(f.get('count', 1) for f in m.faults))

    def test_mock_preserves_legacy_roles_and_adds_cci(self):
        self.assertEqual(ROLES, ('B', 'L', 'GPU'))
        self.assertEqual(set(ALL_ROLES), {'B', 'L', 'CCI', 'GPU'})
        m = self.mock()
        self.assertFalse((m.module / 'cup.conf').exists())
        self.assertNotIn('CCI_OPP_', (m.module / 'cpu.conf').read_text())
        self.assertEqual(set(m.state), set(ALL_ROLES))
        path = node('CCI', 'margin')
        self.assertEqual(path, '/proc/eem/EEM_DET_CCI/eem_setmargin')
        self.assertEqual(m.paths[path], ('CCI', 'margin'))
        result = m.run(source_only=True)
        self.assertEqual(result.stdout, 'SOURCE_ONLY_OK')
        self.assertEqual(m.events, [])

    def test_margin_only_snapshots_readback_and_group_order(self):
        m = self.mock(offsets=OFFSETS, margins=MARGINS)
        self.targets(m)
        self.run_case(m)
        self.assert_targets(m)
        margins = [e for e in m.writes if e['kind'] == 'margin']
        self.assertEqual(len(margins), 64)
        self.assertEqual({(e['role'], e['index'], int(e['value'].split()[2])) for e in margins},
                         {(r, i, TARGET[r][i]) for r in ALL_ROLES for i in range(16)})
        cci_writes = [e for e in m.writes if e['role'] == 'CCI']
        first = cci_writes[0]['seq']
        snapshot = {(e.get('role'), e.get('kind')) for e in m.events[:first]
                    if e['op'] == 'read'}
        self.assertIn(('CCI', 'margin'), snapshot)
        self.assertEqual(cci_writes[0]['kind'], 'margin')
        self.assertFalse([e for e in m.events if e.get('kind') == 'offset'])
        applied = next(e['seq'] for e in m.events if e['op'] == 'log'
                       and 'APPLIED group=cci ' in e['value'])
        cci_reads = [e for e in m.events if e['op'] == 'read' and e.get('role') == 'CCI']
        self.assertEqual(len(cci_reads), 2)
        self.assertLess(cci_reads[0]['seq'], cci_writes[0]['seq'])
        self.assertGreater(cci_reads[-1]['seq'], cci_writes[-1]['seq'])
        for role in ALL_ROLES:
            role_reads = [e for e in m.events if e['op'] == 'read' and e.get('role') == role]
            self.assertEqual(len(role_reads), 2, role)
        cpu_b_done = next(e['seq'] for e in m.events if e['op'] == 'log'
                          and 'APPLIED group=cpu_b ' in e['value'])
        cpu_l_done = next(e['seq'] for e in m.events if e['op'] == 'log'
                          and 'APPLIED group=cpu_l ' in e['value'])
        gpu_done = next(e['seq'] for e in m.events if e['op'] == 'log'
                        and 'APPLIED group=gpu ' in e['value'])
        cpu_start = min(e['seq'] for e in m.events if e['op'] == 'write'
                        and e.get('role') in ('B', 'L'))
        cci_start = min(e['seq'] for e in m.events if e['op'] == 'write'
                        and e.get('role') == 'CCI')
        self.assertLess(gpu_done, cpu_start)
        self.assertLess(cpu_b_done, cci_start)
        self.assertLess(cpu_l_done, cci_start)
        self.assertLess(cci_start, applied)

    def test_repeat_is_idempotent_with_one_previous_log_backup(self):
        m = self.mock(offsets=OFFSETS, margins=MARGINS)
        self.targets(m)
        self.run_case(m)
        writes, previous = len(m.writes), m.log
        self.run_case(m)
        self.assertEqual(len(m.writes), writes)
        self.assert_targets(m)
        self.assertEqual(m.backup_log, previous)
        self.assertEqual(m.log.count('FINAL_EXIT=0'), 1)

    def test_matching_margins_preserve_nonzero_offset_without_writes(self):
        m = self.mock(offsets={'CCI': -19}, margins={'CCI': TARGET['CCI']})
        self.cci_only(m)
        self.run_case(m)
        self.assertEqual(m.state['CCI'], m.initial['CCI'])
        self.assertEqual(m.writes, [])
        self.assertFalse([e for e in m.events if e.get('kind') == 'offset'])

    def test_temperature_compensation_switch_reissues_matching_margin_targets(self):
        m = self.mock(offsets=OFFSETS, margins=TARGET)
        self.targets(m)
        (m.module / 'module.conf').write_text(
            'START_DELAY=20\nEXTRA_TEMP_OFF_L=1\nEXTRA_TEMP_OFF_GPU=1\n')
        self.run_case(m)
        writes = [e for e in m.writes if e.get('kind') == 'margin']
        self.assertEqual(len(writes), 48)
        self.assertEqual({e['role'] for e in writes}, {'L', 'CCI', 'GPU'})
        first_margin = min(e['seq'] for e in writes)
        confirmed = [e['seq'] for e in m.events if e['op'] == 'log'
                     and 'TEMP_COMP_CONFIRMED' in e['value']]
        self.assertTrue(confirmed)
        self.assertLess(max(confirmed), first_margin)
        self.assertIn('APPLIED group=gpu', m.log)
        self.assertIn('opp_writes=16', m.log)

    def test_dynamic_8_and_20_opps_partial_negative_targets(self):
        for count in (8, 20):
            with self.subTest(count=count):
                old = [-13] * count
                m = self.mock(count=count, offsets={'CCI': -9}, margins={'CCI': old})
                changes = {0: 100000000, count // 2: -123456789, count - 1: 5}
                self.cci_only(m, ''.join(f'CCI_OPP_{i}={v}\n' for i, v in changes.items()))
                self.run_case(m)
                expected = old.copy()
                for index, value in changes.items():
                    if value < 0:
                        expected[index] = value
                self.assertEqual(m.state['CCI'], {'offset': m.initial['CCI']['offset'], 'margins': expected})
                self.assertEqual(len([e for e in m.writes if e['kind'] == 'margin']), 1)
                self.assert_untouched(m, ROLES)

    def test_bom_crlf_comments_spaces_canonical_numbers_no_final_newline(self):
        m = self.mock(offsets=OFFSETS, margins=MARGINS,
                      module_name='module directory with spaces')
        self.cci_only(m)
        (m.module / 'cpu.conf').write_bytes(
            '\ufeff# CCI settings\r\n CCI_OPP_000 = -00023 # absolute\r\n'
            '\tCCI_OPP_015 = 00042 # last'.encode())
        self.run_case(m)
        expected = MARGINS['CCI'].copy()
        expected[0] = -23
        self.assertEqual(m.state['CCI'], {'offset': m.initial['CCI']['offset'], 'margins': expected})
        self.assert_untouched(m, ROLES)

    def test_empty_whitespace_and_comments_never_access_cci(self):
        texts = ('', ' \t\r\n', '# CCI_OPP_0=-999\n',
                 '# optional\n' + ''.join(f'# CCI_OPP_{i}=0\n' for i in range(16)))
        for text in texts:
            with self.subTest(text=text[:30]):
                m = self.mock(offsets=OFFSETS, margins=MARGINS)
                self.targets(m)
                (m.module / 'cpu.conf').write_text(profile(('B', 'L'), TARGET) + text)
                m.missing.add(node('CCI', 'margin'))
                self.run_case(m)
                self.assert_untouched(m, ('CCI',))
                self.assert_targets(m, ROLES)
                self.assertIn('SKIPPED_EMPTY group=cci', m.log)

    def test_shipped_cpu_skips_all16_zero_cci_entries(self):
        data = (ROOT / 'module/cpu.conf').read_bytes()
        rows = data.decode('utf-8-sig').splitlines()
        active = []
        for row in rows:
            row = row.split('#', 1)[0].strip()
            if row.startswith('CCI_OPP_'):
                match = re.fullmatch(r'CCI_OPP_([0-9]+)\s*=\s*0', row)
                self.assertIsNotNone(match, row)
                active.append(int(match[1]))
        self.assertEqual(sorted(active), list(range(16)))
        m = self.mock(offsets=OFFSETS, margins=MARGINS)
        self.targets(m)
        (m.module / 'cpu.conf').write_bytes(data)
        self.run_case(m)
        self.assert_untouched(m, ('B', 'L', 'CCI'))
        self.assert_targets(m, ('GPU',))
        self.assertIn('SKIPPED_EMPTY group=cpu_b', m.log)
        self.assertIn('SKIPPED_EMPTY group=cpu_l', m.log)
        self.assertIn('SKIPPED_EMPTY group=cci', m.log)

    def test_shared_cpu_config_errors_disable_cpu_cci_but_not_gpu(self):
        invalid = {
            'missing': None,
            'symlink': 'SYMLINK',
            'duplicate': 'CCI_OPP_0=-1\nCCI_OPP_0=-2',
            'canonical_duplicate': 'CCI_OPP_00=-1\nCCI_OPP_0=-2',
            'duplicate_skipped_first': 'CCI_OPP_00=0\nCCI_OPP_0=-2',
            'duplicate_skipped_last': 'CCI_OPP_0=-2\nCCI_OPP_00=-000',
            'duplicate_both_skipped': 'CCI_OPP_00=99\nCCI_OPP_0=0',
            'negative_index': 'CCI_OPP_-1=-2',
            'fraction_index': 'CCI_OPP_1.5=-2',
            'empty_index': 'CCI_OPP_=-2',
            'wrong_role': 'GPU_OPP_0=-2',
            'unknown_key': 'CCI_OFFSET=-2',
            'invalid_big': 'B_OPP_0=+1',
            'invalid_little': 'L_OPP_0=-1.5',
            'fraction_value': 'CCI_OPP_0=-1.5',
            'plus_value': 'CCI_OPP_0=+1',
            'expression': 'CCI_OPP_0=1-2',
            'empty_value': 'CCI_OPP_0=',
            'shell_substitution': 'SUBSTITUTION',
            'backtick': 'BACKTICK',
            'command_suffix': 'SUFFIX',
        }
        for kind, text in invalid.items():
            with self.subTest(kind=kind):
                m = self.mock(offsets=OFFSETS, margins=MARGINS)
                self.targets(m)
                path, marker = m.module / 'cpu.conf', m.root / 'injected'
                command = 'printf injected > ' + shlex.quote(str(marker))
                if text is None:
                    path.unlink()
                elif text == 'SYMLINK':
                    other = m.root / 'linked-cpu'
                    other.write_text(profile(('CCI',), TARGET))
                    path.unlink()
                    path.symlink_to(other)
                else:
                    if text == 'SUBSTITUTION':
                        text = f'CCI_OPP_0=$({command})'
                    elif text == 'BACKTICK':
                        text = f'CCI_OPP_0=`{command}`'
                    elif text == 'SUFFIX':
                        text = f'CCI_OPP_0=-1; {command}'
                    prefix = profile(('B', 'L'), TARGET).splitlines()
                    key = text.split('=', 1)[0]
                    prefix = [row for row in prefix if row.split('=', 1)[0] != key]
                    path.write_text('\n'.join(prefix) + '\nCCI_OPP_1=-77\n' + text + '\n')
                self.run_case(m, False)
                self.assertIn('INVALID_CPU_CONFIG', m.log)
                self.assertNotIn('INVALID_CCI_CONFIG', m.log)
                self.assert_untouched(m, ('B', 'L', 'CCI'))
                self.assert_targets(m, ('GPU',))
                self.assertFalse(marker.exists())

    def test_out_of_range_preflight_performs_no_cci_writes(self):
        for count, index in ((8, '8'), (20, '20'), (16, '9' * 50)):
            with self.subTest(count=count, index=index):
                m = self.mock(count=count, offsets={'CCI': -6})
                self.cci_only(m, f'CCI_OPP_0=-91\nCCI_OPP_{index}=-92\n')
                self.run_case(m, False)
                self.assertEqual(m.writes, [])
                self.assertEqual(m.state, m.initial)
                self.assertIn('OPP_NOT_IN_DRIVER group=cci', m.log)
                self.assertNotIn('INVALID_CCI_CONFIG', m.log)

    def test_missing_margin_interface_never_partially_writes(self):
        m = self.mock(offsets=OFFSETS, margins=MARGINS)
        self.targets(m)
        m.missing.add(node('CCI', 'margin'))
        self.run_case(m, False)
        self.assert_original(m, ('CCI',))
        self.assertFalse([e for e in m.writes if e['role'] == 'CCI'])
        self.assert_targets(m, ROLES)
        self.assertIn('INTERFACE_MISSING group=cci', m.log)
        self.assertNotIn('SNAPSHOT_FAILED group=cci', m.log)
        self.assertFalse([e for e in m.events if e.get('role') == 'CCI' and e['op'] == 'read'])

    def test_corrupt_margin_snapshot_is_consumed_and_never_writes(self):
        m = self.mock(offsets=OFFSETS, margins=MARGINS, faults=[
            {'op': 'read', 'role': 'CCI', 'kind': 'margin', 'mode': 'corrupt'}])
        self.targets(m)
        self.run_case(m, False)
        self.assert_faults_consumed(m)
        self.assert_original(m, ('CCI',))
        self.assertFalse([e for e in m.writes if e['role'] == 'CCI'])
        self.assert_targets(m, ROLES)
        self.assertIn('SNAPSHOT_FAILED group=cci', m.log)

    def test_margin_fail_silent_corrupt_restore_snapshot(self):
        for mode in ('fail', 'silent', 'corrupt'):
            with self.subTest(mode=mode):
                fault = {'op': 'write', 'role': 'CCI', 'kind': 'margin', 'mode': mode, 'index': 7}
                m = self.mock(offsets=OFFSETS, margins=MARGINS, faults=[fault])
                self.targets(m)
                self.run_case(m, False)
                self.assert_faults_consumed(m)
                self.assert_original(m, ('CCI',))
                self.assert_targets(m, ROLES)
                self.assertFalse([e for e in m.events if e.get('kind') == 'offset'])
                self.assertIn('ROLLED_BACK group=cci', m.log)
                self.assertNotIn('ROLLBACK_INCOMPLETE', m.log)

    def test_incomplete_cci_margin_recovery_preserves_offset_and_stops_gpu(self):
        for mode in ('fail', 'silent', 'corrupt'):
            with self.subTest(mode=mode):
                restore = {'op': 'write', 'role': 'CCI', 'kind': 'margin', 'mode': mode,
                           'index': 15, 'value': f'setopp 15 {MARGINS["CCI"][15]}'}
                m = self.mock(offsets=OFFSETS, margins=MARGINS, faults=[
                    {'op': 'write', 'role': 'CCI', 'kind': 'margin', 'index': 7, 'mode': 'fail'},
                    restore])
                self.targets(m)
                self.run_case(m, False)
                self.assert_faults_consumed(m)
                self.assert_targets(m, ('B', 'L', 'GPU'))
                self.assertEqual(m.state['CCI']['offset'], m.initial['CCI']['offset'])
                self.assertFalse([e for e in m.events if e.get('kind') == 'offset'])
                self.assertIn('ROLLBACK_INCOMPLETE group=cci', m.log)
                self.assertNotIn('APPLIED group=cci', m.log)
                cci_writes = [e for e in m.writes if e.get('role') == 'CCI']
                self.assertTrue(cci_writes)
                self.assertTrue(all(e['kind'] == 'margin' for e in cci_writes))
                last_cci_write = max(e['seq'] for e in cci_writes)
                self.assertFalse([e for e in m.writes if e['seq'] > last_cci_write])
                self.assertNotEqual(m.state['CCI']['margins'], m.initial['CCI']['margins'])

    def test_incomplete_cpu_recovery_never_accesses_cci_or_gpu(self):
        m = self.mock(offsets=OFFSETS, margins=MARGINS, faults=[
            {'op': 'write', 'role': 'L', 'kind': 'margin', 'index': 7, 'mode': 'fail'},
            {'op': 'write', 'role': 'L', 'kind': 'margin', 'index': 15,
             'value': f'setopp 15 {MARGINS["L"][15]}', 'mode': 'fail'}])
        self.targets(m)
        self.run_case(m, False)
        self.assert_faults_consumed(m)
        self.assert_untouched(m, ('CCI',))
        self.assert_targets(m, ('GPU', 'B'))
        self.assertNotEqual(m.state['L']['margins'], m.initial['L']['margins'])
        self.assertIn('APPLIED group=gpu', m.log)
        self.assertIn('ROLLBACK_INCOMPLETE group=cpu_l', m.log)

    def test_complete_cpu_recovery_allows_cci_then_gpu(self):
        m = self.mock(offsets=OFFSETS, margins=MARGINS, faults=[
            {'op': 'write', 'role': 'L', 'kind': 'margin', 'index': 7, 'mode': 'fail'}])
        self.targets(m)
        self.run_case(m, False)
        self.assert_faults_consumed(m)
        self.assert_targets(m, ('B', 'CCI', 'GPU'))
        self.assert_original(m, ('L',))
        self.assertIn('ROLLED_BACK group=cpu_l', m.log)
        self.assertNotIn('ROLLBACK_INCOMPLETE', m.log)

    def test_gpu_failure_does_not_undo_successful_cci(self):
        m = self.mock(offsets=OFFSETS, margins=MARGINS, faults=[
            {'op': 'write', 'role': 'GPU', 'kind': 'margin', 'index': 7, 'mode': 'fail'}])
        self.targets(m)
        self.run_case(m, False)
        self.assert_faults_consumed(m)
        self.assert_targets(m, ('B', 'L', 'CCI'))
        self.assert_original(m, ('GPU',))
        self.assertIn('ROLLED_BACK group=gpu', m.log)

    def test_cci_only_with_empty_cpu_gpu(self):
        m = self.mock(offsets=OFFSETS, margins=MARGINS)
        self.cci_only(m)
        self.run_case(m)
        self.assert_targets(m, ('CCI',))
        self.assert_untouched(m, ROLES)

    def test_cci_only_with_invalid_gpu_still_applies_and_exits_nonzero(self):
        m = self.mock(offsets=OFFSETS, margins=MARGINS)
        self.cci_only(m)
        (m.module / 'gpu.conf').unlink()
        self.run_case(m, False)
        self.assert_targets(m, ('CCI',))
        self.assert_untouched(m, ROLES)
        self.assertNotIn('INVALID_CPU_CONFIG', m.log)
        self.assertIn('INVALID_GPU_CONFIG', m.log)

    def test_ll_and_cci_conf_presence_does_not_gate_cpu(self):
        m = self.mock(offsets=OFFSETS, margins=MARGINS)
        self.targets(m)
        (m.module / 'll.conf').write_text('LL_OPP_0=-888\n')
        (m.module / 'cci.conf').write_text('CCI_OPP_0=-999\n')
        self.run_case(m)
        self.assert_targets(m)

    def test_all_roles_skip_zero_and_positive_targets_without_integer_overflow(self):
        values = ['1', '00042', '9223372036854775808', '18446744073709551615',
                  '9' * 12000, '0' * 512 + '5', '0', '0000', '-0', '-0000',
                  '-1', '-00023', '-' + '9' * 512, '-123456789', '-10', '-00101']
        negatives = [-1, -23, -int('9' * 512), -123456789, -10, -101]
        m = self.mock(offsets=OFFSETS, margins=MARGINS)
        m.write_profiles({role: values for role in ALL_ROLES})
        result = self.run_case(m)
        for role in ALL_ROLES:
            expected = MARGINS[role][:10] + negatives
            self.assertEqual(m.state[role], {'offset': m.initial[role]['offset'], 'margins': expected})
            self.assertEqual([e['index'] for e in m.writes
                              if e['role'] == role and e['kind'] == 'margin'],
                             list(range(15, 9, -1)))
        self.assertTrue(all(int(e['value'].split()[2]) < 0 for e in m.writes
                            if e['kind'] == 'margin'))
        self.assertNotIn('Illegal number', result.stderr)
        self.assertNotIn('out of range', result.stderr)

    def test_plus_fraction_and_expression_are_invalid_in_every_role(self):
        for role in ALL_ROLES:
            for value in ('+1', '1.5', '1-2'):
                with self.subTest(role=role, value=value):
                    m = self.mock(offsets=OFFSETS, margins=MARGINS)
                    self.targets(m)
                    group = 'gpu' if role == 'GPU' else 'cpu'
                    path = m.module / f'{group}.conf'
                    data = path.read_text().replace(f'{role}_OPP_0={TARGET[role][0]}\n',
                                                    f'{role}_OPP_0={value}\n')
                    path.write_text(data)
                    self.run_case(m, False)
                    bad = ('GPU',) if group == 'gpu' else ('B', 'L', 'CCI')
                    good = ('B', 'L', 'CCI') if group == 'gpu' else ('GPU',)
                    self.assert_untouched(m, bad)
                    self.assert_targets(m, good)
                    self.assertIn(f'INVALID_{group.upper()}_CONFIG invalid integer:', m.log)

    def test_rollback_restores_original_zero_margin_only_for_attempted_opps(self):
        m = self.mock(offsets=OFFSETS, faults=[
            {'op': 'write', 'role': 'CCI', 'kind': 'margin', 'index': 7, 'mode': 'corrupt'}])
        self.cci_only(m, 'CCI_OPP_0=-9\nCCI_OPP_7=-7\nCCI_OPP_8=0\nCCI_OPP_15=-15\n')
        self.run_case(m, False)
        self.assert_faults_consumed(m)
        self.assert_original(m, ('CCI',))
        self.assertIn('ROLLED_BACK group=cci', m.log)
        margins = [e['value'] for e in m.writes if e['kind'] == 'margin']
        self.assertEqual(margins[:3], ['setopp 15 -15', 'setopp 7 -7', 'setopp 0 -9'])
        self.assertEqual(margins[3:], ['setopp 0 0', 'setopp 7 0', 'setopp 15 0'])

    def test_rollback_never_overwrites_external_changes_to_skipped_or_pending_opps(self):
        m = self.mock(offsets=OFFSETS, margins=MARGINS, faults=[
            {'op': 'write', 'role': 'CCI', 'kind': 'margin', 'index': 7, 'mode': 'fail'}])
        self.cci_only(m, 'CCI_OPP_0=-9\nCCI_OPP_7=-7\nCCI_OPP_8=0\nCCI_OPP_15=-15\n')
        dispatch = m.dispatch

        def concurrent_change(op, path, value):
            result = dispatch(op, path, value)
            if op == 'write' and value == 'setopp 7 -7':
                m.state['CCI']['margins'][0] = -42
                m.state['CCI']['margins'][8] = -43
            return result

        m.dispatch = concurrent_change
        self.run_case(m, False)
        self.assert_faults_consumed(m)
        self.assertFalse([e for e in m.writes if e.get('index') in (0, 8)])
        self.assertEqual(m.state['CCI']['margins'][0], -42)
        self.assertEqual(m.state['CCI']['margins'][8], -43)
        self.assertEqual(m.state['CCI']['margins'][15], MARGINS['CCI'][15])
        self.assertIn('ROLLBACK_INCOMPLETE group=cci', m.log)

    def test_positive_snapshot_margins_restore_without_offset_access_or_clamping(self):
        offsets = {role: int('9' * 512) + j for j, role in enumerate(ALL_ROLES)}
        margins = {role: [int('8' * 512) + j * 16 + i for i in range(16)]
                   for j, role in enumerate(ALL_ROLES)}
        for group, role in (('cpu_l', 'L'), ('cci', 'CCI'), ('gpu', 'GPU')):
            with self.subTest(group=group):
                m = self.mock(offsets=offsets, margins=margins, faults=[
                    {'op': 'write', 'role': role, 'kind': 'margin', 'index': 7, 'mode': 'fail'}])
                self.targets(m)
                self.run_case(m, False)
                self.assert_faults_consumed(m)
                bad = (role,)
                good = tuple(r for r in ALL_ROLES if r not in bad)
                self.assert_original(m, bad)
                self.assert_targets(m, good)
                for restored in bad:
                    writes = [e for e in m.writes if e['role'] == restored and e.get('applied')]
                    self.assertTrue(any(e['kind'] == 'margin' and
                                        e['value'] == f'setopp 15 {margins[restored][15]}'
                                        for e in writes))
                self.assertFalse([e for e in m.events if e.get('kind') == 'offset'])
                self.assertIn(f'ROLLED_BACK group={group}', m.log)
                self.assertNotIn('ROLLBACK_INCOMPLETE', m.log)

    def test_leading_zero_start_delay_remains_positive_and_unclamped(self):
        for value in ('00020', '00060', '000240'):
            with self.subTest(value=value):
                m = self.mock(offsets={'CCI': -6}, margins=MARGINS)
                self.cci_only(m)
                (m.module / 'module.conf').write_text(f'START_DELAY={value}\n')
                self.run_case(m)
                self.assertEqual(m.clock, int(value))
                self.assertEqual(m.writes[0]['time'], int(value))
                self.assert_targets(m, ('CCI',))
                self.assertNotIn('INVALID_DELAY', m.log)

    def test_cup_file_is_never_a_runtime_configuration_source(self):
        main = LIB.read_text().split('uv_main() {', 1)[1]
        files = re.findall(r'uv_(?:load_delay|parse_config) "\$UV_MODDIR/([^"]+)"', main)
        self.assertEqual(files, ['module.conf', 'cpu.conf', 'gpu.conf'])
        self.assertNotIn('cup.conf', main)
        for kind in ('missing', 'valid', 'invalid', 'symlink', 'directory', 'fifo'):
            with self.subTest(kind=kind):
                m = self.mock(offsets=OFFSETS, margins=MARGINS)
                self.targets(m)
                path, marker = m.module / 'cup.conf', m.root / 'injected'
                if kind == 'valid':
                    path.write_text('CCI_OPP_0=-999\n')
                elif kind == 'invalid':
                    path.write_text(f'CCI_OPP_0=$(printf injected > {shlex.quote(str(marker))})\n')
                elif kind == 'symlink':
                    other = m.root / 'old-cup'
                    other.write_text('CCI_OPP_0=-999\n')
                    path.symlink_to(other)
                elif kind == 'directory':
                    path.mkdir()
                elif kind == 'fifo':
                    os.mkfifo(path, 0o600)
                self.run_case(m)
                self.assert_targets(m)
                self.assertFalse(marker.exists())
                self.assertNotIn('INVALID_CCI_CONFIG', m.log)

    def test_cup_targets_cannot_enable_empty_cci_profile(self):
        m = self.mock(offsets=OFFSETS, margins=MARGINS)
        m.write_profiles({r: TARGET[r] for r in ROLES})
        (m.module / 'cup.conf').write_text(profile(('CCI',), TARGET))
        self.run_case(m)
        self.assert_targets(m, ROLES)
        self.assert_untouched(m, ('CCI',))
        self.assertIn('SKIPPED_EMPTY group=cci', m.log)

    def test_invalid_cpu_and_gpu_configs_never_wait_or_access_nodes(self):
        m = self.mock(offsets=OFFSETS, margins=MARGINS)
        self.targets(m)
        with (m.module / 'cpu.conf').open('a') as output:
            output.write('CCI_OPP_0=+1\n')
        (m.module / 'gpu.conf').write_text('GPU_OPP_0=+1\n')
        (m.module / 'cup.conf').write_text(profile(('CCI',), TARGET))
        self.run_case(m, False)
        self.assert_untouched(m, ALL_ROLES)
        self.assertEqual(m.clock, 0)
        self.assertIn('INVALID_CPU_CONFIG', m.log)
        self.assertIn('INVALID_GPU_CONFIG', m.log)


if __name__ == '__main__':
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(CciAcceptance)
    result = unittest.TextTestRunner(stream=sys.stdout, verbosity=2).run(suite)
    failed = len(result.failures) + len(result.errors)
    print(f'TOTAL {result.testsRun}: FAILURES/ERRORS {failed}')
    raise SystemExit(0 if result.wasSuccessful() else 1)
