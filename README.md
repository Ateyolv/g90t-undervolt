# G90T降压 1.8.5

作者：**随风二改**。本项目由「天玑降压 v3.2」修改、重建，原模块作者为「自由电子」。模块 ID 为 `G90T_OPP_Undervolt`，`versionCode=108005`。运行核心用可读 shell 重写，不再执行原混淆 DEX。

## 1.8.5 配置变化

- GPU、大核 B、小核 L、CCI 现在是四个独立事务组，执行顺序为 GPU→CPU_B→CPU_L→CCI。
- 每组只读取一次初始 margin 表，按 OPP15→OPP0 写入后再读取一次完整表确认。单个 OPP 写入不再重复触发整表读取。
- 组失败时只恢复本组实际写过或尝试写入的档位。恢复确认失败会停止后续组。
- 打包版本号从 `module/module.prop` 自动读取，GitHub Actions 支持安全地重新上传已有版本的 Release 资产。
- `module.conf` 新增四个温度补偿开关。值为 `0` 时跳过，值为 `1` 时在任何 OPP margin 写入前向对应 EEM detector 写入 `eem_debug=1`。
- `EXTRA_TEMP_OFF_L=1` 同时处理小核 L 和 CCI，`EXTRA_TEMP_OFF_B=1` 同时处理大核 B 和 B_HI。两个 GPU 开关任意一个为 1 时处理 GPU 和 GPU_HI。
- 温度补偿开关全部写入并完成一轮回读确认后，才开始 GPU→CPU_B→CPU_L→CCI 的降压事务。写入或确认失败只记录日志，不阻止后续 OPP margin。
- 启用了温度补偿关闭的域会重新提交配置中的负值 OPP，即使快照 margin 已等于目标值，以免 `eem_debug=1` 后因相等值优化跳过 setopp。

**OPP 值为 0 时跳过该档，保留当前 margin。** 旧配置也按此规则执行，即使升级保留下来的旧注释仍说会归零。将某项从负数改为 0 后，模块不再写这个档位，也不主动撤销已经生效的调整。

| 配置 | 行为 |
| --- | --- |
| `GPU_OPP_0=0` | 保留 GPU 第 0 档的 margin |
| `GPU_OPP_0=-1` | 将 GPU 第 0 档的目标设为 −1，已匹配则省去写入 |
| `GPU_OPP_0=5` | 跳过并计入日志中的正值数量 |
| 注释或未列出 | 保留当前 margin |

以上各行是独立的格式示例，参数请自行验证。新装的 64 项默认值全部为 0，服务记录日志后直接退出，不等启动延时，不访问 EEM 节点。

**全局 offset 保持不变。** 本版不读取或写入 `eem_offset` 节点。有负值的配置只改对应 OPP 的 margin；为 0、正数或未配置的档位不写入。

**小核与 CCI 共用 VPROC2 电轨，实际电压由 VPROC2 决定，并非两个独立供电电压。** 分别设置它们的 OPP margin 不代表能分别得到两个物理电压。公开 MT6785 平台源码将 `MT_CPU_DVFS_LL` 和 `MT_CPU_DVFS_CCI` 都映射到 `CPU_DVFS_VPROC2`（配套 VSRAM2）；参考 [MiCode MT6785 平台实现](https://github.com/MiCode/Xiaomi_Kernel_OpenSource/blob/begonia-p-oss/drivers/misc/mediatek/base/power/cpufreq_v1/src/mach/mt6785/mtk_cpufreq_platform.c)。源码依据不代表已验证当前 ROM 的节点或实际电压。

## 安装与文件位置

本地安装包为 `dist/v1.8.5/G90T_OPP_Undervolt-v1.8.5-module.zip`。`-source.zip` 和 GitHub 自动生成的 Source code 压缩包用于查看源码，不能直接安装为模块。`build.py --publish` 只复制到本机下载目录 `DSH-Go`，不会上传 GitHub。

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
- 两者都没有可迁移 CCI 内容时，向旧 CPU 配置追加默认 16 项 CCI=0，默认跳过 CCI。
- 新模块不再包含或读取独立 `cup.conf`。迁移不修改旧模块目录中的源配置；安装目标与旧目录相同时只保留现状，不做自复制或追加。

本版不会接管旧 ID `DimensityDropVoltage` 的模块。切换 ID 前请先停用或卸载旧模块，避免两份模块同时调压。共享存储中的旧「降压配置.conf」不再读取、生成或删除，旧整簇值不会自动扩散成逐档值。

## CPU / CCI / GPU 配置

`cpu.conf` 接受 `B_OPP_编号`（大核）、`L_OPP_编号`（小核）、`CCI_OPP_编号`；`gpu.conf` 接受 `GPU_OPP_编号`。模板为 0–15，实际档数从驱动读取，可按真实节点增删。未配置档位保留当前 margin，空组不访问该组节点。

数值是 EEM 的绝对目标 margin step，单位并非毫伏。只应用负整数，不累加。`0`、`-0`、前导零组成的零值和不带符号的正整数全部跳过。带 `+` 号、小数、表达式和非数字仍报错。运行时不改写配置文件。

支持空白、注释、UTF-8 BOM 和 CRLF。重复键（包括跳过的行）、未知键或非法整数使该配置文件无效。`cpu.conf` 无效时 CPU 和 CCI 均不应用，GPU 可独立处理。只检查负值目标的编号是否存在于驱动表中，编号不存在则该组不写入。档位按编号从大到小应用，不依赖配置行顺序。

节点：

```text
/proc/eem/EEM_DET_B/eem_setmargin
/proc/eem/EEM_DET_L/eem_setmargin
/proc/eem/EEM_DET_CCI/eem_setmargin
/proc/eem/EEM_DET_GPU/eem_setmargin
```

各节点使用 `setopp 编号 整数`，模块只读写 `eem_setmargin`，不会读取或修改同目录的 `eem_offset`。未配置档位及被跳过的 OPP margin 不写入。重复运行不累计，已匹配的档位不重复写入。

## 启动延时

`module.conf`：

```ini
START_DELAY=60
```

范围 20–240 秒，默认 60 秒。缺省、非整数、越界或歧义配置回退 60 秒并写日志。从服务入口计时，只等待一次；不额外等待 `sys.boot_completed`，不叠加原 DEX 固定延时。完成此启动延时后，应用每个非空组前检查所需接口；接口缺失时最多额外等待 25 秒并重试一次，这个接口重试在整次服务运行中共享，最多发生一次。若重试后接口仍缺失，该组不写入；其他组仍按顺序独立处理。`START_DELAY` 独立校验。全部跳过时不等待。

## 日志和错误处理

每次服务开始时，日志文件 `/storage/emulated/0/降压日志.log` 轮换到 `/storage/emulated/0/降压日志.log.1`；较旧的 `.1` 会被新备份替换。轮换成功后，本次运行的日志逐条追加到新文件，不保留内存缓存；单条文件写入失败后停止写文件，继续向标准错误报告，不重试该条或缓存后续日志。轮换失败时保留现有日志，关闭文件日志并继续调压；日志故障不增加调压门禁，但最终退出状态为非零。日志文件和备份尽量设置为仅所有者可读写（0600）；它们位于共享存储，不应视为安全的秘密存储。

- `CONFIG` 记录每份文件的负值目标数、零值和正整数跳过数。`NO_TARGETS` 表示没有要应用的档位。
- `APPLIED` 表示该组回读通过。`opp_writes` 记录实际逐档 `setopp` 提交次数。启用温度补偿关闭的域会重新提交已匹配的负值目标。
- `INVALID_CPU_CONFIG` / `INVALID_GPU_CONFIG`：配置无效；CPU 配置同时控制 CCI。
- `SKIPPED_EMPTY`：该组没有活动配置，不访问该组节点。
- `SNAPSHOT_FAILED` / `OPP_NOT_IN_DRIVER`：快照或 OPP 预检失败，该组不写入。
- `INTERFACE_MISSING` / `INTERFACES_READY`：接口缺失后的单次 25 秒等待及复检结果。
- `ROLLED_BACK`：失败后原 margin 已恢复并回读确认；模块从未写入 offset。
- `ROLLBACK_INCOMPLETE`：恢复未确认，停止后续组调整。

应用顺序为 **GPU → CPU_B → CPU_L → CCI**。大核 B、小核 L、CCI、GPU 各自为独立组。每组按 OPP15→OPP0 写入，先检查接口并读取一次初始 margin 表，完成写入后只做一次完整表回读确认；全程不访问或修改 `eem_offset`。普通失败且完整恢复后继续后续组；恢复不完整则停止尚未执行的组。回滚只尝试恢复本组实际写过或尝试写入的档位，随后核对完整 margin 快照。原值为 0 时允许恢复为 0，配置为 0 的档位不参与写入或恢复。CCI 不增加额外小核冲突门禁。

没有常驻抢写循环。启动等待和应用期间识别模块 `disable` / `remove` 标记。收到 HUP/INT/TERM 时记录中断并尽力回滚正在执行的事务，再写明最终退出状态；断电、SIGKILL、内核卡死或第三方并发写入时仍无法保证完成。停用或卸载后重启，由内核重新初始化参数；每次开始运行前只保留本次日志和一份 `.1` 备份，不会自动清除这两份文件。锁记录进程 PID 与 `/proc` 启动标记；若确认所有者已退出才尝试回收陈旧锁。

## 源码与验收

源码包包含运行脚本、配置、测试、打包工具、原包分析和验收记录。仅需 Python 标准库及 POSIX shell：

```sh
python3 verify.py --output dist/v1.8.5
```

运行 `python3 verify.py --output dist/v1.8.5` 会执行模拟节点与安装迁移测试，并校验 ZIP、权限、校验和及可复现构建。本次 v1.8.5 已通过 60 项行为、29 项 CCI 和 87 项安装迁移测试，结果详见源码包中的 `verification.txt`。`--publish` 仅复制到下载目录 `DSH-Go`，拒绝覆盖不同内容的文件。

原 CPU/GPU 接口修改沿用用户提供的参数已验证前提；本次没有新增 CCI 真机节点、物理电压或稳定性验证。软件回读确认的是驱动报告的 margin，不能代替物理电压测量或稳定性测试。
