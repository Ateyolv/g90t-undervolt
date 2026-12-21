#!/usr/bin/env python3
"""Hardware-free acceptance gate, packaging checks, and optional final publication."""
from __future__ import annotations

import argparse
import ast
import importlib.util
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile
import time
import zipfile

ROOT = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
spec = importlib.util.spec_from_file_location('opp_rebuild_build', ROOT / 'build.py')
pack = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pack)


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def run(command: list[str], transcript: list[str]) -> str:
    result = subprocess.run(command, cwd=ROOT, text=True, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, timeout=300,
                            env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'})
    output = result.stdout
    stable_output = re.sub(r'(?m)(Ran [1-9]\d* tests? in )\d+(?:\.\d+)?s',
                           r'\1<elapsed>s', output)
    stable_command = []
    for argument in command:
        if argument == sys.executable:
            stable_command.append('python3')
            continue
        try:
            stable_command.append(str(Path(argument).resolve().relative_to(ROOT)))
        except (ValueError, OSError):
            stable_command.append(argument)
    transcript.extend(['$ ' + ' '.join(stable_command), stable_output.rstrip(),
                       f'EXIT {result.returncode}'])
    print(output, end='' if output.endswith('\n') else '\n', flush=True)
    require(result.returncode == 0, f'Acceptance command failed: {command}')
    return output


def check_test_completion(output: str, label: str) -> None:
    totals = re.findall(r'^TOTAL (\d+): PASS (\d+), FAIL (\d+)\s*$', output, re.MULTILINE)
    if totals:
        require(len(totals) == 1, f'{label} reported ambiguous test totals')
        total, passed, failed = map(int, totals[0])
        require(total > 0 and passed == total and failed == 0,
                f'{label} did not report consistent successful test totals')
        return
    completed = re.findall(
        r'^Ran ([1-9]\d*) tests? in [^\n]+\n\s*\nOK(?: \([^\n]*\))?\s*$',
        output, re.MULTILINE)
    require(len(completed) == 1, f'{label} did not report a successful completed test run')


def check_release_metadata() -> None:
    module_values = pack.MODULE_METADATA
    expected = {
        'id': pack.MODULE_ID,
        'name': 'G90T降压',
        'version': pack.VERSION,
        'versionCode': module_values['versionCode'],
        'author': '随风二改',
        'description': 'G90T/MT6785 逐档降压。只应用负整数，0 和正整数跳过，保留该档 margin。可在 module.conf 用四个 EXTRA_TEMP_OFF 开关写入 eem_debug=1。默认全 0。模块全程不读取或修改 eem_offset。GPU→CPU_B→CPU_L→CCI，OPP15→0。默认延时 60 秒，缺接口最多再等 25 秒。日志：/storage/emulated/0/降压日志.log，保留 .1 备份。',
    }
    lines = (ROOT / 'module/module.prop').read_text(encoding='utf-8').splitlines()
    require(len(lines) == len(expected) and dict(line.split('=', 1) for line in lines) == expected,
            'Module metadata does not match the approved CPU/CCI/GPU configuration text')
    require(pack.MODULE_ID == expected['id'] and pack.VERSION == expected['version'],
            'Build metadata differs from module.prop')
    cpu = (ROOT / 'module/cpu.conf').read_text(encoding='utf-8')
    gpu = (ROOT / 'module/gpu.conf').read_text(encoding='utf-8')
    module_conf = (ROOT / 'module/module.conf').read_text(encoding='utf-8')
    for key in ('EXTRA_TEMP_OFF_L', 'EXTRA_TEMP_OFF_B',
                'EXTRA_TEMP_OFF_GPU', 'EXTRA_LOW_TEMP_OFF_GPU'):
        require(re.search(rf'^{key}=0$', module_conf, re.MULTILINE),
                f'Module defaults must include {key}=0')
    for text in (cpu, gpu):
        require('只填写 0 或负整数' in text and '0 表示跳过' in text and '正整数也跳过' in text,
                'Configuration must explain skipped zero and positive OPPs')
        require('不是毫伏' in text and '未配置档位保留当前 margin' in text,
                'Configuration must explain margin units and omitted OPPs')
    require('小核与 CCI 共用 VPROC2 电轨，实际电压由 VPROC2 决定' in cpu,
            'CPU configuration must explain the shared VPROC2 rail')
    require('CCI 默认全 0，整组跳过' in cpu,
            'CPU configuration must explain skipped CCI defaults')
    cpu_rows = re.findall(r'^((?:B|L|CCI)_OPP_\d+)=(.*)$', cpu, re.MULTILINE)
    gpu_rows = re.findall(r'^(GPU_OPP_\d+)=(.*)$', gpu, re.MULTILINE)
    defaults = {f'{role}_OPP_{i}': '0' for role in ('B', 'L', 'CCI', 'GPU') for i in range(16)}
    rows = cpu_rows + gpu_rows
    require(len(cpu_rows) == 48 and len(gpu_rows) == 16 and dict(rows) == defaults,
            'Shipped defaults must keep all 64 OPP rows at zero, including CCI in cpu.conf')
    expected_cpu_order = [f'{role}_OPP_{i}' for role in ('B', 'L', 'CCI')
                          for i in range(15, -1, -1)]
    expected_gpu_order = [f'GPU_OPP_{i}' for i in range(15, -1, -1)]
    require([key for key, _ in cpu_rows] == expected_cpu_order
            and [key for key, _ in gpu_rows] == expected_gpu_order,
            'Shipped default rows must be ordered from OPP15 down to OPP0')
    library_text = (ROOT / 'module/lib/uv.sh').read_text(encoding='utf-8')
    require('uv_wait_for_group_interfaces' in library_text and 'sort -rn' in library_text,
            'Runtime must precheck interfaces and numerically sort OPP targets descending')
    require('uv_disable_temperature_compensation' in library_text
            and 'TEMP_COMP_UNCONFIRMED' in library_text,
            'Runtime must log temperature compensation confirmation without gating OPP writes')
    require('eem_offset' not in library_text and 'uv_read_offset' not in library_text
            and 'uv_set_offset' not in library_text,
            'Runtime must not access or modify global eem_offset')
    require('cup.conf' not in pack.MODULE_FILES and not (ROOT / 'module/cup.conf').exists(),
            'Separate CCI configuration must not be packaged or left in module sources')
    for name in pack.MODULE_FILES:
        require(b'DimensityDropVoltage' not in (ROOT / 'module' / name).read_bytes(),
                f'Old runtime identity remains: {name}')
    customize = (ROOT / 'module/customize.sh').read_text(encoding='utf-8')
    library = (ROOT / 'module/lib/uv.sh').read_text(encoding='utf-8')
    require(customize.count('ACTIVE_MODULE=/data/adb/modules/G90T_OPP_Undervolt') == 1,
            'Upgrade configuration path mismatch')
    require(library.count('/dev/.G90T_OPP_Undervolt-opp.lock') >= 3,
            'Lock path guards and assignment differ')


def check_archive(path: Path, expected: dict[str, tuple[bytes, int]], checksum_name: str) -> None:
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        require(len(names) == len(set(names)), f'Duplicate members: {path.name}')
        require(set(names) == set(expected), f'Unexpected members: {path.name}')
        require(archive.testzip() is None, f'CRC failure: {path.name}')
        for name, (data, mode) in expected.items():
            info = archive.getinfo(name)
            require(archive.read(name) == data, f'Content drift: {name}')
            require(stat.S_ISREG(info.external_attr >> 16), f'Nonregular member: {name}')
            require(stat.S_IMODE(info.external_attr >> 16) == mode, f'Permission mismatch: {name}')
            require(info.date_time == (1980, 1, 1, 0, 0, 0), f'Nonreproducible timestamp: {name}')
            require(not name.startswith('/') and '..' not in Path(name).parts and '\\' not in name,
                    f'Unsafe member path: {name}')
            require(not data.startswith(b'dex\n'), f'Unexpected DEX: {name}')
        lines = archive.read(checksum_name).decode('utf-8').splitlines()
        covered = set()
        for line in lines:
            digest, name = line.split('  ', 1)
            require(name in expected and name != checksum_name and name not in covered,
                    'Invalid internal checksum coverage')
            require(pack.sha256(archive.read(name)) == digest, f'Internal checksum failure: {name}')
            covered.add(name)
        require(covered == set(expected) - {checksum_name}, 'Incomplete internal checksums')


def check_products(products: list[Path]) -> None:
    paths = {p.name: p for p in products}
    module_name = pack.BASE + '-module.zip'
    source_name = pack.BASE + '-source.zip'
    check_archive(paths[module_name], pack.module_entries(), 'FILES.sha256')
    check_archive(paths[source_name], pack.source_entries(), pack.BASE + '-source/FILES.sha256')
    manifest = json.loads(paths[pack.BASE + '-manifest.json'].read_text(encoding='utf-8'))
    require(manifest['module_id'] == pack.MODULE_ID and manifest['version'] == pack.VERSION,
            'Module ID or version drift')
    require({a['filename'] for a in manifest['archives']} == {module_name, source_name},
            'Manifest archive coverage mismatch')
    for entry in manifest['archives']:
        path = paths[entry['filename']]
        require(entry['sha256'] == pack.sha256(path.read_bytes()), 'Archive SHA-256 mismatch')
        require(entry['bytes'] == path.stat().st_size, 'Archive length mismatch')
        with zipfile.ZipFile(path) as archive:
            require({v['path'] for v in entry['files']} == set(archive.namelist()), 'Manifest file coverage')
            for value in entry['files']:
                data = archive.read(value['path'])
                info = archive.getinfo(value['path'])
                require(value['sha256'] == pack.sha256(data) and value['bytes'] == len(data),
                        'Manifest file digest mismatch')
                require(value['mode'] == f'{stat.S_IMODE(info.external_attr >> 16):04o}',
                        'Manifest file mode mismatch')
    sums = paths[pack.SUMS_NAME].read_text().splitlines()
    require(len(sums) == 3, 'External checksum count mismatch')
    for line in sums:
        digest, name = line.split('  ', 1)
        require(name in paths and digest == pack.sha256(paths[name].read_bytes()),
                'External checksum failure')


def check_publishing() -> None:
    # Only temporary files: test both identical-file reuse and differing-file refusal.
    with tempfile.TemporaryDirectory(prefix='opp-publish-test-') as temporary:
        area = Path(temporary)
        src = area / 'input'
        src.mkdir()
        a, b = src / 'a.zip', src / 'b.zip'
        a.write_bytes(b'a'); b.write_bytes(b'b')
        dest = area / 'published'
        first = pack.publish([a, b], dest)
        require([p.read_bytes() for p in first] == [b'a', b'b'], 'Publish copy mismatch')
        require(pack.publish([a, b], dest) == first, 'Identical publish not reusable')
        a.write_bytes(b'changed')
        try:
            pack.publish([a, b], dest)
        except FileExistsError:
            pass
        else:
            raise AssertionError('Publishing overwrote a differing existing file')
        require((dest / 'a.zip').read_bytes() == b'a', 'Existing published file changed')
        (dest / 'a.zip').unlink()
        (dest / 'a.zip').symlink_to(a)
        try:
            pack.publish([a, b], dest)
        except ValueError:
            pass
        else:
            raise AssertionError('Publishing followed an output symlink')
        destination_link = area / 'published-link'
        destination_link.symlink_to(dest, target_is_directory=True)
        try:
            pack.publish([b], destination_link)
        except ValueError:
            pass
        else:
            raise AssertionError('Publishing followed a destination directory symlink')
        output_link = area / 'output-link'
        output_link.symlink_to(dest, target_is_directory=True)
        try:
            pack.build(output_link)
        except ValueError:
            pass
        else:
            raise AssertionError('Build followed an output directory symlink')


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--publish', action='store_true', help='Publish only after all checks pass')
    parser.add_argument('--output', type=Path, help='Output directory (default: project dist/)')
    args = parser.parse_args()
    started = time.monotonic()
    report = ROOT / 'verification.txt'
    transcript = [
        f'G90T降压 {pack.VERSION}：真实软件验收记录',
        'Scope: temporary simulated EEM nodes and installer helpers only.',
        'No module installation, reboot, hardware voltage writes, or stability testing.',
        '',
    ]
    try:
        python_sources = ('build.py', 'verify.py', 'tests/mock_nodes.py',
                          'tests/acceptance.py', 'tests/cci_tests.py', 'tests/installer_tests.py')
        for relative in python_sources:
            ast.parse((ROOT / relative).read_text(encoding='utf-8'), filename=relative)
        transcript.append(f'PASS Python syntax: {len(python_sources)} source files')
        check_release_metadata()
        metadata_status = (f'PASS {pack.VERSION} metadata, interface retry, descending OPP defaults, '
                           'GPU→CPU_B→CPU_L→CCI order, four temperature compensation switches, '
                           'shared VPROC2 comments and 64 skipped zero defaults')
        transcript.append(metadata_status)
        print(metadata_status, flush=True)
        for relative in ('service.sh', 'lib/uv.sh', 'customize.sh',
                         'META-INF/com/google/android/update-binary'):
            run(['sh', '-n', str(ROOT / 'module' / relative)], transcript)
        transcript.append('PASS Shell syntax: 4 production scripts')
        behavior = run([sys.executable, 'tests/acceptance.py'], transcript)
        check_test_completion(behavior, 'Behavioral acceptance')
        cci = run([sys.executable, 'tests/cci_tests.py'], transcript)
        check_test_completion(cci, 'CCI tests')
        installation = run([sys.executable, 'tests/installer_tests.py'], transcript)
        check_test_completion(installation, 'Installer tests')
        check_publishing()
        transcript.append('PASS Publication: copy/readback, identical reuse, different-file refusal, symlink refusal')
        transcript.extend(['', 'Source SHA-256 (excluding generated records and packages):'])
        for relative in sorted(set(pack.SOURCE_FILES) - {'verification.txt'}):
            transcript.append(f'{pack.sha256((ROOT / relative).read_bytes())}  {relative}')
        for relative in sorted(pack.MODULE_FILES):
            transcript.append(f'{pack.sha256((ROOT / "module" / relative).read_bytes())}  module/{relative}')
        transcript.extend(['', 'RESULT: PASS (code and simulated installation)',
                           'Final ZIP CRC, exact members, file modes, embedded checksums, external manifest',
                           'and reproducible builds are checked after this record is packaged.',
                           f'Archive SHA-256 values are in the accompanying manifest and {pack.SUMS_NAME}.'])
        report.write_text('\n'.join(transcript) + '\n', encoding='utf-8')
        products = pack.build(args.output)
        check_products(products)
        with tempfile.TemporaryDirectory(prefix='opp-reproducible-') as temporary:
            repeated = pack.build(Path(temporary))
            require({p.name: p.read_bytes() for p in repeated} ==
                    {p.name: p.read_bytes() for p in products}, 'Reproducible build mismatch')
            check_products(repeated)
        print('PASS Final ZIP content, CRC, permissions, checksums, manifest, reproducible build', flush=True)
        if args.publish:
            products = pack.publish(products)
            # Read back and check the actual public copies, not only the staging files.
            check_products(products)
            print('PASS Published files read back and verified', flush=True)
        print(f'ACCEPTANCE: PASS; elapsed {time.monotonic() - started:.3f}s')
        for path in products:
            print(f'{pack.sha256(path.read_bytes())}  {path} ({path.stat().st_size} bytes)')
        return 0
    except Exception as error:
        transcript.extend(['', 'RESULT: FAIL', f'{type(error).__name__}: {error}'])
        report.write_text('\n'.join(transcript) + '\n', encoding='utf-8')
        print(f'ACCEPTANCE: FAIL: {error}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
