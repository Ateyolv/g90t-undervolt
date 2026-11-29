#!/system/bin/sh
# Magisk late_start service. All configuration paths are relative to this module.
MODDIR=${0%/*}
PATH=/data/adb/magisk:/debug_ramdisk:/sbin:/system/bin:/system/xbin
export PATH
if [ ! -f "$MODDIR/lib/uv.sh" ] || [ -L "$MODDIR/lib/uv.sh" ]; then
  printf '%s\n' 'G90T_OPP_Undervolt: missing or unsafe lib/uv.sh' >&2
  exit 1
fi
. "$MODDIR/lib/uv.sh" || exit 1
uv_main "$MODDIR"
exit "$?"
