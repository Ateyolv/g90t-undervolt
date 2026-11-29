# G90T降压 v0.1.0-g90t

本项目由「天玑降压 v3.2」模块修改、重建而来。原模块作者为「自由电子」，本版保留署名「自由电子（原模块）；随风二改」。模块 ID 为 `G90T_OPP_Undervolt`。运行核心用可读 shell 重写，不再执行原混淆 DEX。本版按用户截图调整模块信息和配置注释，未采用截图中的 OPP 数值，模板 48 项默认值仍全部为 0。

## 已实现

- CPU 大核、小核与 GPU 使用逐 OPP 的 `eem_setmargin` / `setopp` 接口。
- G90T GPU 路径改为 `/proc/eem/EEM_DET_GPU/eem_setmargin`。
- CPU、GPU 配置分开，全部位于模块目录。
- 启动延时 20–240 秒、默认 60 秒，只计时一次。
- 日志继续追加到 `/storage/emulated/0/降压日志.log`。
- 按最新要求，不额外限制 OPP 数值幅度，不固定实际 OPP 档数，不要求验证凭据、机型白名单或启动完成属性。

本次按 G90T 各 OPP 已验证的前提修改软件接口，不重新探测电压、不自动压测。

## 安装与文件位置

请从 [GitHub Releases](https://github.com/Ateyolv/g90t-undervolt/releases) 下载文件名以 `-module.zip` 结尾的安装包；`-source.zip` 和 GitHub 自动生成的 Source code 压缩包用于查看源码，不能直接作为模块安装。

这是 Magisk 格式模块 ZIP。安装入口使用安装环境提供的 `install_module`；没有额外版本号检查。其他管理器的独立安装流程未实测。安装后重启。

安装后的目录：

```text
/data/adb/modules/G90T_OPP_Undervolt/
  cpu.conf       CPU 大核、小核逐档值
  gpu.conf       GPU 逐档值
  module.conf    启动延时
  service.sh
  lib/uv.sh      可读运行核心
```

用有 root 文件访问能力的编辑器修改配置，保存后重启生效。配置权限为 root:root、0600。本版使用新 ID，不会自动替换旧 ID `DimensityDropVoltage` 的模块。若已安装旧版，请先停用或卸载旧版，再安装本版并重启，避免两份模块同时调压；本包不自动操作其他已安装模块。

升级同一 ID `G90T_OPP_Undervolt` 的版本时，保留已有模块内三份配置。首次从旧 ID 切换到本版时，不自动迁移旧模块内配置；需要继续使用的已验证参数请自行保存、填入本版配置。共享存储中的旧「降压配置.conf」不再读取、不再生成、也不删除；旧整簇数值不会被自动复制成逐档数值。

## CPU / GPU 配置

`cpu.conf` 的键名为 `B_OPP_编号`、`L_OPP_编号`；`gpu.conf` 为 `GPU_OPP_编号`。模板列出 0–15，实际档数从驱动读取，可以按真实节点增删配置项。未配置档位保留当前 margin；空配置不调整该组。

数值是 EEM 的**绝对目标 margin step**，不是毫伏，不是在当前值上累加。模块不加 −50 至 0 等幅度范围；填写的整数直接交给驱动。0 明确表示把该档用户 margin 设为 0，不是保留当前非零值。默认模板所有值均为 0；请自行填入已验证的参数。

格式示例，仅说明写法：

```ini
B_OPP_0=-1
L_OPP_0=0
```

支持空白、注释、UTF-8 BOM 和 CRLF。不执行配置中的 shell 内容；非整数、重复键和未知键会报错。配置编号必须真实存在于驱动表中，否则该组不写入，这属于实际接口读写检查，不是固定档数白名单。

应用顺序：读取整组当前 margin/offset 快照 → 将该组旧 `eem_offset` 归零 → 写入所配置的 OPP 绝对目标值 → 回读确认。未配置档位的 margin 不写入；全局 offset 归零仍对整簇生效。重复运行不会累计降压，已匹配的档位不重复写入。默认全 0 会将模板所列档位 margin 与旧全局 offset 归零。

## 启动延时

`module.conf`：

```ini
START_DELAY=60
```

范围仅保留用户指定的 20–240 秒。缺省、非整数、越界或有歧义的延时配置回退 60 秒，并写日志。从启动服务进入时开始计时；达到设定时间直接应用，不额外等待 `sys.boot_completed`，不叠加原 DEX 的固定 60 秒。

## 日志和错误处理

日志固定追加到 `/storage/emulated/0/降压日志.log`，不清空旧日志、不改用其他公开目录。启动初期写不了时先在进程内存缓冲，后续重试；日志错误会报告到标准错误并反映在退出状态，但不额外阻止按配置调压。

状态：`APPLIED` 表示本组参数软件回读通过；`INVALID_CPU_CONFIG` / `INVALID_GPU_CONFIG` 表示配置格式错误；`SNAPSHOT_FAILED` 表示节点缺失或读回失败；`ROLLED_BACK` 表示该组失败后原参数已恢复并回读；`ROLLBACK_INCOMPLETE` 表示恢复未确认，停止后续组调整。

CPU 大小核为一组，GPU 独立一组。CPU 普通失败并成功恢复后，GPU 仍可独立应用；恢复不完整则停止后续 GPU 调整。组内恢复是尽力执行，不能保证在断电、SIGKILL、内核卡死或第三方并发写入时完成。

没有常驻抢写循环。启动等待和逐档应用时识别模块 `disable` / `remove` 标记。禁用或卸载后重启，由内核重新初始化运行时参数；日志不自动删除。

## 源码与验收

源码包包含 `module/`、`tests/`、`build.py`、`verify.py`、原包分析和真实验收记录。

```sh
python3 verify.py
python3 build.py
```

验收只使用临时模拟节点，不调用当前手机真实 EEM 接口、不安装模块。`build.py` 输出到工程 `dist/`；`--publish` 将最终 ZIP 复制到下载目录的 `DSH-Go` 文件夹，拒绝覆盖内容不同的已有交付文件。

软件验收通过不表示已经刷入当前手机或做过新的实机电压/稳定性测试。
