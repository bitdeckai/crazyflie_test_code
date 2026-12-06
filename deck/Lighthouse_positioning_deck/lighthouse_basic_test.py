"""Lighthouse Positioning Deck 基础测试：读取基站角度帧和四路接收器脉冲宽度。

运行前：

    pip install cflib

PowerShell 示例：

    $env:CFLIB_URI = "radio://0/80/2M/E7E7E7E7E7"
    python .\deck\Lighthouse_positioning_deck\lighthouse_basic_test.py

说明：如果附近没有 Lighthouse 基站，frames/s 可能为 0。
sensor_widths 显示 S0–S3 在本秒内最后采样到的脉冲宽度。
sensor_changed 列出本秒内观察到宽度变化的通道；读数不变不代表没收到新脉冲。
脉冲宽度不能用于判断某个基站的角度帧是否包含四路有效数据。

数据判定参考：

正常判据：
- 有基站工作时 frames/s 持续大于 0。
- visible_base_stations 能稳定显示 1 个或多个基站编号。
- 轻微移动机体后，仍能持续收到角度帧。

异常判据：
- 明确有基站在工作，但 frames/s 长期为 0。
- 可见基站列表频繁丢失并长时间为 None。
- 稍微移动就完全无帧，提示视场、遮挡或同步问题。
"""

import logging
import time
from threading import Lock

import sys
from pathlib import Path

sys.path.insert(0, str(next(p for p in Path(__file__).resolve().parents if (p / 'cf_safe.py').exists())))
import cf_safe  # noqa: E402,F401
import cflib.crtp
from cflib.crazyflie import Crazyflie
from cflib.crazyflie.log import LogConfig
from cflib.crazyflie.syncCrazyflie import SyncCrazyflie
from cflib.localization.lighthouse_sweep_angle_reader import LighthouseSweepAngleReader
from cflib.utils import uri_helper


URI = uri_helper.uri_from_env(default='radio://0/80/2M/E7E7E7E7E7')
WIDTH_NAMES = tuple(f'lighthouse.width{i}' for i in range(4))

logging.basicConfig(level=logging.ERROR)


def main():
    cflib.crtp.init_drivers()

    with SyncCrazyflie(URI, cf=Crazyflie(rw_cache='./cache')) as scf:
        scf.wait_for_params()

        if 'bcLighthouse4' not in scf.cf.param.toc.toc.get('deck', {}):
            raise RuntimeError('缺少参数 deck.bcLighthouse4，请先升级 Crazyflie 固件。')
        if int(scf.cf.param.get_value('deck.bcLighthouse4')) == 0:
            raise RuntimeError('固件未识别到 Lighthouse Positioning Deck。')

        frame_counter = 0
        visible_bs = set()
        lock = Lock()
        last_widths = None
        widths_sampled = False
        changed_sensors = set()

        def on_sweep(base_station_id, _angles):
            nonlocal frame_counter
            with lock:
                frame_counter += 1
                visible_bs.add(base_station_id)

        def on_widths(_timestamp, data, _logconf):
            nonlocal last_widths, widths_sampled
            widths = tuple(data[name] for name in WIDTH_NAMES)
            with lock:
                if last_widths is not None:
                    changed_sensors.update(
                        i for i, (old, new) in enumerate(zip(last_widths, widths))
                        if new != 0 and new != old
                    )
                last_widths = widths
                widths_sampled = True

        width_log = None
        log_toc = scf.cf.log.toc
        missing = [name for name in WIDTH_NAMES if log_toc.get_element_by_complete_name(name) is None]
        if missing:
            print(f'接收器脉冲宽度不可用（固件缺少日志变量：{", ".join(missing)}）。')
        else:
            width_log = LogConfig(name='LH widths', period_in_ms=100)
            for name in WIDTH_NAMES:
                width_log.add_variable(name)
            width_log.data_received_cb.add_callback(on_widths)
            width_log.error_cb.add_callback(
                lambda _config, message: logging.error('Lighthouse 脉冲宽度日志失败：%s', message)
            )
            scf.cf.log.add_config(width_log)

        reader = LighthouseSweepAngleReader(scf.cf, on_sweep)
        reader.start()

        print('Lighthouse test started. Ctrl+C to stop.')
        try:
            if width_log is not None:
                width_log.start()
            while scf.is_link_open():
                time.sleep(1.0)
                with lock:
                    fps, frame_counter = frame_counter, 0
                    seen = ','.join(str(i + 1) for i in sorted(visible_bs)) or 'None'
                    visible_bs.clear()
                    widths = last_widths if widths_sampled else None
                    widths_sampled = False
                    changed = ','.join(f'S{i}' for i in sorted(changed_sensors)) or 'None'
                    changed_sensors.clear()

                line = f'frames/s={fps:3} | visible_base_stations={seen}'
                if width_log is not None:
                    if widths is None:
                        line += ' | sensor_widths=no_samples'
                    else:
                        values = ' '.join(f'S{i}={width}' for i, width in enumerate(widths))
                        line += f' | sensor_widths={values} | sensor_changed={changed}'
                print(line)
        except KeyboardInterrupt:
            print('\nTest stopped.')
        finally:
            reader.stop()
            if width_log is not None:
                width_log.delete()


if __name__ == '__main__':
    main()
