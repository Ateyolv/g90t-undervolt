#!/usr/bin/env python3
"""Reproducible standard-library packaging; never installs or accesses EEM nodes."""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import stat
import zipfile
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parent
def module_metadata() -> dict[str, str]:
    values = {}
    for line in (ROOT / 'module/module.prop').read_text(encoding='utf-8').splitlines():
        if '=' in line:
            key, value = line.split('=', 1)
            values[key] = value
    return values


MODULE_METADATA = module_metadata()
MODULE_ID = MODULE_METADATA['id']
VERSION = MODULE_METADATA['version']
BASE = f'{MODULE_ID}-v{VERSION}'
SUMS_NAME = BASE + '-SHA256SUMS.txt'
PUBLISH_DIR = Path('/sdcard/Download/DSH-Go')
MODULE_FILES = {
    'module.prop': 0o644,
    'service.sh': 0o755,
    'lib/uv.sh': 0o644,
    'cpu.conf': 0o600,
    'gpu.conf': 0o600,
    'module.conf': 0o600,
    'customize.sh': 0o755,
    'META-INF/com/google/android/update-binary': 0o755,
    'META-INF/com/google/android/updater-script': 0o644,
}
SOURCE_FILES = (
    'README.md', 'ANALYSIS.md', 'build.py', 'verify.py', 'verification.txt',
    'tests/mock_nodes.py', 'tests/acceptance.py', 'tests/cci_tests.py',
    'tests/installer_tests.py',
)


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read_regular(path: Path) -> bytes:
    if path.is_symlink() or not path.is_file():
        raise ValueError(f'Required regular source file unavailable: {path}')
    return path.read_bytes()


def checksums(entries: dict[str, tuple[bytes, int]]) -> bytes:
    return ''.join(f'{sha256(data)}  {name}\n'
                   for name, (data, _) in sorted(entries.items())).encode('utf-8')


def module_entries() -> dict[str, tuple[bytes, int]]:
    entries = {name: (read_regular(ROOT / 'module' / name), mode)
               for name, mode in MODULE_FILES.items()}
    entries['skip_mount'] = (b'', 0o644)
    entries['README.md'] = (read_regular(ROOT / 'README.md'), 0o644)
    entries['FILES.sha256'] = (checksums(entries), 0o644)
    return entries


def source_entries() -> dict[str, tuple[bytes, int]]:
    prefix = BASE + '-source/'
    entries = {prefix + 'module/' + name:
               (read_regular(ROOT / 'module' / name), mode)
               for name, mode in MODULE_FILES.items()}
    entries.update({prefix + name: (read_regular(ROOT / name), 0o644)
                    for name in SOURCE_FILES})
    entries[prefix + 'FILES.sha256'] = (checksums(entries), 0o644)
    return entries


def write_zip(path: Path, entries: dict[str, tuple[bytes, int]]) -> None:
    if path.is_symlink():
        raise ValueError(f'Refusing output symlink: {path}')
    with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for name, (data, mode) in sorted(entries.items()):
            part = PurePosixPath(name)
            if part.is_absolute() or '..' in part.parts or '\\' in name:
                raise ValueError(f'Invalid archive member: {name}')
            info = zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = (stat.S_IFREG | mode) << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)


def build(output_dir: Path | None = None) -> list[Path]:
    requested = output_dir or ROOT / 'dist'
    if requested.exists() and requested.is_symlink():
        raise ValueError(f'Refusing output symlink: {requested}')
    output = requested.resolve()
    output.mkdir(parents=True, exist_ok=True)
    specs = ((BASE + '-module.zip', module_entries()),
             (BASE + '-source.zip', source_entries()))
    archives = []
    metadata = {'format': 1, 'module_id': MODULE_ID,
                'version': VERSION, 'archives': []}
    for filename, entries in specs:
        path = output / filename
        write_zip(path, entries)
        archives.append(path)
        metadata['archives'].append({
            'filename': filename, 'sha256': sha256(read_regular(path)),
            'bytes': path.stat().st_size,
            'files': [{'path': name, 'bytes': len(data), 'mode': f'{mode:04o}',
                       'sha256': sha256(data)}
                      for name, (data, mode) in sorted(entries.items())],
        })
    manifest = output / (BASE + '-manifest.json')
    sums = output / SUMS_NAME
    for path in (manifest, sums):
        if path.is_symlink():
            raise ValueError(f'Refusing output symlink: {path}')
    manifest.write_text(json.dumps(metadata, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    products = archives + [manifest]
    sums.write_text(''.join(f'{sha256(read_regular(p))}  {p.name}\n' for p in products), encoding='utf-8')
    return products + [sums]


def publish(products: list[Path], destination: Path = PUBLISH_DIR) -> list[Path]:
    if destination.exists() and destination.is_symlink():
        raise ValueError(f'Refusing published directory symlink: {destination}')
    destination.mkdir(parents=True, exist_ok=True)
    directory = destination.resolve()
    pairs = [(source, directory / source.name) for source in products]
    # Preflight every name before publishing the first file. Never replace user files.
    for source, target in pairs:
        if target.is_symlink():
            raise ValueError(f'Refusing published symlink: {target}')
        if target.exists() and (not target.is_file() or read_regular(target) != read_regular(source)):
            raise FileExistsError(f'Different existing deliverable; not overwritten: {target}')
    result = []
    for source, target in pairs:
        if not target.exists():
            try:
                with source.open('rb') as src, target.open('xb') as dst:
                    shutil.copyfileobj(src, dst)
            except FileExistsError:
                if read_regular(target) != read_regular(source):
                    raise
        if sha256(read_regular(target)) != sha256(read_regular(source)):
            raise OSError(f'Published checksum mismatch: {target}')
        result.append(target)
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, help='Output directory (default: project dist/)')
    parser.add_argument('--publish', action='store_true', help='Also publish into /sdcard/Download/DSH-Go/')
    args = parser.parse_args()
    products = build(args.output)
    if args.publish:
        products = publish(products)
    for path in products:
        print(f'{sha256(read_regular(path))}  {path} ({path.stat().st_size} bytes)')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
