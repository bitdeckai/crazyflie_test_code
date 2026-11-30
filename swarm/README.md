# Crazyflie 集群地面测试

使用 `cflib` 的 `Swarm` 并行连接至少两台 Crazyflie，每台读取一帧电池电压和位置估计后断开。脚本不解锁电机、不起飞，也不要求安装 Loco Deck。

在仓库根目录运行（URI 替换成实际配置）：

```powershell
pip install cflib
python .\swarm\swarm_basic_test.py --uri radio://0/80/2M/E7E7E7E701 --uri radio://0/80/2M/E7E7E7E702
```

上例是一个 Crazyradio（`radio://0`）连接两台使用不同地址的 Crazyflie。若第二台用另一只 Crazyradio，按实际配置将第二个 URI 改为 `radio://1/...`。增加设备时继续追加 `--uri`。

示例输出：

```text
Connected to 2 Crazyflies. Reading telemetry...
radio://0/80/2M/E7E7E7E701 | vbat=4.05 V | x=0.010 m | y=-0.005 m | z=0.000 m
radio://0/80/2M/E7E7E7E702 | vbat=3.98 V | x=0.004 m | y=0.013 m | z=0.002 m
```

每台均成功连接并返回遥测，测试才会打印结果。如果某台缺少日志变量，或启动日志后 5 秒未收到数据，异常会指出对应的 URI。坐标是各机报告的估计值；收到坐标不代表定位有效，也不代表各机使用同一坐标系。
