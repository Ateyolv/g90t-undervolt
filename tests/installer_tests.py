#!/usr/bin/env python3
"""Run the real installer scripts against temporary directories and helper stubs."""
from pathlib import Path
import os
import shlex
import shutil
import stat
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
CONFIGS = ('cpu.conf', 'gpu.conf', 'module.conf')
REQUIRED = ('module.prop', 'service.sh', 'lib/uv.sh', *CONFIGS)
HELPERS = r'''
abort() { printf 'ABORT %s\n' "$*" >&2; exit 99; }
ui_print() { printf '%s\n' "$*"; }
cp() {
  printf 'cp|%s|%s|%s\n' "$1" "$2" "$3" >> "$CALLS"
  [ "${FAIL_COPY:-0}" != 1 ] || return 1
  command cp "$@"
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
        source = (ROOT / 'module/customize.sh').read_text()
        self.assertEqual(source.count('ACTIVE_MODULE=/data/adb/modules/G90T_OPP_Undervolt'), 1)
        self.customize.write_text(source.replace('ACTIVE_MODULE=/data/adb/modules/G90T_OPP_Undervolt',
                                                'ACTIVE_MODULE=' + shlex.quote(str(self.old))))
        self.shared = self.area / 'shared-storage'
        self.shared.mkdir()
        self.legacy = self.shared / '降压配置.conf'
        self.log = self.shared / '降压日志.log'
        self.legacy.write_text('B=-2\nGPU=-3\n')
        self.log.write_text('existing log\n')

    def install(self, ok=True, **environment):
        prior = (self.legacy.read_bytes(), self.log.read_bytes())
        result = subprocess.run(['sh', '-c', HELPERS], cwd=self.area, capture_output=True, text=True,
                                env={**os.environ, 'MODPATH': str(self.stage),
                                     'CUSTOMIZE': str(self.customize), 'CALLS': str(self.calls),
                                     **{key: str(value) for key, value in environment.items()}}, timeout=10)
        self.assertEqual(result.returncode, 0 if ok else 99, result.stdout + result.stderr)
        self.assertEqual('INSTALL_FINISHED' in result.stdout, ok, result.stdout + result.stderr)
        self.assertEqual(prior, (self.legacy.read_bytes(), self.log.read_bytes()))
        if not ok:
            self.assertIn('ABORT', result.stderr)
        return result

    def old_configs(self):
        self.old.mkdir()
        values = {'cpu.conf': b'# existing\nB_OPP_3=-4\n', 'gpu.conf': b'GPU_OPP_1=-8\n',
                  'module.conf': b'START_DELAY=123\n'}
        for name, data in values.items():
            (self.old / name).write_bytes(data)
        return values

    def test_first_install_defaults_permissions_and_skip_mount(self):
        self.install()
        self.assertTrue((self.stage / 'skip_mount').is_file())
        self.assertEqual((self.stage / 'skip_mount').read_bytes(), b'')
        for name in CONFIGS:
            self.assertEqual((self.stage / name).read_bytes(), self.defaults[name])
            self.assertEqual(stat.S_IMODE((self.stage / name).stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE((self.stage / 'service.sh').stat().st_mode), 0o755)
        self.assertEqual(stat.S_IMODE((self.stage / 'lib/uv.sh').stat().st_mode), 0o644)
        calls = self.calls.read_text().splitlines()
        self.assertIn(f'recursive|{self.stage}|0|0|0755|0644', calls)
        for name, mode in [('service.sh', '0755'), ('lib/uv.sh', '0644'),
                           *[(name, '0600') for name in CONFIGS]]:
            self.assertIn(f'perm|{self.stage / name}|0|0|{mode}', calls)
        self.assertFalse(any(line.startswith('cp|') for line in calls))

    def test_upgrade_preserves_all_three_configs(self):
        expected = self.old_configs()
        self.install()
        for name, data in expected.items():
            self.assertEqual((self.stage / name).read_bytes(), data)
            self.assertEqual((self.old / name).read_bytes(), data)

    def test_upgrade_preserves_only_existing_config(self):
        self.old.mkdir()
        (self.old / 'gpu.conf').write_text('GPU_OPP_5=-72\n')
        self.install()
        self.assertEqual((self.stage / 'gpu.conf').read_text(), 'GPU_OPP_5=-72\n')
        for name in ('cpu.conf', 'module.conf'):
            self.assertEqual((self.stage / name).read_bytes(), self.defaults[name])

    def test_missing_old_configs_retain_defaults(self):
        self.old.mkdir()
        self.install()
        for name, data in self.defaults.items():
            self.assertEqual((self.stage / name).read_bytes(), data)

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

    def test_copy_failure_aborts_without_permission_work(self):
        self.old_configs()
        self.install(False, FAIL_COPY=1)
        self.assertFalse(any(line.startswith(('perm|', 'recursive|', 'touch|'))
                             for line in self.calls.read_text().splitlines()))
        self.assertFalse((self.stage / 'skip_mount').exists())

    def test_touch_failure_aborts(self):
        self.install(False, FAIL_TOUCH=1)
        self.assertFalse((self.stage / 'skip_mount').exists())

    def test_no_version_bootmode_or_module_name_gate(self):
        self.install(MAGISK_VER_CODE='not-a-number', BOOTMODE='arbitrary', MODID='arbitrary')

    def test_active_stage_same_directory_does_not_copy_to_itself(self):
        self.customize.write_text(self.customize.read_text().replace(
            'ACTIVE_MODULE=' + shlex.quote(str(self.old)), 'ACTIVE_MODULE=' + shlex.quote(str(self.stage))))
        self.install()
        self.assertFalse(any(line.startswith('cp|') for line in self.calls.read_text().splitlines()))


def register_install(name, operation):
    def test(self):
        operation(self)
    setattr(Installation, 'test_' + name, test)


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

for name in CONFIGS:
    def bad_old(self, name=name, linked=True):
        self.old_configs()
        (self.old / name).unlink()
        if linked:
            (self.old / name).symlink_to(self.stage / name)
        else:
            (self.old / name).mkdir()
        self.install(False)
        self.assertEqual(self.calls.read_text(), '')
    register_install('symlink_old_' + name.replace('.', '_'), bad_old)
    def directory_old(self, name=name):
        bad_old(self, name, linked=False)
    register_install('directory_old_' + name.replace('.', '_'), directory_old)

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
