"""Temporary FIFO-backed node model. Real device paths are protocol keys only."""
from __future__ import annotations
import copy
import os
from pathlib import Path
import re
import select
import subprocess
import tempfile
import threading

ROLES = ('B', 'L', 'GPU')
ALL_ROLES = ('B', 'L', 'CCI', 'GPU')
DEBUG_ROLES = (*ALL_ROLES, 'B_HI', 'GPU_HI')
LOG_PATH = '/storage/emulated/0/降压日志.log'
LOCK_PATH = '/dev/.G90T_OPP_Undervolt-opp.lock'
END = '__UV_MOCK_RESPONSE_END_73df__'
OVERRIDES = r'''
uv_mock_rpc() {
  printf '%s\037%s\037%s\036' "$1" "${2-}" "${3-}" > "$UV_MOCK_REQUEST" || return 1
  {
    IFS= read -r UV_MOCK_STATUS || return 1
    while IFS= read -r UV_MOCK_LINE; do
      [ "$UV_MOCK_LINE" = __UV_MOCK_RESPONSE_END_73df__ ] && break
      printf '%s\n' "$UV_MOCK_LINE"
    done
  } < "$UV_MOCK_RESPONSE"
  [ "$UV_MOCK_STATUS" = 0 ]
}
uv_read_node() { uv_mock_rpc read "$1"; }
uv_write_node() {
  uv_mock_rpc write "$1" "$2" || return 1
  if [ -n "${UV_MOCK_SIGNAL_WRITE-}" ]; then
    case "$1|$2" in
      "${UV_MOCK_SIGNAL_WRITE}"*)
        UV_MOCK_SIGNAL_WRITE=
        kill -TERM "$$"
        ;;
    esac
  fi
}
uv_node_readable() {
  uv_mock_rpc readable "$1"
}
uv_now_seconds() { uv_mock_rpc now; }
uv_pause() { uv_mock_rpc pause; }
uv_log_sink() {
  [ "$UV_LOG_FD_OPEN" = 1 ] || return 1
  uv_mock_rpc log "$UV_LOG_PATH" "$1"
}
uv_rotate_logs() {
  if uv_mock_rpc rotate "$UV_LOG_PATH" "$UV_LOG_BACKUP"; then
    UV_LOG_FD_OPEN=1
    if [ "${UV_MOCK_SIGNAL_ROTATE-}" = 1 ]; then
      UV_MOCK_SIGNAL_ROTATE=
      kill -TERM "$$"
    fi
    return 0
  fi
  return 1
}
uv_acquire_lock() { if uv_mock_rpc acquire "$UV_LOCK"; then UV_LOCK_OWNED=1; return 0; fi; return 1; }
uv_release_lock() {
  [ "${UV_LOCK_OWNED:-0}" = 1 ] || return 0
  if uv_mock_rpc release "$UV_LOCK"; then UV_LOCK_OWNED=0; return 0; fi
  return 1
}
'''

def node(role, kind):
    assert role in ALL_ROLES and kind in ('offset', 'margin')
    return '/proc/eem/EEM_DET_' + role + ('/eem_offset' if kind == 'offset' else '/eem_setmargin')

def debug_node(role):
    assert role in DEBUG_ROLES
    return '/proc/eem/EEM_DET_' + role + '/eem_debug'

def profile(roles, values=None):
    if values is None: values = {role: [0] * 16 for role in roles}
    return ''.join(f'{r}_OPP_{i}={v}\n' for r in roles for i, v in enumerate(values[r]))

def declaration_only(path):
    inside = False
    for number, line in enumerate(path.read_text().splitlines(), 1):
        if inside:
            if line == '}': inside = False
            continue
        if not line.strip() or line.lstrip().startswith('#'): continue
        if not re.match(r'^uv_[A-Za-z0-9_]+\(\) \{', line):
            raise AssertionError(f'Unexpected top-level statement at {number}')
        if line.rstrip().endswith('{'): inside = True
        elif not line.rstrip().endswith('}'): raise AssertionError('Unsupported function layout')
    assert not inside

class Mock:
    def __init__(self, library, *, count=16, offsets=None, margins=None, faults=(), log_fail=False,
                 log_fail_count=0, rotate_fail=False, lock_busy=False, release_fail=False,
                 disable_at=None, present_at=None, signal_at=None, signal_write=None,
                 signal_rotate=False, module_name='module'):
        self.library = Path(library).resolve()
        declaration_only(self.library)
        self.temp = tempfile.TemporaryDirectory(prefix='g90t-opp-test-')
        self.root = Path(self.temp.name)
        self.module = self.root / module_name
        self.module.mkdir()
        self.log_path = self.root / 'log.txt'
        self.backup_path = self.root / 'log.txt.1'
        self.state = {r: {'offset': (offsets or {}).get(r, 0),
                          'margins': list((margins or {}).get(r, [0] * count))} for r in ALL_ROLES}
        self.debug_state = {r: 1 for r in DEBUG_ROLES}
        self.initial = copy.deepcopy(self.state)
        self.events = []; self.errors = []; self.unsafe = []; self.clock = 0
        self.log_fail = log_fail; self.log_fail_count = log_fail_count; self.rotate_fail = rotate_fail
        self.lock_busy = lock_busy; self.release_fail = release_fail
        self.locked = False; self.disable_at = disable_at; self.signal_at = signal_at
        self.signal_write = signal_write; self.signal_rotate = signal_rotate
        self.present_at = dict(present_at or {}); self.missing = set(); self.corrupt_next = set()
        self.signal_sent = False; self.shell_pid = None
        self.signal_timer = None
        self.faults = [dict(f, remaining=f.get('count', 1)) for f in faults]
        self.paths = {node(r, 'margin'): (r, 'margin') for r in ALL_ROLES}
        self.paths.update({debug_node(r): (r, 'debug') for r in DEBUG_ROLES})
        (self.module / 'module.prop').write_text('version=test\n')
        self.write_profiles()
        self.request = self.root / 'request'; self.response = self.root / 'response'
        for p in (self.request, self.response): os.mkfifo(p, 0o600)
        self.req = os.open(self.request, os.O_RDWR | os.O_NONBLOCK)
        self.res = os.open(self.response, os.O_RDWR | os.O_NONBLOCK)
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.serve, daemon=True)
        self.thread.start()

    def close(self):
        if self.signal_timer is not None:
            self.signal_timer.cancel()
        self.stop.set(); self.thread.join(2)
        os.close(self.req); os.close(self.res)
        self.temp.cleanup()

    def write_profiles(self, values=None, delay='START_DELAY=20\n'):
        # Legacy acceptance fixtures have no CCI targets unless explicitly supplied.
        cpu_roles = ('B', 'L', 'CCI') if values is not None and 'CCI' in values else ('B', 'L')
        (self.module / 'cpu.conf').write_text(profile(cpu_roles, values))
        (self.module / 'gpu.conf').write_text(profile(('GPU',), values))
        (self.module / 'module.conf').write_text(delay)

    @property
    def writes(self): return [e for e in self.events if e['op'] == 'write']
    @property
    def log(self): return self.log_path.read_text() if self.log_path.exists() else ''
    @property
    def backup_log(self): return self.backup_path.read_text() if self.backup_path.exists() else ''

    def run(self, source_only=False):
        declaration_only(self.library)
        env = os.environ.copy()
        env.update(UV_LIBRARY=str(self.library), UV_MODULE=str(self.module),
                   UV_MOCK_REQUEST=str(self.request), UV_MOCK_RESPONSE=str(self.response))
        if self.signal_rotate:
            env['UV_MOCK_SIGNAL_ROTATE'] = '1'
        if self.signal_write:
            signal_role, signal_kind, signal_index, _ = self.signal_write
            signal_path = node(signal_role, signal_kind)
            signal_prefix = f'{signal_path}|setopp {signal_index} ' if signal_kind == 'margin' else f'{signal_path}|0'
            env['UV_MOCK_SIGNAL_WRITE'] = signal_prefix
        tail = 'printf SOURCE_ONLY_OK' if source_only else 'uv_main "$UV_MODULE"'
        process = subprocess.Popen(['sh', '-c', '. "$UV_LIBRARY" || exit 90\n' + OVERRIDES + '\n' + tail],
                                   env=env, cwd=self.root, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.shell_pid = process.pid
        stdout, stderr = process.communicate(timeout=30)
        result = subprocess.CompletedProcess(process.args, process.returncode, stdout, stderr)
        if self.errors: raise AssertionError(self.errors)
        if self.unsafe: raise AssertionError(self.unsafe)
        return result

    def dispatch(self, op, path, value):
        e = {'op': op, 'path': path, 'value': value, 'time': self.clock, 'seq': len(self.events)}
        self.events.append(e)
        if op in ('read', 'write', 'readable'):
            if path not in self.paths: self.unsafe.append(path); return 1, ''
            role, kind = self.paths[path]; e.update(role=role, kind=kind)
            if path in self.missing or self.clock < self.present_at.get(path, -1): return 1, ''
            if op == 'write' and kind == 'margin':
                parts = value.split()
                if len(parts) != 3 or parts[0] != 'setopp': return 1, ''
                index = int(parts[1]); e['index'] = index
                if not 0 <= index < len(self.state[role]['margins']): return 1, ''
            mode = None
            for f in self.faults:
                if f['remaining'] and all(e.get(k) == f[k] for k in ('op', 'role', 'kind', 'index', 'value') if k in f):
                    f['remaining'] -= 1; mode = f['mode']; e['fault'] = mode; break
            if mode == 'fail': return 1, ''
            if op == 'readable': return 0, ''
            if op == 'read':
                if kind == 'debug':
                    label = 'enable' if self.debug_state[role] else 'disabled'
                    return 0, f'[{role}] {label} ({self.debug_state[role]})\n'
                if mode == 'corrupt' or (role, kind) in self.corrupt_next:
                    self.corrupt_next.discard((role, kind)); return 0, 'BROKEN_READBACK\n'
                return 0, f'[{role}] volt clamp:0\n' + ''.join(
                    f'[Opp{i}] aging margin:{v}\n' for i, v in enumerate(self.state[role]['margins']))
            if mode == 'silent': return 0, ''
            if kind == 'debug':
                if value not in ('0', '1'): return 1, ''
                # The driver prints "enable (1)" before a write and
                # "disabled (1)" after eem_debug=1. Keep the state as the
                # effective enable flag rather than the command argument.
                self.debug_state[role] = 0 if value == '1' else 1
                e['applied'] = True
                return 0, ''
            new_value = int(parts[2])
            if mode == 'corrupt':
                # An uncertain restore must leave the attempted value
                # unconfirmed. Corrupt apply writes still update the model so
                # the rollback path has to restore that attempted OPP.
                restoring = (new_value == self.initial[role]['margins'][index]
                             and self.state[role]['margins'][index] != new_value)
                if not restoring:
                    self.state[role]['margins'][index] = new_value
                    e['applied'] = True
                self.corrupt_next.add((role, kind))
                return 0, ''
            self.state[role]['margins'][index] = new_value
            e['applied'] = True
            return 0, ''
        if op == 'now': return 0, str(self.clock) + '\n'
        if op == 'pause':
            self.clock += 1
            if self.disable_at is not None and self.clock >= self.disable_at: (self.module / 'disable').touch()
            if self.signal_at is not None and self.clock >= self.signal_at[0] and not self.signal_sent:
                self.signal_sent = True
                # Let the pause RPC response reach the shell before sending
                # the signal. Sending from inside this request can race with
                # the signal handler's nested log RPC on the same FIFO.
                self.signal_timer = threading.Timer(0.02, os.kill,
                                                   args=(self.shell_pid, self.signal_at[1]))
                self.signal_timer.daemon = True
                self.signal_timer.start()
            return 0, ''
        if op == 'rotate':
            if path != LOG_PATH or value != LOG_PATH + '.1':
                self.unsafe.append((path, value)); return 1, ''
            if self.rotate_fail: return 1, ''
            if self.log_path.exists(): self.backup_path.write_bytes(self.log_path.read_bytes())
            self.log_path.write_text('')
            return 0, ''
        if op == 'log':
            if path != LOG_PATH: self.unsafe.append(path); return 1, ''
            if self.log_fail or self.log_fail_count:
                if self.log_fail_count: self.log_fail_count -= 1
                return 1, ''
            with self.log_path.open('a') as output: output.write(value + '\n')
            return 0, ''
        if op in ('acquire', 'release'):
            if path != LOCK_PATH: self.unsafe.append(path); return 1, ''
            if op == 'acquire':
                if self.lock_busy or self.locked: return 1, ''
                self.locked = True
            else:
                if self.release_fail: return 1, ''
                self.locked = False
            return 0, ''
        self.unsafe.append(op); return 1, ''

    def serve(self):
        pending = b''
        while not self.stop.is_set():
            ready, _, _ = select.select([self.req], [], [], 0.1)
            if not ready: continue
            try: pending += os.read(self.req, 65536)
            except BlockingIOError: continue
            while b'\x1e' in pending:
                frame, pending = pending.split(b'\x1e', 1)
                try:
                    status, text = self.dispatch(*frame.decode().split('\x1f', 2))
                    self.events[-1]['status'] = status
                except Exception as exc:
                    self.errors.append(repr(exc)); status, text = 1, ''
                payload = (str(status) + '\n' + text.rstrip('\n') + ('\n' if text else '') + END + '\n').encode()
                while payload and not self.stop.is_set():
                    try: payload = payload[os.write(self.res, payload):]
                    except BlockingIOError: select.select([], [self.res], [], 0.1)
