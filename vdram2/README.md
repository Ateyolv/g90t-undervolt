# VDRAM2

Redmi Note 8 Pro（begonia / MT6785）上的 **VDRAM2 临时降压实验工具**。

本分支保存已实机执行的 `600 → 590 mV，观察 60 秒，再恢复 600 mV` 实验程序、源码、离线测试和记录。它没有接入仓库原来的 CPU / CCI / GPU 模块，也不是开机自动降压模块。

**内存供电实验可能造成死机或数据错误。恢复是有条件的尝试，不能保证在死机、掉电、SIGKILL 或总线阻塞后执行。**

## 本轮实测

用户于 **2026-12-01** 提供的终端截图显示：

| 项目 | 结果 |
| --- | --- |
| 起始原始值 | 连续两次 `0x10`，解码 600 mV |
| 降压读回 | `0x09`，解码 590 mV |
| 观察 | 60 个有效样本、`60000 ms`；全部为 `0x09` |
| 驱动显示值 | 60 个样本均为 `600000 µV`，与原始值不同 |
| 恢复 | 恢复传输报告完成，最终 CRC 读回 `0x10` |
| 程序退出码 | `0` |

这是寄存器设置值及有限采样的结果，**不是物理电压测量，也不证明长期内存稳定、没有静默数据错误或覆盖所有 DDR OPP**。本次没有同步记录 DDR 数据率。

详细记录见 [DEVICE_RESULT.md](docs/DEVICE_RESULT.md)。

## 使用

从本目录取以下两个文件，放到手机 `/sdcard/Download/DSH-Go/`：

- [AArch64 二进制](bin/mt6360-vdram2-hold590-60s-r2-aarch64)
- [启动脚本](scripts/mt6360-vdram2-hold590-60s-r2.sh)

也可解压 [完整工具包](releases/mt6360-vdram2-hold590-60s-20261201-r2.zip) 取得相同文件。**这个 ZIP 不可作为 Magisk 模块安装。**

在已有 Android root 终端运行：

```sh
s=/sdcard/Download/DSH-Go
sh "$s/mt6360-vdram2-hold590-60s-r2.sh" --run
```

程序要求原始起点是 600 mV；确认 590 mV 选择值后，计划在第 1～60 秒各采样一次，结束执行有条件恢复。若系统改回 600 mV，会提前结束，不会再次降压。驱动显示值只作为附带信息。

正常完成时应看到 `valid_samples=60`、`full_60s_window=yes`、`final_readback_raw=0x10`、`baseline_600_selector_confirmed=yes`。若显示 `BASELINE_NOT_CONFIRMED_DO_NOT_RERUN`，不要重复启动降压，保留完整日志。

单独恢复入口、退出码、信号处理和并发限制见 [详细使用说明](docs/USAGE.md)。

## 实现边界

- 固定 `/dev/i2c-5`、PMIC `0x1a`、VDRAM2 VSEL `0x35`；仅允许写 `0x09` / `0x10`。
- 要求驱动绑定、设备编号、VDRAM2 约束及 PMU `0x53` 身份检查通过。
- 原始读取检查 CRC 和返回消息数量；恢复依据新的原始值核对，不以可能缓存的驱动电压为门槛。
- 工具层最多提交一次降压 ioctl 和一次恢复 ioctl，不改变内核 adapter 的重试设置。
- 恢复前读取与写回不是原子比较写；不能协调内核、固件或其他电压工具的并发修改。
- 没有任意电压、OPP 请求、扫描、开机服务或持久化选项。实际驻留时间还包含 I/O、调度和恢复耗时，不能承诺严格最多 60 秒。

## 构建与离线验证

在 AArch64 Linux 上，使用带静态 libc 的 GCC：

```sh
make -C vdram2 check
```

构建和检查只运行纯软件自检、模拟 ioctl / 时钟的测试及 shell 语法检查，不访问手机设备节点。当前记录为 **503 个模拟用例、3272 条断言通过**。模拟成功不代表硬件稳定。

- [生产源码](src/observe590.c)
- [固定目标的 I²C 辅助代码](src/fixed_transport.h)
- [离线测试源码](tests/test_observe590.c)
- [原始构建记录](verification/BUILD_VALIDATION.txt)
- [离线测试记录](verification/TEST_VALIDATION.txt)
- [本分支重新构建及产物一致性检查](verification/REPOSITORY_VALIDATION.txt)
- [原工具包成员校验和](verification/ORIGINAL_PACKAGE_SHA256SUMS)：针对完整 ZIP 内的扁平文件名，不对应本分支重新组织后的目录路径。

本目录采用 [MIT License](LICENSE)；不改变仓库其他内容的来源、署名或授权。
