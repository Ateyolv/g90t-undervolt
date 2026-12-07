# 使用说明

本目录收录一个固定用途的 Android shell 工具，只对 MT6785 的 DVFSRC 电压表进行临时调整与观察；它不是 Magisk 模块，不会写开机配置。

在设备 root 终端执行：

```sh
sh /sdcard/Download/DSH-Go/vcore1-minus1-10min-20261207-r1/observe-vcore1-10min.sh
```

该次脚本读取当前 13 项 `dvfsrc_opp_table`，确认映射格式后将 VCORE0／1／2 各降低 6,250 µV，随后不锁频、不强制 OPP、不造负载，目标观察十分钟。全局每约 250 ms 轮询 DVFSRC 状态，但运行开销会拉长实际间隔。只有 `CURRENT_LEVEL` 解码为 OPP5～8 的轮询结果写入 `vcore1-samples.tsv`。结束时按运行前保存的目标值逐项恢复，并在 `restore.log` 与 `table-after.txt` 保存恢复检查。

实验数据目录按日期归档在 `results/2026-12-07/`。`summary.txt` 的 `vcore1_target_selector_samples` 仅统计同一份非原子 dump 中 PMIC 选择器等于 VCORE1 写入目标的记录，不能作为电气稳定性判断。VCORE 读数是 PMIC 选择寄存器解码值，不是模拟电压。查看[设备实测记录](DEVICE_RESULT.md)了解本次 775,000 µV 未匹配样本及恢复后即时选择器读数。

这个脚本可能需要持有 root 权限以及源码对应的 DVFSRC sysfs 接口。脚本带有信号清理和冲突检查，但它不能与内核、固件或外部写入者进行原子同步；SIGKILL、断电、重启或设备卡死可能阻止清理。不能仅凭 `restoration_verified=1` 推断当前 PMIC 选择器已回到基线；该标记仅代表目标表恢复核对通过。短时实验不验证长期稳定性。
