#!/system/bin/sh
# Fixed VMDDR 750->500mV, observe 3s, guarded 750mV restore.
set -f
umask 077
case "${1-}" in
    --run) [ "$#" -eq 1 ] || exit 2; mode=--observe-500-3s-restore-750 ;;
    --restore-only) [ "$#" -eq 1 ] || exit 2; mode=--restore-750-from-500 ;;
    --help|'')
        printf '%s\n' 'Usage: sh mt6360-vmddr-hold500-3s-r1.sh --run | --restore-only' \
            '--run: fixed 750->500mV, observe 3s, guarded restore750.' \
            '--restore-only: guarded raw00->25; no lowering.' \
            'A severe undervolt may hang the phone before the restore can execute.'
        exit 0 ;;
    *) printf '%s\n' 'Unknown option; use --help.' >&2; exit 2 ;;
esac
[ "$(id -u)" = 0 ] || { printf '%s\n' 'Use your existing Android root terminal.' >&2; exit 1; }
s=/sdcard/Download/DSH-Go
source_bin="$s/mt6360-vmddr-hold500-3s-r1-aarch64"
expected_hash=f7443ede510b17dced25b097c42ca589131f0a206b86898f0796713ac261ebe4
[ -f "$source_bin" ] || { printf 'Missing binary: %s\n' "$source_bin" >&2; exit 1; }
d=$(mktemp -d /data/local/tmp/vmddr-hold500-r1.XXXXXX) || exit 1
cp "$source_bin" "$d/experiment" && chmod 700 "$d/experiment" || exit 1
actual_hash=$(sha256sum "$d/experiment") || exit 1
[ "${actual_hash%% *}" = "$expected_hash" ] || { printf '%s\n' 'Hash mismatch; no device access.' >&2; exit 1; }
"$d/experiment" --self-test || exit 1
out=$(mktemp -d "$s/vmddr-hold500-3s-r1-result.XXXXXX") || exit 1
printf 'RESULT_DIR=%s\n' "$out"
"$d/experiment" "$mode" "$out"
rc=$?
printf 'EXPERIMENT_EXIT=%s\nRESULT_DIR=%s\n' "$rc" "$out"
exit "$rc"
