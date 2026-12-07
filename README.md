# G90T降压 1.0.0

> **VDRAM2 分支**：新增 [VDRAM2 临时降压实验工具与实测记录](vdram2/README.md)，固定执行 600 → 590 mV、观察 60 秒、再尝试恢复 600 mV。该工具独立于下述 CPU / CCI / GPU 模块，尚未接入开机自动降压。
>
> **vmddr 分支**：新增 [VMDDR 临时实验工具与结果说明](vmddr/README.md)。包含 740 mV/60 秒的寄存器选择值读回记录，以及用户报告 500 mV 尝试时手机卡死（没有本次运行日志；不声称已验证 500 mV 实际输出、3 秒完整驻留或恢复）。
>
> **vdram1 分支**：新增 [VDRAM1 1115 mV / 60 秒临时实验与实测记录](vdram1/README.md)。固定 1125 → 1115 mV 设置值；原始日志记录 60 次目标采样、完整 60000 ms 观察及最终 1125 mV 选择值恢复。包含源码、交付二进制、脚本、离线测试和三份原始结果文件；不代表模拟电压测量或长期稳定性验证。
>
> **vcore 分支**：新增 [VCORE1 十分钟临时统计与实测记录](vcore/README.md)。把 VCORE0/1/2 各降低 6.25 mV 后，只收录综合 OPP5～8 样本。附实际执行脚本、原始样本和恢复记录；恢复核验确认软件目标表回到原值，但结束 dump 的 PMIC 选择器仍为 818.75 mV，不能据此声称选择器已恢复基线。

作者：**随风二改**。本项目由「天玑降压 v3.2」修改、重建，原模块作者为「自由电子」。模块 ID 为 `G90T_OPP_Undervolt`，`versionCode=100000`。运行核心用可读 shell 重写，不再执行原混淆 DEX。

## 1.0.0 变更

- 增加 CCI 逐 OPP 调整，将 `CCI_OPP_*` 合并到 `cpu.conf`，不再单独使用 `cup.conf`。
- CCI 默认启用：B、L、CCI、GPU 各提供 0–15 共 16 条活动配置，所有 64 项默认值均为 0。
- OPP 值只填写 **0 或负整数**；运行时识别到正整数，一律按 0 应用。此规则不影响启动延时，也不修改回滚所需的原始快照。
- CPU、CCI、GPU 按顺序独立执行快照、应用、回读与失败恢复。

**小核与 CCI 共用 VPROC2 电轨，实际电压由 VPROC2 决定，并非两个独立供电电压。** 分别设置它们的 OPP margin 不代表能分别得到两个物理电压。公开 MT6785 平台源码将 `MT_CPU_DVFS_LL` 和 `MT_CPU_DVFS_CCI` 都映射到 `CPU_DVFS_VPROC2`（配套 VSRAM2）；参考 [MiCode MT6785 平台实现](https://github.com/MiCode/Xiaomi_Kernel_OpenSource/blob/begonia-p-oss/drivers/misc/mediatek/base/power/cpufreq_v1/src/mach/mt6785/mtk_cpufreq_platform.c)。源码依据不代表已验证当前 ROM 的节点或实际电压。

## 安装与文件位置

从 [1.0.0 发行页](https://github.com/Ateyolv/g90t-undervolt/releases/tag/v1.0.0) 下载 `G90T_OPP_Undervolt-v1.0.0-module.zip`。`-source.zip` 和 GitHub 自动生成的 Source code 压缩包用于查看源码，不能直接安装为模块。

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

范围 20–240 秒，默认 60 秒。缺省、非整数、越界或歧义配置回退 60 秒并写日志。从服务入口计时，只等待一次；不额外等待 `sys.boot_completed`，不叠加原 DEX 固定延时。OPP 正整数归零规则不适用于 `START_DELAY`。

## 日志和错误处理

日志追加到 `/storage/emulated/0/降压日志.log`。启动初期无法写入时先在内存缓冲并重试；日志错误报告至标准错误且反映在退出状态，不增加调压门禁。

- `APPLIED`：该组配置的软件回读通过。
- `INVALID_CPU_CONFIG` / `INVALID_GPU_CONFIG`：配置无效；CPU 配置同时控制 CCI。
- `SKIPPED_EMPTY`：该组没有活动配置，不访问该组节点。
- `SNAPSHOT_FAILED` / `OPP_NOT_IN_DRIVER`：预检失败，该组不写入。
- `ROLLED_BACK`：失败后原 margin 和 offset 已恢复并回读确认。
- `ROLLBACK_INCOMPLETE`：恢复未确认，停止后续组调整。

应用顺序为 **CPU → CCI → GPU**。CPU 大小核为一组，CCI、GPU 各一组；每组先快照原 margin/offset、清零 offset、应用所配 OPP、再回读。普通失败且完整恢复后继续后续组；恢复不完整则停止。回滚保留原始正负值，不受配置正整数归零规则影响。CCI 不增加额外小核冲突门禁。

没有常驻抢写循环。启动等待和应用期间识别模块 `disable` / `remove` 标记。停用或卸载后重启，由内核重新初始化参数，日志不自动删除。回滚仅为尽力恢复，断电、SIGKILL、内核卡死或第三方并发写入时无法保证完成。

## 源码与验收

源码包包含运行脚本、配置、测试、打包工具、原包分析和真实软件验收记录。仅需 Python 标准库及 POSIX shell：

```sh
python3 verify.py --output dist/v1.0.0
```

验收运行原 56 项 CPU/GPU 行为测试、CCI/正数归零测试和安装迁移测试，并检查元数据、64 项默认值、ZIP 成员及权限、CRC、内外 SHA-256、清单和可复现构建。所有节点均为临时模拟，不调用真实 EEM、不安装或重启模块。`build.py --output dist/v1.0.0` 可单独打包；`--publish` 仅复制到下载目录 `DSH-Go`，拒绝覆盖不同内容的文件，不代表上传 GitHub。

原 CPU/GPU 接口修改沿用用户提供的参数已验证前提；本次没有新增 CCI 真机节点、物理电压或稳定性验证。软件回读确认的是驱动报告的 margin/offset，不能代替物理电压测量或稳定性测试。
