#!/system/bin/sh
# Temporarily lower VCORE OPP0/1/2 by one PMIC step, then passively
# sample only composite DVFSRC OPP5..8 (VCORE OPP1) for ten minutes.
# Saved VCORE values are conditionally restored on normal exit/signals.
set -f
umask 077
OUTROOT=/sdcard/Download/DSH-Go
LOCK=/data/local/tmp/dsh-vcore-minus1.lock
DURATION_MS=600000
SAMPLE_MS=250
BASE=
LOGDIR=
HAVE_LOCK=0
BASELINE_READY=0
TOUCHED0=0
TOUCHED1=0
TOUCHED2=0
OBSERVED_MS=0
RUN_STATUS=not_started
TOTAL_SAMPLES=0
VCORE1_SAMPLES=0
VCORE1_SELECTOR_TARGET=0
OPP5_SAMPLES=0
OPP6_SAMPLES=0
OPP7_SAMPLES=0
OPP8_SAMPLES=0

fail() { printf 'ERROR: %s\n' "$*" >&2; RUN_STATUS=aborted; exit 1; }
clock_ms() { awk '{printf "%.0f\n", $1 * 1000}' /proc/uptime; }
pause_ms() { sleep "$(awk -v ms="$1" 'BEGIN {printf "%.3f", ms / 1000}')"; }
read_table() { cat "$BASE/dvfsrc_opp_table"; }
read_dump() { cat "$BASE/dvfsrc_dump"; }
write_value() { printf '%s %s\n' "$1" "$2" > "$BASE/dvfsrc_set_vcore_uv"; }

# Validate the 13-row table and shared VCORE/DDR mappings before writing.
parse_table() {
    awk '
    /^[[:space:]]*$/ {next}
    /^\[OPP[[:space:]]*[0-9]+[[:space:]]*\]:[[:space:]]*[0-9]+[[:space:]]+uv[[:space:]]+[0-9]+[[:space:]]+khz[[:space:]]*$/ {
        idx=$0; sub(/^\[OPP[[:space:]]*/, "", idx); sub(/[[:space:]]*\]:.*/, "", idx); idx+=0
        rest=$0; sub(/^\[[^]]+\]:[[:space:]]*/, "", rest); split(rest,a,/[[:space:]]+/)
        u=a[1]+0; f=a[3]+0
        if(idx>12 || seen[idx]++ || u<400000 || u>1193750 || (u-400000)%6250 || f<=0 || f>10000000) bad=1
        g=(idx<5 ? 0 : (idx<9 ? 1 : 2)); d=(idx<5 ? idx : (idx<9 ? idx-4 : idx-7))
        if((g in v) && v[g]!=u) bad=1
        if((d in hz) && hz[d]!=f) bad=1
        v[g]=u; hz[d]=f; count++; next
    }
    {bad=1}
    END {
        if(count!=13 || bad) exit 1
        for(i=0;i<13;i++) if(!(i in seen)) exit 1
        if(!(v[0]>v[1] && v[1]>v[2])) exit 1
        for(i=0;i<5;i++) if(hz[i]<=hz[i+1]) exit 1
        printf "%d %d %d",v[0],v[1],v[2]
        for(i=0;i<6;i++) printf " %d",hz[i]
        printf "\n"
    }'
}
read_current() {
    RAW=$(read_table) || return 1
    PARSED=$(printf '%s\n' "$RAW" | parse_table) || return 1
    set -- $PARSED
    [ "$#" = 9 ] || return 1
    CUR0=$1; CUR1=$2; CUR2=$3
    shift 3
    CUR_FREQ="$*"
}
expected_current() {
    read_current || return 1
    [ "$CUR0" = "$E0" ] && [ "$CUR1" = "$E1" ] &&
    [ "$CUR2" = "$E2" ] && [ "$CUR_FREQ" = "$BASE_FREQ" ]
}
locate_base() {
    for candidate in /sys/devices/platform/10012000.dvfsrc/helio-dvfsrc /sys/bus/platform/devices/10012000.dvfsrc/helio-dvfsrc; do
        if [ -d "$candidate" ]; then BASE=$candidate; break; fi
    done
    [ -n "$BASE" ] && [ -r "$BASE/dvfsrc_opp_table" ] &&
    [ -r "$BASE/dvfsrc_dump" ] && [ -w "$BASE/dvfsrc_set_vcore_uv" ]
}

# Decode the live combined OPP from CURRENT_LEVEL using the driver's ffs()-1 rule.
read_snapshot() {
    SNAP=$(read_dump) || return 1
    INFO=$(printf '%s\n' "$SNAP" | awk '
        $1=="Vcore" && $2==":" && $3~/^[0-9]+$/ && $4=="uv" {v=$3; nv++}
        $1=="Vsram" && $2==":" && $3~/^[0-9]+$/ && $4=="uv" {s=$3; ns++}
        $1=="DDR" && $2==":" && $3~/^[0-9]+$/ && $4=="khz" {d=$3; nd++}
        $1=="CURRENT_LEVEL" && $2==":" && $3~/^0x[0-9a-fA-F]+$/ {l=$3; nl++}
        END {
            if(nv!=1 || ns!=1 || nd!=1 || nl!=1 || v<400000 || v>1193750 || s<500000 || s>1600000 || d<=0) exit 1
            print v,s,d,l
        }') || return 1
    set -- $INFO
    [ "$#" = 4 ] || return 1
    PMIC_UV=$1; VSRAM_UV=$2; DDR_KHZ=$3; LEVEL_HEX=$4
    case "$LEVEL_HEX" in 0x[0-9a-fA-F]*) :;; *) return 1;; esac
    LEVEL_MASK=$((LEVEL_HEX)) || return 1
    CURRENT_OPP=13
    bit=0
    while [ "$bit" -lt 32 ]; do
        if [ $((LEVEL_MASK & (1 << bit))) -ne 0 ]; then CURRENT_OPP=$bit; break; fi
        bit=$((bit+1))
    done
}

restore_slot() {
    slot=$1
    case "$slot" in
        0) touched=$TOUCHED0; original=$B0; target=$T0;;
        1) touched=$TOUCHED1; original=$B1; target=$T1;;
        2) touched=$TOUCHED2; original=$B2; target=$T2;;
        *) return 1;;
    esac
    [ "$touched" = 1 ] || return 0
    if ! read_current || [ "$CUR_FREQ" != "$BASE_FREQ" ]; then
        printf 'RESTORE_REFUSED slot=%s reason=unreadable_or_changed_table\n' "$slot"; return 1
    fi
    case "$slot" in 0) current=$CUR0;; 1) current=$CUR1;; 2) current=$CUR2;; esac
    [ "$current" = "$original" ] && return 0
    if [ "$current" != "$target" ]; then
        printf 'RESTORE_CONFLICT slot=%s current=%s own_target=%s original=%s\n' "$slot" "$current" "$target" "$original"; return 1
    fi
    before0=$CUR0; before1=$CUR1; before2=$CUR2
    case "$slot" in 0) before0=$original;; 1) before1=$original;; 2) before2=$original;; esac
    if ! write_value "$slot" "$original"; then
        printf 'RESTORE_WRITE_FAILED slot=%s\n' "$slot"; return 1
    fi
    if ! read_current || [ "$CUR0" != "$before0" ] || [ "$CUR1" != "$before1" ] ||
       [ "$CUR2" != "$before2" ] || [ "$CUR_FREQ" != "$BASE_FREQ" ]; then
        printf 'RESTORE_VERIFY_FAILED slot=%s\n' "$slot"; return 1
    fi
    printf 'RESTORE_OK slot=%s uv=%s\n' "$slot" "$original"
}
write_summary() {
    {
        printf 'status=%s\n' "$RUN_STATUS"
        printf 'duration_target_ms=%s\nsample_interval_target_ms=%s\nobserved_ms=%s\n' "$DURATION_MS" "$SAMPLE_MS" "$OBSERVED_MS"
        printf 'total_samples=%s\n' "$TOTAL_SAMPLES"
        printf 'vcore1_opp_samples=%s\n' "$VCORE1_SAMPLES"
        printf 'vcore1_target_selector_samples=%s\n' "$VCORE1_SELECTOR_TARGET"
        printf 'opp5_samples=%s\nopp6_samples=%s\nopp7_samples=%s\nopp8_samples=%s\n' "$OPP5_SAMPLES" "$OPP6_SAMPLES" "$OPP7_SAMPLES" "$OPP8_SAMPLES"
        printf 'baseline_uv=%s,%s,%s\ntarget_uv=%s,%s,%s\n' "$B0" "$B1" "$B2" "$T0" "$T1" "$T2"
    } > "$LOGDIR/summary.txt"
}
cleanup() {
    result=$?
    trap - 0 1 2 15
    restore_bad=0
    if [ "$BASELINE_READY" = 1 ]; then
        restore_slot 2 >> "$LOGDIR/restore.log" 2>&1 || restore_bad=1
        restore_slot 1 >> "$LOGDIR/restore.log" 2>&1 || restore_bad=1
        restore_slot 0 >> "$LOGDIR/restore.log" 2>&1 || restore_bad=1
        if read_current; then
            printf '%s\n' "$RAW" > "$LOGDIR/table-after.txt"
            if [ "$CUR0" != "$B0" ] || [ "$CUR1" != "$B1" ] || [ "$CUR2" != "$B2" ] || [ "$CUR_FREQ" != "$BASE_FREQ" ]; then restore_bad=1; fi
        else restore_bad=1; fi
        read_dump > "$LOGDIR/dump-after.txt" 2>&1 || restore_bad=1
        if [ "$restore_bad" = 0 ]; then
            printf 'RESTORED_TABLE: %s %s %s uV\n' "$B0" "$B1" "$B2"
            case "$RUN_STATUS" in complete|aborted) :;; *) RUN_STATUS=interrupted;; esac
        else
            printf 'RESTORE_INCOMPLETE: inspect %s/restore.log and table-before.txt\n' "$LOGDIR" >&2
            result=2; RUN_STATUS=restore_incomplete
        fi
        write_summary
        printf 'restoration_verified=%s\nexit_code=%s\n' "$((1-restore_bad))" "$result" >> "$LOGDIR/summary.txt"
    fi
    if [ "$HAVE_LOCK" = 1 ]; then
        resolved_lock=$(readlink -f "$LOCK")
        if [ "$resolved_lock" = "$LOCK" ]; then rmdir "$LOCK" || result=2; else result=2; fi
    fi
    [ -z "$LOGDIR" ] || printf 'LOG_DIR=%s\n' "$LOGDIR"
    exit "$result"
}
apply_slot() {
    expected_current || fail 'VCORE table changed before write; stopping.'
    case "$1" in 0) TOUCHED0=1;; 1) TOUCHED1=1;; 2) TOUCHED2=1;; esac
    write_value "$1" "$2" || fail "Write failed for VCORE$1; entering guarded restoration."
    case "$1" in 0) E0=$2;; 1) E1=$2;; 2) E2=$2;; esac
    expected_current || fail "Readback mismatch after setting VCORE$1."
    printf 'SET_OK VCORE%s=%s uV\n' "$1" "$2"
}
sample_vcore1() {
    TOTAL_SAMPLES=$((TOTAL_SAMPLES+1))
    read_snapshot || fail 'Cannot decode DVFSRC current level / PMIC selector.'
    case "$CURRENT_OPP" in
        5) OPP5_SAMPLES=$((OPP5_SAMPLES+1));;
        6) OPP6_SAMPLES=$((OPP6_SAMPLES+1));;
        7) OPP7_SAMPLES=$((OPP7_SAMPLES+1));;
        8) OPP8_SAMPLES=$((OPP8_SAMPLES+1));;
        *) return 0;;
    esac
    VCORE1_SAMPLES=$((VCORE1_SAMPLES+1))
    target_match=0
    if [ "$PMIC_UV" = "$T1" ]; then
        target_match=1
        VCORE1_SELECTOR_TARGET=$((VCORE1_SELECTOR_TARGET+1))
    fi
    printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$ELAPSED" "$CURRENT_OPP" "$LEVEL_HEX" "$PMIC_UV" "$target_match" "$VSRAM_UV" "$DDR_KHZ" >> "$LOGDIR/vcore1-samples.tsv" || fail 'Cannot write VCORE1 sample.'
}
main() {
    [ "$#" = 0 ] || fail 'Run with no arguments.'
    [ "$(id -u)" = 0 ] || fail 'Run in an Android root terminal.'
    platform=$(getprop ro.board.platform)
    case "$platform" in mt6785|MT6785) :;; *) fail "Expected MT6785, got: $platform";; esac
    locate_base || fail 'Required DVFSRC sysfs nodes are unavailable or not writable.'
    [ "$(readlink -f "$(dirname "$LOCK")")" = "$(dirname "$LOCK")" ] || fail 'Unexpected lock parent.'
    mkdir "$LOCK" 2>/dev/null || fail "Another VCORE run or stale lock exists: $LOCK"
    HAVE_LOCK=1
    trap cleanup 0
    trap 'RUN_STATUS=interrupted; exit 129' 1
    trap 'RUN_STATUS=interrupted; exit 130' 2
    trap 'RUN_STATUS=interrupted; exit 143' 15
    mkdir -p "$OUTROOT" || fail 'Cannot create log root.'
    LOGDIR=$(mktemp -d "$OUTROOT/vcore1-minus1-10min-XXXXXX") || fail 'Cannot create unique log directory.'
    printf 'LOG_DIR=%s\n' "$LOGDIR"
    read_current || fail 'Unrecognized or inconsistent 13-row VCORE table.'
    B0=$CUR0; B1=$CUR1; B2=$CUR2; BASE_FREQ=$CUR_FREQ
    T0=$((B0-6250)); T1=$((B1-6250)); T2=$((B2-6250))
    [ "$T0" -ge 400000 ] && [ "$T1" -ge 400000 ] && [ "$T2" -ge 400000 ] || fail 'A one-step target is below the PMIC range.'
    E0=$B0; E1=$B1; E2=$B2
    printf '%s\n' "$RAW" > "$LOGDIR/table-before.txt" || fail 'Cannot save baseline table.'
    printf 'opp\toriginal_uv\ttarget_uv\n0\t%s\t%s\n1\t%s\t%s\n2\t%s\t%s\n' "$B0" "$T0" "$B1" "$T1" "$B2" "$T2" > "$LOGDIR/baseline.tsv" || fail 'Cannot save recovery values.'
    printf 'elapsed_ms\tcurrent_dvfsrc_opp\tcurrent_level_hex\tvcore_pmic_selector_uv\tselector_matches_vcore1_target\tvsram_selector_uv\tddr_table_rate_khz\n' > "$LOGDIR/vcore1-samples.tsv" || fail 'Cannot start VCORE1 log.'
    : > "$LOGDIR/restore.log" || fail 'Cannot start restore log.'
    BASELINE_READY=1
    printf 'BASELINE: %s %s %s uV\nTARGET:   %s %s %s uV\n' "$B0" "$B1" "$B2" "$T0" "$T1" "$T2"
    apply_slot 0 "$T0"
    apply_slot 1 "$T1"
    apply_slot 2 "$T2"
    expected_current || fail 'VCORE table changed before observation.'
    read_snapshot || fail 'Cannot verify DVFSRC status before observation.'
    START=$(clock_ms); DEADLINE=$((START+DURATION_MS)); index=0
    RUN_STATUS=observing
    while :; do
        NOW=$(clock_ms)
        [ "$NOW" -lt "$DEADLINE" ] || break
        ELAPSED=$((NOW-START)); OBSERVED_MS=$ELAPSED
        if [ "$((TOTAL_SAMPLES%20))" -eq 0 ]; then
            expected_current || fail 'VCORE target table changed during observation.'
        fi
        sample_vcore1
        NOW=$(clock_ms)
        if [ "$((TOTAL_SAMPLES%20))" -eq 0 ]; then
            printf 'PROGRESS elapsed_ms=%s vcore1_samples=%s target_selector_samples=%s\n' "$((NOW-START))" "$VCORE1_SAMPLES" "$VCORE1_SELECTOR_TARGET"
        fi
        [ "$NOW" -lt "$DEADLINE" ] || break
        index=$((index+1)); NEXT=$((START+index*SAMPLE_MS)); NOW=$(clock_ms)
        if [ "$NEXT" -le "$NOW" ]; then NEXT=$((NOW+SAMPLE_MS)); fi
        [ "$NEXT" -gt "$DEADLINE" ] && NEXT=$DEADLINE
        if [ "$NEXT" -gt "$NOW" ]; then pause_ms "$((NEXT-NOW))" || fail 'Observation sleep interrupted.'; fi
    done
    OBSERVED_MS=$(($(clock_ms)-START))
    RUN_STATUS=complete
    write_summary
    printf 'OBSERVATION_COMPLETE elapsed_ms=%s total_samples=%s vcore1_samples=%s target_selector_samples=%s\n' "$OBSERVED_MS" "$TOTAL_SAMPLES" "$VCORE1_SAMPLES" "$VCORE1_SELECTOR_TARGET"
    exit 0
}
main "$@"
