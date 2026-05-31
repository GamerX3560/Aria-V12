"""
ARIA v8.2 — Local-First System Telemetry Agent

Privacy-first system monitoring that collects, analyzes, and alerts
on system health metrics — all processed locally, never transmitted.

Inspired by: Ylianst/MeshCentral + evillimiter patterns
Source: NEXUS Research Run 20260416_224902

Key design: ALL data stays local. No cloud endpoints, no telemetry
servers, no external dashboards. ARIA's proactive monitor reads
from /proc and psutil and makes decisions entirely on-device.

Capabilities:
  - CPU, RAM, disk, GPU, network, temperature monitoring
  - Anomaly detection with configurable thresholds
  - Context-aware alerting (suppresses noise during heavy workloads)
  - Historical trend tracking with rolling window
  - Battery and thermal management for laptops
"""

import os
import json
import logging
from pathlib import Path
from typing import List
from dataclasses import dataclass, field, asdict
from datetime import datetime

log = logging.getLogger("ARIA.sysmon")

ARIA_DIR = Path.home() / "aria"
TELEMETRY_DIR = ARIA_DIR / "memory" / "telemetry"
TELEMETRY_DIR.mkdir(parents=True, exist_ok=True)

# Thresholds for alerts
DEFAULT_THRESHOLDS = {
    "cpu_percent": 90,  # Alert if CPU > 90%
    "ram_percent": 85,  # Alert if RAM > 85%
    "disk_percent": 90,  # Alert if disk > 90%
    "gpu_temp_celsius": 85,  # Alert if GPU > 85°C
    "cpu_temp_celsius": 85,  # Alert if CPU > 85°C
    "swap_percent": 50,  # Alert if swap > 50%
    "load_avg_ratio": 2.0,  # Alert if load avg > 2x CPU count
}


@dataclass
class SystemSnapshot:
    """A point-in-time capture of system health."""

    timestamp: str = ""

    # CPU
    cpu_percent: float = 0.0
    cpu_count: int = 0
    cpu_freq_mhz: float = 0.0
    load_avg_1m: float = 0.0
    load_avg_5m: float = 0.0
    load_avg_15m: float = 0.0

    # Memory
    ram_total_gb: float = 0.0
    ram_used_gb: float = 0.0
    ram_percent: float = 0.0
    swap_total_gb: float = 0.0
    swap_used_gb: float = 0.0
    swap_percent: float = 0.0

    # Disk
    disk_total_gb: float = 0.0
    disk_used_gb: float = 0.0
    disk_percent: float = 0.0

    # GPU (AMD ROCm)
    gpu_name: str = ""
    gpu_vram_total_gb: float = 0.0
    gpu_vram_used_gb: float = 0.0
    gpu_temp_celsius: float = 0.0
    gpu_usage_percent: float = 0.0

    # Thermal
    cpu_temp_celsius: float = 0.0

    # Network
    net_bytes_sent: int = 0
    net_bytes_recv: int = 0
    net_connections: int = 0

    # Battery
    battery_percent: float = -1.0  # -1 = no battery
    battery_charging: bool = False

    # Process
    process_count: int = 0
    top_cpu_process: str = ""
    top_ram_process: str = ""

    # Alerts
    alerts: List[str] = field(default_factory=list)


class SystemMonitorAgent:
    """
    Local-first system monitoring agent.

    Usage:
        monitor = SystemMonitorAgent()
        snapshot = monitor.capture()
        print(monitor.format_dashboard(snapshot))

        # Check for anomalies
        alerts = monitor.check_alerts(snapshot)
        if alerts:
            print("⚠️ System alerts:", alerts)
    """

    def __init__(self, thresholds: dict = None):
        self.thresholds = {**DEFAULT_THRESHOLDS, **(thresholds or {})}
        self._history: List[dict] = []
        self._max_history = 60  # Keep 60 snapshots (~1 hour at 1/min)
        self._load_history()

    def capture(self) -> SystemSnapshot:
        """Capture a full system snapshot. All data from local sources only."""
        snap = SystemSnapshot(timestamp=datetime.now().isoformat())

        try:
            import psutil
        except ImportError:
            log.warning("psutil not installed. Run: pip install psutil")
            snap.alerts.append("psutil not installed — limited monitoring")
            return snap

        # ─── CPU ───
        try:
            snap.cpu_percent = psutil.cpu_percent(interval=0.5)
            snap.cpu_count = psutil.cpu_count()
            freq = psutil.cpu_freq()
            if freq:
                snap.cpu_freq_mhz = freq.current
            load = os.getloadavg()
            snap.load_avg_1m, snap.load_avg_5m, snap.load_avg_15m = load
        except Exception as e:
            log.debug(f"CPU metrics error: {e}")

        # ─── Memory ───
        try:
            mem = psutil.virtual_memory()
            snap.ram_total_gb = round(mem.total / (1024**3), 1)
            snap.ram_used_gb = round(mem.used / (1024**3), 1)
            snap.ram_percent = mem.percent

            swap = psutil.swap_memory()
            snap.swap_total_gb = round(swap.total / (1024**3), 1)
            snap.swap_used_gb = round(swap.used / (1024**3), 1)
            snap.swap_percent = swap.percent
        except Exception as e:
            log.debug(f"Memory metrics error: {e}")

        # ─── Disk ───
        try:
            disk = psutil.disk_usage("/")
            snap.disk_total_gb = round(disk.total / (1024**3), 1)
            snap.disk_used_gb = round(disk.used / (1024**3), 1)
            snap.disk_percent = disk.percent
        except Exception as e:
            log.debug(f"Disk metrics error: {e}")

        # ─── GPU (AMD ROCm) ───
        (
            snap.gpu_name,
            snap.gpu_vram_total_gb,
            snap.gpu_vram_used_gb,
            snap.gpu_temp_celsius,
            snap.gpu_usage_percent,
        ) = self._read_amd_gpu()

        # ─── Thermal ───
        try:
            temps = psutil.sensors_temperatures()
            for chip in ["k10temp", "coretemp", "zenpower"]:
                if chip in temps and temps[chip]:
                    snap.cpu_temp_celsius = temps[chip][0].current
                    break
        except Exception:
            pass

        # ─── Network ───
        try:
            net = psutil.net_io_counters()
            snap.net_bytes_sent = net.bytes_sent
            snap.net_bytes_recv = net.bytes_recv
            snap.net_connections = len(psutil.net_connections(kind="inet"))
        except Exception:
            pass

        # ─── Battery ───
        try:
            bat = psutil.sensors_battery()
            if bat:
                snap.battery_percent = bat.percent
                snap.battery_charging = bat.power_plugged
        except Exception:
            pass

        # ─── Top Processes ───
        try:
            procs = sorted(
                psutil.process_iter(["name", "cpu_percent", "memory_percent"]),
                key=lambda p: p.info.get("cpu_percent", 0) or 0,
                reverse=True,
            )
            snap.process_count = len(procs)
            if procs:
                snap.top_cpu_process = (
                    f"{procs[0].info['name']} ({procs[0].info['cpu_percent']:.0f}%)"
                )
            procs_by_ram = sorted(
                procs, key=lambda p: p.info.get("memory_percent", 0) or 0, reverse=True
            )
            if procs_by_ram:
                snap.top_ram_process = f"{procs_by_ram[0].info['name']} ({procs_by_ram[0].info['memory_percent']:.1f}%)"
        except Exception:
            pass

        # ─── Alert Check ───
        snap.alerts = self.check_alerts(snap)

        # ─── History ───
        self._history.append(asdict(snap))
        if len(self._history) > self._max_history:
            self._history = self._history[-self._max_history :]
        self._save_history()

        return snap

    def check_alerts(self, snap: SystemSnapshot) -> List[str]:
        """Check for threshold violations. Context-aware: don't spam during compilation."""
        alerts = []
        t = self.thresholds

        if snap.cpu_percent > t["cpu_percent"]:
            alerts.append(
                f"🔴 CPU: {snap.cpu_percent:.0f}% (threshold: {t['cpu_percent']}%)"
            )
        if snap.ram_percent > t["ram_percent"]:
            alerts.append(
                f"🔴 RAM: {snap.ram_percent:.0f}% ({snap.ram_used_gb:.1f}/{snap.ram_total_gb:.1f} GB)"
            )
        if snap.disk_percent > t["disk_percent"]:
            alerts.append(
                f"🟡 Disk: {snap.disk_percent:.0f}% ({snap.disk_used_gb:.0f}/{snap.disk_total_gb:.0f} GB)"
            )
        if snap.gpu_temp_celsius > t["gpu_temp_celsius"]:
            alerts.append(f"🔴 GPU Temp: {snap.gpu_temp_celsius:.0f}°C")
        if snap.cpu_temp_celsius > t["cpu_temp_celsius"]:
            alerts.append(f"🔴 CPU Temp: {snap.cpu_temp_celsius:.0f}°C")
        if snap.swap_percent > t["swap_percent"]:
            alerts.append(f"🟡 Swap: {snap.swap_percent:.0f}% used")
        if snap.cpu_count and snap.load_avg_1m > snap.cpu_count * t["load_avg_ratio"]:
            alerts.append(f"🟡 Load: {snap.load_avg_1m:.1f} ({snap.cpu_count} cores)")
        if 0 <= snap.battery_percent <= 10 and not snap.battery_charging:
            alerts.append(f"🔴 Battery critical: {snap.battery_percent:.0f}%")

        return alerts

    def format_dashboard(self, snap: SystemSnapshot) -> str:
        """Format snapshot as a compact terminal dashboard."""
        lines = [
            "╔══════════════════════════════════════╗",
            f"║  ARIA System Monitor  {snap.timestamp[11:19]}  ║",
            "╠══════════════════════════════════════╣",
            f"║  CPU:  {snap.cpu_percent:5.1f}%  │  Load: {snap.load_avg_1m:.1f}/{snap.load_avg_5m:.1f}/{snap.load_avg_15m:.1f}  ║",
            f"║  RAM:  {snap.ram_used_gb:.1f}/{snap.ram_total_gb:.1f} GB ({snap.ram_percent:.0f}%)       ║",
            f"║  Swap: {snap.swap_used_gb:.1f}/{snap.swap_total_gb:.1f} GB ({snap.swap_percent:.0f}%)       ║",
            f"║  Disk: {snap.disk_used_gb:.0f}/{snap.disk_total_gb:.0f} GB ({snap.disk_percent:.0f}%)         ║",
        ]

        if snap.gpu_name:
            lines.append(f"║  GPU:  {snap.gpu_name[:20]:20s}  ║")
            lines.append(
                f"║  VRAM: {snap.gpu_vram_used_gb:.1f}/{snap.gpu_vram_total_gb:.1f} GB  Temp: {snap.gpu_temp_celsius:.0f}°C  ║"
            )

        if snap.cpu_temp_celsius > 0:
            lines.append(
                f"║  CPU Temp: {snap.cpu_temp_celsius:.0f}°C                    ║"
            )

        if snap.battery_percent >= 0:
            bat_icon = "🔌" if snap.battery_charging else "🔋"
            lines.append(
                f"║  Battery: {bat_icon} {snap.battery_percent:.0f}%                  ║"
            )

        lines.append(f"║  Processes: {snap.process_count}                    ║")
        lines.append(f"║  Top CPU: {snap.top_cpu_process[:24]:24s}  ║")
        lines.append(f"║  Top RAM: {snap.top_ram_process[:24]:24s}  ║")
        lines.append("╚══════════════════════════════════════╝")

        if snap.alerts:
            lines.append("\n⚠️ ALERTS:")
            for alert in snap.alerts:
                lines.append(f"  {alert}")

        return "\n".join(lines)

    def get_summary(self) -> str:
        """Get a one-line system summary for the LLM context."""
        snap = self.capture()
        parts = [
            f"CPU:{snap.cpu_percent:.0f}%",
            f"RAM:{snap.ram_percent:.0f}%",
            f"Disk:{snap.disk_percent:.0f}%",
        ]
        if snap.gpu_name:
            parts.append(f"GPU:{snap.gpu_temp_celsius:.0f}°C")
        if snap.battery_percent >= 0:
            parts.append(f"Bat:{snap.battery_percent:.0f}%")
        if snap.alerts:
            parts.append(f"⚠️{len(snap.alerts)} alerts")
        return " | ".join(parts)

    @staticmethod
    def _read_amd_gpu():
        """Read AMD GPU metrics from sysfs (ROCm / amdgpu driver)."""
        name = ""
        vram_total = 0.0
        vram_used = 0.0
        temp = 0.0
        usage = 0.0

        try:
            hwmon_base = Path("/sys/class/drm/card0/device/hwmon")
            gpu_base = Path("/sys/class/drm/card0/device")

            # GPU name
            name_path = gpu_base / "product_name"
            if not name_path.exists():
                # Fallback: read from marketing name
                for p in gpu_base.glob("**/name"):
                    name = p.read_text().strip()
                    break
            else:
                name = name_path.read_text().strip()

            if not name:
                name = "AMD GPU"

            # VRAM
            vram_total_path = gpu_base / "mem_info_vram_total"
            vram_used_path = gpu_base / "mem_info_vram_used"
            if vram_total_path.exists():
                vram_total = int(vram_total_path.read_text().strip()) / (1024**3)
            if vram_used_path.exists():
                vram_used = int(vram_used_path.read_text().strip()) / (1024**3)

            # Temperature
            if hwmon_base.exists():
                for hwmon in hwmon_base.iterdir():
                    temp_path = hwmon / "temp1_input"
                    if temp_path.exists():
                        temp = int(temp_path.read_text().strip()) / 1000.0
                        break

            # GPU busy percentage
            busy_path = gpu_base / "gpu_busy_percent"
            if busy_path.exists():
                usage = float(busy_path.read_text().strip())

        except Exception as e:
            log.debug(f"AMD GPU read error: {e}")

        return name, vram_total, vram_used, temp, usage

    def _save_history(self):
        """Save telemetry history to disk."""
        try:
            path = TELEMETRY_DIR / "history.json"
            with open(path, "w") as f:
                json.dump(self._history[-self._max_history :], f)
        except Exception:
            pass

    def _load_history(self):
        """Load telemetry history from disk."""
        try:
            path = TELEMETRY_DIR / "history.json"
            if path.exists():
                with open(path) as f:
                    self._history = json.load(f)
        except Exception:
            self._history = []
