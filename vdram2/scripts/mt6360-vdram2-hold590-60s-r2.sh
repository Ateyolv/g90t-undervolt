#!/system/bin/sh
# Explicit temporary experiment only. Default/help never open hardware.
set -f
umask 077
case "${1-}" in
    --run) [ "$#" -eq 1 ] || exit 2; mode=--observe-590-60s-restore-600 ;;
    --restore-only) [ "$#" -eq 1 ] || exit 2; mode=--restore-600-from-590 ;;
    --help|'')
        printf '%s\n' 'Usage: sh mt6360-vdram2-hold590-60s-r2.sh --run | --restore-only' \
            '--run: fixed 600->590 mV, observe 60 seconds, guarded restore600.' \
            '--restore-only: guarded raw590->600; no lowering.' \
            'Use your existing Android root terminal. A hang or power loss can prevent restoration.'
        exit 0 ;;
    *) printf '%s\n' 'Unknown option; use --help.' >&2; exit 2 ;;
esac
[ "$(id -u)" = 0 ] || { printf '%s\n' 'Use your existing Android root terminal.' >&2; exit 1; }
s=/sdcard/Download/DSH-Go
source_bin="$s/mt6360-vdram2-hold590-60s-r2-aarch64"
expected_hash=ede6caa67d66d210bc8ca3caa6bb416446f74638debc62e60fd9af6c2d575e24
[ -f "$source_bin" ] || { printf 'Missing binary: %s\n' "$source_bin" >&2; exit 1; }
d=$(mktemp -d /data/local/tmp/vdram2-hold590-r2.XXXXXX) || exit 1
cp "$source_bin" "$d/experiment" && chmod 700 "$d/experiment" || exit 1
actual_hash=$(sha256sum "$d/experiment") || exit 1
[ "${actual_hash%% *}" = "$expected_hash" ] || { printf '%s\n' 'Hash mismatch; no device access.' >&2; exit 1; }
"$d/experiment" --self-test || exit 1
out=$(mktemp -d "$s/vdram2-hold590-60s-r2-result.XXXXXX") || exit 1
printf 'RESULT_DIR=%s\n' "$out"
"$d/experiment" "$mode" "$out"
rc=$?
printf 'EXPERIMENT_EXIT=%s\nRESULT_DIR=%s\n' "$rc" "$out"
exit "$rc"
