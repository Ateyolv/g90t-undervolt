#!/system/bin/sh
# G90T / MT6785 OPP controller. This library does not execute when sourced.
# Configuration is parsed as data. No eval, configuration sourcing, or old DEX.

uv_now_seconds() {
  IFS=' ' read -r UV_CLOCK_UPTIME UV_CLOCK_REST < /proc/uptime || return 1
  printf '%s\n' "${UV_CLOCK_UPTIME%%.*}"
}
uv_pause() { sleep 1; }
uv_read_node() { cat "$1"; }
uv_write_node() { printf '%s\n' "$2" > "$1"; }
uv_node_readable() { [ -f "$1" ] && [ -r "$1" ] && [ ! -L "$1" ]; }
uv_disabled() { [ -e "$UV_MODDIR/disable" ] || [ -e "$UV_MODDIR/remove" ]; }

uv_process_start_token() {
  UV_PS_TOKEN=$(
    UV_PS_FILE=/proc/$1/stat
    [ -r "$UV_PS_FILE" ] || exit 1
    IFS= read -r UV_PS_LINE < "$UV_PS_FILE" || exit 1
    UV_PS_REST=${UV_PS_LINE##*) }
    [ "$UV_PS_REST" != "$UV_PS_LINE" ] || exit 1
    set -f
    set -- $UV_PS_REST
    [ -n "${20-}" ] || exit 1
    printf '%s\n' "${20}"
  ) || return 1
  [ -n "$UV_PS_TOKEN" ] || return 1
  printf '%s\n' "$UV_PS_TOKEN"
}
uv_lock_try_create() {
  (umask 077; mkdir "$UV_LOCK") 2>/dev/null || return 1
  UV_LOCK_PROC_START=$(uv_process_start_token "$$") || {
    rmdir "$UV_LOCK" 2>/dev/null || :
    return 1
  }
  UV_LOCK_TOKEN=$$:$UV_LOCK_PROC_START
  if ! (umask 077; printf '%s %s\n' "$$" "$UV_LOCK_PROC_START" > "$UV_LOCK/owner"); then
    rm -f "$UV_LOCK/owner" 2>/dev/null || :
    rmdir "$UV_LOCK" 2>/dev/null || :
    return 1
  fi
  UV_LOCK_OWNED=1
  return 0
}
uv_reap_stale_lock() {
  [ "$UV_LOCK" = /dev/.G90T_OPP_Undervolt-opp.lock ] || return 1
  [ -d "$UV_LOCK" ] && [ ! -L "$UV_LOCK" ] || return 1
  [ -f "$UV_LOCK/owner" ] && [ ! -L "$UV_LOCK/owner" ] || return 1
  IFS=' ' read -r UV_STALE_PID UV_STALE_START < "$UV_LOCK/owner" || return 1
  uv_index "$UV_STALE_PID" && [ "$UV_STALE_PID" -gt 0 ] || return 1
  uv_index "$UV_STALE_START" || return 1
  if [ -d "/proc/$UV_STALE_PID" ]; then
    UV_LIVE_START=$(uv_process_start_token "$UV_STALE_PID") || return 1
    [ "$UV_LIVE_START" != "$UV_STALE_START" ] || return 1
  fi
  UV_STALE_TOKEN=$UV_STALE_PID:$UV_STALE_START
  UV_REAP_DIR=$UV_LOCK/reap
  mkdir "$UV_REAP_DIR" 2>/dev/null || return 1
  IFS=' ' read -r UV_CHECK_PID UV_CHECK_START < "$UV_LOCK/owner" || { rmdir "$UV_REAP_DIR" 2>/dev/null || :; return 1; }
  if [ "$UV_CHECK_PID:$UV_CHECK_START" != "$UV_STALE_TOKEN" ]; then
    rmdir "$UV_REAP_DIR" 2>/dev/null || :
    return 1
  fi
  if [ -d "/proc/$UV_CHECK_PID" ]; then
    UV_CHECK_LIVE_START=$(uv_process_start_token "$UV_CHECK_PID") || {
      rmdir "$UV_REAP_DIR" 2>/dev/null || :
      return 1
    }
    if [ "$UV_CHECK_LIVE_START" = "$UV_CHECK_START" ]; then
      rmdir "$UV_REAP_DIR" 2>/dev/null || :
      return 1
    fi
  fi
  UV_RETIRED_LOCK=$UV_LOCK.stale.$$.$UV_STARTED
  if ! (umask 077; mkdir "$UV_RETIRED_LOCK") 2>/dev/null; then
    rmdir "$UV_REAP_DIR" 2>/dev/null || :
    return 1
  fi
  if ! mv "$UV_LOCK" "$UV_RETIRED_LOCK/retired"; then
    rmdir "$UV_RETIRED_LOCK" 2>/dev/null || :
    rmdir "$UV_REAP_DIR" 2>/dev/null || :
    return 1
  fi
  rm -f "$UV_RETIRED_LOCK/retired/owner" 2>/dev/null || :
  rmdir "$UV_RETIRED_LOCK/retired/reap" 2>/dev/null || :
  rmdir "$UV_RETIRED_LOCK/retired" 2>/dev/null || :
  rmdir "$UV_RETIRED_LOCK" 2>/dev/null || :
  return 0
}
uv_acquire_lock() {
  [ "$UV_LOCK" = /dev/.G90T_OPP_Undervolt-opp.lock ] || return 1
  uv_lock_try_create && return 0
  uv_reap_stale_lock || return 1
  uv_lock_try_create
}
uv_release_lock() {
  [ "$UV_LOCK_OWNED" = 1 ] || return 0
  [ "$UV_LOCK" = /dev/.G90T_OPP_Undervolt-opp.lock ] || return 1
  [ -f "$UV_LOCK/owner" ] && [ ! -L "$UV_LOCK/owner" ] || return 1
  IFS=' ' read -r UV_OWNER_PID UV_OWNER_START < "$UV_LOCK/owner" || return 1
  [ "$UV_OWNER_PID:$UV_OWNER_START" = "$UV_LOCK_TOKEN" ] || return 1
  rm -f "$UV_LOCK/owner" 2>/dev/null || return 1
  if ! rmdir "$UV_LOCK" 2>/dev/null; then
    (umask 077; printf '%s %s\n' "$$" "$UV_LOCK_PROC_START" > "$UV_LOCK/owner") 2>/dev/null || :
    return 1
  fi
  UV_LOCK_OWNED=0
}

uv_log_sink() {
  [ "$UV_LOG_PATH" = /storage/emulated/0/降压日志.log ] || return 1
  [ "$UV_LOG_FD_OPEN" = 1 ] || return 1
  printf '%s\n' "$1" >&9
}
uv_rotate_logs() {
  [ "$UV_LOG_PATH" = /storage/emulated/0/降压日志.log ] || return 1
  [ "$UV_LOG_BACKUP" = /storage/emulated/0/降压日志.log.1 ] || return 1
  [ -d /storage/emulated/0 ] || return 1
  [ ! -L "$UV_LOG_PATH" ] && [ ! -L "$UV_LOG_BACKUP" ] || return 1
  if [ -e "$UV_LOG_PATH" ] && [ ! -f "$UV_LOG_PATH" ]; then return 1; fi
  if [ -e "$UV_LOG_BACKUP" ] && [ ! -f "$UV_LOG_BACKUP" ]; then return 1; fi
  UV_LOG_TEMP=/storage/emulated/0/.降压日志.log.new.$$
  UV_LOG_BACKUP_STAGE=/storage/emulated/0/.降压日志.log.old.$$
  [ ! -e "$UV_LOG_TEMP" ] && [ ! -L "$UV_LOG_TEMP" ] || return 1
  [ ! -e "$UV_LOG_BACKUP_STAGE" ] && [ ! -L "$UV_LOG_BACKUP_STAGE" ] || return 1
  set -C
  if exec 9> "$UV_LOG_TEMP"; then :; else set +C; return 1; fi
  set +C
  UV_LOG_FD_OPEN=1
  chmod 600 "$UV_LOG_TEMP" || { exec 9>&-; UV_LOG_FD_OPEN=0; rm -f "$UV_LOG_TEMP" 2>/dev/null || :; return 1; }
  UV_LOG_BACKUP_STAGED=0; UV_LOG_CURRENT_MOVED=0
  if [ -e "$UV_LOG_BACKUP" ]; then
    if ! mv "$UV_LOG_BACKUP" "$UV_LOG_BACKUP_STAGE"; then
      exec 9>&-; UV_LOG_FD_OPEN=0; rm -f "$UV_LOG_TEMP" 2>/dev/null || :; return 1
    fi
    UV_LOG_BACKUP_STAGED=1
    if [ -L "$UV_LOG_BACKUP_STAGE" ] || [ ! -f "$UV_LOG_BACKUP_STAGE" ]; then
      mv "$UV_LOG_BACKUP_STAGE" "$UV_LOG_BACKUP" 2>/dev/null || :
      exec 9>&-; UV_LOG_FD_OPEN=0; rm -f "$UV_LOG_TEMP" 2>/dev/null || :; return 1
    fi
  fi
  if [ -e "$UV_LOG_PATH" ]; then
    if ! mv "$UV_LOG_PATH" "$UV_LOG_BACKUP"; then
      if [ "$UV_LOG_BACKUP_STAGED" = 1 ]; then mv "$UV_LOG_BACKUP_STAGE" "$UV_LOG_BACKUP" 2>/dev/null || :; fi
      exec 9>&-; UV_LOG_FD_OPEN=0; rm -f "$UV_LOG_TEMP" 2>/dev/null || :; return 1
    fi
    UV_LOG_CURRENT_MOVED=1
    if [ -L "$UV_LOG_BACKUP" ] || [ ! -f "$UV_LOG_BACKUP" ] || ! chmod 600 "$UV_LOG_BACKUP"; then
      if [ ! -e "$UV_LOG_PATH" ] && [ ! -L "$UV_LOG_PATH" ]; then mv "$UV_LOG_BACKUP" "$UV_LOG_PATH" 2>/dev/null || :; fi
      if [ "$UV_LOG_BACKUP_STAGED" = 1 ] && [ ! -e "$UV_LOG_BACKUP" ] && [ ! -L "$UV_LOG_BACKUP" ]; then mv "$UV_LOG_BACKUP_STAGE" "$UV_LOG_BACKUP" 2>/dev/null || :; fi
      exec 9>&-; UV_LOG_FD_OPEN=0; rm -f "$UV_LOG_TEMP" 2>/dev/null || :; return 1
    fi
  fi
  if ! mv "$UV_LOG_TEMP" "$UV_LOG_PATH"; then
    if [ "$UV_LOG_CURRENT_MOVED" = 1 ] && [ ! -e "$UV_LOG_PATH" ] && [ ! -L "$UV_LOG_PATH" ]; then
      mv "$UV_LOG_BACKUP" "$UV_LOG_PATH" 2>/dev/null || :
    fi
    if [ "$UV_LOG_BACKUP_STAGED" = 1 ] && [ ! -e "$UV_LOG_BACKUP" ] && [ ! -L "$UV_LOG_BACKUP" ]; then
      mv "$UV_LOG_BACKUP_STAGE" "$UV_LOG_BACKUP" 2>/dev/null || :
    fi
    exec 9>&-; UV_LOG_FD_OPEN=0; rm -f "$UV_LOG_TEMP" 2>/dev/null || :; return 1
  fi
  if [ "$UV_LOG_BACKUP_STAGED" = 1 ]; then rm -f "$UV_LOG_BACKUP_STAGE" 2>/dev/null || :; fi
  UV_LOG_FILE_ENABLED=1
  return 0
}
uv_log() {
  UV_LOG_TIME=$(date '+%Y-%m-%d %H:%M:%S%z' 2>/dev/null) || UV_LOG_TIME=unknown-time
  UV_LOG_LINE="[$UV_LOG_TIME] [$1] $2"
  if [ "$UV_LOG_FILE_ENABLED" = 1 ] && ! uv_log_sink "$UV_LOG_LINE"; then
    UV_LOG_FILE_ENABLED=0
    UV_LOG_FAILED=1
    if [ "$UV_LOG_FD_OPEN" = 1 ]; then exec 9>&-; UV_LOG_FD_OPEN=0; fi
    printf '%s\n' 'LOG_UNAVAILABLE: file logging disabled after write failure' >&2
  fi
  printf '%s\n' "$UV_LOG_LINE" >&2
  return 0
}

uv_trim() {
  UV_TRIMMED=$1
  UV_TRIMMED=${UV_TRIMMED#"${UV_TRIMMED%%[![:space:]]*}"}
  UV_TRIMMED=${UV_TRIMMED%"${UV_TRIMMED##*[![:space:]]}"}
}
# Canonical decimal integers, without arithmetic evaluation or octal handling.
uv_number() {
  UV_NUM_DIGITS=$1
  UV_NUM_SIGN=
  case "$UV_NUM_DIGITS" in -*) UV_NUM_SIGN=-; UV_NUM_DIGITS=${UV_NUM_DIGITS#-} ;; esac
  case "$UV_NUM_DIGITS" in ''|*[!0-9]*) return 1 ;; esac
  while [ "${UV_NUM_DIGITS#0}" != "$UV_NUM_DIGITS" ]; do UV_NUM_DIGITS=${UV_NUM_DIGITS#0}; done
  [ -n "$UV_NUM_DIGITS" ] || UV_NUM_DIGITS=0
  [ "$UV_NUM_DIGITS" != 0 ] || UV_NUM_SIGN=
  UV_NUMBER=$UV_NUM_SIGN$UV_NUM_DIGITS
}
uv_index() { case "$1" in ''|*[!0-9]*) return 1 ;; *) return 0 ;; esac; }

# Sets UV_PROFILE to canonical key=value lines, UV_ERROR on failure.
uv_parse_config() {
  UV_PC_FILE=$1; UV_PC_KIND=$2
  UV_PROFILE=; UV_ERROR=; UV_PC_SEEN='|'; UV_PC_COUNT=0; UV_PC_SKIPPED=0; UV_PC_POSITIVE=0; UV_PC_FIRST=1
  if [ ! -f "$UV_PC_FILE" ] || [ ! -r "$UV_PC_FILE" ] || [ -L "$UV_PC_FILE" ]; then
    UV_ERROR="configuration unavailable or symlink: $UV_PC_FILE"; return 1
  fi
  UV_PC_BOM=$(printf '\357\273\277')
  while IFS= read -r UV_PC_LINE || [ -n "$UV_PC_LINE" ]; do
    if [ "$UV_PC_FIRST" = 1 ]; then UV_PC_LINE=${UV_PC_LINE#"$UV_PC_BOM"}; UV_PC_FIRST=0; fi
    UV_PC_LINE=${UV_PC_LINE%%#*}
    uv_trim "$UV_PC_LINE"; UV_PC_LINE=$UV_TRIMMED
    [ -n "$UV_PC_LINE" ] || continue
    case "$UV_PC_LINE" in *=*) ;; *) UV_ERROR='expected key=value'; return 1 ;; esac
    uv_trim "${UV_PC_LINE%%=*}"; UV_PC_KEY=$UV_TRIMMED
    uv_trim "${UV_PC_LINE#*=}"; UV_PC_VALUE=$UV_TRIMMED
    case "$UV_PC_KIND:$UV_PC_KEY" in
      cpu:B_OPP_*|cpu:L_OPP_*|cpu:CCI_OPP_*|gpu:GPU_OPP_*|cci:CCI_OPP_*)
        UV_PC_ROLE=${UV_PC_KEY%%_OPP_*}; UV_PC_INDEX=${UV_PC_KEY#*_OPP_}
        uv_index "$UV_PC_INDEX" && uv_number "$UV_PC_INDEX" || { UV_ERROR="invalid key: $UV_PC_KEY"; return 1; }
        UV_PC_KEY=${UV_PC_ROLE}_OPP_$UV_NUMBER
        ;;
      module:START_DELAY|module:EXTRA_TEMP_OFF_L|module:EXTRA_TEMP_OFF_B|module:EXTRA_TEMP_OFF_GPU|module:EXTRA_LOW_TEMP_OFF_GPU) ;;
      *) UV_ERROR="unknown key: $UV_PC_KEY"; return 1 ;;
    esac
    case "$UV_PC_SEEN" in *"|$UV_PC_KEY|"*) UV_ERROR="duplicate key: $UV_PC_KEY"; return 1 ;; esac
    uv_number "$UV_PC_VALUE" || { UV_ERROR="invalid integer: $UV_PC_KEY"; return 1; }
    # Remember all keys, including skipped rows, so duplicates still fail.
    UV_PC_SEEN=$UV_PC_SEEN$UV_PC_KEY'|'
    if [ "$UV_PC_KIND" = module ]; then
      case "$UV_PC_KEY" in
        START_DELAY)
          if [ "${#UV_NUMBER}" -gt 3 ] || [ "$UV_NUMBER" -lt 20 ] || [ "$UV_NUMBER" -gt 240 ]; then UV_ERROR='START_DELAY outside 20..240'; return 1; fi
          ;;
        EXTRA_TEMP_OFF_L|EXTRA_TEMP_OFF_B|EXTRA_TEMP_OFF_GPU|EXTRA_LOW_TEMP_OFF_GPU)
          case "$UV_NUMBER" in
            0|1)
              case "$UV_PC_KEY" in
                EXTRA_TEMP_OFF_L) UV_TEMP_OFF_L=$UV_NUMBER ;;
                EXTRA_TEMP_OFF_B) UV_TEMP_OFF_B=$UV_NUMBER ;;
                EXTRA_TEMP_OFF_GPU) UV_TEMP_OFF_GPU=$UV_NUMBER ;;
                EXTRA_LOW_TEMP_OFF_GPU) UV_TEMP_LOW_OFF_GPU=$UV_NUMBER ;;
              esac
              ;;
            *) UV_ERROR="$UV_PC_KEY must be 0 or 1"; return 1 ;;
          esac
          ;;
      esac
    else
      # uv_number normalizes -0 and leading zeros. No arithmetic on OPP values.
      case "$UV_NUMBER" in
        -*) ;;
        0) UV_PC_SKIPPED=$((UV_PC_SKIPPED + 1)); continue ;;
        *) UV_PC_POSITIVE=$((UV_PC_POSITIVE + 1)); continue ;;
      esac
    fi
    UV_PROFILE="$UV_PROFILE$UV_PC_KEY=$UV_NUMBER
"
    UV_PC_COUNT=$((UV_PC_COUNT + 1))
  done < "$UV_PC_FILE"
  case "$UV_PC_KIND" in
    cpu|gpu|cci) return 0 ;;
    module) [ "$UV_PC_COUNT" -gt 0 ] && return 0 ;;
  esac
  UV_ERROR="invalid $UV_PC_KIND configuration ($UV_PC_COUNT entries)"; return 1
}
uv_log_profile() {
  uv_log INFO "CONFIG file=$1 targets=$UV_PC_COUNT skipped_zero=$UV_PC_SKIPPED skipped_positive=$UV_PC_POSITIVE"
}
uv_lookup() {
  UV_VALUE=
  while IFS= read -r UV_LOOK_LINE; do
    case "$UV_LOOK_LINE" in "$2="*) UV_VALUE=${UV_LOOK_LINE#*=}; return 0 ;; esac
  done <<UV_LOOKUP_DATA
$1
UV_LOOKUP_DATA
  return 1
}
uv_load_delay() {
  UV_DELAY=60; UV_DELAY_WARNING=
  UV_TEMP_OFF_L=0; UV_TEMP_OFF_B=0; UV_TEMP_OFF_GPU=0; UV_TEMP_LOW_OFF_GPU=0
  if uv_parse_config "$1" module && uv_lookup "$UV_PROFILE" START_DELAY; then
    UV_DELAY=$UV_VALUE
  else
    UV_TEMP_OFF_L=0; UV_TEMP_OFF_B=0; UV_TEMP_OFF_GPU=0; UV_TEMP_LOW_OFF_GPU=0
    UV_DELAY_WARNING="${UV_ERROR:-invalid START_DELAY}; fallback=60"
  fi
  return 0
}

uv_role_paths() {
  case "$1" in
    B) UV_DETECTOR=/proc/eem/EEM_DET_B ;;
    L) UV_DETECTOR=/proc/eem/EEM_DET_L ;;
    GPU) UV_DETECTOR=/proc/eem/EEM_DET_GPU ;;
    CCI) UV_DETECTOR=/proc/eem/EEM_DET_CCI ;;
    *) return 1 ;;
  esac
  UV_MARGIN_NODE=$UV_DETECTOR/eem_setmargin
}
uv_debug_path() {
  case "$1" in
    L) UV_DEBUG_NODE=/proc/eem/EEM_DET_L/eem_debug ;;
    B) UV_DEBUG_NODE=/proc/eem/EEM_DET_B/eem_debug ;;
    CCI) UV_DEBUG_NODE=/proc/eem/EEM_DET_CCI/eem_debug ;;
    GPU) UV_DEBUG_NODE=/proc/eem/EEM_DET_GPU/eem_debug ;;
    B_HI) UV_DEBUG_NODE=/proc/eem/EEM_DET_B_HI/eem_debug ;;
    GPU_HI) UV_DEBUG_NODE=/proc/eem/EEM_DET_GPU_HI/eem_debug ;;
    *) return 1 ;;
  esac
}
uv_temp_read_state() {
  uv_debug_path "$1" || return 1
  uv_node_readable "$UV_DEBUG_NODE" || return 1
  UV_TEMP_STATE=$(uv_read_node "$UV_DEBUG_NODE") || return 1
  case "$UV_TEMP_STATE" in
    *disabled*) UV_TEMP_ENABLED=0 ;;
    *enable*) UV_TEMP_ENABLED=1 ;;
    *) return 1 ;;
  esac
}
uv_temp_add_role() {
  case " $UV_TEMP_ROLES " in *" $1 "*) return 0 ;; esac
  UV_TEMP_ROLES="${UV_TEMP_ROLES:+$UV_TEMP_ROLES }$1"
}
uv_temp_restore() {
  UV_TEMP_RESTORE_OK=1
  for UV_TEMP_ROLE in $UV_TEMP_CHANGED; do
    uv_debug_path "$UV_TEMP_ROLE" || { UV_TEMP_RESTORE_OK=0; continue; }
    if ! uv_write_node "$UV_DEBUG_NODE" 0; then
      UV_TEMP_RESTORE_OK=0
    elif ! uv_temp_read_state "$UV_TEMP_ROLE" || [ "$UV_TEMP_ENABLED" != 1 ]; then
      UV_TEMP_RESTORE_OK=0
    fi
  done
  [ "$UV_TEMP_RESTORE_OK" = 1 ]
}
uv_disable_temperature_compensation() {
  UV_TEMP_ROLES=; UV_TEMP_CHANGED=; UV_TEMP_FAILED=0
  [ "$UV_TEMP_OFF_L" = 1 ] && { uv_temp_add_role L; uv_temp_add_role CCI; }
  [ "$UV_TEMP_OFF_B" = 1 ] && { uv_temp_add_role B; uv_temp_add_role B_HI; }
  if [ "$UV_TEMP_OFF_GPU" = 1 ] || [ "$UV_TEMP_LOW_OFF_GPU" = 1 ]; then
    uv_temp_add_role GPU; uv_temp_add_role GPU_HI
  fi
  [ -n "$UV_TEMP_ROLES" ] || return 0
  uv_log INFO "TEMP_COMP_DISABLE requested roles=$UV_TEMP_ROLES"
  for UV_TEMP_ROLE in $UV_TEMP_ROLES; do
    if ! uv_temp_read_state "$UV_TEMP_ROLE"; then
      uv_log ERROR "TEMP_COMP_FAILED role=$UV_TEMP_ROLE state_unavailable"
      UV_TEMP_FAILED=1; break
    fi
    if [ "$UV_TEMP_ENABLED" = 0 ]; then
      uv_log INFO "TEMP_COMP_ALREADY_DISABLED role=$UV_TEMP_ROLE"
      continue
    fi
    uv_debug_path "$UV_TEMP_ROLE" || { UV_TEMP_FAILED=1; break; }
    if ! uv_write_node "$UV_DEBUG_NODE" 1 || ! uv_temp_read_state "$UV_TEMP_ROLE" || [ "$UV_TEMP_ENABLED" != 0 ]; then
      uv_log ERROR "TEMP_COMP_FAILED role=$UV_TEMP_ROLE disable_unconfirmed"
      UV_TEMP_FAILED=1; break
    fi
    UV_TEMP_CHANGED="${UV_TEMP_CHANGED:+$UV_TEMP_CHANGED }$UV_TEMP_ROLE"
    uv_log INFO "TEMP_COMP_DISABLED role=$UV_TEMP_ROLE"
  done
  if [ "$UV_TEMP_FAILED" = 1 ]; then
    if [ -n "$UV_TEMP_CHANGED" ] && ! uv_temp_restore; then
      uv_log ERROR 'TEMP_COMP_RESTORE_FAILED; reboot to restore EEM state'
    fi
    return 1
  fi
  return 0
}
# Read the actual driver table; its OPP count is not hard-coded.
uv_parse_margins() {
  UV_MARGIN=; UV_PM_NEXT=0
  while IFS= read -r UV_PM_LINE; do
    uv_trim "$UV_PM_LINE"; UV_PM_LINE=$UV_TRIMMED
    case "$UV_PM_LINE" in
      \[Opp*\]\ aging\ margin:*)
        UV_PM_INDEX=${UV_PM_LINE#\[Opp}; UV_PM_INDEX=${UV_PM_INDEX%%\]*}
        uv_index "$UV_PM_INDEX" && [ "$UV_PM_INDEX" = "$UV_PM_NEXT" ] || return 1
        uv_trim "${UV_PM_LINE#*aging margin:}"
        uv_number "$UV_TRIMMED" || return 1
        UV_MARGIN="$UV_MARGIN$UV_PM_INDEX=$UV_NUMBER
"
        UV_PM_NEXT=$((UV_PM_NEXT + 1))
        ;;
      \[Opp*) return 1 ;;
      *) : ;;
    esac
  done <<UV_MARGIN_DATA
$1
UV_MARGIN_DATA
  [ "$UV_PM_NEXT" -gt 0 ]
}
uv_read_margin() {
  uv_role_paths "$1" || return 1
  uv_node_readable "$UV_MARGIN_NODE" || return 1
  UV_READ_RAW=$(uv_read_node "$UV_MARGIN_NODE") || return 1
  uv_parse_margins "$UV_READ_RAW"
}
uv_snapshot_role() {
  UV_SNAP_ROLE=$1
  uv_read_margin "$UV_SNAP_ROLE" || return 1
  case "$UV_SNAP_ROLE" in
    B) UV_SAVE_B_MARGIN=$UV_MARGIN ;;
    L) UV_SAVE_L_MARGIN=$UV_MARGIN ;;
    GPU) UV_SAVE_GPU_MARGIN=$UV_MARGIN ;;
    CCI) UV_SAVE_CCI_MARGIN=$UV_MARGIN ;;
  esac
}
uv_saved_role() {
  case "$1" in
    B) UV_SAVED_MARGIN=$UV_SAVE_B_MARGIN ;;
    L) UV_SAVED_MARGIN=$UV_SAVE_L_MARGIN ;;
    GPU) UV_SAVED_MARGIN=$UV_SAVE_GPU_MARGIN ;;
    CCI) UV_SAVED_MARGIN=$UV_SAVE_CCI_MARGIN ;;
    *) return 1 ;;
  esac
}
uv_plan_role() {
  UV_PLAN_ROWS=
  while IFS='=' read -r UV_PLAN_KEY UV_PLAN_VALUE; do
    case "$UV_PLAN_KEY" in
      "${1}_OPP_"*)
        UV_PLAN_ROWS="$UV_PLAN_ROWS${UV_PLAN_KEY#*_OPP_}=$UV_PLAN_VALUE
"
        ;;
    esac
  done <<UV_PLAN_INPUT
$2
UV_PLAN_INPUT
  [ -n "$UV_PLAN_ROWS" ] || return 0
  UV_PLAN_SORTED=$(printf '%s' "$UV_PLAN_ROWS" | sort -rn) || return 1
  [ -n "$UV_PLAN_SORTED" ] || return 1
  case "$1" in
    B) UV_PLAN_B=$UV_PLAN_SORTED ;;
    L) UV_PLAN_L=$UV_PLAN_SORTED ;;
    GPU) UV_PLAN_GPU=$UV_PLAN_SORTED ;;
    CCI) UV_PLAN_CCI=$UV_PLAN_SORTED ;;
    *) return 1 ;;
  esac
  UV_GROUP_ROLES="${UV_GROUP_ROLES:+$UV_GROUP_ROLES }$1"
}
uv_select_target() {
  case "$1" in
    B) UV_TARGET_MARGIN=$UV_PLAN_B ;;
    L) UV_TARGET_MARGIN=$UV_PLAN_L ;;
    GPU) UV_TARGET_MARGIN=$UV_PLAN_GPU ;;
    CCI) UV_TARGET_MARGIN=$UV_PLAN_CCI ;;
    *) return 1 ;;
  esac
}
uv_target_exists() {
  UV_TE_TABLE=$1; UV_TE_TARGET=$2
  while IFS='=' read -r UV_TE_INDEX UV_TE_VALUE; do
    [ -n "$UV_TE_INDEX" ] || continue
    uv_lookup "$UV_TE_TABLE" "$UV_TE_INDEX" || return 1
  done <<UV_TE_ROWS
$UV_TE_TARGET
UV_TE_ROWS
}
uv_target_matches() {
  UV_TM_TABLE=$1; UV_TM_TARGET=$2
  while IFS='=' read -r UV_TM_INDEX UV_TM_VALUE; do
    [ -n "$UV_TM_INDEX" ] || continue
    uv_lookup "$UV_TM_TABLE" "$UV_TM_INDEX" && [ "$UV_VALUE" = "$UV_TM_VALUE" ] || return 1
  done <<UV_TM_ROWS
$UV_TM_TARGET
UV_TM_ROWS
}
# Check only the interfaces needed by this group, before any group write.
# The one delayed retry is shared by all groups in this service run.
uv_group_interfaces_present() {
  for UV_GI_ROLE in $UV_GROUP_ROLES; do
    uv_role_paths "$UV_GI_ROLE" || return 1
    uv_node_readable "$UV_MARGIN_NODE" || return 1
  done
  return 0
}
uv_wait_for_group_interfaces() {
  UV_WGI_GROUP=$1
  if uv_group_interfaces_present; then return 0; fi
  if [ "$UV_INTERFACE_DELAY_USED" = 1 ]; then
    uv_log ERROR "INTERFACE_MISSING group=$UV_WGI_GROUP; one retry already used"
    return 1
  fi
  UV_INTERFACE_DELAY_USED=1
  uv_log WARN "INTERFACE_MISSING group=$UV_WGI_GROUP; delaying=25 seconds once"
  UV_WGI_TICKS=0
  while [ "$UV_WGI_TICKS" -lt 25 ]; do
    if uv_disabled; then uv_log WARN "DISABLED during interface wait group=$UV_WGI_GROUP"; return 2; fi
    uv_pause || { uv_log ERROR 'INTERFACE_WAIT_FAILED'; return 1; }
    UV_WGI_TICKS=$((UV_WGI_TICKS + 1))
  done
  if uv_group_interfaces_present; then
    uv_log INFO "INTERFACES_READY group=$UV_WGI_GROUP retry_elapsed=25"
    return 0
  fi
  uv_log ERROR "INTERFACE_MISSING group=$UV_WGI_GROUP after one 25-second retry"
  return 1
}
# Apply a target against the group snapshot. The group performs one complete
# margin read after all writes, so each OPP write does not trigger another full
# table read. Only writes that were actually attempted enter the rollback set.
uv_apply_margin() {
  UV_AM_ROLE=$1; UV_AM_INDEX=$2; UV_AM_VALUE=$3
  uv_saved_role "$UV_AM_ROLE" || return 1
  uv_lookup "$UV_SAVED_MARGIN" "$UV_AM_INDEX" || return 1
  [ "$UV_VALUE" != "$UV_AM_VALUE" ] || return 0
  case "$UV_AM_VALUE" in -[1-9]*) ;; *) return 1 ;; esac
  uv_role_paths "$UV_AM_ROLE" || return 1
  UV_TXN_TOUCHED="${UV_TXN_TOUCHED}|$UV_AM_ROLE:$UV_AM_INDEX|"
  UV_GROUP_WRITES=$((UV_GROUP_WRITES + 1))
  uv_write_node "$UV_MARGIN_NODE" "setopp $UV_AM_INDEX $UV_AM_VALUE"
}

# Best-effort recovery of attempted margins, followed by complete table readback.
uv_restore_group() {
  UV_RESTORE_ROLES=$UV_TXN_ROLES
  [ -n "$UV_RESTORE_ROLES" ] || return 1
  UV_RESTORE_MARGIN_OK=1
  for UV_RESTORE_ROLE in $UV_RESTORE_ROLES; do
    uv_saved_role "$UV_RESTORE_ROLE" || { UV_RESTORE_MARGIN_OK=0; continue; }
    UV_RESTORE_DATA=$UV_SAVED_MARGIN
    while IFS='=' read -r UV_RESTORE_INDEX UV_RESTORE_VALUE; do
      [ -n "$UV_RESTORE_INDEX" ] || continue
      case "$UV_TXN_TOUCHED" in
        *"|$UV_RESTORE_ROLE:$UV_RESTORE_INDEX|"*)
          UV_RESTORE_WRITE_READY=1
          uv_role_paths "$UV_RESTORE_ROLE" || UV_RESTORE_WRITE_READY=0
          if [ "$UV_RESTORE_WRITE_READY" = 1 ] && ! uv_write_node "$UV_MARGIN_NODE" "setopp $UV_RESTORE_INDEX $UV_RESTORE_VALUE"; then
            UV_RESTORE_MARGIN_OK=0
          elif [ "$UV_RESTORE_WRITE_READY" = 0 ]; then
            UV_RESTORE_MARGIN_OK=0
          fi ;;
      esac
    done <<UV_RESTORE_ROWS
$UV_RESTORE_DATA
UV_RESTORE_ROWS
    if ! uv_read_margin "$UV_RESTORE_ROLE" || [ "$UV_MARGIN" != "$UV_RESTORE_DATA" ]; then UV_RESTORE_MARGIN_OK=0; fi
  done
  UV_RESTORE_OK=$UV_RESTORE_MARGIN_OK
  UV_TXN_ACTIVE=0
  if [ "$UV_RESTORE_OK" = 1 ]; then
    uv_log WARN "ROLLED_BACK group=$UV_TXN_KIND original margins confirmed; offsets untouched"
    return 0
  fi
  UV_RECOVERY_FAILED=1
  uv_log ERROR "ROLLBACK_INCOMPLETE group=$UV_TXN_KIND; reboot before further adjustment"
  return 1
}
uv_apply_group() {
  UV_GROUP=$1
  UV_GROUP_ROLES=
  case "$UV_GROUP" in
    cpu_b) uv_plan_role B "$UV_CPU_PROFILE" ;;
    cpu_l) uv_plan_role L "$UV_CPU_PROFILE" ;;
    cci) uv_plan_role CCI "$UV_CPU_PROFILE" ;;
    gpu) uv_plan_role GPU "$UV_GPU_PROFILE" ;;
    *) return 1 ;;
  esac || { uv_log ERROR "PLAN_FAILED group=$UV_GROUP"; return 1; }
  if [ -z "$UV_GROUP_ROLES" ]; then uv_log INFO "SKIPPED_EMPTY group=$UV_GROUP"; return 0; fi
  if uv_disabled; then uv_log WARN "DISABLED before group=$UV_GROUP"; return 2; fi
  uv_wait_for_group_interfaces "$UV_GROUP" || return "$?"
  # Snapshot the actual table and confirm configured indices before any write.
  for UV_GROUP_ROLE in $UV_GROUP_ROLES; do
    if ! uv_snapshot_role "$UV_GROUP_ROLE"; then
      uv_log ERROR "SNAPSHOT_FAILED group=$UV_GROUP role=$UV_GROUP_ROLE; no group writes performed"
      return 1
    fi
    uv_select_target "$UV_GROUP_ROLE" || return 1
    if ! uv_target_exists "$UV_MARGIN" "$UV_TARGET_MARGIN"; then
      uv_log ERROR "OPP_NOT_IN_DRIVER group=$UV_GROUP role=$UV_GROUP_ROLE; no group writes performed"
      return 1
    fi
  done
  if uv_disabled; then uv_log WARN "DISABLED before group=$UV_GROUP"; return 1; fi
  UV_TXN_TOUCHED=; UV_GROUP_WRITES=0
  UV_TXN_KIND=$UV_GROUP; UV_TXN_ROLES=$UV_GROUP_ROLES; UV_TXN_ACTIVE=1; UV_GROUP_FAILED=0
  for UV_GROUP_ROLE in $UV_GROUP_ROLES; do
    uv_select_target "$UV_GROUP_ROLE" || { UV_GROUP_FAILED=1; break; }
    UV_GROUP_TARGET=$UV_TARGET_MARGIN
    while IFS='=' read -r UV_GROUP_INDEX UV_GROUP_VALUE; do
      [ -n "$UV_GROUP_INDEX" ] || continue
      if uv_disabled || ! uv_apply_margin "$UV_GROUP_ROLE" "$UV_GROUP_INDEX" "$UV_GROUP_VALUE"; then
        uv_log ERROR "OPP_WRITE_OR_READBACK_FAILED group=$UV_GROUP role=$UV_GROUP_ROLE opp=$UV_GROUP_INDEX target=$UV_GROUP_VALUE"
        UV_GROUP_FAILED=1; break
      fi
    done <<UV_APPLY_ROWS
$UV_GROUP_TARGET
UV_APPLY_ROWS
    [ "$UV_GROUP_FAILED" = 0 ] || break
  done
  if [ "$UV_GROUP_FAILED" = 0 ]; then
    for UV_GROUP_ROLE in $UV_GROUP_ROLES; do
      if ! uv_select_target "$UV_GROUP_ROLE" || ! uv_read_margin "$UV_GROUP_ROLE" || ! uv_target_matches "$UV_MARGIN" "$UV_TARGET_MARGIN"; then
        uv_log ERROR "FINAL_READBACK_FAILED group=$UV_GROUP role=$UV_GROUP_ROLE"
        UV_GROUP_FAILED=1; break
      fi
    done
  fi
  if [ "$UV_GROUP_FAILED" != 0 ]; then uv_restore_group || :; return 1; fi
  UV_TXN_ACTIVE=0
  uv_log INFO "APPLIED group=$UV_GROUP opp_targets_confirmed opp_writes=$UV_GROUP_WRITES"
  return 0
}

uv_init() {
  UV_MODDIR=$1
  case "$UV_MODDIR" in /*) ;; *) printf '%s\n' 'Module directory must be absolute' >&2; return 1 ;; esac
  if [ ! -d "$UV_MODDIR" ] || [ -L "$UV_MODDIR" ]; then printf '%s\n' 'Module directory unavailable or symlink' >&2; return 1; fi
  UV_VERSION=$(sed -n 's/^version=//p' "$UV_MODDIR/module.prop" 2>/dev/null | head -n 1)
  [ -n "$UV_VERSION" ] || UV_VERSION=unknown
  LC_ALL=C; export LC_ALL
  umask 077
  UV_LOG_PATH=/storage/emulated/0/降压日志.log
  UV_LOG_BACKUP=/storage/emulated/0/降压日志.log.1
  UV_LOG_FILE_ENABLED=0; UV_LOG_FAILED=0; UV_LOG_FD_OPEN=0
  UV_LOCK=/dev/.G90T_OPP_Undervolt-opp.lock
  UV_LOCK_OWNED=0; UV_LOCK_TOKEN=; UV_TXN_ACTIVE=0; UV_TXN_KIND=; UV_RECOVERY_FAILED=0
  UV_INTERFACE_DELAY_USED=0
  UV_PENDING_SIGNAL=; UV_LOG_ROTATING=0
  UV_CPU_PROFILE=; UV_GPU_PROFILE=
  UV_CPU_VALID=0; UV_GPU_VALID=0
  UV_TEMP_OFF_L=0; UV_TEMP_OFF_B=0; UV_TEMP_OFF_GPU=0; UV_TEMP_LOW_OFF_GPU=0
  UV_TEMP_ROLES=; UV_TEMP_CHANGED=; UV_TEMP_FAILED=0
  return 0
}
uv_wait_for_start() {
  uv_log INFO "START_DELAY=$UV_DELAY seconds; timer starts at service entry"
  while :; do
    if uv_disabled; then uv_log WARN 'DISABLED during startup wait'; return 2; fi
    UV_WAIT_NOW=$(uv_now_seconds) || { uv_log ERROR 'CLOCK_UNAVAILABLE'; return 1; }
    uv_number "$UV_WAIT_NOW" || { uv_log ERROR 'INVALID_CLOCK'; return 1; }
    UV_WAIT_NOW=$UV_NUMBER
    UV_WAIT_ELAPSED=$((UV_WAIT_NOW - UV_STARTED))
    if [ "$UV_WAIT_ELAPSED" -lt 0 ]; then uv_log ERROR 'CLOCK_MOVED_BACKWARDS'; return 1; fi
    if [ "$UV_WAIT_ELAPSED" -ge "$UV_DELAY" ]; then
      uv_log INFO "START_READY elapsed=$UV_WAIT_ELAPSED seconds"
      return 0
    fi
    uv_pause || { uv_log ERROR 'STARTUP_WAIT_FAILED'; return 1; }
  done
}
uv_on_signal() {
  trap '' HUP INT TERM
  if [ "${UV_LOG_ROTATING:-0}" = 1 ]; then
    UV_PENDING_SIGNAL=$1
    return 0
  fi
  UV_SIGNAL_EXIT=$((128 + $1))
  uv_log ERROR "INTERRUPTED signal=$1"
  if [ "${UV_TXN_ACTIVE:-0}" = 1 ]; then uv_restore_group || :; fi
  uv_log INFO "RUN_RESULT exit=$UV_SIGNAL_EXIT"
  if ! uv_release_lock; then
    UV_SIGNAL_EXIT=1
    printf '%s\n' 'LOCK_RELEASE_FAILED' >&2
    if [ "$UV_LOG_FILE_ENABLED" = 1 ]; then uv_log ERROR 'LOCK_RELEASE_FAILED'; fi
  fi
  if [ "$UV_LOG_FAILED" != 0 ]; then UV_SIGNAL_EXIT=1; fi
  uv_log INFO "FINAL_EXIT=$UV_SIGNAL_EXIT signal=$1"
  if [ "$UV_LOG_FAILED" != 0 ]; then
    UV_SIGNAL_EXIT=1
    printf '%s\n' 'FINAL_EXIT=1 reason=LOG_UNAVAILABLE; check standard error' >&2
  fi
  if [ "$UV_LOG_FD_OPEN" = 1 ]; then exec 9>&-; UV_LOG_FD_OPEN=0; fi
  trap - EXIT
  exit "$UV_SIGNAL_EXIT"
}
uv_finish() {
  UV_FINISH_RC=$1
  if [ "$UV_LOG_FAILED" != 0 ]; then UV_FINISH_RC=1; fi
  uv_log INFO "RUN_RESULT exit=$1"
  if ! uv_release_lock; then
    UV_FINISH_RC=1
    printf '%s\n' 'LOCK_RELEASE_FAILED' >&2
    if [ "$UV_LOG_FILE_ENABLED" = 1 ]; then uv_log ERROR 'FINAL_EXIT=1 reason=LOCK_RELEASE_FAILED'; fi
  fi
  if [ "$UV_LOG_FAILED" != 0 ]; then UV_FINISH_RC=1; fi
  uv_log INFO "FINAL_EXIT=$UV_FINISH_RC"
  if [ "$UV_LOG_FAILED" != 0 ]; then
    UV_FINISH_RC=1
    printf '%s\n' 'FINAL_EXIT=1 reason=LOG_UNAVAILABLE; check standard error' >&2
  fi
  if [ "$UV_LOG_FD_OPEN" = 1 ]; then exec 9>&-; UV_LOG_FD_OPEN=0; fi
  trap - EXIT HUP INT TERM
  return "$UV_FINISH_RC"
}
uv_main() {
  uv_init "$1" || return 1
  UV_STARTED=$(uv_now_seconds) || { printf '%s\n' 'CLOCK_UNAVAILABLE before lock acquisition' >&2; return 1; }
  uv_number "$UV_STARTED" || { printf '%s\n' 'INVALID_CLOCK before lock acquisition' >&2; return 1; }
  UV_STARTED=$UV_NUMBER
  if ! uv_acquire_lock; then printf '%s\n' 'LOCKED: another instance, stale lock, or unsafe lock state' >&2; return 1; fi
  trap 'uv_release_lock || :' EXIT
  trap 'uv_on_signal 1' HUP
  trap 'uv_on_signal 2' INT
  trap 'uv_on_signal 15' TERM
  UV_LOG_ROTATING=1
  if uv_rotate_logs; then
    UV_LOG_FILE_ENABLED=1
  else
    UV_LOG_FAILED=1
    printf '%s\n' 'LOG_ROTATION_FAILED: existing log preserved; continuing without file logging' >&2
  fi
  UV_LOG_ROTATING=0
  uv_log INFO "G90T_OPP_Undervolt v$UV_VERSION service started; zero OPP values skipped"
  if [ -n "$UV_PENDING_SIGNAL" ]; then UV_PENDING_SIGNAL_EXIT=$UV_PENDING_SIGNAL; UV_PENDING_SIGNAL=; uv_on_signal "$UV_PENDING_SIGNAL_EXIT"; fi
  uv_load_delay "$UV_MODDIR/module.conf"
  if [ -n "$UV_DELAY_WARNING" ]; then uv_log WARN "INVALID_DELAY $UV_DELAY_WARNING"; fi
  UV_TEMP_OFF_L=${UV_TEMP_OFF_L:-0}
  UV_TEMP_OFF_B=${UV_TEMP_OFF_B:-0}
  UV_TEMP_OFF_GPU=${UV_TEMP_OFF_GPU:-0}
  UV_TEMP_LOW_OFF_GPU=${UV_TEMP_LOW_OFF_GPU:-0}
  UV_RESULT=0
  if uv_parse_config "$UV_MODDIR/cpu.conf" cpu; then
    UV_CPU_PROFILE=$UV_PROFILE; UV_CPU_VALID=1
    uv_log_profile cpu.conf
  else
    uv_log ERROR "INVALID_CPU_CONFIG $UV_ERROR"; UV_RESULT=1
  fi
  if uv_parse_config "$UV_MODDIR/gpu.conf" gpu; then
    UV_GPU_PROFILE=$UV_PROFILE; UV_GPU_VALID=1
    uv_log_profile gpu.conf
  else
    uv_log ERROR "INVALID_GPU_CONFIG $UV_ERROR"; UV_RESULT=1
  fi
  if [ -n "$UV_CPU_PROFILE$UV_GPU_PROFILE" ]; then
    uv_wait_for_start
    UV_WAIT_RC=$?
    if [ "$UV_WAIT_RC" != 0 ]; then uv_finish "$UV_WAIT_RC"; return "$?"; fi
    if [ "$UV_LOG_FAILED" != 0 ]; then
      printf '%s\n' 'LOG_UNAVAILABLE: continuing configured OPP writes; final status will report logging errors' >&2
    fi
  else
    uv_log INFO 'NO_TARGETS startup delay skipped'
  fi
  if ! uv_disable_temperature_compensation; then
    UV_RESULT=1
    uv_finish "$UV_RESULT"
    return "$?"
  fi
  for UV_NEXT_GROUP in gpu cpu_b cpu_l cci; do
    case "$UV_NEXT_GROUP" in
      gpu) [ "$UV_GPU_VALID" = 1 ] || continue ;;
    cpu_b|cpu_l|cci) [ "$UV_CPU_VALID" = 1 ] || continue ;;
    esac
    uv_apply_group "$UV_NEXT_GROUP" || UV_RESULT=1
    if [ "$UV_RECOVERY_FAILED" = 1 ]; then
      uv_log ERROR 'ABORT_REMAINING_GROUPS: recovery incomplete'
      break
    fi
    if uv_disabled; then UV_RESULT=1; break; fi
  done
  uv_finish "$UV_RESULT"
  return "$?"
}
