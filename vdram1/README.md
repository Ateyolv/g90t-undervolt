# VDRAM1 1115 mV / 60 秒临时实验

固定用于本次 Redmi Note 8 Pro（begonia / MT6785）的 MT6360 BUCK2 / VDRAM1：**1125 → 1115 mV 设置值，观察 60 秒，随后有条件地尝试恢复 1125 mV**。这是独立临时工具，不是 Magisk 模块，不调整 DDR OPP，也没有开机持久化。

## 本次实测

用户在 2026-12-06 运行已交付工具，随后提供终端截图；本目录同时保存其运行生成的原始日志、采样与汇总：

- 起始两次 `raw=0xa5`，目标读回 `raw=0xa3`。
- 60 个有效样本均为 `0xa3` / 1115000 µV 选择值；观察窗口 60000 ms。
- 恢复后最终 `raw=0xa5`，`baseline_1125_selector_confirmed=yes`，退出码 0。
- 驱动报告的 1125000 µV 在 60 个样本中均与原始选择值不同，未用于判定目标或恢复。

详细边界见 [实测说明](docs/DEVICE_RESULT.md)，原始证据见 [运行日志](results/2026-12-06/run.log)、[60 次采样](results/2026-12-06/samples.csv)、[汇总](results/2026-12-06/summary.txt)。**选择值不是模拟电压测量；这次短时观察不证明长期稳定或没有静默数据错误。**

## 使用

把 [AArch64 二进制](bin/mt6360-vdram1-hold1115-60s-r1-aarch64) 和 [启动脚本](scripts/mt6360-vdram1-hold1115-60s-r1.sh) 放进 `/sdcard/Download/DSH-Go/`，在已有 Android root 终端运行：

```sh
s=/sdcard/Download/DSH-Go
sh "$s/mt6360-vdram1-hold1115-60s-r1.sh" --run
```

先保存工作，勿同时运行其他电压写入工具。程序必须确认 PMU 信息为 `0x53`、设备与驱动身份、唯一 VDRAM1、起始两次 `0xa5` 后才会降压。**卡死、断电、SIGKILL 或总线阻塞可能阻止恢复；60 秒不是低压驻留的硬上限。**

完整运行、恢复入口、CRC/编码和恢复限制见 [使用说明](docs/USAGE.md)。该工具没有任意电压、寄存器、地址或观察时长参数；不建议修改固定值后直接用于设备。

## 源码与离线复核

- [固定传输与身份检查](src/fixed_transport.h)
- [观察与恢复状态机](src/observe1115.c)
- [模拟测试](tests/test_observe1115.c)
- [初始构建记录](verification/BUILD_VALIDATION.txt)
- [仓库验证记录](verification/REPOSITORY_VALIDATION.txt)
- [SHA-256 清单](SHA256SUMS)

在具备静态 GCC 工具链的 AArch64 Linux 环境：

```sh
make -C vdram1 check
(cd vdram1 && sha256sum -c SHA256SUMS)
```

`make check` 仅编译、软件自检、模拟测试、脚本语法检查和比较预编译二进制，不进入硬件模式。503 个模拟用例 / 3534 条断言通过；模拟覆盖传输与观察状态机，完整仅恢复入口仅经静态审查。构建结果与用户运行的交付二进制逐字节一致。

二进制 SHA-256：

```text
5b178b9440ef585e74cc2bf10163ad7aa5c201dc70498278eade0860c72a739a
```
