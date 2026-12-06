# VDRAM1 实机结果与证据边界

记录日期：2026-12-06。设备为用户此前确认的 Redmi Note 8 Pro（begonia / MT6785）。用户手动在 Android root 终端运行交付工具，并提供成功结束的终端截图；发布整理时读取了同次运行生成的三个原始结果文件。

## 原始证据

以下文件从本次结果目录逐字节复制，未重写、删节或补造内容：

- [run.log](../results/2026-12-06/run.log)：启动说明、60 次采样与结束汇总。
- [samples.csv](../results/2026-12-06/samples.csv)：表头及 60 行采样。
- [summary.txt](../results/2026-12-06/summary.txt)：结束汇总。

来源目录为 `/sdcard/Download/DSH-Go/vdram1-hold1115-60s-r1-result.XBf1rR/`。日志不含墙钟时间，记录日期取自用户提供结果时的对话日期，不推定精确开始时刻。用户截图中的 `EXPERIMENT_EXIT=0` 与原始汇总中的 `exit_code=0` 一致；截图由启动脚本额外输出的字段没有补写进原始日志。

## 可核对结果

| 项目 | 原始日志结果 |
| --- | --- |
| 固定目标 | BUCK2 / VDRAM1，bus 5，PMIC `0x1a`，VSEL `0x20` |
| 芯片信息 | `chip_info=0x53` |
| 起始 CRC 读回 | `initial_raw_1=0xa5`，`initial_raw_2=0xa5` |
| 降压传输 | `lower_attempted=yes`，`lower_reported_complete=yes` |
| 目标 CRC 读回 | `target_readback_raw=0xa3`，对应 1115000 µV 设置值 |
| 采样 | `valid_samples=60`，60 个样本均为 `0xa3` / 1115000 µV 设置值 |
| 观察窗口 | `observation_elapsed_ms=60000`，`full_60s_window=yes` |
| 驱动报告 | 全部 60 次均为 1125000 µV，与原始选择值不同 |
| 恢复传输 | `restore_attempted=yes`，`restore_reported_complete=yes` |
| 最终 CRC 读回 | `final_readback_raw=0xa5`，对应 1125000 µV 设置值 |
| 基线确认 | `baseline_1125_selector_confirmed=yes` |
| 软件退出 | `exit_code=0`，`signal=0`，记录的四项 errno 均为 0 |
| 最终分类 | `COMPLETED_BASELINE_1125_RAW_CONFIRMED` |

第 7、17–20、31–33、57 个样本较计划时点晚 1 ms，其余样本位于整数秒；末次为 60000 ms。这是程序记录的单调时钟观察时间，不包含全部降压前后传输及恢复耗时，不能视为模拟电压低于某阈值的严格最长驻留时间。

## 可以与不可以得出的结论

本次证据确认工具读到了两次基线选择值、目标选择值、60 个目标样本以及结束时恢复的基线选择值。BUCK2 编码为 `300000 + raw * 5000` µV，因此 `0xa5` 对应 1125 mV、`0xa3` 对应 1115 mV 设置值。

驱动报告持续为 1125 mV，与此前识别的缓存可能性相符，但不是独立模拟电压证据；程序没有把驱动值作为恢复条件。

本次没有芯片引脚电压测量、内存压力测试、错误检测/校正计数、静默错误校验或全部 DDR OPP 覆盖。因此不声称物理电压恰为 1115 mV、不声称长期稳定，也不推定其他负载、频点、芯片修订或设备可复现相同结果。发布与离线复核没有再次执行降压、恢复或硬件读取。

## 原始文件 SHA-256

```text
20ea8085bfcfda4be902c26ea4e30efdad955da5caaa2a092378cef64304e608  run.log
e16bfa618aca0616e49aecc5a997836d3a5d4fb39fdb3d7037a471c66eecee30  samples.csv
999a1699a5c8fdbe3eb519183af4d787f5d8f67033097d1c44b34442d5c492ba  summary.txt
```
