# VDRAM1 1115 mV / 60 秒临时实验（r1）

固定目标：Redmi Note 8 Pro（begonia / MT6785）所观察到的 MT6360 BUCK2 / VDRAM1，1125 → 1115 mV 设置值；确认目标后每秒读取一次，计划观察 60 秒，然后有条件地尝试恢复 1125 mV。开发阶段仅进行离线验证；用户随后在 2026-12-06 执行本工具，原始日志显示 60 个目标选择值样本及最终基线恢复，详见 [实测记录](DEVICE_RESULT.md)。

## 运行

将本包二进制和脚本放在 `/sdcard/Download/DSH-Go/`，在已有 Android root 终端执行：

```sh
s=/sdcard/Download/DSH-Go
sh "$s/mt6360-vdram1-hold1115-60s-r1.sh" --run
```

启动器复制到新的可执行临时目录、校验 SHA-256、执行纯软件自检，再创建新的结果目录并启动实验。请保存工作，保持终端打开，不同时运行其他电压写入工具。

**内存供电不足可能造成死机、重启或数据错误。恢复依赖手机继续执行程序；若系统卡死、掉电、进程被强制终止或总线阻塞，无法保证恢复。**

## 固定目标与编码

- 仅 `/dev/i2c-5`（字符设备 89:5）、PMIC 7 位地址 `0x1a`、BUCK2 VSEL `0x20`。
- 需要 `mt6360_pmic`、`mt6360_pmu` 绑定及唯一 VDRAM1 regulator，约束为 300000–1300000 µV。
- PMU `0x34:0x00` 必须读到 `0x53`（参考驱动解释为修订版 3）；不适用于要求额外 FPWM 下降序列的旧修订版。
- BUCK2 是二进制线性编码：300000 + raw × 5000 µV，与 LDO6/7 的高低半字节十进制编码不同。
- 起始两次 CRC 原始读回都必须为 `0xa5`（1125 mV），否则不提交降压。
- 唯一目标 `0xa3`（1115 mV），唯一恢复值 `0xa5`。没有任意电压、地址、寄存器、时长、OPP 请求、扫描或开机持久化选项。

## 观察、恢复与结果

确认目标原始值后，在第 1–60 秒计划各采样一次。慢 I/O 导致错过下次采样时会提前结束，不突发补读；实际低压驻留还包括传输、调度和恢复耗时，不能保证严格最多 60 秒。

正常结束、可处理信号或采样/日志/时钟错误时停止观察，执行一次独立恢复前读回。仅当新值为 `0xa3` 时提交一次 `0xa5` 写入，并作最终 CRC 读回；原始值已是 `0xa5` 则不写，未知或不可读则不写。写入报错可能已经生效，因此降压报错仍进入一次恢复核对，绝不盲目重发降压或恢复写入。

工具层最多提交一次降压 ioctl 和一次恢复 ioctl；内核适配器可能内部重试。恢复前读回和写入是两个独立传输，无法与内核、固件或其他程序原子协调。复用此前 VDRAM2 r2 / VMDDR 工具的进程锁以避免这些工具同时运行。

驱动 `microvolts` 可能是缓存值，仅作附带信息，不用作恢复门槛。所有 `selector_uV` 均为原始选择值解码，不是模拟电压测量，也不证明内存稳定或没有静默错误。

完整成功报告应同时出现（下列仅为预期，不是实测）：

```text
target_readback_raw=0xa3
valid_samples=60 ... full_60s_window=yes
raw=0xa3 selector_uV=1115000 samples=60
final_readback_raw=0xa5
baseline_1125_selector_confirmed=yes
RESULT=COMPLETED_BASELINE_1125_RAW_CONFIRMED
EXPERIMENT_EXIT=0
```

`RESULT_DIR` 下保存 `run.log`、`samples.csv`、`summary.txt`。`STOPPED_BASELINE_1125_RAW_CONFIRMED` 表示提前结束/异常但已读到基线，不是完整观察通过；`BASELINE_NOT_CONFIRMED_DO_NOT_RERUN` 表示未确认恢复，不要重复降压，应先保存并检查输出。

## 仅恢复入口

用于检查后结束残留的 1115 mV 状态；不会进一步降压：

```sh
s=/sdcard/Download/DSH-Go
sh "$s/mt6360-vdram1-hold1115-60s-r1.sh" --restore-only
```

它核对身份及两次一致原始值：若已是 `0xa5` 则只确认；若是 `0xa3`，再读一次核对后最多提交一次 `0xa5`；其他值或读不出则不写。仍不保证恢复，不应在结果未知时反复执行。

## 软件验证

GCC 静态 AArch64 构建；生产软件自检通过，模拟用例 503 个 / 3534 条断言通过。模拟覆盖传输帧、CRC、BUCK2 全编码范围和故障恢复。开发和发布验证均未执行硬件模式；用户后续运行的证据另见实测记录。详细初始构建命令及结果见 [构建记录](../verification/BUILD_VALIDATION.txt)，仓库布局下的验证见 [仓库验证记录](../verification/REPOSITORY_VALIDATION.txt)。mock 测试覆盖传输与观察状态机；完整仅恢复入口经过静态检查，未执行硬件路径。
