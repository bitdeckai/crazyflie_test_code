"""Make cflib's blocking sync helpers time out instead of hanging.

Import this module once, before using SyncCrazyflie or SyncLogger:

    import cf_safe  # noqa: F401

Patched behavior:
- SyncCrazyflie.open_link / wait_for_params / close_link give up after a timeout.
- SyncLogger iteration ends (with a warning) when no log data arrives for a while.
- All waits are sliced so Ctrl+C works on Windows.
"""

import os
import sys
import time
from queue import Empty

from cflib.crazyflie.syncCrazyflie import SyncCrazyflie
from cflib.crazyflie.syncLogger import SyncLogger

CONNECT_TIMEOUT = float(os.environ.get('CF_CONNECT_TIMEOUT', 15))
PARAMS_TIMEOUT = float(os.environ.get('CF_PARAMS_TIMEOUT', 30))
DISCONNECT_TIMEOUT = float(os.environ.get('CF_DISCONNECT_TIMEOUT', 3))
LOG_STALL_TIMEOUT = float(os.environ.get('CF_LOG_STALL_TIMEOUT', 5))
_SLICE = 0.2


def _wait(event, timeout):
    deadline = time.monotonic() + timeout
    while not event.is_set():
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        event.wait(min(_SLICE, remaining))
    return True


def _open_link(self):
    from threading import Event

    if self.is_link_open():
        raise Exception('Link already open')

    self._add_callbacks()
    self._connect_event = Event()
    self._params_updated_event.clear()
    self.cf.open_link(self._link_uri)
    connected = _wait(self._connect_event, CONNECT_TIMEOUT)
    self._connect_event = None

    if not connected or not self._is_link_open:
        message = self._error_message if connected else f'Connection to {self._link_uri} timed out after {CONNECT_TIMEOUT:g} s'
        self._remove_callbacks()
        self._params_updated_event.clear()
        try:
            self.cf.close_link()
        except Exception:
            pass
        raise TimeoutError(message) if not connected else Exception(message)


def _wait_for_params(self):
    if not _wait(self._params_updated_event, PARAMS_TIMEOUT):
        raise TimeoutError(f'Parameter download timed out after {PARAMS_TIMEOUT:g} s')


def _close_link(self):
    from threading import Event

    if self.is_link_open():
        self._disconnect_event = Event()
        try:
            self.cf.close_link()
            _wait(self._disconnect_event, DISCONNECT_TIMEOUT)
        finally:
            self._disconnect_event = None
            self._params_updated_event.clear()


def _next(self):
    if not self._is_connected:
        raise StopIteration

    last_data = time.monotonic()
    while True:
        try:
            data = self._queue.get(timeout=_SLICE)
        except Empty:
            if not self._is_connected:
                raise StopIteration
            if time.monotonic() - last_data > LOG_STALL_TIMEOUT:
                print(
                    f'[cf_safe] No log data for {LOG_STALL_TIMEOUT:g} s; sensor or link stalled, stopping.',
                    file=sys.stderr,
                    flush=True,
                )
                raise StopIteration
            continue

        if data == self.DISCONNECT_EVENT:
            raise StopIteration
        return data


SyncCrazyflie.open_link = _open_link
SyncCrazyflie.wait_for_params = _wait_for_params
SyncCrazyflie.close_link = _close_link
SyncLogger.__next__ = _next
