# deck 测试脚本

先安装官方库：

```powershell
pip install cflib
```

建议先设置 URI：

```powershell
$env:CFLIB_URI = "radio://0/80/2M/E7E7E7E7E7"
```

说明：各脚本文件顶部都带有“数据判定参考”，统一使用“正常判据 / 异常判据”术语。

## 测试命令与先看日志信息

| 脚本 | 测试命令 | 先看日志信息 |
|---|---|---|
| 通用识别 | `python .\deck\detect_attached_decks.py` | `Detected Decks` 列表；`deck.bc*` 对应 Deck 是否为 1 |
| Multi-ranger | `python .\deck\Multiranger_deck\multiranger_print_distance.py` | `Front/Back/Left/Right/Up/Down` 6 向距离 |
| Flow Deck v2 | `python .\deck\Flow_deck_v2\flow_print_data.py` | `deltaX`、`deltaY`、`squal`、`down` |
| LED-ring | `python .\deck\LED_ring_deck\led_ring_basic_test.py` | `Set ring.effect = ...` 与 `Restored ring.effect = ...` |
| Color LED | `python .\deck\Color_LED_deck\color_led_basic_test.py` | `deckTemp`、`throttlePct`、`ledCurR/G/B/W` |
| Micro SD | `python .\deck\Micro_SD_card_deck\micro_sd_basic_test.py` | `usd.canLog`、`usd.logging`、`spiWrBps/spiReBps/fatWrBps` |
| Active Marker | `python .\deck\Active_marker_deck\active_marker_basic_test.py` | `activeMarker.mode`、`i2cOk`、`btSns`、恢复日志 |
| Motion Capture Marker | `python .\deck\Motion_capture_marker_deck\motion_capture_marker_basic_test.py` | `activeMarker.mode = 3`、`i2cOk`、`btSns` |
| Loco Positioning | `python .\deck\Loco_positioning_deck\loco_basic_test.py` | `deck.bcLoco`、`loco.mode`、TWR 距离或 TDoA 距离差（视固件支持） |
| Lighthouse Positioning | `python .\deck\Lighthouse_positioning_deck\lighthouse_basic_test.py` | `frames/s`、`visible_base_stations`、`sensor_widths`、`sensor_changed` |
| BigQuad | `python .\deck\BigQuad_deck\bigquad_basic_test.py` | `BigQuad deck detected`、`V/I/P` 电源监测日志 |
| Buzzer | `python .\deck\Buzzer_deck\buzzer_basic_test.py` | `Buzzer Deck detected` |
| Qi 1.2 Charger | `python .\deck\Qi_1_2_charger_deck\qi_1_2_charger_basic_test.py` | `deck.*` 标志输出与供电行为 |
| Prototyping | `python .\deck\Prototyping_deck\prototyping_basic_test.py` | `deck.*` 标志输出与自定义外设响应 |
| Breakout | `python .\deck\Breakout_deck\breakout_basic_test.py` | `deck.*` 标志输出与外接器件响应 |

## 各脚本测试日志示例

### 1) 通用识别：detect_attached_decks.py

```text
Detected Decks:
	- Flow Deck v2 (deck.bcFlow2)
	- Multi-ranger Deck (deck.bcMultiRanger)
	- LED-ring Deck (deck.bcLedRing)
```

### 2) Multi-ranger：multiranger_print_distance.py

```text
Multi-ranger test started. Ctrl+C to stop.
Front:  1.24 m | Back:  2.05 m | Left:  0.86 m | Right:  0.91 m | Up:  2.03 m | Down:  0.12 m
Front:  1.22 m | Back:  2.05 m | Left:  0.85 m | Right:  0.90 m | Up:  2.03 m | Down:  0.12 m
```

### 3) Flow Deck v2：flow_print_data.py

```text
Flow Deck v2 test started. Ctrl+C to stop.
deltaX:      1 | deltaY:     -1 | squal:  72 | down: 0.118 m
deltaX:      0 | deltaY:      1 | squal:  75 | down: 0.119 m
```

### 4) LED-ring：led_ring_basic_test.py

```text
Original ring.effect = 0
Set ring.effect = 1
Set ring.effect = 2
Set ring.effect = 7
Restored ring.effect = 0
```

### 5) Color LED：color_led_basic_test.py

```text
Detected: colorLedTop
Set WRGB: 0x00FF0000
Set WRGB: 0x0000FF00
colorLedTop: T=35 C, throttle=0%, I(mA)=R:11 G:0 B:0 W:0
Color restored to original values.
```

### 6) Micro SD：micro_sd_basic_test.py

```text
usd.canLog = 1
original usd.logging = 0
Set usd.logging = 1
spiWrBps=   2048 | spiReBps=    320 | fatWrBps=    896
Restored usd.logging = 0
```

### 7) Active Marker：active_marker_basic_test.py

```text
Original activeMarker.mode = 0
Set activeMarker.mode = 0
Set activeMarker.mode = 1
Set activeMarker.mode = 2
Set activeMarker.mode = 3
i2cOk=1 | btSns=0
Restored activeMarker.mode = 0
```

### 8) Motion Capture Marker：motion_capture_marker_basic_test.py

```text
Set activeMarker.mode = 3 (Qualisys mode)
i2cOk=1 | btSns=0
i2cOk=1 | btSns=1
Restored activeMarker.mode = 0
```

### 9) Loco Positioning：loco_basic_test.py

```text
deck.bcLoco=1
Loco test started. Ctrl+C to stop.
mode=1 | ranging.state=3 | A0=2.41 m | A1=3.08 m | A2=N/A | A3=N/A | A4=N/A | A5=N/A | A6=N/A | A7=N/A
```

`deck.bcLoco=1` 只表示固件已识别到 Deck。脚本根据实际运行模式选择输出，不修改模式，也不解锁电机。多个日志包收到后合并到同一行，包内读数不保证严格同步。

- **TWR (`mode=1`)**：`A0`、`A1` 等是固件 `ranging.distanceN` 报告的直接距离（米）。值无效或 `ranging.state` 位掩码未标记该锚点时显示 `N/A`；缺少位掩码时无法判断读数是否过期。
- **TDoA2 (`mode=2`)**：例如 `delta(A0,A1)=-0.42 m`，保留 `tdoa2.d0-1` 等日志的正负号，只显示固件提供的锚点对。
- **TDoA3 (`mode=3`)**：`tdoaEngine.tdoa` 提供一个锚点对的距离差；编号取自启动时读取的 `tdoaEngine.logId` 和 `tdoaEngine.logOthrId`。测试期间若修改这两个参数，请重启脚本。

距离和距离差日志可能保留上一次读数。若当前模式没有可用的测距日志，脚本会提示，不会用坐标估算代替。

### 10) Lighthouse Positioning：lighthouse_basic_test.py

```text
Lighthouse test started. Ctrl+C to stop.
frames/s= 58 | visible_base_stations=2,3 | sensor_widths=S0=120 S1=118 S2=124 S3=119 | sensor_changed=S0,S1,S2,S3
```

`visible_base_stations` 是基站编号，`S0`–`S3` 才是 Deck 上的接收器。
`sensor_widths` 是本秒最后采样到的四路脉冲宽度；`sensor_changed` 列出观察到读数变为非零新值的通道。
宽度是固件保留的最后读数，不变不等于没收到新脉冲，也不能据此判断某个基站的四路角度均有效。
`no_samples` 表示本秒未收到宽度日志；若固件不提供 `lighthouse.width0`–`width3`，脚本会提示并继续显示基站统计。

### 11) BigQuad：bigquad_basic_test.py

```text
BigQuad deck detected.
Power monitor test started. Ctrl+C to stop.
V=15080 mV | I=220 mA | P=3317 mW
V=15076 mV | I=218 mA | P=3286 mW
```

### 12) Buzzer：buzzer_basic_test.py

```text
Buzzer Deck detected.
提示：蜂鸣器的开关控制由固件内部模块使用，未暴露通用参数。
```

### 13) Qi 1.2 Charger：qi_1_2_charger_basic_test.py

```text
Connected. Current deck.* flags:
	deck.bcFlow2 = 1
	deck.bcMultiRanger = 1
	... (按当前安装 Deck 而变化)
Qi Deck 无专用 host 参数时，可通过硬件指示灯/供电行为做人工验证。
```

### 14) Prototyping：prototyping_basic_test.py

```text
Connected. Current deck.* flags:
	deck.bcFlow2 = 1
	deck.bcLedRing = 1
	... (按当前安装 Deck 而变化)
Prototyping Deck 的功能取决于你自定义电路，需按应用自行写测试项。
```

### 15) Breakout：breakout_basic_test.py

```text
Connected. Current deck.* flags:
	deck.bcLoco = 1
	deck.bcUSD = 0
	... (按当前安装 Deck 而变化)
Breakout Deck 的功能取决于外接器件，需按你的硬件连线写专项测试。
```

说明：以上是示例日志，实际数值会随固件版本、环境、传感器视场和供电状态变化。

## 可选：语法快速校验

```powershell
python -m compileall .\deck
```
