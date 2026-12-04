#!/system/bin/sh
# G90T / MT6785 OPP controller. This library does not execute when sourced.
# Configuration is parsed as data. No eval, configuration sourcing, or old DEX.

uv_now_seconds() {
  IFS=' ' read -r UV_CLOCK_UPTIME UV_CLOCK_REST < /proc/uptime || return 1
  printf '%s\n' "${UV_CLOCK_UPTIME%%.*}"
}
uv_pause() { sleep 1; }
uv_system_ready() { [ "$(/system/bin/getprop sys.boot_completed 2>/dev/null)" = 1 ]; }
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
uv_lock_owner_is_live() {
  UV_LOCK_OWNER_PID=$1; UV_LOCK_OWNER_START=$2
  uv_index "$UV_LOCK_OWNER_PID" && [ "$UV_LOCK_OWNER_PID" -gt 0 ] || return 1
  uv_index "$UV_LOCK_OWNER_START" || return 1
  UV_LIVE_START=$(uv_process_start_token "$UV_LOCK_OWNER_PID") || return 1
  [ "$UV_LIVE_START" = "$UV_LOCK_OWNER_START" ]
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
  UV_PROFILE=; UV_ERROR=; UV_PC_SEEN='|'; UV_PC_COUNT=0; UV_PC_BYTES=0; UV_PC_FIRST=1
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
      module:START_DELAY) ;;
      *) UV_ERROR="unknown key: $UV_PC_KEY"; return 1 ;;
    esac
    case "$UV_PC_SEEN" in *"|$UV_PC_KEY|"*) UV_ERROR="duplicate key: $UV_PC_KEY"; return 1 ;; esac
    uv_number "$UV_PC_VALUE" || { UV_ERROR="invalid integer: $UV_PC_KEY"; return 1; }
    if [ "$UV_PC_KIND" = module ]; then
      if [ "${#UV_NUMBER}" -gt 3 ] || [ "$UV_NUMBER" -lt 20 ] || [ "$UV_NUMBER" -gt 240 ]; then UV_ERROR='START_DELAY outside 20..240'; return 1; fi
    else
      # Clamp only configured OPP targets, never readback or recovery values.
      # Sign inspection also handles positive integers wider than shell arithmetic.
      case "$UV_NUMBER" in -*) ;; *) UV_NUMBER=0 ;; esac
    fi
    UV_PC_SEEN=$UV_PC_SEEN$UV_PC_KEY'|'
    UV_PROFILE="$UV_PROFILE$UV_PC_KEY=$UV_NUMBER
"
    UV_PC_COUNT=$((UV_PC_COUNT + 1))
  done < "$UV_PC_FILE"
  case "$UV_PC_KIND" in
    cpu|gpu|cci) return 0 ;;
    module) [ "$UV_PC_COUNT" = 1 ] && return 0 ;;
  esac
  UV_ERROR="invalid $UV_PC_KIND configuration ($UV_PC_COUNT entries)"; return 1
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
  if uv_parse_config "$1" module && uv_lookup "$UV_PROFILE" START_DELAY; then
    UV_DELAY=$UV_VALUE
  else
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
  UV_OFFSET_NODE=$UV_DETECTOR/eem_offset
  UV_MARGIN_NODE=$UV_DETECTOR/eem_setmargin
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
uv_read_offset() {
  uv_role_paths "$1" || return 1
  uv_node_readable "$UV_OFFSET_NODE" || return 1
  UV_READ_OFFSET=$(uv_read_node "$UV_OFFSET_NODE") || return 1
  uv_trim "$UV_READ_OFFSET"; uv_number "$UV_TRIMMED"
}
uv_snapshot_role() {
  UV_SNAP_ROLE=$1
  uv_read_offset "$UV_SNAP_ROLE" || return 1
  UV_SNAP_OFFSET=$UV_NUMBER
  uv_read_margin "$UV_SNAP_ROLE" || return 1
  case "$UV_SNAP_ROLE" in
    B) UV_SAVE_B_OFFSET=$UV_SNAP_OFFSET; UV_SAVE_B_MARGIN=$UV_MARGIN ;;
    L) UV_SAVE_L_OFFSET=$UV_SNAP_OFFSET; UV_SAVE_L_MARGIN=$UV_MARGIN ;;
    GPU) UV_SAVE_GPU_OFFSET=$UV_SNAP_OFFSET; UV_SAVE_GPU_MARGIN=$UV_MARGIN ;;
    CCI) UV_SAVE_CCI_OFFSET=$UV_SNAP_OFFSET; UV_SAVE_CCI_MARGIN=$UV_MARGIN ;;
  esac
}
uv_saved_role() {
  case "$1" in
    B) UV_SAVED_OFFSET=$UV_SAVE_B_OFFSET; UV_SAVED_MARGIN=$UV_SAVE_B_MARGIN ;;
    L) UV_SAVED_OFFSET=$UV_SAVE_L_OFFSET; UV_SAVED_MARGIN=$UV_SAVE_L_MARGIN ;;
    GPU) UV_SAVED_OFFSET=$UV_SAVE_GPU_OFFSET; UV_SAVED_MARGIN=$UV_SAVE_GPU_MARGIN ;;
    CCI) UV_SAVED_OFFSET=$UV_SAVE_CCI_OFFSET; UV_SAVED_MARGIN=$UV_SAVE_CCI_MARGIN ;;
    *) return 1 ;;
  esac
}
uv_make_target() {
  UV_TARGET_ROLE=$1; UV_TARGET_MARGIN=
  case "$UV_TARGET_ROLE" in
    B|L) UV_TARGET_PROFILE=$UV_CPU_PROFILE ;;
    GPU) UV_TARGET_PROFILE=$UV_GPU_PROFILE ;;
    CCI) UV_TARGET_PROFILE=$UV_CCI_PROFILE ;;
    *) return 1 ;;
  esac
  # Configuration order is not trusted; apply the numerically largest OPP first.
  UV_TARGET_MARGIN=$(
    while IFS='=' read -r UV_TARGET_KEY UV_TARGET_VALUE; do
      case "$UV_TARGET_KEY" in
        "${UV_TARGET_ROLE}_OPP_"*)
          UV_TARGET_INDEX=${UV_TARGET_KEY#*_OPP_}
          printf '%s=%s\n' "$UV_TARGET_INDEX" "$UV_TARGET_VALUE"
          ;;
      esac
    done <<UV_TARGET_ROWS | sort -rn
$UV_TARGET_PROFILE
UV_TARGET_ROWS
  )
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
  UV_GI_GROUP=$1
  case "$UV_GI_GROUP" in
    cpu) UV_GI_CANDIDATES='B L' ;;
    cci) UV_GI_CANDIDATES=CCI ;;
    gpu) UV_GI_CANDIDATES=GPU ;;
    *) return 1 ;;
  esac
  UV_GI_ACTIVE=0
  for UV_GI_ROLE in $UV_GI_CANDIDATES; do
    uv_make_target "$UV_GI_ROLE" || return 1
    [ -n "$UV_TARGET_MARGIN" ] || continue
    UV_GI_ACTIVE=1
    uv_role_paths "$UV_GI_ROLE" || return 1
    uv_node_readable "$UV_OFFSET_NODE" && uv_node_readable "$UV_MARGIN_NODE" || return 1
  done
  [ "$UV_GI_ACTIVE" = 1 ] || return 0
  return 0
}
uv_wait_for_group_interfaces() {
  UV_WGI_GROUP=$1
  if uv_group_interfaces_present "$UV_WGI_GROUP"; then return 0; fi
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
  if uv_group_interfaces_present "$UV_WGI_GROUP"; then
    uv_log INFO "INTERFACES_READY group=$UV_WGI_GROUP retry_elapsed=25"
    return 0
  fi
  uv_log ERROR "INTERFACE_MISSING group=$UV_WGI_GROUP after one 25-second retry"
  return 1
}
uv_set_offset_checked() {
  UV_SO_ROLE=$1; UV_SO_VALUE=$2
  uv_read_offset "$UV_SO_ROLE" || return 1
  if [ "$UV_NUMBER" != "$UV_SO_VALUE" ]; then
    uv_role_paths "$UV_SO_ROLE" || return 1
    uv_write_node "$UV_OFFSET_NODE" "$UV_SO_VALUE" || return 1
  fi
  uv_read_offset "$UV_SO_ROLE" && [ "$UV_NUMBER" = "$UV_SO_VALUE" ]
}
uv_set_margin_checked() {
  UV_SM_ROLE=$1; UV_SM_INDEX=$2; UV_SM_VALUE=$3
  uv_read_margin "$UV_SM_ROLE" && uv_lookup "$UV_MARGIN" "$UV_SM_INDEX" || return 1
  if [ "$UV_VALUE" != "$UV_SM_VALUE" ]; then
    uv_role_paths "$UV_SM_ROLE" || return 1
    uv_write_node "$UV_MARGIN_NODE" "setopp $UV_SM_INDEX $UV_SM_VALUE" || return 1
  fi
  uv_read_margin "$UV_SM_ROLE" && uv_lookup "$UV_MARGIN" "$UV_SM_INDEX" && [ "$UV_VALUE" = "$UV_SM_VALUE" ]
}

# Best-effort recovery, followed by complete readback. Restore global offsets
# only after the original per-OPP margins of the whole group are confirmed.
uv_restore_group() {
  UV_RESTORE_ROLES=$UV_TXN_ROLES
  [ -n "$UV_RESTORE_ROLES" ] || return 1
  UV_RESTORE_MARGIN_OK=1
  for UV_RESTORE_ROLE in $UV_RESTORE_ROLES; do uv_set_offset_checked "$UV_RESTORE_ROLE" 0 || :; done
  for UV_RESTORE_ROLE in $UV_RESTORE_ROLES; do
    uv_saved_role "$UV_RESTORE_ROLE" || { UV_RESTORE_MARGIN_OK=0; continue; }
    UV_RESTORE_DATA=$UV_SAVED_MARGIN
    while IFS='=' read -r UV_RESTORE_INDEX UV_RESTORE_VALUE; do
      [ -n "$UV_RESTORE_INDEX" ] || continue
      uv_set_margin_checked "$UV_RESTORE_ROLE" "$UV_RESTORE_INDEX" "$UV_RESTORE_VALUE" || :
    done <<UV_RESTORE_ROWS
$UV_RESTORE_DATA
UV_RESTORE_ROWS
    if ! uv_read_margin "$UV_RESTORE_ROLE" || [ "$UV_MARGIN" != "$UV_RESTORE_DATA" ]; then UV_RESTORE_MARGIN_OK=0; fi
  done
  UV_RESTORE_OK=$UV_RESTORE_MARGIN_OK
  if [ "$UV_RESTORE_MARGIN_OK" = 1 ]; then
    for UV_RESTORE_ROLE in $UV_RESTORE_ROLES; do
      uv_saved_role "$UV_RESTORE_ROLE" || { UV_RESTORE_OK=0; continue; }
      uv_set_offset_checked "$UV_RESTORE_ROLE" "$UV_SAVED_OFFSET" || UV_RESTORE_OK=0
      if ! uv_read_margin "$UV_RESTORE_ROLE" || [ "$UV_MARGIN" != "$UV_SAVED_MARGIN" ]; then UV_RESTORE_OK=0; fi
    done
  else
    for UV_RESTORE_ROLE in $UV_RESTORE_ROLES; do uv_set_offset_checked "$UV_RESTORE_ROLE" 0 || :; done
  fi
  UV_TXN_ACTIVE=0
  if [ "$UV_RESTORE_OK" = 1 ]; then
    uv_log WARN "ROLLED_BACK group=$UV_TXN_KIND original margins and offsets confirmed"
    return 0
  fi
  for UV_RESTORE_ROLE in $UV_RESTORE_ROLES; do uv_set_offset_checked "$UV_RESTORE_ROLE" 0 || :; done
  UV_RECOVERY_FAILED=1
  uv_log ERROR "ROLLBACK_INCOMPLETE group=$UV_TXN_KIND; reboot before further adjustment"
  return 1
}
uv_apply_group() {
  UV_GROUP=$1
  case "$UV_GROUP" in
    cpu) UV_GROUP_CANDIDATES='B L' ;;
    cci) UV_GROUP_CANDIDATES=CCI ;;
    gpu) UV_GROUP_CANDIDATES=GPU ;;
    *) return 1 ;;
  esac
  UV_GROUP_ROLES=
  for UV_GROUP_ROLE in $UV_GROUP_CANDIDATES; do
    uv_make_target "$UV_GROUP_ROLE" || return 1
    if [ -n "$UV_TARGET_MARGIN" ]; then UV_GROUP_ROLES="$UV_GROUP_ROLES $UV_GROUP_ROLE"; fi
  done
  if [ -z "$UV_GROUP_ROLES" ]; then uv_log INFO "SKIPPED_EMPTY group=$UV_GROUP"; return 0; fi
  # Check interfaces before the group's snapshot/write phase. If the retry still
  # fails, continue into the existing snapshot path so it reports no writes.
  uv_wait_for_group_interfaces "$UV_GROUP" || :
  # Snapshot the actual table and confirm configured indices before any write.
  for UV_GROUP_ROLE in $UV_GROUP_ROLES; do
    if ! uv_snapshot_role "$UV_GROUP_ROLE"; then
      uv_log ERROR "SNAPSHOT_FAILED group=$UV_GROUP role=$UV_GROUP_ROLE; no group writes performed"
      return 1
    fi
    uv_make_target "$UV_GROUP_ROLE"
    if ! uv_target_exists "$UV_MARGIN" "$UV_TARGET_MARGIN"; then
      uv_log ERROR "OPP_NOT_IN_DRIVER group=$UV_GROUP role=$UV_GROUP_ROLE; no group writes performed"
      return 1
    fi
  done
  if uv_disabled; then uv_log WARN "DISABLED before group=$UV_GROUP"; return 1; fi
  UV_TXN_KIND=$UV_GROUP; UV_TXN_ROLES=$UV_GROUP_ROLES; UV_TXN_ACTIVE=1; UV_GROUP_FAILED=0
  for UV_GROUP_ROLE in $UV_GROUP_ROLES; do
    if ! uv_set_offset_checked "$UV_GROUP_ROLE" 0; then
      uv_log ERROR "OFFSET_ZERO_FAILED group=$UV_GROUP role=$UV_GROUP_ROLE"
      UV_GROUP_FAILED=1; break
    fi
  done
  if [ "$UV_GROUP_FAILED" = 0 ]; then
    for UV_GROUP_ROLE in $UV_GROUP_ROLES; do
      uv_make_target "$UV_GROUP_ROLE" || { UV_GROUP_FAILED=1; break; }
      UV_GROUP_TARGET=$UV_TARGET_MARGIN
      while IFS='=' read -r UV_GROUP_INDEX UV_GROUP_VALUE; do
        [ -n "$UV_GROUP_INDEX" ] || continue
        if uv_disabled || ! uv_set_margin_checked "$UV_GROUP_ROLE" "$UV_GROUP_INDEX" "$UV_GROUP_VALUE"; then
          uv_log ERROR "OPP_WRITE_OR_READBACK_FAILED group=$UV_GROUP role=$UV_GROUP_ROLE opp=$UV_GROUP_INDEX target=$UV_GROUP_VALUE"
          UV_GROUP_FAILED=1; break
        fi
      done <<UV_APPLY_ROWS
$UV_GROUP_TARGET
UV_APPLY_ROWS
      [ "$UV_GROUP_FAILED" = 0 ] || break
    done
  fi
  if [ "$UV_GROUP_FAILED" = 0 ]; then
    for UV_GROUP_ROLE in $UV_GROUP_ROLES; do
      if ! uv_make_target "$UV_GROUP_ROLE" || ! uv_read_margin "$UV_GROUP_ROLE" || ! uv_target_matches "$UV_MARGIN" "$UV_TARGET_MARGIN" || ! uv_read_offset "$UV_GROUP_ROLE" || [ "$UV_NUMBER" != 0 ]; then
        uv_log ERROR "FINAL_READBACK_FAILED group=$UV_GROUP role=$UV_GROUP_ROLE"
        UV_GROUP_FAILED=1; break
      fi
    done
  fi
  if [ "$UV_GROUP_FAILED" != 0 ]; then uv_restore_group || :; return 1; fi
  UV_TXN_ACTIVE=0
  uv_log INFO "APPLIED group=$UV_GROUP global_offset=0 opp_targets_confirmed"
  return 0
}

uv_init() {
  UV_MODDIR=$1
  case "$UV_MODDIR" in /*) ;; *) printf '%s\n' 'Module directory must be absolute' >&2; return 1 ;; esac
  if [ ! -d "$UV_MODDIR" ] || [ -L "$UV_MODDIR" ]; then printf '%s\n' 'Module directory unavailable or symlink' >&2; return 1; fi
  LC_ALL=C; export LC_ALL
  umask 077
  UV_LOG_PATH=/storage/emulated/0/降压日志.log
  UV_LOG_BACKUP=/storage/emulated/0/降压日志.log.1
  UV_LOG_FILE_ENABLED=0; UV_LOG_FAILED=0; UV_LOG_FD_OPEN=0
  UV_LOCK=/dev/.G90T_OPP_Undervolt-opp.lock
  UV_LOCK_OWNED=0; UV_LOCK_TOKEN=; UV_TXN_ACTIVE=0; UV_TXN_KIND=; UV_RECOVERY_FAILED=0
  UV_INTERFACE_DELAY_USED=0
  UV_PENDING_SIGNAL=; UV_LOG_ROTATING=0
  UV_CPU_PROFILE=; UV_GPU_PROFILE=; UV_CCI_PROFILE=
  UV_CPU_VALID=0; UV_GPU_VALID=0; UV_CCI_VALID=0
  UV_READY_TIMEOUT=300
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
  uv_log INFO 'G90T_OPP_Undervolt v1.7.0 service started; no legacy DEX'
  if [ -n "$UV_PENDING_SIGNAL" ]; then UV_PENDING_SIGNAL_EXIT=$UV_PENDING_SIGNAL; UV_PENDING_SIGNAL=; uv_on_signal "$UV_PENDING_SIGNAL_EXIT"; fi
  uv_load_delay "$UV_MODDIR/module.conf"
  if [ -n "$UV_DELAY_WARNING" ]; then uv_log WARN "INVALID_DELAY $UV_DELAY_WARNING"; fi
  UV_RESULT=0
  if uv_parse_config "$UV_MODDIR/cpu.conf" cpu; then
    UV_CPU_PROFILE=$UV_PROFILE; UV_CPU_VALID=1
    UV_CCI_PROFILE=$UV_CPU_PROFILE; UV_CCI_VALID=1
  else
    uv_log ERROR "INVALID_CPU_CONFIG $UV_ERROR"; UV_RESULT=1
  fi
  if uv_parse_config "$UV_MODDIR/gpu.conf" gpu; then
    UV_GPU_PROFILE=$UV_PROFILE; UV_GPU_VALID=1
  else
    uv_log ERROR "INVALID_GPU_CONFIG $UV_ERROR"; UV_RESULT=1
  fi
  if [ "$UV_CPU_VALID" = 0 ] && [ "$UV_GPU_VALID" = 0 ] && [ "$UV_CCI_VALID" = 0 ]; then uv_finish 1; return "$?"; fi
  uv_wait_for_start
  UV_WAIT_RC=$?
  if [ "$UV_WAIT_RC" != 0 ]; then uv_finish "$UV_WAIT_RC"; return "$?"; fi
  # Logging errors are reported, but do not add a new voltage-apply gate.
  if [ "$UV_LOG_FAILED" != 0 ]; then
    printf '%s\n' 'LOG_UNAVAILABLE: continuing configured OPP writes; final status will report logging errors' >&2
  fi
  if [ "$UV_GPU_VALID" = 1 ]; then uv_apply_group gpu || UV_RESULT=1; fi
  if [ "$UV_RECOVERY_FAILED" = 1 ]; then
    uv_log ERROR 'ABORT_REMAINING_GROUPS: recovery incomplete'
    uv_finish 1; return "$?"
  fi
  if [ "$UV_CPU_VALID" = 1 ]; then uv_apply_group cpu || UV_RESULT=1; fi
  if [ "$UV_RECOVERY_FAILED" = 1 ]; then
    uv_log ERROR 'ABORT_REMAINING_GROUPS: recovery incomplete'
    uv_finish 1; return "$?"
  fi
  if [ "$UV_CCI_VALID" = 1 ]; then uv_apply_group cci || UV_RESULT=1; fi
  uv_finish "$UV_RESULT"
  return "$?"
}
