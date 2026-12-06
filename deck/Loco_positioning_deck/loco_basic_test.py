"""Loco Positioning Deck 基础测试：打印 TWR 距离或 TDoA 距离差。

运行前：

    pip install cflib

PowerShell 示例：

    $env:CFLIB_URI = "radio://0/80/2M/E7E7E7E7E7"
    python .\deck\Loco_positioning_deck\loco_basic_test.py

说明：脚本只读取数据，不切换模式或解锁电机。请先配置锚点和
Crazyflie，使其使用相同的测距模式。
测距结果按列对齐，无效值显示为 N/A。

数据判定参考：

正常判据：
- 启动时 deck.bcLoco 非 0，表示固件已识别到 Deck。
- loco.mode 稳定在 1、2 或 3（对应 TWR、TDoA2、TDoA3）。
- 若固件提供 ranging.state，有锚点时应为非 0，且随可见锚点变化。

异常判据：
- deck.bcLoco 为 0，表示固件未识别到 Deck。
- loco.mode 长时间不在 1 到 3。
- 已确认有锚点，但固件提供的 ranging.state 长期为 0。
"""

import logging
from math import isfinite

import sys
from pathlib import Path

sys.path.insert(0, str(next(p for p in Path(__file__).resolve().parents if (p / 'cf_safe.py').exists())))
import cf_safe  # noqa: E402,F401
import cflib.crtp
from cflib.crazyflie import Crazyflie
from cflib.crazyflie.log import LogConfig
from cflib.crazyflie.syncCrazyflie import SyncCrazyflie
from cflib.crazyflie.syncLogger import SyncLogger
from cflib.utils import uri_helper


URI = uri_helper.uri_from_env(default='radio://0/80/2M/E7E7E7E7E7')
TWR_MODE = 1
TDOA2_MODE = 2
TDOA3_MODE = 3
RANGE_VARIABLES = tuple(f'ranging.distance{anchor}' for anchor in range(8))
TDOA2_VARIABLES = {f'tdoa2.d{a}-{(a + 1) % 8}': (a, (a + 1) % 8) for a in range(8)}
TDOA3_VARIABLE = 'tdoaEngine.tdoa'
MODE_VARIABLES = {
    TWR_MODE: RANGE_VARIABLES,
    TDOA2_MODE: tuple(TDOA2_VARIABLES),
    TDOA3_MODE: (TDOA3_VARIABLE,),
}

logging.basicConfig(level=logging.ERROR)


def build_log_configs(toc):
    has_state = toc.get_element_by_complete_name('ranging.state') is not None
    status = LogConfig(name='LocoStatus', period_in_ms=1000)
    status.add_variable('loco.mode')
    if has_state:
        status.add_variable('ranging.state')
    configs = [status]
    log_modes = {}
    for mode, names in MODE_VARIABLES.items():
        available = [name for name in names if toc.get_element_by_complete_name(name) is not None]
        # Five float values, uint8 mode and optional uint16 state fit in a 26-byte log payload.
        for offset in range(0, len(available), 5):
            config = LogConfig(name=f'Loco{mode}-{offset // 5 + 1}', period_in_ms=200)
            config.add_variable('loco.mode')
            if has_state and mode == TWR_MODE:
                config.add_variable('ranging.state')
            for name in available[offset:offset + 5]:
                config.add_variable(name)
            configs.append(config)
            log_modes[config.name] = mode
    return configs, log_modes


def read_tdoa3_pair(param):
    names = param.toc.toc.get('tdoaEngine', {})
    if 'logId' in names and 'logOthrId' in names:
        return (int(param.get_value('tdoaEngine.logId')), int(param.get_value('tdoaEngine.logOthrId')))
    return None


def format_sample(data, tdoa3_pair=None):
    mode = data['loco.mode']
    state = data.get('ranging.state')
    fields = [f'mode={mode}']
    if state is not None:
        fields.append(f'ranging.state={state:3d}')
    if mode == TWR_MODE:
        for anchor, name in enumerate(RANGE_VARIABLES):
            if name in data:
                distance = data[name]
                available = isfinite(distance) and distance > 0 and (state is None or state & (1 << anchor))
                value = f'{distance:.2f} m' if available else 'N/A'
                fields.append(f'A{anchor}={value:>7}')
    elif mode == TDOA2_MODE:
        for name, (a, b) in TDOA2_VARIABLES.items():
            if name in data:
                delta = data[name]
                value = f'{delta:+.2f} m' if isfinite(delta) else 'N/A'
                fields.append(f'delta(A{a},A{b})={value:>8}')
    elif mode == TDOA3_MODE and TDOA3_VARIABLE in data:
        delta = data[TDOA3_VARIABLE]
        value = f'{delta:+.2f} m' if isfinite(delta) else 'N/A'
        label = f'delta(A{tdoa3_pair[0]},A{tdoa3_pair[1]})' if tdoa3_pair else TDOA3_VARIABLE
        fields.append(f'{label}={value:>8}')
    return ' | '.join(fields)


def main():
    cflib.crtp.init_drivers()

    with SyncCrazyflie(URI, cf=Crazyflie(rw_cache='./cache')) as scf:
        scf.wait_for_params()

        if 'bcLoco' not in scf.cf.param.toc.toc.get('deck', {}):
            raise RuntimeError('缺少参数 deck.bcLoco，请先升级 Crazyflie 固件。')
        deck_detected = int(scf.cf.param.get_value('deck.bcLoco'))
        if deck_detected == 0:
            raise RuntimeError('固件未识别到 Loco Positioning Deck。')

        log_configs, log_modes = build_log_configs(scf.cf.log.toc)
        supported_modes = set(log_modes.values())
        tdoa3_pair = read_tdoa3_pair(scf.cf.param) if TDOA3_MODE in supported_modes else None
        print(f'deck.bcLoco={deck_detected}')
        if TWR_MODE in supported_modes and scf.cf.log.toc.get_element_by_complete_name('ranging.state') is None:
            print('固件未提供 ranging.state；无法判断 TWR 距离是否已过期。')
        if TDOA3_MODE in supported_modes and tdoa3_pair is None:
            print('固件未提供 TDoA3 锚点对参数；仅显示距离差，不标注锚点编号。')
        print('Loco test started. Ctrl+C to stop.')

        try:
            active_mode = None
            pending = {}
            with SyncLogger(scf, log_configs) as logger:
                for _, data, config in logger:
                    mode = data['loco.mode']
                    if mode != active_mode:
                        pending.clear()
                        active_mode = mode
                    log_mode = log_modes.get(config.name)
                    if log_mode is None and mode not in supported_modes:
                        names = MODE_VARIABLES.get(mode)
                        message = f'固件未提供此模式的测距日志 ({names[0]} 等)' if names else '尚无活动测距模式'
                        print(f'{format_sample(data)} | {message}')
                    elif log_mode == mode:
                        if config.name in pending:
                            pending.clear()
                        pending[config.name] = data
                        if len(pending) == list(log_modes.values()).count(mode):
                            combined = {}
                            for block in pending.values():
                                combined.update(block)
                            print(format_sample(combined, tdoa3_pair))
                            pending.clear()
        except KeyboardInterrupt:
            print('\nTest stopped.')
        except KeyError as error:
            raise RuntimeError(
                f'日志变量 {error} 不在 TOC 中，请检查固件版本。'
            ) from error


if __name__ == '__main__':
    main()
