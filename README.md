# G90T降压 1.7.0

作者：**随风二改**。本项目由「天玑降压 v3.2」修改、重建，原模块作者为「自由电子」。模块 ID 为 `G90T_OPP_Undervolt`，`versionCode=107000`。运行核心用可读 shell 重写，不再执行原混淆 DEX。

## 1.7.0 变更

- 应用每个非空组前检查其所需接口；发现接口缺失时延迟 25 秒后只重试一次。重试仍失败则该组不写入；同一次服务运行的等待总计最多一次。
- 默认配置文件按 OPP 15→0 排列；运行时也按 OPP 数字从大到小应用。
- 应用顺序调整为 **GPU → CPU（大核与小核）→ CCI**；每组仍独立快照、回读和失败恢复。
- 版本基于 1.0.0 源码，保留 CCI 默认启用、全部 64 个逐 OPP 默认值为 0 的既有行为。

**小核与 CCI 共用 VPROC2 电轨，实际电压由 VPROC2 决定，并非两个独立供电电压。** 分别设置它们的 OPP margin 不代表能分别得到两个物理电压。公开 MT6785 平台源码将 `MT_CPU_DVFS_LL` 和 `MT_CPU_DVFS_CCI` 都映射到 `CPU_DVFS_VPROC2`（配套 VSRAM2）；参考 [MiCode MT6785 平台实现](https://github.com/MiCode/Xiaomi_Kernel_OpenSource/blob/begonia-p-oss/drivers/misc/mediatek/base/power/cpufreq_v1/src/mach/mt6785/mtk_cpufreq_platform.c)。源码依据不代表已验证当前 ROM 的节点或实际电压。

## 安装与文件位置

本地安装包为 `dist/v1.7.0/G90T_OPP_Undervolt-v1.7.0-module.zip`。`-source.zip` 和 GitHub 自动生成的 Source code 压缩包用于查看源码，不能直接安装为模块。`build.py --publish` 只复制到本机下载目录 `DSH-Go`，不会上传 GitHub。

这是 Magisk 格式模块 ZIP，使用安装环境提供的 `install_module`，没有额外数字版本检查。其他管理器的独立安装流程未实测。安装后重启。

```text
/data/adb/modules/G90T_OPP_Undervolt/
  cpu.conf       CPU 大核、小核及 CCI 逐档值
  gpu.conf       GPU 逐档值
  module.conf    启动延时
  service.sh
  lib/uv.sh      可读运行核心
```

用有 root 文件访问能力的编辑器修改配置，保存后重启生效。三份配置权限为 root:root、0600。升级同一 ID 时保留旧 CPU/GPU 值和延时：

- 旧 `cpu.conf` 已含 CCI 配置行或注释模板时，原样保留；将全部 CCI 行注释掉的停用选择也保留。
- 旧 `cpu.conf` 没有 CCI 模板，而旧 `cup.conf` 有活动内容时，将旧文件内容追加到 CPU 配置，仅移除旧文件开头的 UTF-8 BOM，保留其余字节。内容按数据迁移，不执行；错误内容仍由运行时拒绝。
- 两者都没有可迁移 CCI 内容时，向旧 CPU 配置追加默认 16 项 CCI=0，默认启用 CCI。
- 新模块不再包含或读取独立 `cup.conf`。迁移不修改旧模块目录中的源配置；安装目标与旧目录相同时只保留现状，不做自复制或追加。

本版不会接管旧 ID `DimensityDropVoltage` 的模块。切换 ID 前请先停用或卸载旧模块，避免两份模块同时调压。共享存储中的旧「降压配置.conf」不再读取、生成或删除，旧整簇值不会自动扩散成逐档值。

## CPU / CCI / GPU 配置

`cpu.conf` 接受 `B_OPP_编号`（大核）、`L_OPP_编号`（小核）、`CCI_OPP_编号`；`gpu.conf` 接受 `GPU_OPP_编号`。模板为 0–15，实际档数从驱动读取，可按真实节点增删。未配置档位保留当前 margin，空组不访问该组节点。

数值是 EEM 的**绝对目标 margin step**，不是毫伏，也不在当前值上累加。只填写 0 或负整数，不额外限定负整数幅度；正整数（包括超长正整数）在应用前按 0 处理，配置文件本身不被改写。带 `+` 号、小数、表达式和非数字仍报错。0 表示将该档 margin 设为 0，不是保留当前非零值或停用该项。默认全 0 会将配置涉及角色的全局 `eem_offset` 及所列档位 margin 归零。

格式示例仅说明写法，请自行填写已验证的参数：

```ini
# cpu.conf
B_OPP_0=-1
L_OPP_0=0
CCI_OPP_0=-1
```

CCI 默认启用；将 `cpu.conf` 内全部 `CCI_OPP_*` 行加上 `#` 注释即可停止 CCI 调整。支持空白、注释、UTF-8 BOM 和 CRLF，不执行配置内容。重复键、未知键或非法整数使该配置文件无效；`cpu.conf` 无效时 CPU 和 CCI 均不应用，GPU 仍可独立处理。OPP 编号不存在于实际驱动表时，该组不写入。

节点：

```text
/proc/eem/EEM_DET_B/eem_setmargin
/proc/eem/EEM_DET_L/eem_setmargin
/proc/eem/EEM_DET_CCI/eem_setmargin
/proc/eem/EEM_DET_GPU/eem_setmargin
```

各节点使用 `setopp 编号 整数`，同目录 `eem_offset` 用于快照、应用前归零及失败恢复。未配置档位 margin 不写入，全局 offset 归零仍对整个角色生效。重复运行不累计，已匹配的档位不重复写入。

## 启动延时

`module.conf`：

```ini
START_DELAY=60
```

范围 20–240 秒，默认 60 秒。缺省、非整数、越界或歧义配置回退 60 秒并写日志。从服务入口计时，只等待一次；不额外等待 `sys.boot_completed`，不叠加原 DEX 固定延时。完成此启动延时后，应用每个非空组前检查所需接口；接口缺失时最多额外等待 25 秒并重试一次，这个接口重试在整次服务运行中共享，最多发生一次。若重试后接口仍缺失，该组不写入；其他组仍按顺序独立处理。OPP 正整数归零规则不适用于 `START_DELAY`。

## 日志和错误处理

每次服务开始时，日志文件 `/storage/emulated/0/降压日志.log` 轮换到 `/storage/emulated/0/降压日志.log.1`；较旧的 `.1` 会被新备份替换。轮换成功后，本次运行的日志逐条追加到新文件，不保留内存缓存；单条文件写入失败后停止写文件，继续向标准错误报告，不重试该条或缓存后续日志。轮换失败时保留现有日志，关闭文件日志并继续调压；日志故障不增加调压门禁，但最终退出状态为非零。日志文件和备份尽量设置为仅所有者可读写（0600）；它们位于共享存储，不应视为安全的秘密存储。

- `APPLIED`：该组配置的软件回读通过。
- `INVALID_CPU_CONFIG` / `INVALID_GPU_CONFIG`：配置无效；CPU 配置同时控制 CCI。
- `SKIPPED_EMPTY`：该组没有活动配置，不访问该组节点。
- `SNAPSHOT_FAILED` / `OPP_NOT_IN_DRIVER`：快照或 OPP 预检失败，该组不写入。
- `INTERFACE_MISSING` / `INTERFACES_READY`：接口缺失后的单次 25 秒等待及复检结果。
- `ROLLED_BACK`：失败后原 margin 和 offset 已恢复并回读确认。
- `ROLLBACK_INCOMPLETE`：恢复未确认，停止后续组调整。

应用顺序为 **GPU → CPU → CCI**。CPU 大小核为一组，先处理大核 B、再处理小核 L；CCI、GPU 各为一组。每组按 OPP15→OPP0 写入，先检查接口，再快照原 margin/offset、清零 offset、应用所配 OPP、再回读。普通失败且完整恢复后继续后续组；恢复不完整则停止尚未执行的组。回滚保留原始正负值，不受配置正整数归零规则影响。CCI 不增加额外小核冲突门禁。

没有常驻抢写循环。启动等待和应用期间识别模块 `disable` / `remove` 标记。收到 HUP/INT/TERM 时记录中断并尽力回滚正在执行的事务，再写明最终退出状态；断电、SIGKILL、内核卡死或第三方并发写入时仍无法保证完成。停用或卸载后重启，由内核重新初始化参数；每次开始运行前只保留本次日志和一份 `.1` 备份，不会自动清除这两份文件。锁记录进程 PID 与 `/proc` 启动标记；若确认所有者已退出才尝试回收陈旧锁。

## 源码与验收

源码包包含运行脚本、配置、测试、打包工具、原包分析和真实软件验收记录。仅需 Python 标准库及 POSIX shell：

```sh
python3 verify.py --output dist/v1.7.0
```

验收运行 66 项行为测试、27 项 CCI/正数归零测试和 87 项安装迁移测试，并检查版本元数据、64 项默认值及其行序、接口单次重试、GPU→CPU→CCI 顺序、ZIP 成员与权限、CRC、内外 SHA-256、清单和可复现构建。所有节点均为临时模拟，不调用真实 EEM、不安装或重启模块。`build.py --output dist/v1.7.0` 可单独打包；`--publish` 仅复制到下载目录 `DSH-Go`，拒绝覆盖不同内容的文件，不代表上传 GitHub。

原 CPU/GPU 接口修改沿用用户提供的参数已验证前提；本次没有新增 CCI 真机节点、物理电压或稳定性验证。软件回读确认的是驱动报告的 margin/offset，不能代替物理电压测量或稳定性测试。
