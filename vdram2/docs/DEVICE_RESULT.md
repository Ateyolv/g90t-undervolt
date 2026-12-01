# VDRAM2 实机观察记录（2026-12-01）

## 证据来源与范围

以下结果来自用户在 2026-12-01 提供的 Android root 终端截图，使用本分支保存的 r2 二进制和启动脚本。本文件为截图字段转录；未把截图附件或手机上生成的完整 `run.log`、`samples.csv`、`summary.txt` 收录到仓库，不能据此重建逐秒完整日志。

设备为 Redmi Note 8 Pro（begonia / MT6785、Helio G90T），使用 PooWeR 内核。此前记录的运行内核标识为 `4.14.356-openela-rc1-PooWeR`。研究使用的公开内核树未证实与运行内核及设备树完全相同。

本次固定步骤：连续两次 CRC 有效的原始 `0x10` 起点检查 → 一次固定 `0x09` 降压请求 → CRC 确认 `0x09` → 60 秒采样 → 有条件恢复 → 最终 CRC 读回。

## 截图中的汇总字段

```text
reason=FULL_60S_WINDOW_COMPLETED
recovery_reason=RESTORE_TRANSFER_COMPLETE_BASELINE_OBSERVED
exit_code=0 chip_info=0x53 signal=0
target_readback_raw=0x09
valid_samples=60 observation_elapsed_ms=60000 full_60s_window=yes
raw=0x09 selector_uV=590000 samples=60
driver_difference_samples=60 driver_unavailable_samples=0
last_observed_raw=0x10 final_readback_raw=0x10
baseline_600_selector_confirmed=yes
RESULT=COMPLETED_BASELINE_600_RAW_CONFIRMED
EXPERIMENT_EXIT=0
```

截图还显示：起点两次读回均为 `0x10`；降压及恢复均已尝试，传输均报告完成；四个 errno 字段均为 0。程序在确认目标值后才开始计时，起始确认不计入 60 个有效观察样本。

VDRAM2 的原始选择值 `0x10` 解码为 `600000 µV`，`0x09` 解码为 `590000 µV`。本次 60 个观察样本均为 `0x09`，驱动附带电压读数均为 `600000 µV`；最终恢复读回为 `0x10`。

## 如何解释驱动读数差异

此前源码核对已纠正旧工具的缓存判断：VDRAM2 选择寄存器 `0x35` 是 LDO7_CTRL3，在所查 RT-regmap 表中属于 `RT_NORMAL_WR_ONCE`，不能把 CTRL1 的 volatile 属性套到它。原始 I²C 路径绕过该缓存，因此驱动仍显示 `600000 µV` 不等于原始 `0x09` 写入失败。

源码缓存机制与本次差异相符，但未对运行内核的实际缓存命中进行插桩验证。r2 将驱动读数作为附带信息，目标值及恢复确认均依据 CRC 有效的原始读回。

## 已确认及未确认事项

- 已确认：本轮固定工具报告完成 60 秒观察，60 个有效采样均观察到 `0x09`，结束时 CRC 读回 `0x10`。
- 没有物理电压测量；上述毫伏数为寄存器选择值解码。
- 没有同步记录 DDR 数据率或 OPP，不证明所有 DDR 档位均覆盖。
- 不是连续总线跟踪，不能排除两次样本之间发生短暂变化。
- 没有长期负载、稳定性或数据完整性验证，不证明没有静默内存错误。
- 恢复前读回与写入不是原子操作，不能排除内核、固件或其他程序的并发修改。
- 这次成功恢复不构成死机、掉电、SIGKILL 或总线阻塞时仍能恢复的保证。
- 未实现或验证开机自动降压；本轮结果不能直接推广为常驻电压方案。

## 对应产物

本分支保留已交付版本的原始字节：

| 文件 | SHA-256 |
| --- | --- |
| [AArch64 二进制](../bin/mt6360-vdram2-hold590-60s-r2-aarch64) | `ede6caa67d66d210bc8ca3caa6bb416446f74638debc62e60fd9af6c2d575e24` |
| [启动脚本](../scripts/mt6360-vdram2-hold590-60s-r2.sh) | `2aa1545bcc16bee90704aeaf5cb3262653f2d4d68b14fd74ab7b5cfbafabe63d` |
| [完整 ZIP](../releases/mt6360-vdram2-hold590-60s-20261201-r2.zip) | `7cc757de91fb57921652c5d3218acb67f0adcd58766c187c19cdf794bd4c91c4` |

ZIP 是独立实验工具包，不能作为 Magisk 模块安装。使用方法及恢复限制见 [USAGE.md](USAGE.md)。
