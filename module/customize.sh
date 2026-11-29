#!/system/bin/sh
# Sourced only by Magisk's install_module, never by the boot service.
[ -n "$MODPATH" ] && [ -d "$MODPATH" ] && [ ! -L "$MODPATH" ] || abort '! 无效的模块安装目录。'

ui_print '- G90T降压 v0.1.0-g90t'
for required in module.prop service.sh lib/uv.sh cpu.conf gpu.conf module.conf; do
  [ -f "$MODPATH/$required" ] && [ -r "$MODPATH/$required" ] && [ ! -L "$MODPATH/$required" ] || abort "! 缺少文件或文件不安全：$required"
done

# Check all upgrade sources before copying any of them. Never import the old
# shared-storage, cluster-wide configuration as unverified per-OPP values.
ACTIVE_MODULE=/data/adb/modules/G90T_OPP_Undervolt
if [ -L "$ACTIVE_MODULE" ]; then abort '! 旧模块目录为符号链接，停止升级。'; fi
if [ -e "$ACTIVE_MODULE" ] && [ ! -d "$ACTIVE_MODULE" ]; then abort '! 旧模块路径不是目录，停止升级。'; fi
for cfg in cpu.conf gpu.conf module.conf; do
  if [ -L "$ACTIVE_MODULE/$cfg" ]; then abort "! 旧配置为符号链接：$cfg"; fi
  if [ -e "$ACTIVE_MODULE/$cfg" ]; then
    [ -f "$ACTIVE_MODULE/$cfg" ] && [ -r "$ACTIVE_MODULE/$cfg" ] || abort "! 旧配置不可读取：$cfg"
  fi
done
if [ "$ACTIVE_MODULE" != "$MODPATH" ]; then
  for cfg in cpu.conf gpu.conf module.conf; do
    if [ -f "$ACTIVE_MODULE/$cfg" ]; then
      cp -f "$ACTIVE_MODULE/$cfg" "$MODPATH/$cfg" || abort "! 保留配置失败：$cfg"
      ui_print "- 已保留模块内配置：$cfg"
    fi
  done
fi

set_perm_recursive "$MODPATH" 0 0 0755 0644 || abort '! 无法设置模块权限。'
set_perm "$MODPATH/service.sh" 0 0 0755 || abort '! 无法设置启动脚本权限。'
set_perm "$MODPATH/lib/uv.sh" 0 0 0644 || abort '! 无法设置运行核心权限。'
for cfg in cpu.conf gpu.conf module.conf; do
  set_perm "$MODPATH/$cfg" 0 0 0600 || abort "! 无法设置配置权限：$cfg"
done
touch "$MODPATH/skip_mount" || abort '! 无法创建 skip_mount。'
ui_print '- 配置：模块目录内 cpu.conf / gpu.conf / module.conf'
ui_print '- 日志：/storage/emulated/0/降压日志.log'
ui_print '- 默认 margin 全部为 0，启动延时 60 秒。'
ui_print '- 请填写已验证的 OPP 参数；重启后生效。'
