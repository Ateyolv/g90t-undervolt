# 原包静态分析与重建说明

> 本文保留 v0.1.0-g90t 初始重建的历史分析，下文的旧版本号、署名、CPU/GPU 两组和整数原样应用描述均对应当时实现。1.0.0 作者为「随风二改」，已将默认启用的 CCI 配置合入 `cpu.conf`，OPP 正整数应用时按 0 处理；小核与 CCI 共用 VPROC2 电轨，实际电压由 VPROC2 决定。当前版本与验收方法见 [README.md](README.md)。1.7.0 以 1.0.0 为基线，加入每个非空组应用前接口预检、单次全局 25 秒重试，并将组顺序设为 GPU→CPU_B→CPU_L→CCI；运行逻辑和默认配置均按 OPP15→OPP0。CCI 接口未作目标设备实机验证，原 CPU/GPU 参数已验证的说明不延伸为 CCI 稳定性结论。

## 输入与分析边界

本项目由「天玑降压 v3.2」模块修改、重建而来，原模块作者为自由电子，本版署名为「自由电子（原模块）；随风二改」。输入为用户上传的「天玑降压.zip」。原附件只读，未修改。根据用户说明，G90T 的各 OPP 参数已经验证，本次仅改模块接口和配置组织，不开展电压探测、压测或实机安装。

- 原 ZIP SHA-256：`61802bd739e0c4f458576ffb18722d24ca71daa20d639d6512d5307911244d72`
- ZIP 共 11 项，其中 4 个目录项；解压后文件合计 149068 字节。
- `drop` 长 144416 字节，开头为 `dex\n035\0`，是 Dalvik DEX 035，不是 ELF。
- `drop` SHA-256：`0523af31bea1714305ed5b70fa2165a4741fa878c417425fd267b9853bc9cd38`

## 原版运行链

原 `service.sh` 只确定模块目录，然后执行：

```sh
dalvikvm -cp $MODDIR/drop Main $MODDIR
```

原 `drop.conf` 使用 `B`、`M`、`L`、`GPU` 四个整组键。原说明要求 0 至 −50，配置位于共享存储。此次未保留原整簇配置的数值范围，也未把整组数值自动扩散到所有 OPP。

DEX 的关键字符串使用 short 数组常量加 XOR 混淆。提取静态初始化方法中的数组写入后，复核得出以下内容；普通 `strings` 或直接搜索原始字节不能找到这些明文。

| 内容 | 数组起始索引 | XOR key |
| --- | ---: | ---: |
| `/proc/eem/EEM_DET_B/eem_offset` | 14 | `0x380` |
| `/proc/eem/EEM_DET_L/eem_offset` | 77 | `0x97a` |
| `/proc/eemg/EEMG_DET_GPU/eemg_offset` | 108 | `0x861` |
| module.prop 的 MD5 | 247 | `0x35a` |
| service.sh 的 MD5 | 290 | `0x483` |
| drop.conf 的 MD5 | 332 | `0x296` |

三个 MD5 分别为：

```text
4e6f4d658fa7e31aa6c5af2d995b27ae  module.prop
357b1216b76f9d27bd25102647bff336  service.sh
214a51e07ac97cc04902a9641b870612  drop.conf
```

它们与原包对应文件实算 MD5 相同。这说明原核心含有绑定文件内容的校验字符串；本次没有完整还原所有校验分支的触发条件，不据此声称某一种修改必然触发哪个校验结果。

DEX 字节偏移 32808 处的小端 32 位值为 60000，结合原模块说明和既有静态分析，对应固定一分钟等待。因此，只给新脚本再加一次延时会造成叠加；此次直接替换运行核心，原 DEX 不再随包发布或执行。

## 原安装链问题

原包带有 `install.sh`。原 update-binary 因此进入旧回调分支，随后调用 `print_modname`、`on_install`、`set_permissions`；所附 install.sh 却没有定义这些回调，只含顶层 unzip 命令。新版改为安装环境原生的 `install_module` 入口及 customize.sh，不再继续使用旧回调混合结构。

安装器只检查所需能力是否存在，不增加机型、BOOTMODE 或 Magisk 数字版本白名单。常规文件缺失、复制失败和权限设置失败仍明确报错。当前版本使用用户确定的新 ID `G90T_OPP_Undervolt`，仅升级同一新 ID 时保留该模块目录中的三份配置；不自动接管旧 ID 的模块或配置。

## G90T 接口依据

公开参考为小米官方内核仓库 MiCode/Xiaomi_Kernel_OpenSource 的 begonia-p-oss 分支，MT6785 EEM v2 驱动：[mtk_eem.c](https://github.com/MiCode/Xiaomi_Kernel_OpenSource/blob/begonia-p-oss/drivers/misc/mediatek/base/power/eem_v2/mt6785/mtk_eem.c)。本次已读取源代码，相关函数为 `eem_setmargin_proc_show`、`eem_setmargin_proc_write`、`eem_offset_proc_write` 和 `create_procfs`。

- create_procfs 在 `/proc/eem` 下为 detector 创建 `eem_offset` 和 `eem_setmargin`。
- setmargin 读回包含 `[Opp编号] aging margin:整数`，实际数量按 detector 的频率表遍历。
- `setopp 编号 整数` 给对应 `volt_aging` 表项赋值，然后请求驱动更新电压；不是给当前表项累加。
- `eem_offset` 则是独立的整组 offset，需与逐项 margin 分开处理。

本模块使用的节点：

```text
/proc/eem/EEM_DET_B/eem_setmargin
/proc/eem/EEM_DET_L/eem_setmargin
/proc/eem/EEM_DET_GPU/eem_setmargin
```

驱动提供的 `eem_offset` 是独立整组值；本版不读取或写入它，只操作 `eem_setmargin`。模块将配置整数原样作为目标 margin step 提交，不换算毫伏，不替用户推断已验证参数的正负方向。驱动自身的整数表示、钳位及返回结果仍由实际内核决定。公开源代码不等于已读取用户当前内核，也不代表对所有自定义内核作出兼容承诺。

## 重建后的行为

当前显示名称为「G90T降压」、版本 v1.8.5、versionCode 108005，作者署名为「随风二改」。配置目录为 `/data/adb/modules/G90T_OPP_Undervolt/`，单实例锁为 `/dev/.G90T_OPP_Undervolt-opp.lock`。切换旧 ID 前需先停用旧模块，避免同时调压。

1. `service.sh` 加载可读函数库，配置解析不使用 eval 或 source。
2. 存在负值时从服务入口开始计时，只等一次 module.conf 指定的 20–240 秒，默认 60。不额外等待启动完成属性。
3. 每个非空应用组写入前只检查该组 margin 接口；缺失时最多在整次服务中延迟 25 秒并复检一次。复检仍缺失就跳过该组写入；普通后续组仍可独立继续。
4. cpu.conf 与 gpu.conf 位于模块目录。模板各角色列 15→0；运行时按数值从大到小排序，忽略配置文件内行顺序。
5. 事务组依次为 GPU、CPU_B、CPU_L、CCI；每组读取一次 margin 快照，逐项提交负值绝对目标，再做一次完整表回读确认；全程保留全局 offset。
6. 若 module.conf 的温度补偿开关为 1，先按开关映射写入对应 detector 的 eem_debug=1，再对全部请求 detector 做一轮回读确认；结果只记录日志，不阻止 OPP margin 事务。
7. 组内失败尝试恢复原 margin。普通组恢复成功后继续后续组；恢复不完整停止剩余组。
8. 日志在服务开始时轮换：`/storage/emulated/0/降压日志.log` 移至 `.1`，旧 `.1` 替换；本次运行逐条追加，不使用内存缓存。轮换或单条写入失败后关闭文件日志、报错到标准错误，但不新增调压前置门槛，最终退出状态报告失败。日志与备份设置为 0600，但共享存储不属于秘密存储。
9. 保留单实例锁和管理器 disable/remove 标记处理，不设置循环抢写守护。

1.8.0 开始在规范化数值和检查重复键后过滤掉 0 和正整数。1.8.1 移除 `eem_offset` 读写与接口依赖；仅对负数目标操作逐档 margin，失败恢复也只处理曾尝试写入的 margin。1.8.2 将大核、小核、CCI、GPU 拆为独立事务组，并将逐 OPP 回读改为组级最终回读。1.8.3 增加四个温度补偿 detector 开关。1.8.4 将温度补偿写入和回读改为日志信息，不再作为 OPP 降压门禁。1.8.5 在已请求关闭温度补偿的域中，即使快照 margin 已匹配，也重新提交配置的负值 OPP 目标。

## 验收与交付范围

验收包含真实 shell 执行的模拟 EEM 接口集成测试、临时安装目录测试，以及 ZIP 成员、权限、CRC、SHA-256 和可重复构建检查。所有 EEM 硬件访问边界由临时 FIFO 驱动模型替代；安装器的绝对路径仅在临时测试副本中重定向。测试不会写入当前手机 `/proc/eem` 或 `/data/adb/modules`。

实际命令和结果记录在源码包的 verification.txt；最终包及成员 SHA-256 列于随附清单。原混淆 DEX、原 install.sh、其他工程文件、缓存和临时测试节点不进入交付包。
