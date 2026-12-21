#!/system/bin/sh
# Sourced only by Magisk's install_module, never by the boot service.
g90t_stage_path=$MODPATH
while :; do
  case "$g90t_stage_path" in
    /) break ;;
    */.) g90t_stage_path=${g90t_stage_path%/.} ;;
    */) g90t_stage_path=${g90t_stage_path%/} ;;
    *) break ;;
  esac
done
[ -n "$MODPATH" ] && [ -d "$MODPATH" ] && [ ! -L "$g90t_stage_path" ] || abort '! 无效的模块安装目录。'

g90t_version=$(sed -n 's/^version=//p' "$MODPATH/module.prop" | head -n 1)
[ -n "$g90t_version" ] || abort '! 模块版本缺失。'
ui_print "- G90T降压 v$g90t_version"
[ -d "$MODPATH/lib" ] && [ ! -L "$MODPATH/lib" ] || abort '! 运行核心目录不安全。'
for required in module.prop service.sh lib/uv.sh cpu.conf gpu.conf module.conf; do
  [ -f "$MODPATH/$required" ] && [ -r "$MODPATH/$required" ] && [ ! -L "$MODPATH/$required" ] || abort "! 缺少文件或文件不安全：$required"
done

# Check every upgrade source, including the retired standalone CCI file, before
# copying anything. Configuration is data: never source it or evaluate its text.
ACTIVE_MODULE=/data/adb/modules/G90T_OPP_Undervolt
if [ -L "$ACTIVE_MODULE" ]; then abort '! 旧模块目录为符号链接，停止升级。'; fi
if [ -e "$ACTIVE_MODULE" ] && [ ! -d "$ACTIVE_MODULE" ]; then abort '! 旧模块路径不是目录，停止升级。'; fi
for cfg in cpu.conf gpu.conf module.conf cup.conf; do
  if [ -L "$ACTIVE_MODULE/$cfg" ]; then abort "! 旧配置为符号链接：$cfg"; fi
  if [ -e "$ACTIVE_MODULE/$cfg" ]; then
    [ -f "$ACTIVE_MODULE/$cfg" ] && [ -r "$ACTIVE_MODULE/$cfg" ] || abort "! 旧配置不可读取：$cfg"
  fi
done

# Compare physical directories too: trailing slashes and /./ must not cause a
# copy onto the active file or append migration data to the original CPU file.
g90t_install_dir=$(CDPATH= cd -P "$MODPATH" && pwd -P) || abort '! 无法解析模块安装目录。'
g90t_active_dir=
if [ -d "$ACTIVE_MODULE" ]; then
  g90t_active_dir=$(CDPATH= cd -P "$ACTIVE_MODULE" && pwd -P) || abort '! 无法解析旧模块目录。'
fi

# Scan data with explicit read-error handling. The retired standalone CCI file
# may start with a BOM, which is not active configuration by itself.
g90t_scan() {
  awk -v kind="$1" '
    BEGIN {
      first = 1
      while ((status = (getline line < ARGV[1])) > 0) {
        if (first) { sub(/^\357\273\277/, "", line); first = 0 }
        if (kind == "cpu") {
          if (index(line, "CCI_OPP_")) found = 1
        } else if (line ~ /^[[:space:]]*[^[:space:]#]/) found = 1
      }
      close(ARGV[1])
      if (status < 0) exit 2
      exit (found ? 0 : 1)
    }
  ' "$2"
  g90t_scan_status=$?
  case "$g90t_scan_status" in
    0) return 0 ;;
    1) return 1 ;;
    *) abort "! 无法检查旧配置：${2##*/}" ;;
  esac
}

if [ "$g90t_install_dir" = "$g90t_active_dir" ]; then
  ui_print '- 安装目录与旧模块相同，原样保留配置，跳过复制和 CCI 迁移。'
else
  g90t_cci_migration=
  if [ -f "$ACTIVE_MODULE/cpu.conf" ] && g90t_scan cpu "$ACTIVE_MODULE/cpu.conf"; then
    # Even commented templates are intentional: do not re-enable disabled CCI.
    :
  elif [ -f "$ACTIVE_MODULE/cup.conf" ] && g90t_scan cci "$ACTIVE_MODULE/cup.conf"; then
    g90t_cci_migration=legacy
  elif [ -f "$ACTIVE_MODULE/cpu.conf" ]; then
    g90t_cci_migration=defaults
  fi

  if [ "$g90t_cci_migration" = defaults ]; then
    # Save the package defaults before the old CPU file replaces cpu.conf.
    # A broken package must not silently install an incomplete default profile.
    g90t_default_cci=$(awk '
      /^[[:space:]]*CCI_OPP_/ {
        line = $0
        sub(/#.*/, "", line)
        gsub(/[[:space:]]/, "", line)
        if (line !~ /^CCI_OPP_[0-9]+=0$/) exit 1
        split(line, fields, "=")
        index_text = substr(fields[1], 9)
        if (index_text !~ /^(0|[1-9][0-9]*)$/ || index_text + 0 > 15 || seen[index_text]++) exit 1
        count++
        print $0
      }
      END { if (count != 16) exit 1 }
    ' "$MODPATH/cpu.conf") || abort '! 新包 CPU 配置缺少 16 条 CCI 默认值。'
  elif [ "$g90t_cci_migration" = legacy ] && [ ! -f "$ACTIVE_MODULE/cpu.conf" ]; then
    # With no old CPU file, retain the package CPU values but replace its CCI
    # defaults with the legacy text, avoiding duplicate CCI keys at runtime.
    g90t_cpu_base=$(awk '!/^[[:space:]]*CCI_OPP_/' "$MODPATH/cpu.conf") || abort '! 无法读取新包 CPU 配置。'
  fi

  for cfg in cpu.conf gpu.conf module.conf; do
    if [ -f "$ACTIVE_MODULE/$cfg" ]; then
      cp -f "$ACTIVE_MODULE/$cfg" "$MODPATH/$cfg" || abort "! 保留配置失败：$cfg"
      ui_print "- 已保留模块内配置：$cfg"
    fi
  done

  case "$g90t_cci_migration" in
    legacy)
      if [ ! -f "$ACTIVE_MODULE/cpu.conf" ]; then
        printf '%s\n' "$g90t_cpu_base" > "$MODPATH/cpu.conf" || abort '! 无法写入 CPU 配置。'
      fi
      printf '\n# 从旧独立 CCI 配置迁移，以下内容按原文保留。\n' >> "$MODPATH/cpu.conf" || abort '! 无法写入 CCI 迁移段。'
      # A leading BOM is valid only at the start of a file. Drop precisely its
      # three bytes when embedding CCI, preserving CRLF and the final newline.
      g90t_cup_bom=$(printf '\357\273\277')
      g90t_cup_prefix=$(dd if="$ACTIVE_MODULE/cup.conf" bs=3 count=1 2>/dev/null) || abort '! 无法读取旧 CCI 配置。'
      if [ "$g90t_cup_prefix" = "$g90t_cup_bom" ]; then
        dd if="$ACTIVE_MODULE/cup.conf" bs=1 skip=3 2>/dev/null >> "$MODPATH/cpu.conf" || abort '! 无法迁移旧 CCI 配置。'
      else
        cat "$ACTIVE_MODULE/cup.conf" >> "$MODPATH/cpu.conf" || abort '! 无法迁移旧 CCI 配置。'
      fi
      ui_print '- 已将旧独立 CCI 配置迁移到 cpu.conf（仅移除文件开头 BOM）。'
      ;;
    defaults)
      printf '\n# 新包 CCI 默认配置。\n%s\n' "$g90t_default_cci" >> "$MODPATH/cpu.conf" || abort '! 无法追加 CCI 默认配置。'
      ui_print '- 已在 cpu.conf 追加 16 条 CCI 默认值 0，全部跳过。'
      ;;
  esac
fi

set_perm_recursive "$MODPATH" 0 0 0755 0644 || abort '! 无法设置模块权限。'
set_perm "$MODPATH/service.sh" 0 0 0755 || abort '! 无法设置启动脚本权限。'
set_perm "$MODPATH/lib/uv.sh" 0 0 0644 || abort '! 无法设置运行核心权限。'
for cfg in cpu.conf gpu.conf module.conf; do
  set_perm "$MODPATH/$cfg" 0 0 0600 || abort "! 无法设置配置权限：$cfg"
done
touch "$MODPATH/skip_mount" || abort '! 无法创建 skip_mount。'
ui_print '- 配置：模块目录内 cpu.conf / gpu.conf / module.conf（CCI_OPP_* 位于 cpu.conf）'
ui_print '- 日志：/storage/emulated/0/降压日志.log；每次运行轮换，保留上一份为 .1。'
ui_print '- 新装默认全 0，整组跳过。升级后旧配置也按新规则执行。'
ui_print '- 仅应用负整数，0 和正整数均跳过。顺序 GPU→CPU_B→CPU_L→CCI，OPP15→0。'
ui_print '- 全局 offset 保持不变，不读取该节点。默认等待 60 秒，缺接口最多再等 25 秒。'
ui_print '- 请填写已验证的 OPP 参数；重启后生效。'
