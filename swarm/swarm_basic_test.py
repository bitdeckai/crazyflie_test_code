# -*- coding: utf-8 -*-
#
#     ||          ____  _ __
#  +------+      / __ )(_) /_______________ _____  ___
#  | 0xBC |     / __  / / __/ ___/ ___/ __ `/_  / / _ \
#  +------+    / /_/ / / /_/ /__/ /  / /_/ / / /_/  __/
#   ||  ||    /_____/_/\__/\___/_/   \__,_/ /___/\___/
#
#  Copyright (C) 2019 Bitcraze AB
#
#  This program is free software; you can redistribute it and/or
#  modify it under the terms of the GNU General Public License
#  as published by the Free Software Foundation; either version 2
#  of the License, or (at your option) any later version.
#
#  This program is distributed in the hope that it will be useful,
#  but WITHOUT ANY WARRANTY; without even the implied warranty of
#  MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#  GNU General Public License for more details.
# You should have received a copy of the GNU General Public License
# along with this program. If not, see <https://www.gnu.org/licenses/>.
"""
Simple example of a swarm using the High level commander.

The swarm takes off and flies a synchronous square shape before landing.
The trajectories are relative to the starting positions and the Crazyflies can
be at any position on the floor when the script is started.

This example is intended to work with any absolute positioning system.
It aims at documenting how to use the High Level Commander together with
the Swarm class.

The estimator check aborts before arming if its variance does not stabilize
within 30 seconds after variance logging starts.
"""
import time
from collections import deque
from math import isfinite
from queue import Empty, SimpleQueue

import sys
from pathlib import Path

sys.path.insert(0, str(next(p for p in Path(__file__).resolve().parents if (p / 'cf_safe.py').exists())))
import cf_safe  # noqa: E402,F401
import cflib.crtp
from cflib.crazyflie.log import LogConfig
from cflib.crazyflie.swarm import CachedCfFactory
from cflib.crazyflie.swarm import Swarm


ESTIMATOR_TIMEOUT = 30
VARIANCE_NAMES = ('kalman.varPX', 'kalman.varPY', 'kalman.varPZ')


def reset_estimator(scf):
    cf = scf.cf
    uri = cf.link_uri
    log = LogConfig(name='Kalman Variance', period_in_ms=500)
    for name in VARIANCE_NAMES:
        if cf.log.toc.get_element_by_complete_name(name) is None:
            raise RuntimeError(f'[{uri}] Missing estimator log variable: {name}')
        log.add_variable(name, 'float')

    samples = SimpleQueue()
    log.data_received_cb.add_callback(
        lambda _, data, __: samples.put(tuple(data[name] for name in VARIANCE_NAMES))
    )
    log.error_cb.add_callback(lambda _, message: samples.put(RuntimeError(f'[{uri}] {message}')))
    cf.log.add_config(log)
    history = deque(maxlen=10)
    count = 0
    try:
        cf.param.set_value('kalman.resetEstimation', '1')
        time.sleep(0.1)
        cf.param.set_value('kalman.resetEstimation', '0')
        log.start()
        deadline = time.monotonic() + ESTIMATOR_TIMEOUT
        print(f'[{uri}] Waiting up to {ESTIMATOR_TIMEOUT} s for stable Kalman variance', flush=True)
        while (remaining := deadline - time.monotonic()) > 0:
            try:
                sample = samples.get(timeout=remaining)
            except Empty:
                break
            if isinstance(sample, RuntimeError):
                raise sample
            count += 1
            if not all(map(isfinite, sample)):
                history.clear()
                continue
            history.append(sample)
            if len(history) == history.maxlen and all(
                max(values) - min(values) < 0.001 for values in zip(*history)
            ):
                print(f'[{uri}] Kalman variance stable', flush=True)
                return
        detail = f'{count} variance samples, not stable' if count else 'no variance telemetry received'
        raise TimeoutError(f'[{uri}] Estimator check timed out: {detail}; arming skipped')
    finally:
        log.delete()


def activate_mellinger_controller(scf, use_mellinger):
    controller = 1
    if use_mellinger:
        controller = 2
    print(f'[{scf.cf.link_uri}] Setting stabilizer.controller={controller}', flush=True)
    scf.cf.param.set_value('stabilizer.controller', controller)


def arm(scf):
    print(f'[{scf.cf.link_uri}] Requesting arming; waiting 1 s (no status check)', flush=True)
    scf.cf.platform.send_arming_request(True)
    time.sleep(1.0)


def run_shared_sequence(scf):
    activate_mellinger_controller(scf, False)

    box_size = 0.4
    flight_time = 2

    commander = scf.cf.high_level_commander

    print(f'[{scf.cf.link_uri}] Sending takeoff: target 0.4 m, duration 1 s; waiting 3 s', flush=True)
    commander.takeoff(0.4,1)
    time.sleep(3)

    # commander.go_to(box_size, 0, 0, 0, flight_time, relative=True)
    # time.sleep(flight_time)

    # commander.go_to(0, box_size, 0, 0, flight_time, relative=True)
    # time.sleep(flight_time)

    # commander.go_to(-box_size, 0, 0, 0, flight_time, relative=True)
    # time.sleep(flight_time)

    # commander.go_to(0, -box_size, 0, 0, flight_time, relative=True)
    # time.sleep(flight_time)

    print(f'[{scf.cf.link_uri}] Sending land: target 0.0 m, duration 1 s; waiting 2 s', flush=True)
    commander.land(0.0, 1)
    time.sleep(2)

    print(f'[{scf.cf.link_uri}] Sending stop command', flush=True)
    commander.stop()


uris = {
    'radio://0/80/2M/E7E7E7E7E7',
    # 'radio://0/80/2M/E7E7E7E701',
    # 'radio://0/80/2M/E7E7E7E702',
    # 'radio://0/80/2M/E7E7E7E703',
    # 'radio://0/80/2M/E7E7E7E704',
    # Add more URIs if you want more copters in the swarm
    # URIs in a swarm using the same radio must also be on the same channel
}

if __name__ == '__main__':
    print('[swarm] Initializing radio drivers', flush=True)
    cflib.crtp.init_drivers()
    factory = CachedCfFactory(rw_cache='./cache')
    print(f'[swarm] Connecting: {", ".join(sorted(uris))}', flush=True)
    with Swarm(uris, factory=factory) as swarm:
        print('[swarm] Resetting position estimators', flush=True)
        swarm.parallel_safe(reset_estimator)
        swarm.parallel_safe(arm)
        swarm.parallel_safe(run_shared_sequence)
        print('[swarm] Closing radio links', flush=True)
