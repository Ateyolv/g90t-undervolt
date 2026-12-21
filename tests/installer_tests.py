#!/usr/bin/env python3
"""Run the real installer scripts against temporary directories and helper stubs."""
from pathlib import Path
import os
import re
import shlex
import shutil
import stat
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
CONFIGS = ('cpu.conf', 'gpu.conf', 'module.conf')
OLD_CONFIGS = (*CONFIGS, 'cup.conf')
REQUIRED = ('module.prop', 'service.sh', 'lib/uv.sh', *CONFIGS)
ACTIVE_ASSIGNMENT = 'ACTIVE_MODULE=/data/adb/modules/G90T_OPP_Undervolt'
HELPERS = r'''
abort() { printf 'ABORT %s\n' "$*" >&2; exit 99; }
ui_print() { printf '%s\n' "$*"; }
printf() {
  case "$1" in '\n'*) [ "${FAIL_APPEND:-0}" != 1 ] || return 1 ;; esac
  command printf "$@"
}
cp() {
  printf 'cp|%s|%s|%s\n' "$1" "$2" "$3" >> "$CALLS"
  [ "${FAIL_COPY:-}" != 1 ] && [ "${FAIL_COPY:-}" != "${3##*/}" ] || return 1
  command cp "$@"
}
cat() {
  printf 'cat|%s\n' "$1" >> "$CALLS"
  [ "${FAIL_READ:-}" != "${1##*/}" ] || return 1
  command cat "$@"
}
awk() {
  if [ "$1" = -v ]; then
    [ "${FAIL_SCAN:-}" != "${4##*/}" ] || return 2
  else
    [ "${FAIL_DEFAULT_READ:-0}" != 1 ] || return 1
  fi
  command awk "$@"
}
dd() {
  [ "${FAIL_READ:-}" != cup.conf ] || return 1
  command dd "$@"
}
touch() {
  printf 'touch|%s\n' "$1" >> "$CALLS"
  [ "${FAIL_TOUCH:-0}" != 1 ] || return 1
  command touch "$@"
}
set_perm_recursive() {
  printf 'recursive|%s|%s|%s|%s|%s\n' "$1" "$2" "$3" "$4" "$5" >> "$CALLS"
  [ "${FAIL_PERM:-}" != recursive ]
}
set_perm() {
  printf 'perm|%s|%s|%s|%s\n' "$1" "$2" "$3" "$4" >> "$CALLS"
  [ "${FAIL_PERM:-}" != "${1#"$MODPATH"/}" ] || return 1
  command chmod "$4" "$1"
}
. "$CUSTOMIZE"
printf 'INSTALL_FINISHED\n'
'''


def active_cci(data):
    rows = []
    for line in data.splitlines():
        match = re.fullmatch(rb'\s*(CCI_OPP_[0-9]+)\s*=\s*([^#]*)(?:#.*)?', line)
        if match:
            rows.append((match[1], match[2].strip()))
    return rows


class Installation(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='g90t-install-test-')
        self.addCleanup(self.temp.cleanup)
        self.area = Path(self.temp.name)
        self.stage = self.area / 'new module'
        self.old = self.area / 'active module'
        shutil.copytree(ROOT / 'module', self.stage)
        self.defaults = {name: (self.stage / name).read_bytes() for name in CONFIGS}
        self.calls = self.area / 'helper calls'
        self.calls.write_text('')
        self.customize = self.area / 'customize-test.sh'
        self.source = (ROOT / 'module/customize.sh').read_text()
        self.assertEqual(self.source.count(ACTIVE_ASSIGNMENT), 1)
        self.set_active(self.old)
        self.shared = self.area / 'shared-storage'
        self.shared.mkdir()
        self.legacy = self.shared / '降压配置.conf'
        self.log = self.shared / '降压日志.log'
        self.legacy.write_text('B=-2\nGPU=-3\n')
        self.log.write_text('existing log\n')

    def set_active(self, path):
        self.customize.write_text(self.source.replace(ACTIVE_ASSIGNMENT,
                                                     'ACTIVE_MODULE=' + shlex.quote(str(path))))

    def install(self, ok=True, unprivileged=False, **environment):
        prior = (self.legacy.read_bytes(), self.log.read_bytes())
        old_files = {}
        for name in OLD_CONFIGS:
            path = self.old / name
            if path.is_file() and not path.is_symlink():
                try:
                    data = path.read_bytes()
                except PermissionError:
                    data = None
                old_files[name] = (data, path.stat().st_mode)
        options = {}
        if unprivileged:
            # Root's -r check succeeds even for mode 000: use an unprivileged
            # child to exercise real unreadability rather than mocking test(1).
            self.area.chmod(0o755)
            self.calls.chmod(0o666)
            if os.geteuid() == 0:
                options.update(user=65534, group=65534, extra_groups=())
        result = subprocess.run(['sh', '-c', HELPERS], cwd=self.area, capture_output=True, text=True,
                                env={**os.environ, 'MODPATH': str(self.stage),
                                     'CUSTOMIZE': str(self.customize), 'CALLS': str(self.calls),
                                     **{key: str(value) for key, value in environment.items()}},
                                timeout=10, **options)
        self.assertEqual(result.returncode, 0 if ok else 99, result.stdout + result.stderr)
        self.assertEqual('INSTALL_FINISHED' in result.stdout, ok, result.stdout + result.stderr)
        self.assertEqual(prior, (self.legacy.read_bytes(), self.log.read_bytes()))
        for name, (data, mode) in old_files.items():
            if data is not None:
                self.assertEqual((self.old / name).read_bytes(), data)
            self.assertEqual((self.old / name).stat().st_mode, mode)
        if not ok:
            self.assertIn('ABORT', result.stderr)
        return result

    def old_configs(self, include_cup=False):
        self.old.mkdir()
        values = {'cpu.conf': b'# existing\nB_OPP_3=-4\nL_OPP_7=-9\n',
                  'gpu.conf': b'GPU_OPP_1=-8\n', 'module.conf': b'START_DELAY=123\n'}
        if include_cup:
            values['cup.conf'] = b'# existing CCI\nCCI_OPP_2=-6\n'
        for name, data in values.items():
            (self.old / name).write_bytes(data)
        return values

    def assert_default_cci(self, cpu):
        self.assertEqual(active_cci(cpu), [(f'CCI_OPP_{index}'.encode(), b'0') for index in range(15, -1, -1)])

    def assert_no_permission_work(self):
        self.assertFalse(any(line.startswith(('perm|', 'recursive|', 'touch|'))
                             for line in self.calls.read_text().splitlines()))
        self.assertFalse((self.stage / 'skip_mount').exists())

    def assert_no_cup_installed(self):
        self.assertFalse((self.stage / 'cup.conf').exists())
        self.assertFalse(any(line.startswith(('cp|', 'perm|')) and 'cup.conf' in line
                             for line in self.calls.read_text().splitlines()))

    def test_first_install_defaults_permissions_and_skip_mount(self):
        result = self.install()
        self.assertTrue((self.stage / 'skip_mount').is_file())
        self.assertEqual((self.stage / 'skip_mount').read_bytes(), b'')
        self.assertEqual({path.name for path in self.stage.glob('*.conf')}, set(CONFIGS))
        for name in CONFIGS:
            self.assertEqual((self.stage / name).read_bytes(), self.defaults[name])
            self.assertEqual(stat.S_IMODE((self.stage / name).stat().st_mode), 0o600)
        self.assert_default_cci((self.stage / 'cpu.conf').read_bytes())
        self.assertEqual(stat.S_IMODE((self.stage / 'service.sh').stat().st_mode), 0o755)
        self.assertEqual(stat.S_IMODE((self.stage / 'lib/uv.sh').stat().st_mode), 0o644)
        calls = self.calls.read_text().splitlines()
        self.assertIn(f'recursive|{self.stage}|0|0|0755|0644', calls)
        for name, mode in [('service.sh', '0755'), ('lib/uv.sh', '0644'),
                           *[(name, '0600') for name in CONFIGS]]:
            self.assertIn(f'perm|{self.stage / name}|0|0|{mode}', calls)
        self.assertFalse(any(line.startswith(('cp|', 'cat|')) for line in calls))
        self.assert_no_cup_installed()
        self.assertIn('G90T降压 v', result.stdout)
        self.assertIn('新装默认全 0，整组跳过。', result.stdout)
        self.assertNotIn('cup.conf', result.stdout)

    def test_three_config_upgrade_preserves_values_and_appends_skipped_cci(self):
        expected = self.old_configs()
        self.assertEqual(set(expected), set(CONFIGS))
        result = self.install()
        self.assertIn('已在 cpu.conf 追加 16 条 CCI 默认值 0，全部跳过。', result.stdout)
        cpu = (self.stage / 'cpu.conf').read_bytes()
        self.assertTrue(cpu.startswith(expected['cpu.conf'] + b'\n'))
        self.assert_default_cci(cpu)
        for name in ('gpu.conf', 'module.conf'):
            self.assertEqual((self.stage / name).read_bytes(), expected[name])
        for name in CONFIGS:
            self.assertEqual(stat.S_IMODE((self.stage / name).stat().st_mode), 0o600)
        self.assert_no_cup_installed()
        self.assertFalse((self.old / 'cup.conf').exists())

    def test_legacy_cup_migrates_verbatim_with_newline_separator(self):
        expected = self.old_configs(include_cup=True)
        cpu = b'# no final newline\nB_OPP_3=-4'
        cup = b'# retain CRLF, spaces, and no final newline\r\n  CCI_OPP_2 = -6 # value\r\nCCI_OPP_15=0'
        (self.old / 'cpu.conf').write_bytes(cpu)
        (self.old / 'cup.conf').write_bytes(cup)
        self.install()
        migrated = (self.stage / 'cpu.conf').read_bytes()
        self.assertTrue(migrated.startswith(cpu + b'\n#'))
        self.assertTrue(migrated.endswith(b'\n' + cup))
        self.assertEqual(migrated.count(cup), 1)
        self.assertEqual(active_cci(migrated), [(b'CCI_OPP_2', b'-6'), (b'CCI_OPP_15', b'0')])
        for name in ('gpu.conf', 'module.conf'):
            self.assertEqual((self.stage / name).read_bytes(), expected[name])
        self.assert_no_cup_installed()

    def test_bom_legacy_cup_preserves_activity_crlf_and_final_line(self):
        self.old_configs(include_cup=True)
        cup = b'\xef\xbb\xbfCCI_OPP_1=-11\r\n# BOM profile\r\nCCI_OPP_15=-7'
        (self.old / 'cup.conf').write_bytes(cup)
        self.install()
        cpu = (self.stage / 'cpu.conf').read_bytes()
        self.assertTrue(cpu.endswith(b'\n' + cup[3:]))
        self.assertNotIn(b'\xef\xbb\xbf', cpu)
        self.assertEqual(active_cci(cpu), [(b'CCI_OPP_1', b'-11'), (b'CCI_OPP_15', b'-7')])
        self.assert_no_cup_installed()

    def test_bom_comment_only_cup_enables_defaults(self):
        self.old_configs(include_cup=True)
        cup = b'\xef\xbb\xbf  # CCI_OPP_0=-21\r\n\t\r\n# inactive standalone CCI'
        (self.old / 'cup.conf').write_bytes(cup)
        self.install()
        self.assert_default_cci((self.stage / 'cpu.conf').read_bytes())
        self.assert_no_cup_installed()

    def test_existing_merged_cci_values_preserved_without_appending_cup(self):
        self.old_configs(include_cup=True)
        cpu = b'# merged profile\r\nB_OPP_3=-4\r\nCCI_OPP_2=-31\r\nCCI_OPP_15=0'
        (self.old / 'cpu.conf').write_bytes(cpu)
        self.install()
        self.assertEqual((self.stage / 'cpu.conf').read_bytes(), cpu)
        self.assert_no_cup_installed()
        self.assertNotIn('cat|', self.calls.read_text())

    def test_all_cci_commented_out_remains_disabled(self):
        self.old_configs(include_cup=True)
        cpu = b'B_OPP_3=-4\n' + b''.join(f'  # CCI_OPP_{index}=0\n'.encode() for index in range(16))
        (self.old / 'cpu.conf').write_bytes(cpu)
        self.install()
        self.assertEqual((self.stage / 'cpu.conf').read_bytes(), cpu)
        self.assertEqual(active_cci(cpu), [])
        self.assert_no_cup_installed()

    def test_commented_cci_template_without_equals_is_preserved(self):
        self.old_configs()
        cpu = b'B_OPP_3=-4\n# CCI_OPP_<index> is deliberately disabled'
        (self.old / 'cpu.conf').write_bytes(cpu)
        self.install()
        self.assertEqual((self.stage / 'cpu.conf').read_bytes(), cpu)

    def test_blank_and_comment_only_legacy_cup_enable_defaults(self):
        for cup in (b'', b' \t\r\n\n', b'# deliberately unused standalone file\n  # CCI_OPP_2=-9\r\n'):
            with self.subTest(cup=cup):
                if not self.old.exists():
                    expected = self.old_configs(include_cup=True)
                (self.old / 'cup.conf').write_bytes(cup)
                self.install()
                cpu = (self.stage / 'cpu.conf').read_bytes()
                self.assertTrue(cpu.startswith(expected['cpu.conf'] + b'\n'))
                self.assert_default_cci(cpu)
                self.assert_no_cup_installed()

    def test_invalid_legacy_text_is_retained_without_execution(self):
        self.old_configs(include_cup=True)
        marker = self.area / 'CONFIG_EXECUTED'
        cup = (f'# legacy data\nCCI_OPP_2=$(touch {shlex.quote(str(marker))})\n'
               'not-an-assignment; false\nCCI_OPP_2=-9\n').encode()
        (self.old / 'cup.conf').write_bytes(cup)
        self.install()
        self.assertTrue((self.stage / 'cpu.conf').read_bytes().endswith(cup))
        self.assertFalse(marker.exists())
        self.assert_no_cup_installed()

    def test_old_cpu_gpu_and_delay_are_never_executed(self):
        self.old_configs()
        marker = self.area / 'CONFIG_EXECUTED'
        payload = f'$(touch {shlex.quote(str(marker))})'.encode()
        values = {'cpu.conf': b'B_OPP_3=' + payload + b'\n',
                  'gpu.conf': b'GPU_OPP_1=' + payload + b'\n',
                  'module.conf': b'START_DELAY=' + payload + b'\n'}
        for name, data in values.items():
            (self.old / name).write_bytes(data)
        self.install()
        self.assertTrue((self.stage / 'cpu.conf').read_bytes().startswith(values['cpu.conf']))
        for name in ('gpu.conf', 'module.conf'):
            self.assertEqual((self.stage / name).read_bytes(), values[name])
        self.assertFalse(marker.exists())

    def test_upgrade_preserves_only_existing_gpu_config(self):
        self.old.mkdir()
        (self.old / 'gpu.conf').write_text('GPU_OPP_5=-72\n')
        self.install()
        self.assertEqual((self.stage / 'gpu.conf').read_text(), 'GPU_OPP_5=-72\n')
        for name in ('cpu.conf', 'module.conf'):
            self.assertEqual((self.stage / name).read_bytes(), self.defaults[name])
        self.assert_no_cup_installed()

    def test_legacy_cup_without_old_cpu_replaces_package_cci_defaults(self):
        self.old.mkdir()
        cup = b'# CCI only upgrade\nCCI_OPP_4=-27'
        (self.old / 'cup.conf').write_bytes(cup)
        self.install()
        cpu = (self.stage / 'cpu.conf').read_bytes()
        self.assertTrue(cpu.endswith(b'\n' + cup))
        self.assertEqual(active_cci(cpu), [(b'CCI_OPP_4', b'-27')])
        for line in self.defaults['cpu.conf'].splitlines():
            if line.startswith((b'B_OPP_', b'L_OPP_')):
                self.assertIn(line + b'\n', cpu)
        self.assert_no_cup_installed()

    def test_missing_old_configs_retain_defaults(self):
        self.old.mkdir()
        self.install()
        for name, data in self.defaults.items():
            self.assertEqual((self.stage / name).read_bytes(), data)
        self.assert_no_cup_installed()

    def test_symlink_active_directory_rejected(self):
        self.old.symlink_to(self.stage, target_is_directory=True)
        self.install(False)
        self.assertEqual(self.calls.read_text(), '')

    def test_nondirectory_active_path_rejected(self):
        self.old.write_text('not a directory')
        self.install(False)
        self.assertEqual(self.calls.read_text(), '')

    def test_symlink_stage_directory_rejected(self):
        alias = self.area / 'stage alias'
        alias.symlink_to(self.stage, target_is_directory=True)
        self.stage = alias
        self.install(False)
        self.assertEqual(self.calls.read_text(), '')

    def test_symlink_stage_directory_with_trailing_slash_rejected(self):
        alias = self.area / 'stage alias'
        alias.symlink_to(self.stage, target_is_directory=True)
        for suffix in ('/', '///', '/./', '/././'):
            with self.subTest(suffix=suffix):
                self.install(False, MODPATH=str(alias) + suffix)
                self.assertEqual(self.calls.read_text(), '')

    def test_symlink_library_directory_rejected(self):
        target = self.area / 'library target'
        library = self.stage / 'lib'
        library.rename(target)
        library.symlink_to(target, target_is_directory=True)
        self.install(False)
        self.assertEqual(self.calls.read_text(), '')

    def test_fifo_old_cup_rejected_before_any_copy(self):
        self.old_configs()
        os.mkfifo(self.old / 'cup.conf')
        self.install(False)
        self.assertEqual(self.calls.read_text(), '')
        for name, data in self.defaults.items():
            self.assertEqual((self.stage / name).read_bytes(), data)

    def test_legacy_read_failure_aborts_without_permission_work(self):
        self.old_configs(include_cup=True)
        self.install(False, FAIL_READ='cup.conf')
        self.assert_no_permission_work()

    def test_migration_append_failure_aborts_without_permission_work(self):
        self.old_configs(include_cup=True)
        self.install(False, FAIL_APPEND=1)
        self.assert_no_permission_work()
        self.assertNotIn('cat|', self.calls.read_text())

    def test_default_append_failure_aborts_without_permission_work(self):
        self.old_configs()
        self.install(False, FAIL_APPEND=1)
        self.assert_no_permission_work()

    def test_unreadable_package_defaults_abort_before_copy(self):
        self.old_configs()
        self.install(False, FAIL_DEFAULT_READ=1)
        self.assertEqual(self.calls.read_text(), '')

    def test_incomplete_package_cci_defaults_abort_before_copy(self):
        self.old_configs()
        (self.stage / 'cpu.conf').write_bytes(self.defaults['cpu.conf'].replace(b'CCI_OPP_15=0', b'# missing'))
        self.install(False)
        self.assertEqual(self.calls.read_text(), '')

    def test_touch_failure_aborts(self):
        self.install(False, FAIL_TOUCH=1)
        self.assertFalse((self.stage / 'skip_mount').exists())

    def test_no_version_bootmode_or_module_name_gate(self):
        self.install(MAGISK_VER_CODE='not-a-number', BOOTMODE='arbitrary', MODID='arbitrary')

    def test_active_stage_same_physical_directory_preserves_original_configs(self):
        for suffix in ('', '/', '/./'):
            with self.subTest(suffix=suffix):
                cpu = b'# old in-place profile without CCI\nB_OPP_0=-23'
                cup = b'CCI_OPP_1=-8\n'
                (self.stage / 'cpu.conf').write_bytes(cpu)
                (self.stage / 'cup.conf').write_bytes(cup)
                self.set_active(str(self.stage) + suffix)
                result = self.install(MODPATH=str(self.stage) + '/./')
                self.assertEqual((self.stage / 'cpu.conf').read_bytes(), cpu)
                self.assertEqual((self.stage / 'cup.conf').read_bytes(), cup)
                self.assertIn('原样保留配置', result.stdout)
                self.assertFalse(any(line.startswith(('cp|', 'cat|'))
                                     for line in self.calls.read_text().splitlines()))

    def test_shell_metacharacters_in_paths_do_not_execute(self):
        stage = self.area / 'stage;touch PATH_EXECUTED;#'
        self.stage.rename(stage)
        self.stage = stage
        self.old = self.area / "old'$(touch PATH_EXECUTED)"
        self.set_active(self.old)
        self.old_configs(include_cup=True)
        self.install()
        self.assertFalse((self.area / 'PATH_EXECUTED').exists())


def register_install(name, operation):
    setattr(Installation, 'test_' + name, operation)


for name in REQUIRED:
    def missing(self, name=name):
        (self.stage / name).unlink()
        self.install(False)
        self.assertEqual(self.calls.read_text(), '')
    register_install('missing_package_' + name.replace('/', '_').replace('.', '_'), missing)

    def linked(self, name=name):
        target = self.area / 'file-target'
        target.write_bytes((self.stage / name).read_bytes())
        (self.stage / name).unlink()
        (self.stage / name).symlink_to(target)
        self.install(False)
        self.assertEqual(self.calls.read_text(), '')
    register_install('symlink_package_' + name.replace('/', '_').replace('.', '_'), linked)

    def directory(self, name=name):
        (self.stage / name).unlink()
        (self.stage / name).mkdir()
        self.install(False)
        self.assertEqual(self.calls.read_text(), '')
    register_install('directory_package_' + name.replace('/', '_').replace('.', '_'), directory)

    def unreadable(self, name=name):
        (self.stage / name).chmod(0)
        self.install(False, unprivileged=True)
        self.assertEqual(self.calls.read_text(), '')
    register_install('unreadable_package_' + name.replace('/', '_').replace('.', '_'), unreadable)

for name in OLD_CONFIGS:
    def bad_old(self, name=name):
        self.old_configs(include_cup=True)
        (self.old / name).unlink()
        (self.old / name).symlink_to(self.area / 'missing symlink target')
        self.install(False)
        self.assertEqual(self.calls.read_text(), '')
    register_install('symlink_old_' + name.replace('.', '_'), bad_old)

    def directory_old(self, name=name):
        self.old_configs(include_cup=True)
        (self.old / name).unlink()
        (self.old / name).mkdir()
        self.install(False)
        self.assertEqual(self.calls.read_text(), '')
    register_install('directory_old_' + name.replace('.', '_'), directory_old)

    def unreadable_old(self, name=name):
        expected = self.old_configs(include_cup=True)
        (self.old / name).chmod(0)
        self.install(False, unprivileged=True)
        self.assertEqual(self.calls.read_text(), '')
        (self.old / name).chmod(0o600)
        self.assertEqual((self.old / name).read_bytes(), expected[name])
    register_install('unreadable_old_' + name.replace('.', '_'), unreadable_old)

    def scan_failure(self, name=name):
        self.old_configs(include_cup=True)
        self.install(False, FAIL_SCAN=name)
        self.assertEqual(self.calls.read_text(), '')
    if name in ('cpu.conf', 'cup.conf'):
        register_install('scan_failure_old_' + name.replace('.', '_'), scan_failure)

for name in CONFIGS:
    def copy_failure(self, name=name):
        self.old_configs(include_cup=True)
        self.install(False, FAIL_COPY=name)
        self.assert_no_permission_work()
    register_install('copy_failure_' + name.replace('.', '_'), copy_failure)

for target in ('recursive', 'service.sh', 'lib/uv.sh', *CONFIGS):
    def permission_failure(self, target=target):
        self.install(False, FAIL_PERM=target)
        self.assertFalse((self.stage / 'skip_mount').exists())
    register_install('permission_failure_' + target.replace('/', '_').replace('.', '_'), permission_failure)


class Bootstrap(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='g90t-bootstrap-test-')
        self.addCleanup(self.temp.cleanup)
        self.area = Path(self.temp.name)
        self.util = self.area / 'util functions.sh'
        self.script = self.area / 'update-binary'
        code = (ROOT / 'module/META-INF/com/google/android/update-binary').read_text()
        self.assertEqual(code.count('/data/adb/magisk/util_functions.sh'), 2)
        self.script.write_text(code.replace('/data/adb/magisk/util_functions.sh', shlex.quote(str(self.util))))

    def bootstrap(self, expected, code=None, **environment):
        if code is not None:
            self.util.write_text(code)
        result = subprocess.run(['sh', str(self.script), '3', '17', '/tmp/module archive.zip'],
                                cwd=self.area, capture_output=True, text=True,
                                env={**os.environ, **environment}, timeout=10)
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        return result

    def test_missing_util_rejected(self):
        self.assertIn('install_module', self.bootstrap(1).stdout)

    def test_missing_install_module_rejected(self):
        self.assertIn('install_module', self.bootstrap(1, 'unrelated() { :; }\n').stdout)

    def test_environment_arguments_exported(self):
        result = self.bootstrap(0, 'install_module() { sh -c \'printf "ARGUMENTS|%s|%s\\n" "$OUTFD" "$ZIPFILE"\'; }\n')
        self.assertIn('ARGUMENTS|17|/tmp/module archive.zip', result.stdout)


for code in (0, 1, 37, 126):
    def status(self, code=code):
        result = self.bootstrap(code, f'install_module() {{ printf CALLED; return {code}; }}\n')
        self.assertEqual(result.stdout, 'CALLED')
    setattr(Bootstrap, f'test_install_status_{code}', status)

for version in ('', '0', 'not-a-number', '99999999'):
    def version_test(self, version=version):
        self.bootstrap(0, 'install_module() { return 0; }\n', MAGISK_VER_CODE=version)
    setattr(Bootstrap, 'test_capability_without_version_' + (version or 'empty').replace('-', '_'), version_test)


if __name__ == '__main__':
    unittest.main(verbosity=2)
