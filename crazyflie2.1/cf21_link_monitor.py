"""Ground-only link monitor. Run: python .\\crazyflie2.1\\cf21_link_monitor.py"""

import argparse
import csv
import logging
import math
import queue
import struct
import threading
import time
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import ttk

import sys
from pathlib import Path

sys.path.insert(0, str(next(p for p in Path(__file__).resolve().parents if (p / 'cf_safe.py').exists())))
import cf_safe  # noqa: E402,F401
import cflib.crtp
from cflib.crazyflie import Crazyflie
from cflib.crazyflie.link_statistics import ECHO_CHANNEL, PING_HEADER
from cflib.crazyflie.syncCrazyflie import SyncCrazyflie
from cflib.crtp.crtpstack import CRTPPort

from cf21_basic_health_check import resolve_uri


DEFAULT_OUTPUT_DIR = Path(__file__).resolve().parent


METRICS = {
    "link_quality": ("Link quality (retry-based)", "%"),
    "uplink_rssi": ("Uplink RSSI (raw cflib value)", ""),
    "uplink_rate": ("Uplink rate", "packets/s"),
    "downlink_rate": ("Downlink rate", "packets/s"),
    "uplink_congestion": ("Uplink congestion", "%"),
    "downlink_congestion": ("Downlink congestion", "%"),
    "latency": ("Round-trip latency P95", "ms"),
    "ping_loss_pct": ("Ping timeout / loss rate", "%"),
    "ping_sent": ("Pings sent", ""),
    "ping_received": ("Pings received in time", ""),
    "ping_timed_out": ("Pings timed out", ""),
    "ping_pending": ("Pings awaiting reply", ""),
    "ping_late": ("Late replies", ""),
}


class PingTracker:
    """Measure cflib's existing echo probes, without adding radio traffic."""

    def __init__(self, timeout):
        self.timeout = timeout
        self.pending = {}
        self.sent = 0
        self.received = 0
        self.timed_out = 0
        self.late = 0
        self.last_sent_token = None
        self.expired = {}
        self.early_replies = {}

    @staticmethod
    def token(packet):
        if packet.port != CRTPPort.LINKCTRL or packet.channel != ECHO_CHANNEL:
            return None
        if len(packet.data) != 9:
            return None
        header, timestamp = struct.unpack("<Bd", packet.data)
        if header != PING_HEADER or not math.isfinite(timestamp):
            return None
        return timestamp

    def expire(self, now):
        for token, sent_at in list(self.pending.items()):
            if now - sent_at >= self.timeout:
                del self.pending[token]
                self.expired[token] = sent_at
                self.timed_out += 1
        # Retain bounded history for late replies and callback scheduling races.
        for token, sent_at in list(self.expired.items()):
            if now - sent_at > self.timeout + 60:
                del self.expired[token]
        for token, received_at in list(self.early_replies.items()):
            if now - received_at > 60:
                del self.early_replies[token]

    def on_sent(self, token, now):
        self.expire(now)
        if token == self.last_sent_token:
            return
        self.last_sent_token = token
        self.sent += 1
        # The receive thread can run before packet_sent's callback is dispatched.
        if token in self.early_replies:
            del self.early_replies[token]
            self.received += 1
        else:
            self.pending[token] = now

    def on_received(self, token, now):
        self.expire(now)
        if token in self.pending:
            del self.pending[token]
            self.received += 1
        elif token in self.expired:
            sent_at = self.expired.pop(token)
            if now - sent_at < self.timeout:
                self.timed_out -= 1
                self.received += 1
            else:
                self.late += 1
        elif token != self.last_sent_token:
            self.early_replies[token] = now

    def snapshot(self, now):
        self.expire(now)
        completed = self.received + self.timed_out
        return {
            "ping_loss_pct": 100 * self.timed_out / completed if completed else None,
            "ping_sent": self.sent,
            "ping_received": self.received,
            "ping_timed_out": self.timed_out,
            "ping_pending": len(self.pending),
            "ping_late": self.late,
        }


def display_value(name, value):
    if value is None:
        return "--"
    if name.startswith("ping_") and name != "ping_loss_pct":
        return str(int(value))
    if name.endswith("_congestion"):
        value *= 100
    unit = METRICS[name][1]
    return f"{value:.2f} {unit}".strip()


PORT_NAMES = {
    value: name for name, value in vars(CRTPPort).items()
    if name.isupper() and isinstance(value, int)
}


def decode_crtp(direction, port, channel, data, cf=None):
    """Decode verified layouts only; retain raw bytes for other protocols."""
    reply = direction == "RX"
    if port == CRTPPort.LINKCTRL:
        if channel == 3 and not data:
            return "NULL / idle reply; no application payload"
        if channel == ECHO_CHANNEL:
            if len(data) == 9 and data[0] == PING_HEADER:
                token = struct.unpack("<Bd", data)[1]
                return f"PING {'echo reply' if reply else 'request'}; token/unix_s={token:.6f}; seq=none"
            return f"ECHO payload (not a cflib timestamp ping); data={data.hex(' ')}"
        if channel == 1:
            return f"Link service identity {'reply' if reply else 'request'}; data={data!r}"
    if port == CRTPPort.CONSOLE:
        return f"Console text={data.decode('utf-8', errors='backslashreplace')!r}"
    if port in (CRTPPort.PARAM, CRTPPort.LOGGING) and channel == 0:
        if not data:
            return "MALFORMED: missing TOC command"
        command = data[0]
        if command in (1, 3):
            if not reply:
                return f"TOC info request; version={'v2' if command == 3 else 'v1'}"
            size, fmt = (7, "<HI") if command == 3 else (6, "<BI")
            if len(data) < size:
                return "MALFORMED: truncated TOC info"
            count, crc = struct.unpack(fmt, data[1:size])
            return f"TOC info reply; items={count}; crc=0x{crc:08X}; extra={data[size:].hex(' ')}"
        if command in (0, 2):
            width = 2 if command == 2 else 1
            if len(data) < 1 + width:
                return "MALFORMED: missing TOC item ID"
            ident = int.from_bytes(data[1:1 + width], "little")
            text = f"TOC item {'reply' if reply else 'request'}; id={ident}"
            if reply:
                fields = data[2 + width:].split(b"\0")
                if len(data) < 2 + width or len(fields) < 3:
                    return "MALFORMED: truncated TOC item metadata/names"
                names = [field.decode("latin-1") for field in fields[:2]]
                text += f"; metadata=0x{data[1 + width]:02X}; name={'.'.join(names)}"
            return text
    if port == CRTPPort.PARAM and channel in (1, 2) and cf is not None:
        version = cf.platform.get_protocol_version()
        if version >= 0:
            width = 2 if version >= 4 else 1
            if len(data) < width:
                return "MALFORMED: missing parameter ID"
            ident = int.from_bytes(data[:width], "little")
            action = "read" if channel == 1 else "write"
            text = f"Parameter {action} {'reply' if reply else 'request'}; id={ident}"
            element = cf.param.toc.get_element_by_id(ident)
            if element is not None:
                text += f"; name={element.group}.{element.name}; type={element.ctype}"
                if (reply or channel == 2) and element.pytype:
                    if len(data[width:]) != struct.calcsize(element.pytype):
                        return text + "; MALFORMED: parameter value size mismatch"
                    text += f"; value={struct.unpack(element.pytype, data[width:])[0]}"
            return text + f"; value_hex={data[width:].hex(' ')}"
    if port == CRTPPort.LOGGING and channel == 1 and data:
        commands = {0: "create", 1: "append", 2: "delete", 3: "start",
                    4: "stop", 5: "reset", 6: "create_v2", 7: "append_v2"}
        text = f"Log block {commands.get(data[0], 'unknown')}; cmd={data[0]}"
        if len(data) > 1:
            text += f"; block_id={data[1]}"
        if reply and len(data) > 2:
            text += f"; status={data[2]}"
        elif not reply and data[0] == 3 and len(data) > 2:
            text += f"; period_ms={data[2] * 10}"
        return text + f"; extra_hex={data[3:].hex(' ')}"
    if port == CRTPPort.LOGGING and channel == 2:
        if len(data) < 4:
            return "MALFORMED: truncated log data"
        return (f"Log samples; block_id={data[0]}; firmware_time_ms="
                f"{int.from_bytes(data[1:4], 'little')}; values_hex={data[4:].hex(' ')}"
                "; value schema requires the corresponding log block configuration")
    if port == CRTPPort.PLATFORM and channel == 1 and data:
        if data[0] == 0:
            return (f"Protocol version={data[1]}" if reply and len(data) > 1
                    else "Protocol version request" if not reply else "MALFORMED: missing version")
        if data[0] == 1:
            return f"Firmware version {'reply' if reply else 'request'}; data={data[1:]!r}"
    if port == CRTPPort.COMMANDER and channel == 0:
        if len(data) != 14:
            return "MALFORMED: legacy setpoint requires 14 payload bytes"
        roll, pitch, yawrate, thrust = struct.unpack("<fffH", data)
        return f"Setpoint; roll={roll}; pitch={pitch}; yawrate={yawrate}; thrust={thrust}"
    return f"Undecoded {PORT_NAMES.get(port, 'UNKNOWN')} payload; data={data.hex(' ')}; seq=not inferred"


def monitor(uri, timeout, output_dir, stop, updates, duration=0, terminal_interval=2.0):
    events = queue.SimpleQueue()
    packets = queue.SimpleQueue()
    logger = logging.getLogger("cf21_link_monitor")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    handlers = []
    subscriptions = []
    tracker = PingTracker(timeout)
    packet_file = None
    packet_writer = None
    packet_id = 0
    cf = None
    counts = {"TX": 0, "RX": 0, "RX_idle": 0}
    samples = {}
    latest_statistics = None
    next_terminal = time.monotonic() + terminal_interval

    def terminal_report(now, final=False):
        nonlocal next_terminal
        if now < next_terminal and not final:
            return
        if latest_statistics is not None:
            logger.info("Statistics: %s", latest_statistics)
        logger.info("CRTP cumulative: TX=%d RX=%d (RX idle=%d). "
                    "Sampled output only; files retain every packet.",
                    counts["TX"], counts["RX"], counts["RX_idle"])
        for direction in ("TX", "RX"):
            if direction in samples:
                logger.info("Latest %s sample: %s", direction, samples[direction])
            else:
                logger.info("%s: no new non-idle packet in this interval", direction)
        samples.clear()
        next_terminal = now + terminal_interval

    def drain_packets():
        nonlocal packet_id
        for _ in range(500):
            if packets.empty():
                break
            direction, header, port, channel, data, timestamp = packets.get()
            packet_id += 1
            decoded = decode_crtp(direction, port, channel, data, cf)
            raw = bytes([header]) + data
            name = PORT_NAMES.get(port, "UNKNOWN")
            line = (f"#{packet_id:06d} {direction} hdr=0x{header:02X} port={port:X}/{name} "
                    f"ch={channel} bytes={len(raw)} payload={len(data)} "
                    f"HEX={raw.hex(' ').upper()} | {decoded} | safelink_seq=not visible")
            packet_writer.writerow([packet_id, timestamp, direction, f"{header:02X}",
                                    port, name, channel, len(raw), len(data),
                                    raw.hex(' ').upper(), decoded, "not visible"])
            logger.info(line, extra={"detail_only": True})
            counts[direction] += 1
            idle = port == CRTPPort.LINKCTRL and channel == 3 and not data
            if direction == "RX" and idle:
                counts["RX_idle"] += 1
            if not idle:
                samples[direction] = line
                updates.put(("packet", (timestamp, direction, line)))
        updates.put(("packet_counts", dict(counts)))
        if packet_file is not None:
            packet_file.flush()

    def subscribe(caller, callback):
        caller.add_callback(callback)
        subscriptions.append((caller, callback))

    def packet_callback(kind):
        def callback(packet):
            timestamp = time.time()
            packets.put(("TX" if kind == "sent" else "RX", packet.header,
                         packet.port, packet.channel, bytes(packet.data), timestamp))
            token = tracker.token(packet)
            if token is not None:
                events.put((kind, token, time.monotonic(), timestamp))
        return callback

    def metric_callback(name):
        def callback(value):
            events.put((name, float(value), time.monotonic(), time.time()))
        return callback

    try:
        output_dir.mkdir(parents=True, exist_ok=True)
        stem = datetime.now().strftime("link_stats_%Y%m%d_%H%M%S_%f")
        csv_path = output_dir / f"{stem}.csv"
        log_path = output_dir / f"{stem}.log"
        packet_path = output_dir / f"{stem}_packets.csv"
        handlers.append(logging.StreamHandler())
        handlers[0].addFilter(lambda record: not getattr(record, "detail_only", False))
        handlers.append(logging.FileHandler(log_path, encoding="utf-8"))
        for handler in handlers:
            handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
            logger.addHandler(handler)
        logger.info("Connecting to %s; timeout=%.2fs; CSV=%s; LOG=%s",
                    uri, timeout, csv_path.resolve(), log_path.resolve())
        updates.put(("status", "Connecting..."))
        packet_file = packet_path.open("w", newline="", encoding="utf-8")
        packet_writer = csv.writer(packet_file)
        packet_writer.writerow(["capture_id", "time", "direction", "header_hex", "port",
                                "port_name", "channel", "crtp_bytes", "payload_bytes",
                                "crtp_hex", "decoded", "safelink_seq"])
        updates.put(("paths", f"CSV: {csv_path.resolve()}\nLog: {log_path.resolve()}\n"
                    f"Packets: {packet_path.resolve()}"))
        logger.info("CRTP capture=%s; TX is library submission, not RF delivery. "
                    "Driver polling/retries and SafeLink seq are not captured.", packet_path.resolve())
        cflib.crtp.init_drivers()
        cf = Crazyflie(rw_cache="./cache")
        if not hasattr(cf, "link_statistics"):
            raise RuntimeError("This cflib lacks link_statistics. Upgrade cflib.")
        subscribe(cf.packet_sent, packet_callback("sent"))
        subscribe(cf.packet_received, packet_callback("received"))
        subscribe(cf.connection_lost,
                  lambda uri, message: events.put(("lost", message, time.monotonic(), time.time())))
        stats = cf.link_statistics
        for name in METRICS:
            if name.startswith("ping_"):
                continue
            caller = getattr(stats, f"{name}_updated", None)
            if caller is None:
                logger.warning("Unsupported cflib metric: %s", name)
            else:
                subscribe(caller, metric_callback(name))

        with csv_path.open("w", newline="", encoding="utf-8") as file:
            writer = csv.writer(file)
            writer.writerow(["time", "metric", "value"])
            with SyncCrazyflie(uri, cf=cf):
                logger.info("Connected. Ground-only monitoring; no motor commands.")
                updates.put(("status", "Connected"))
                started = time.monotonic()
                next_report = started
                latest = {}
                last_updated = {}

                def report(now):
                    nonlocal latest_statistics
                    values = {
                        name: value if now - last_updated[name] < 3 else None
                        for name, value in latest.items()
                    }
                    values.update(tracker.snapshot(now))
                    timestamp = time.time()
                    for name in values:
                        if name.startswith("ping_"):
                            writer.writerow([timestamp, name, values[name]])
                    file.flush()
                    updates.put(("metrics", values))
                    line = " | ".join(
                        f"{name}={display_value(name, values.get(name))}" for name in METRICS
                    )
                    latest_statistics = line
                    logger.info(line, extra={"detail_only": True})
                    updates.put(("log", line))

                while not stop.is_set():
                    drain_packets()
                    terminal_report(time.monotonic())
                    try:
                        kind, value, observed, timestamp = events.get(timeout=0.05)
                    except queue.Empty:
                        pass
                    else:
                        if kind == "lost":
                            raise ConnectionError(f"Connection lost: {value}")
                        if kind == "sent":
                            tracker.on_sent(value, observed)
                        elif kind == "received":
                            tracker.on_received(value, observed)
                        else:
                            latest[kind] = value
                            last_updated[kind] = observed
                            writer.writerow([timestamp, kind, value])
                    # Drain queued observations before expiring probes at wall-clock now.
                    if not events.empty():
                        continue
                    now = time.monotonic()
                    if now >= next_report:
                        report(now)
                        next_report = now + 1
                    if duration and now - started >= duration:
                        stop.set()
                report(time.monotonic())
        logger.info("Monitoring stopped; pending pings are not counted as lost.")
        updates.put(("status", "Stopped"))
    except Exception as error:
        if handlers:
            logger.exception("Monitoring failed")
        else:
            logging.exception("Cannot initialize link monitor")
        updates.put(("status", f"Error: {error}"))
        updates.put(("log", f"ERROR: {error}"))
    finally:
        for caller, callback in subscriptions:
            caller.remove_callback(callback)
        if packet_file is not None:
            try:
                while not packets.empty():
                    drain_packets()
                terminal_report(time.monotonic(), final=True)
            except (OSError, ValueError, struct.error):
                logger.exception("Cannot finalize CRTP packet capture")
                updates.put(("status", "Error: cannot finalize CRTP packet capture; see log"))
            finally:
                packet_file.close()
        for handler in handlers:
            logger.removeHandler(handler)
            handler.close()
        updates.put(("done", None))


class MonitorWindow:
    def __init__(self, root, args):
        self.root = root
        self.args = args
        self.worker = None
        self.stop = threading.Event()
        self.updates = queue.SimpleQueue()
        self.closing = False
        root.title("Crazyflie | Link Monitor")
        root.geometry("1100x900")
        root.minsize(960, 840)
        root.configure(background="#eef2f7")
        style = ttk.Style(root)
        style.theme_use("clam")
        style.configure(".", font=("Segoe UI", 10))
        style.configure("Dashboard.TFrame", background="#eef2f7")
        style.configure("Card.TFrame", background="#ffffff")
        style.configure("Card.TLabel", background="#ffffff", foreground="#25324b")
        style.configure("Muted.TLabel", background="#ffffff", foreground="#64748b")
        style.configure("Title.TLabel", background="#eef2f7", foreground="#17243b",
                        font=("Segoe UI", 20, "bold"))
        style.configure("Subtitle.TLabel", background="#eef2f7", foreground="#64748b")
        style.configure("Section.TLabel", background="#ffffff", foreground="#25324b",
                        font=("Segoe UI", 11, "bold"))
        style.configure("Value.TLabel", background="#ffffff", foreground="#25324b",
                        font=("Segoe UI", 10, "bold"))
        style.configure("Hero.TLabel", background="#ffffff", foreground="#2563eb",
                        font=("Segoe UI", 22, "bold"))
        style.configure("Status.TLabel", background="#eef2f7", foreground="#64748b",
                        font=("Segoe UI", 11, "bold"))
        style.configure("TEntry", padding=8, fieldbackground="#f8fafc")
        style.configure("TButton", padding=(16, 8))
        style.configure("Start.TButton", background="#2563eb", foreground="#ffffff")
        style.map("Start.TButton", background=[("disabled", "#dbe3ef"),
                                              ("active", "#1d4ed8")],
                  foreground=[("disabled", "#94a3b8")])
        panel = ttk.Frame(root, padding=16, style="Dashboard.TFrame")
        panel.pack(fill="both", expand=True)
        panel.columnconfigure(0, weight=1)
        panel.rowconfigure(5, weight=1)
        heading = ttk.Frame(panel, style="Dashboard.TFrame")
        heading.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        ttk.Label(heading, text="Crazyflie Link Monitor", style="Title.TLabel").pack(anchor="w")
        ttk.Label(heading, text="LIVE TELEMETRY  /  GROUND TEST  /  NO MOTOR COMMANDS",
                  style="Subtitle.TLabel").pack(anchor="w", pady=(4, 0))

        controls = ttk.Frame(panel, padding=12, style="Card.TFrame")
        controls.grid(row=1, column=0, sticky="ew", pady=(0, 10))
        controls.columnconfigure(0, weight=1)
        self.uri = tk.StringVar(value=resolve_uri(args.uri))
        self.timeout = tk.StringVar(value=str(args.ping_timeout))
        ttk.Label(controls, text="RADIO URI", style="Muted.TLabel").grid(
            row=0, column=0, sticky="w", pady=(0, 6))
        self.uri_entry = ttk.Entry(controls, textvariable=self.uri, width=48)
        self.uri_entry.grid(row=1, column=0, sticky="ew", padx=(0, 16))
        ttk.Label(controls, text="TIMEOUT (s)", style="Muted.TLabel").grid(
            row=0, column=1, sticky="w", pady=(0, 6))
        self.timeout_entry = ttk.Entry(controls, textvariable=self.timeout, width=8)
        self.timeout_entry.grid(row=1, column=1, padx=(0, 16))
        self.start_button = ttk.Button(controls, text="Start monitoring", command=self.start,
                                       style="Start.TButton")
        self.start_button.grid(row=1, column=2, padx=(0, 8))
        self.stop_button = ttk.Button(controls, text="Stop", command=self.stop_monitor,
                                      state="disabled")
        self.stop_button.grid(row=1, column=3)
        self.status = tk.StringVar(value="Ready")
        self.status_label = ttk.Label(heading, textvariable=self.status, style="Status.TLabel",
                                     wraplength=980)
        self.status_label.pack(anchor="w", pady=(8, 0))
        self.values = {name: tk.StringVar(value="--") for name in METRICS}
        heroes = ttk.Frame(panel, style="Dashboard.TFrame")
        heroes.grid(row=2, column=0, sticky="ew", pady=(0, 10))
        for column, (name, title, caption) in enumerate([
            ("link_quality", "LINK QUALITY", "Retry-based score"),
            ("ping_loss_pct", "PING LOSS", "End-to-end timeout rate"),
            ("latency", "LATENCY P95", "Round-trip, rolling window"),
        ]):
            heroes.columnconfigure(column, weight=1, uniform="hero")
            card = ttk.Frame(heroes, padding=12, style="Card.TFrame")
            card.grid(row=0, column=column, sticky="nsew",
                      padx=(0 if column == 0 else 7, 0 if column == 2 else 7))
            ttk.Label(card, text=title, style="Muted.TLabel").pack(anchor="w")
            ttk.Label(card, textvariable=self.values[name], style="Hero.TLabel").pack(
                anchor="w", pady=(4, 2))
            ttk.Label(card, text=caption, style="Muted.TLabel").pack(anchor="w")

        details = ttk.Frame(panel, style="Dashboard.TFrame")
        details.grid(row=3, column=0, sticky="ew")
        groups = [
            ("RADIO TRAFFIC", [
                ("uplink_rate", "Uplink"), ("downlink_rate", "Downlink"),
                ("uplink_congestion", "Uplink congestion"),
                ("downlink_congestion", "Downlink congestion"), ("uplink_rssi", "RSSI (raw)"),
            ]),
            ("PING COUNTERS", [
                ("ping_sent", "Sent"), ("ping_received", "Received in time"),
                ("ping_timed_out", "Timed out"), ("ping_pending", "Awaiting reply"),
                ("ping_late", "Late replies"),
            ]),
        ]
        for column, (title, metrics) in enumerate(groups):
            details.columnconfigure(column, weight=1, uniform="detail")
            card = ttk.Frame(details, padding=12, style="Card.TFrame")
            card.grid(row=0, column=column, sticky="nsew",
                      padx=(0, 7) if column == 0 else (7, 0))
            card.columnconfigure(0, weight=1)
            ttk.Label(card, text=title, style="Section.TLabel").grid(
                row=0, column=0, columnspan=2, sticky="w", pady=(0, 6))
            for row, (name, label) in enumerate(metrics, start=1):
                ttk.Label(card, text=label, style="Muted.TLabel").grid(
                    row=row, column=0, sticky="w", pady=1)
                ttk.Label(card, textvariable=self.values[name], style="Value.TLabel").grid(
                    row=row, column=1, sticky="e", padx=(12, 0), pady=1)
        ttk.Label(
            panel,
            text="Loss = timed out / completed pings (not RF loss). Pending excluded; late replies stay lost."
                 "   -- = unavailable / stale.",
            style="Subtitle.TLabel", wraplength=1000,
        ).grid(row=4, column=0, sticky="w", pady=12)

        log_panel = ttk.Frame(panel, padding=14, style="Card.TFrame")
        log_panel.grid(row=5, column=0, sticky="nsew")
        log_panel.columnconfigure(0, weight=1)
        log_panel.rowconfigure(1, weight=1)
        ttk.Label(log_panel, text="LIVE LOG", style="Section.TLabel").grid(
            row=0, column=0, sticky="w", pady=(0, 10))
        self.autoscroll = tk.BooleanVar(value=True)
        ttk.Checkbutton(log_panel, text="Auto-scroll", variable=self.autoscroll).grid(
            row=0, column=1, sticky="e", pady=(0, 10))
        notebook = ttk.Notebook(log_panel)
        notebook.grid(row=1, column=0, columnspan=2, sticky="nsew")
        log_body = ttk.Frame(notebook, style="Card.TFrame")
        notebook.add(log_body, text="Statistics")
        log_body.columnconfigure(0, weight=1)
        log_body.rowconfigure(0, weight=1)
        self.log = tk.Text(log_body, height=7, wrap="none", state="disabled",
                           background="#152238", foreground="#cbd5e1",
                           font=("Consolas", 10), relief="flat", padx=12, pady=10,
                           selectbackground="#2563eb")
        self.log.grid(row=0, column=0, sticky="nsew")
        vertical = ttk.Scrollbar(log_body, orient="vertical", command=self.log.yview)
        vertical.grid(row=0, column=1, sticky="ns")
        horizontal = ttk.Scrollbar(log_body, orient="horizontal", command=self.log.xview)
        horizontal.grid(row=1, column=0, sticky="ew")
        self.log.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
        self.log.tag_configure("error", foreground="#fca5a5")
        packet_body = ttk.Frame(notebook, style="Card.TFrame")
        notebook.add(packet_body, text="CRTP TX / RX")
        packet_body.columnconfigure(0, weight=1)
        packet_body.rowconfigure(1, weight=1)
        self.packet_counts = tk.StringVar(value="TX: 0   RX: 0   RX idle: 0 (hidden here; saved to files)")
        ttk.Label(packet_body, textvariable=self.packet_counts,
                  style="Muted.TLabel", wraplength=850).grid(row=0, column=0, sticky="w", pady=4)
        self.packet_log = tk.Text(packet_body, height=5, wrap="none", state="disabled",
                                  background="#152238", foreground="#cbd5e1",
                                  font=("Consolas", 10), relief="flat", padx=10, pady=8)
        self.packet_log.grid(row=1, column=0, sticky="nsew")
        packet_vertical = ttk.Scrollbar(packet_body, command=self.packet_log.yview)
        packet_vertical.grid(row=1, column=1, sticky="ns")
        packet_horizontal = ttk.Scrollbar(packet_body, orient="horizontal",
                                          command=self.packet_log.xview)
        packet_horizontal.grid(row=2, column=0, sticky="ew")
        self.packet_log.configure(yscrollcommand=packet_vertical.set,
                                  xscrollcommand=packet_horizontal.set)
        self.packet_log.tag_configure("TX", foreground="#93c5fd")
        self.packet_log.tag_configure("RX", foreground="#86efac")
        self.paths = tk.StringVar(value=f"Logs: {Path(args.output_dir).resolve()}")
        self.paths_label = ttk.Label(panel, textvariable=self.paths, style="Subtitle.TLabel",
                                     wraplength=1000)
        self.paths_label.grid(row=6, column=0, sticky="ew", pady=(10, 0))
        panel.bind("<Configure>", self.resize_labels)
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.after(100, self.poll)

    def resize_labels(self, event):
        self.paths_label.configure(wraplength=max(200, event.width - 44))
        self.status_label.configure(wraplength=max(200, event.width - 44))

    def set_status(self, text):
        self.status.set(text)
        color = "#16a34a" if text == "Connected" else "#64748b"
        if text.startswith("Error:"):
            color = "#dc2626"
        elif text.startswith(("Connecting", "Stopping")):
            color = "#b45309"
        self.status_label.configure(foreground=color)

    def start(self):
        try:
            timeout = positive_float(self.timeout.get())
            uri = self.uri.get().strip()
            if not uri.startswith("radio://"):
                raise ValueError("Enter a radio:// URI.")
        except (ValueError, argparse.ArgumentTypeError) as error:
            self.set_status(f"Error: {error}")
            return
        for value in self.values.values():
            value.set("--")
        self.packet_counts.set("TX: 0   RX: 0   RX idle: 0 (hidden here; saved to files)")
        self.packet_log.configure(state="normal")
        self.packet_log.delete("1.0", "end")
        self.packet_log.configure(state="disabled")
        self.stop.clear()
        self.start_button.configure(state="disabled")
        self.stop_button.configure(state="normal")
        self.uri_entry.configure(state="disabled")
        self.timeout_entry.configure(state="disabled")
        self.worker = threading.Thread(
            target=monitor,
            args=(uri, timeout, Path(self.args.output_dir), self.stop, self.updates, self.args.duration),
            kwargs={"terminal_interval": self.args.terminal_interval},
            name="link-monitor",
        )
        self.worker.start()

    def stop_monitor(self):
        self.stop.set()
        self.set_status("Stopping; waiting for radio connection/cleanup...")
        self.stop_button.configure(state="disabled")

    def close(self):
        self.closing = True
        self.stop_monitor()

    def poll(self):
        for _ in range(300):
            if self.updates.empty():
                break
            kind, value = self.updates.get()
            if kind == "metrics":
                for name, variable in self.values.items():
                    variable.set(display_value(name, value.get(name)))
            elif kind == "status":
                self.set_status(value)
            elif kind == "paths":
                self.paths.set(value)
            elif kind == "packet_counts":
                self.packet_counts.set(
                    f"TX: {value['TX']}   RX: {value['RX']}   RX idle: {value['RX_idle']} "
                    "(hidden here; saved to files). Local # is not protocol seq."
                )
            elif kind == "packet":
                timestamp, direction, line = value
                self.packet_log.configure(state="normal")
                self.packet_log.insert("end", datetime.fromtimestamp(timestamp).strftime("%H:%M:%S.%f")[:-3]
                                       + "  " + line + "\n", (direction,))
                lines = int(self.packet_log.index("end-1c").split(".")[0]) - 1
                if lines > 1000:
                    self.packet_log.delete("1.0", f"{lines - 999}.0")
                if self.autoscroll.get():
                    self.packet_log.see("end")
                self.packet_log.configure(state="disabled")
            elif kind == "log":
                self.log.configure(state="normal")
                self.log.insert("end", datetime.now().strftime("%H:%M:%S  ") + value + "\n",
                                ("error",) if value.startswith("ERROR:") else ())
                lines = int(self.log.index("end-1c").split(".")[0]) - 1
                if lines > 200:
                    self.log.delete("1.0", f"{lines - 199}.0")
                if self.autoscroll.get():
                    self.log.see("end")
                self.log.configure(state="disabled")
        running = self.worker is not None and self.worker.is_alive()
        if self.closing and not running and self.updates.empty():
            self.root.destroy()
            return
        if not running and not self.closing and self.updates.empty():
            self.start_button.configure(state="normal")
            self.stop_button.configure(state="disabled")
            self.uri_entry.configure(state="normal")
            self.timeout_entry.configure(state="normal")
        self.root.after(100, self.poll)


def positive_float(value):
    number = float(value)
    if not math.isfinite(number) or number <= 0:
        raise argparse.ArgumentTypeError("Value must be finite and greater than zero.")
    return number


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--uri", help="Override CFLIB_URI_CF21 / CFLIB_URI")
    parser.add_argument("--ping-timeout", type=positive_float, default=1.0)
    parser.add_argument("--duration", type=positive_float, default=0,
                        help="Stop after this many connected seconds (default: unlimited)")
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR),
                        help="CSV/log directory (default: this script's directory)")
    parser.add_argument("--terminal-interval", type=positive_float, default=2.0,
                        help="Seconds between terminal TX/RX summaries (default: 2)")
    args = parser.parse_args()
    root = tk.Tk()
    MonitorWindow(root, args)
    root.mainloop()


if __name__ == "__main__":
    main()
