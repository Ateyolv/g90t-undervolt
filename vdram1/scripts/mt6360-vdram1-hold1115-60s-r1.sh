#!/system/bin/sh
# Fixed VDRAM1 1125->1115mV, observe 60s, guarded restore1125.
set -f
umask 077
case "${1-}" in
    --run) [ "$#" -eq 1 ] || exit 2; mode=--observe-1115-60s-restore-1125 ;;
    --restore-only) [ "$#" -eq 1 ] || exit 2; mode=--restore-1125-from-1115 ;;
    --help|'')
        printf '%s\n' 'Usage: sh mt6360-vdram1-hold1115-60s-r1.sh --run | --restore-only' \
            '--run: fixed VDRAM1 1125->1115mV, observe 60s, guarded restore1125.' \
            '--restore-only: guarded raw0xa3->0xa5; no lowering.' \
            'Use your existing Android root terminal. A hang or power loss can prevent restoration.'
        exit 0 ;;
    *) printf '%s\n' 'Unknown option; use --help.' >&2; exit 2 ;;
esac
[ "$(id -u)" = 0 ] || { printf '%s\n' 'Use your existing Android root terminal.' >&2; exit 1; }
s=/sdcard/Download/DSH-Go
source_bin="$s/mt6360-vdram1-hold1115-60s-r1-aarch64"
expected_hash=5b178b9440ef585e74cc2bf10163ad7aa5c201dc70498278eade0860c72a739a
[ -f "$source_bin" ] || { printf 'Missing binary: %s\n' "$source_bin" >&2; exit 1; }
d=$(mktemp -d /data/local/tmp/vdram1-hold1115-r1.XXXXXX) || exit 1
cp "$source_bin" "$d/experiment" && chmod 700 "$d/experiment" || exit 1
actual_hash=$(sha256sum "$d/experiment") || exit 1
[ "${actual_hash%% *}" = "$expected_hash" ] || { printf '%s\n' 'Hash mismatch; no device access.' >&2; exit 1; }
"$d/experiment" --self-test || exit 1
out=$(mktemp -d "$s/vdram1-hold1115-60s-r1-result.XXXXXX") || exit 1
printf 'RESULT_DIR=%s\n' "$out"
"$d/experiment" "$mode" "$out"
rc=$?
printf 'EXPERIMENT_EXIT=%s\nRESULT_DIR=%s\n' "$rc" "$out"
exit "$rc"
