#!/usr/bin/env python3
"""Hardware-free acceptance gate, packaging checks, and optional final publication."""
from __future__ import annotations

import argparse
import ast
from datetime import datetime, timezone
import importlib.util
import json
import os
from pathlib import Path
import platform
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
    started = time.monotonic()
    result = subprocess.run(command, cwd=ROOT, text=True, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, timeout=300,
                            env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'})
    output = result.stdout
    transcript.extend(['$ ' + ' '.join(command), output.rstrip(),
                       f'EXIT {result.returncode}; elapsed {time.monotonic() - started:.3f}s'])
    print(output, end='' if output.endswith('\n') else '\n', flush=True)
    require(result.returncode == 0, f'Acceptance command failed: {command}')
    return output


def check_release_metadata() -> None:
    expected = {
        'id': 'G90T_OPP_Undervolt',
        'name': 'G90T降压',
        'version': 'v0.1.0-g90t',
        'versionCode': '40000',
        'author': '自由电子（原模块）；随风二改',
        'description': 'G90T/MT6785 CPU与GPU逐OPP调压。cpu.conf、gpu.conf和module.conf位于模块目录；启动延时默认60秒。日志保留在/storage/emulated/0/降压日志.log。请自行填写已经验证的参数。',
    }
    lines = (ROOT / 'module/module.prop').read_text(encoding='utf-8').splitlines()
    require(len(lines) == len(expected) and dict(line.split('=', 1) for line in lines) == expected,
            'Module metadata does not match the approved screenshot text')
    require(pack.MODULE_ID == expected['id'] and pack.VERSION == expected['version'],
            'Build metadata differs from module.prop')
    cpu_header = '\n'.join((
        '# CPU 逐 OPP 配置，仅由模块目录读取。改动在下次启动时生效。',
        '# B=大核，L=小核；下面列出常用的 OPP 0–15，可按实际节点增删。',
        '# 数值是 eem_setmargin 的绝对目标 margin step，不是毫伏。',
        '# 按填写的整数直接写入，不额外限定幅度；0 表示将该档 margin 设为 0。',
        '# 未配置的档位保留当前 margin；OPP 编号沿用驱动顺序，不重新排序。',
        '', '# 请填入已经验证的逐档值。不要把配置作为 shell 脚本运行。',
        '', '# CPU 大核', ''))
    gpu_header = '\n'.join((
        '# GPU 逐 OPP 配置，仅由模块目录读取。改动在下次启动时生效。',
        '# G90T 接口：/proc/eem/EEM_DET_GPU/eem_setmargin',
        '# 数值是 setopp 写入的绝对目标 margin step，不是毫伏。',
        '# 档位沿用 EEM 顺序，不与其他频率表重排；下面 0–15 可按实际节点增删。',
        '# 按填写的整数直接写入，不额外限定幅度；0 表示将该档 margin 设为 0。',
        '# 请填入已经验证的逐档值。不要把配置作为 shell 脚本运行。', '', ''))
    cpu = (ROOT / 'module/cpu.conf').read_text(encoding='utf-8')
    gpu = (ROOT / 'module/gpu.conf').read_text(encoding='utf-8')
    require(cpu.startswith(cpu_header) and gpu.startswith(gpu_header),
            'Configuration comments do not match the screenshots')
    rows = re.findall(r'^((?:B|L|GPU)_OPP_\d+)=(.*)$', cpu + '\n' + gpu, re.MULTILINE)
    defaults = {f'{role}_OPP_{i}': '0' for role in ('B', 'L', 'GPU') for i in range(16)}
    require(len(rows) == 48 and dict(rows) == defaults, 'Shipped OPP defaults changed')
    for name in pack.MODULE_FILES:
        require(b'DimensityDropVoltage' not in (ROOT / 'module' / name).read_bytes(),
                f'Old runtime identity remains: {name}')
    customize = (ROOT / 'module/customize.sh').read_text(encoding='utf-8')
    library = (ROOT / 'module/lib/uv.sh').read_text(encoding='utf-8')
    require(customize.count('ACTIVE_MODULE=/data/adb/modules/G90T_OPP_Undervolt') == 1,
            'Upgrade configuration path mismatch')
    require(library.count('/dev/.G90T_OPP_Undervolt-opp.lock') == 3,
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


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--publish', action='store_true', help='Publish only after all checks pass')
    args = parser.parse_args()
    started = time.monotonic()
    report = ROOT / 'verification.txt'
    transcript = [
        'G90T降压 v0.1.0-g90t：真实软件验收记录',
        'UTC: ' + datetime.now(timezone.utc).isoformat(),
        'Python: ' + platform.python_version(),
        'Platform: ' + platform.platform(),
        'Scope: temporary simulated EEM nodes and installer helpers only.',
        'No module installation, reboot, hardware voltage writes, or stability testing.',
        '',
    ]
    try:
        for relative in ('build.py', 'verify.py', 'tests/mock_nodes.py',
                         'tests/acceptance.py', 'tests/installer_tests.py'):
            ast.parse((ROOT / relative).read_text(encoding='utf-8'), filename=relative)
        transcript.append('PASS Python syntax: 5 source files')
        check_release_metadata()
        transcript.append('PASS Screenshot metadata/comments, new ID paths, and 48 unchanged zero defaults')
        print('PASS Screenshot metadata/comments, new ID paths, and 48 unchanged zero defaults', flush=True)
        for relative in ('service.sh', 'lib/uv.sh', 'customize.sh',
                         'META-INF/com/google/android/update-binary'):
            run(['sh', '-n', str(ROOT / 'module' / relative)], transcript)
        transcript.append('PASS Shell syntax: 4 production scripts')
        behavior = run([sys.executable, 'tests/acceptance.py'], transcript)
        require(re.search(r'TOTAL 56: PASS 56, FAIL 0', behavior) is not None,
                'Behavioral test coverage changed or did not finish')
        installation = run([sys.executable, 'tests/installer_tests.py'], transcript)
        require(re.search(r'Ran \d+ tests?', installation) is not None,
                'Installer tests did not report a completed test run')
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
        products = pack.build()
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
