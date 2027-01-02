"""System Monitoring Module - Live system metrics collection.

This module provides real-time monitoring of system resources:
- CPU usage per core
- Memory (RAM) usage
- Disk I/O and space
- Network traffic
- GPU usage and memory (NVIDIA/AMD)
- Memory Store usage and statistics
"""

import logging
import subprocess  # nosec B404 - subprocess needed for nvidia-smi GPU monitoring
import threading
import time
from dataclasses import dataclass
from datetime import datetime

import psutil

from core.memory.constants import CATEGORIES
from core.memory.operations import memory_summary
from core.memory.store import DEFAULT_MEMORY_FILE
from core.memory.validation import validate_memory_data
from utils.private_files import FileRevision, file_revision, read_private_json
from utils.units import BYTES_PER_GB, BYTES_PER_MB

_MB_PER_GB = 1024

NVIDIA_SMI_TIMEOUT_SECONDS = 5

logger = logging.getLogger(__name__)


def _io_rate_mb(current, previous, attr: str, time_delta: float) -> float:
    """MB/s between two psutil counter snapshots (0.0 if unavailable)."""
    if current is None or previous is None or time_delta <= 0:
        return 0.0
    # A counter reset (interface restart, wrap) must not show a negative rate
    delta = getattr(current, attr) - getattr(previous, attr)
    return max(0.0, delta) / time_delta / BYTES_PER_MB


def _gpu_number(value: str) -> float:
    """Number from nvidia-smi; 0.0 for values a card does not report ("[N/A]")."""
    try:
        return float(value)
    except ValueError:
        return 0.0


@dataclass
class SystemMetrics:
    """Container for system metrics snapshot."""
    timestamp: datetime
    cpu_percent: float
    cpu_per_core: list[float]
    memory_percent: float
    memory_used_gb: float
    memory_total_gb: float
    disk_percent: float
    disk_used_gb: float
    disk_total_gb: float
    disk_read_mb: float
    disk_write_mb: float
    network_sent_mb: float
    network_recv_mb: float
    # GPU metrics
    gpu_available: bool
    gpu_count: int
    gpu_utilization: list[float]  # Utilization % per GPU
    gpu_memory_used: list[float]  # Used memory in GB per GPU
    gpu_memory_total: list[float]  # Total memory in GB per GPU
    gpu_temperature: list[float]  # Temperature in °C per GPU
    gpu_names: list[str]  # GPU names
    # Memory Store metrics
    memory_store_entries: int
    memory_store_size_kb: float
    memory_store_emails: int
    memory_store_phones: int
    memory_store_ips: int
    memory_store_usernames: int
    memory_store_domains: int
    memory_store_notes: int
    # Space usable by this process (psutil "free"): total - used also counts
    # the blocks reserved for root (ext4: 5 %)
    disk_free_gb: float | None = None


class SystemMonitor:
    """Monitor system resources in real-time."""

    def __init__(self, update_interval: float = 1.0, *, memory_file: str = DEFAULT_MEMORY_FILE):
        """Initialize system monitor.

        Args:
            update_interval: Seconds between metric updates
            memory_file: Local memory file to observe without opening a writable store
        """
        self.update_interval = update_interval
        self.is_running = False
        self.latest_metrics: SystemMetrics | None = None
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._collect_lock = threading.Lock()
        self._stop_event = threading.Event()

        # For network/disk delta calculations
        self._last_disk_io: psutil._common.sdiskio | None = None
        self._last_net_io: psutil._common.snetio | None = None
        self._last_time: float | None = None

        self._memory_file = memory_file
        self._memory_revision: FileRevision | None = None
        self._memory_metrics = self._empty_memory_metrics()

        # GPU monitoring availability check
        self._gpu_available = self._check_gpu_availability()

    def start(self) -> None:
        """Start one worker with its own stop signal for this run."""
        with self._lock:
            if self.is_running:
                return
            self._stop_event = threading.Event()
            thread = threading.Thread(
                target=self._monitor_loop, args=(self._stop_event,), name="system-monitor", daemon=True,
            )
            thread.start()
            self._thread = thread
            self.is_running = True

    def stop(self) -> None:
        """Wake a sleeping worker immediately, allowing a bounded wait for active probes."""
        with self._lock:
            self.is_running = False
            self._stop_event.set()
            thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=2.0)

    def get_latest_metrics(self) -> SystemMetrics | None:
        """Get the most recent metrics snapshot.

        Returns:
            SystemMetrics object or None if not yet collected
        """
        with self._lock:
            return self.latest_metrics

    def _monitor_loop(self, stop: threading.Event) -> None:
        while not stop.is_set():
            try:
                # A slow probe can outlive stop() during a restart. Serialize
                # access to the I/O counters and discard a stopped worker's sample.
                with self._collect_lock:
                    if stop.is_set():
                        return
                    metrics = self._collect_metrics()
                with self._lock:
                    if not stop.is_set():
                        self.latest_metrics = metrics
            except Exception as exc:
                logger.warning("System metrics unavailable (%s)", type(exc).__name__)
            stop.wait(self.update_interval)

    def _collect_metrics(self) -> SystemMetrics:
        """Collect current system metrics."""
        current_time = time.monotonic()

        # CPU
        # One blocking sample: a second call for the overall value doubled the
        # time spent under the collect lock. psutil's overall figure is the
        # mean of the cores, rounded to one decimal like its own result.
        cpu_per_core = psutil.cpu_percent(interval=0.1, percpu=True)
        cpu_percent = round(sum(cpu_per_core) / len(cpu_per_core), 1) if cpu_per_core else 0.0

        # Memory
        mem = psutil.virtual_memory()
        memory_percent = mem.percent
        memory_used_gb = mem.used / BYTES_PER_GB
        memory_total_gb = mem.total / BYTES_PER_GB

        # Disk
        disk = psutil.disk_usage('/')
        disk_percent = disk.percent
        disk_used_gb = disk.used / BYTES_PER_GB
        disk_total_gb = disk.total / BYTES_PER_GB

        # Disk/network I/O rates. psutil returns None on hosts/containers
        # without these counters; that must not break the whole collection.
        time_delta = current_time - self._last_time if self._last_time is not None else 0.0
        disk_io = psutil.disk_io_counters()
        net_io = psutil.net_io_counters()
        disk_read_mb = _io_rate_mb(disk_io, self._last_disk_io, 'read_bytes', time_delta)
        disk_write_mb = _io_rate_mb(disk_io, self._last_disk_io, 'write_bytes', time_delta)
        network_sent_mb = _io_rate_mb(net_io, self._last_net_io, 'bytes_sent', time_delta)
        network_recv_mb = _io_rate_mb(net_io, self._last_net_io, 'bytes_recv', time_delta)
        self._last_disk_io = disk_io
        self._last_net_io = net_io
        self._last_time = current_time

        # GPU metrics
        gpu_metrics = self._get_gpu_metrics()

        # Memory Store metrics
        memory_store_metrics = self._get_memory_store_metrics()

        return SystemMetrics(
            timestamp=datetime.now(),
            cpu_percent=cpu_percent,
            cpu_per_core=cpu_per_core,
            memory_percent=memory_percent,
            memory_used_gb=memory_used_gb,
            memory_total_gb=memory_total_gb,
            disk_percent=disk_percent,
            disk_used_gb=disk_used_gb,
            disk_total_gb=disk_total_gb,
            disk_read_mb=disk_read_mb,
            disk_write_mb=disk_write_mb,
            network_sent_mb=network_sent_mb,
            network_recv_mb=network_recv_mb,
            gpu_available=gpu_metrics['available'],
            gpu_count=gpu_metrics['count'],
            gpu_utilization=gpu_metrics['utilization'],
            gpu_memory_used=gpu_metrics['memory_used'],
            gpu_memory_total=gpu_metrics['memory_total'],
            gpu_temperature=gpu_metrics['temperature'],
            gpu_names=gpu_metrics['names'],
            memory_store_entries=memory_store_metrics['entries'],
            memory_store_size_kb=memory_store_metrics['size_kb'],
            memory_store_emails=memory_store_metrics['emails'],
            memory_store_phones=memory_store_metrics['phones'],
            memory_store_ips=memory_store_metrics['ips'],
            memory_store_usernames=memory_store_metrics['usernames'],
            memory_store_domains=memory_store_metrics['domains'],
            memory_store_notes=memory_store_metrics['notes'],
            disk_free_gb=disk.free / BYTES_PER_GB,
        )

    def _check_gpu_availability(self) -> bool:
        """Check if GPU monitoring is available via nvidia-smi.

        Returns:
            True if nvidia-smi is available, False otherwise
        """
        try:
            result = subprocess.run(  # nosec B603, B607 - nvidia-smi is a trusted system binary
                ['nvidia-smi', '--query-gpu=name', '--format=csv,noheader'],
                capture_output=True,
                text=True,
                timeout=NVIDIA_SMI_TIMEOUT_SECONDS
            )
            return result.returncode == 0
        except Exception:
            return False

    def _get_gpu_metrics(self) -> dict:
        """Collect GPU metrics using nvidia-smi.

        Returns:
            Dictionary with GPU metrics
        """
        default_metrics = {
            'available': False,
            'count': 0,
            'utilization': [],
            'memory_used': [],
            'memory_total': [],
            'temperature': [],
            'names': []
        }

        if not self._gpu_available:
            return default_metrics

        try:
            # Query nvidia-smi for GPU metrics
            result = subprocess.run([  # nosec B603, B607 - nvidia-smi is a trusted system binary
                'nvidia-smi',
                '--query-gpu=name,utilization.gpu,memory.used,memory.total,temperature.gpu',
                '--format=csv,noheader,nounits'
            ], capture_output=True, text=True, timeout=NVIDIA_SMI_TIMEOUT_SECONDS)

            if result.returncode != 0:
                return default_metrics

            lines = result.stdout.strip().split('\n')
            if not lines or not lines[0]:
                return default_metrics

            names = []
            utilization = []
            memory_used = []
            memory_total = []
            temperature = []

            for line in lines:
                parts = [p.strip() for p in line.split(',')]
                if len(parts) >= 5:
                    names.append(parts[0])
                    utilization.append(_gpu_number(parts[1]))
                    memory_used.append(_gpu_number(parts[2]) / _MB_PER_GB)
                    memory_total.append(_gpu_number(parts[3]) / _MB_PER_GB)
                    temperature.append(_gpu_number(parts[4]))

            return {
                'available': True,
                'count': len(names),
                'utilization': utilization,
                'memory_used': memory_used,
                'memory_total': memory_total,
                'temperature': temperature,
                'names': names
            }

        except Exception:
            return default_metrics

    @staticmethod
    def _empty_memory_metrics() -> dict:
        return {"entries": 0, "size_kb": 0.0, **dict.fromkeys(CATEGORIES, 0)}

    def _get_memory_store_metrics(self) -> dict:
        """Read a consistent file snapshot without creating or repairing the store."""
        try:
            revision = file_revision(self._memory_file)
            if revision is None:
                self._memory_revision = None
                return self._empty_memory_metrics()
            if revision != self._memory_revision:
                data, revision = read_private_json(self._memory_file)
                summary = memory_summary(validate_memory_data(data))
                self._memory_metrics = {
                    "entries": summary["total_entries"],
                    "size_kb": revision.size / 1024,
                    **{category: summary[category] for category in CATEGORIES},
                }
                self._memory_revision = revision
            return self._memory_metrics.copy()
        except (OSError, ValueError, RecursionError):
            return self._empty_memory_metrics()

    @staticmethod
    def get_cpu_count() -> tuple[int, int]:
        """Get CPU counts.

        Returns:
            Tuple of (physical_cores, logical_cores)
        """
        return (psutil.cpu_count(logical=False) or 0,
                psutil.cpu_count(logical=True) or 0)

    @staticmethod
    def get_system_info() -> dict[str, str]:
        """Get static system information.

        Returns:
            Dictionary with system info
        """
        import platform

        phys_cores, log_cores = SystemMonitor.get_cpu_count()
        mem = psutil.virtual_memory()

        return {
            'platform': platform.system(),
            'platform_release': platform.release(),
            'platform_version': platform.version(),
            'architecture': platform.machine(),
            'processor': platform.processor(),
            'physical_cores': str(phys_cores),
            'logical_cores': str(log_cores),
            'total_memory': f"{mem.total / BYTES_PER_GB:.2f} GB",
            'python_version': platform.python_version()
        }
