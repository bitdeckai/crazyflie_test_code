# crazyflie_test_code

Crazyflie Deck 的基础测试脚本集合（以地面连通性与数据读取为主，不包含起飞控制）。

## 快速开始

1. 安装依赖

```powershell
pip install cflib
```

2. 设置连接 URI（按你的 Crazyradio 配置修改）

```powershell
$env:CFLIB_URI = "radio://0/80/2M/E7E7E7E7E7"
```

如果不做修改也可以，默认就是 radio://0/80/2M/E7E7E7E7E7

如果地址或者信道被修改了，可以修改成如下：

```powershell
$env:CFLIB_URI = "radio://0/80/2M/E7E7E7E701"
```

也可以直接修改python脚本

3. 进入 deck 目录文档按需运行脚本

- 见 `deck/README.md`
- deck 日志示例在 `deck/README.md` 的“各脚本测试日志示例”章节

## Crazyflie 集群地面测试

见 [swarm/README.md](./swarm/README.md)：并行连接多台 Crazyflie，读取各机电压和位置估计，不解锁电机。

## Crazyradio 基础测试

已提供脚本：

- `crazyradioPA/crazyradioPA_health_check.py`（放在 PA 目录下的入口）
- `crazyradio2.0/crazyradio2_0_health_check.py`（放在 2.0 目录下的入口）

用途：

- 扫描本机可见的 Crazyradio（如 `radio0`、`radio1`）
- 按地址探测飞控是否可达
- 可选验证指定 URI 的端到端连通

地址规则：

- 默认地址：`E7E7E7E7E7`
- 多飞控分配：`E7E7E7E701`、`E7E7E7E702`

PowerShell 示例：

```powershell
# 基础扫描
python .\crazyradioPA\crazyradioPA_health_check.py
python .\crazyradio2.0\crazyradio2_0_health_check.py

# 你有 2 个 radio 时，要求至少识别 2 个 dongle
python .\crazyradioPA\crazyradioPA_health_check.py --expect-radios 2

# 同时验证两个 URI（radio0 和 radio1）
python .\crazyradio2.0\crazyradio2_0_health_check.py --expect-radios 2 --verify-uri radio://0/80/2M/E7E7E7E701 --verify-uri radio://1/80/2M/E7E7E7E702
```

## 飞行器本体基础测试（不解锁电机，不起飞）

你创建的三个机体目录都已提供基础测试脚本：

- `crazyflie2.1/cf21_basic_health_check.py`
- `crazyflie2.1_brushless/cf21_brushless_basic_health_check.py`
- `crazyflie_bot/cf_bot_basic_health_check.py`

每个脚本都支持两种指定连接地址的方式：

1. 通过专用环境变量（推荐）
2. 通过 `--uri` 参数临时指定

两个 Crazyradio 的 URI 写法示例：

- Radio 0: `radio://0/80/2M/E7E7E7E7E7`
- Radio 1: `radio://1/80/2M/E7E7E7E7E7`

多个飞控地址分配规则：

- 默认地址统一使用：`E7E7E7E7E7`
- 多飞控时从以下地址开始分配：
	- 第 1 台：`E7E7E7E701`
	- 第 2 台：`E7E7E7E702`

PowerShell 示例：

```powershell
# Crazyflie 2.1（Radio 0）
$env:CFLIB_URI_CF21 = "radio://0/80/2M/E7E7E7E7E7"
python .\crazyflie2.1\cf21_basic_health_check.py

# Crazyflie 2.1 Brushless（Radio 1）
$env:CFLIB_URI_CF21_BRUSHLESS = "radio://1/80/2M/E7E7E7E702"
python .\crazyflie2.1_brushless\cf21_brushless_basic_health_check.py

# Crazyflie Bot（通过 --uri 临时指定 Radio 0）
python .\crazyflie_bot\cf_bot_basic_health_check.py --uri radio://0/80/2M/E7E7E7E701
```

日志会优先输出：

- 电源状态：`pm.vbat`、`pm.batteryLevel`、`pm.state`
- 姿态状态：`stabilizer.roll`、`stabilizer.pitch`、`stabilizer.yaw`
- 位置估计：`stateEstimate.x`、`stateEstimate.y`、`stateEstimate.z`
- 已识别 deck 标志：`deck.bc*`

## 链路质量实时监控（窗口 + 终端日志）

```powershell
python .\crazyflie2.1\cf21_link_monitor.py
# 自定义地址、Ping 超时及自动停止时间（连接成功后计时）
python .\crazyflie2.1\cf21_link_monitor.py --uri radio://0/80/2M/E7E7E7E701 --ping-timeout 1 --duration 60
```

窗口打开后点击 **Start** 连接，点击 **Stop** 断开并保存日志。支持
`CFLIB_URI_CF21` / `CFLIB_URI` 环境变量；不发送解锁、电机或起飞指令。
使用 Python 自带的 Tkinter，不需要额外界面依赖；cflib 需支持 `link_statistics`。

- 显示链路质量、原始 RSSI、上下行包速率、拥塞比例和往返延迟 P95。
- 丢包指标是 **端到端 Ping 超时率**：超时数 /（按时回复数 + 超时数）。
  利用 cflib 自带的约 10 Hz Echo，不额外发送探测包；默认超时 1 秒。
  待回复包不计入分母，晚到回复单独计数、不撤销超时判定。
  晚到回复保留超时后 60 秒的识别窗口，避免长时间运行时历史无限增长。
- 此指标包含无线重传、排队和响应延迟的影响，不等于底层射频丢包率；
  cflib 的链路质量是重传评分，不能通过 `100 - quality` 得出丢包率。
- 不支持、尚无数据或超过 3 秒未更新的原生指标显示 `--`，不会伪造为零。
- 界面采用卡片仪表盘，突出链路质量、Ping 超时率和 P95 延迟；分组显示
  无线统计及整数 Ping 计数。日志支持横纵滚动、自动滚动开关和错误高亮。
- 窗口每秒更新统计，终端按汇总间隔打印；默认直接在脚本所在的 `crazyflie2.1` 目录下
  按时间生成独立 `.csv` 和 `.log`，不受启动时工作目录影响，也不创建 `link_logs`。
  可用 `--output-dir` 更改目录。CSV 使用 `time,metric,value` 三列，保存原生
  回调值（拥塞为 0–1）及每秒累计 Ping 计数；时间为 Unix 秒。
- 关闭窗口会等待连接线程完成并清理。连接失败/断线会在窗口及日志中显示错误；
  需要重新点击 Start 连接，不会自动重连。
- **CRTP TX / RX** 页显示每个应用层包的时间、方向、本地抓包编号、头部、
  端口/通道、包含 1 字节头部的长度、payload 长度、完整 HEX 与字段解析。
  TX 蓝色、RX 绿色；窗口保留最近 1000 个非空闲包，`.log` 保存完整明细，
  同目录另存 `*_packets.csv`。连接初始化期间的包在连接返回后统一解析，
  连接失败时也会保存已捕获的包。
- 终端默认每 2 秒打印累计 TX/RX 数量，并各显示一条该间隔内的最新非空闲包
  样例（没有时明确提示），避免 RX 刷屏；`--terminal-interval 5` 可改为 5 秒。
  不降低收发频率，文件仍保留所有包。界面显示 TX/RX 累计计数及 RX 空闲数，
  `LINKCTRL/ch=3`、零 payload 的空闲回复不逐条显示，但照常保存。
- 解析 cflib Ping 时间戳（请求/回显使用相同 token）、Console 文本、
  参数/日志 TOC 命令与条目、参数读写的 ID/名称/类型/值（有 TOC 时）、
  日志块控制、日志数据块 ID/24-bit 时间戳、平台版本、旧式姿态 setpoint。
  未支持的协议保持原始 HEX 并标为 Undecoded；日志采样值需要对应块配置，
  不猜测类型。格式不完整时标为 MALFORMED。
- CRTP 没有通用 seq；本地 `#` 只是观察顺序，Ping token 是时间戳。
  SafeLink 上/下行各 1-bit 序号由无线驱动修改头部，应用层回调中不可可靠获取，
  因而标为 `not visible`。这里的 HEX 是 cflib 层数据，不是空中抓包；
  TX 表示交给驱动，不保证已收到。驱动生成的 TX 空包与无线重传不经过 TX 回调；
  当前 cflib 会将部分空闲 ACK payload 交给 RX 回调，因此 RX 数量可能远高于 TX。
  这不代表单向通信或 TX 丢失，也不能由两者数量差推导丢包率。

语法编译检查（无需连接飞行器）：

```powershell
python -m py_compile .\crazyflie2.1\cf21_link_monitor.py
```

## 说明

- 每个 deck 脚本顶部都包含“数据判定参考”，并使用更正式术语：
	- 正常判据
	- 异常判据
- 这些脚本用于快速检查 Deck 是否被识别、参数/日志是否正常，不会主动解锁电机。
