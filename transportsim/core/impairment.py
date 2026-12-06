"""Network impairment engine.

This module emulates adverse network conditions (packet loss, latency, jitter,
reordering, duplication, corruption, limited bandwidth) by intercepting real
UDP datagrams on their way out of the sender. Impairments act on the actual
communication path: a "dropped" packet is simply never handed to the kernel,
a "delayed" packet is handed to the kernel later, etc. No statistics are
faked anywhere downstream - receivers observe genuine loss/reordering.

Important honesty notes (also in the documentation):

* These are *emulated* impairments injected at the sender's application layer,
  not physical network conditions. On a real network they would occur in
  routers/links; the observable effect on the transport protocols is the same.
* Decisions (drop/duplicate/reorder/corrupt) are driven by ``random.Random``
  seeded with ``ImpairmentConfig.seed``, so the *pattern* of impairments is
  reproducible run-to-run. Exact timings still vary slightly with OS thread
  scheduling, as they would on real hardware.
* TCP cannot be impaired this way from user space, because the kernel owns
  TCP segmentation and retransmission. TCP experiments therefore run over the
  real loopback stack (optionally shaped by a delaying TCP relay, see
  :class:`ThrottledTCPRelay`).
"""

from __future__ import annotations

import heapq
import itertools
import logging
import random
import socket
import threading
import time
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)


@dataclass
class ImpairmentConfig:
    """User-configurable network conditions.

    Rates are probabilities in [0, 1]. ``seed`` fixes the random pattern so
    experiments are reproducible; ``None`` means non-deterministic.
    """

    loss_rate: float = 0.0          # P(datagram silently dropped)
    duplicate_rate: float = 0.0     # P(datagram delivered twice)
    reorder_rate: float = 0.0       # P(datagram held back => arrives late)
    corruption_rate: float = 0.0    # P(one payload byte flipped)
    delay_ms: float = 0.0           # fixed one-way delay added to every datagram
    jitter_ms: float = 0.0          # uniform random extra delay in [0, jitter_ms]
    bandwidth_kbps: float = 0.0     # 0 = unlimited; else serialization rate limit
    reorder_extra_delay_ms: float = 30.0  # how long a reordered packet is held
    seed: int | None = None

    def validate(self) -> None:
        for name in ("loss_rate", "duplicate_rate", "reorder_rate", "corruption_rate"):
            v = getattr(self, name)
            if not 0.0 <= v <= 1.0:
                raise ValueError(f"{name} must be in [0,1], got {v}")
        for name in ("delay_ms", "jitter_ms", "bandwidth_kbps", "reorder_extra_delay_ms"):
            if getattr(self, name) < 0:
                raise ValueError(f"{name} must be >= 0")

    @property
    def is_passthrough(self) -> bool:
        return (self.loss_rate == self.duplicate_rate == self.reorder_rate
                == self.corruption_rate == 0.0
                and self.delay_ms == self.jitter_ms == self.bandwidth_kbps == 0.0)


@dataclass
class ImpairmentStats:
    """What the impairment engine actually did (ground truth for the UI)."""

    offered: int = 0        # datagrams handed to sendto()
    forwarded: int = 0      # datagrams actually given to the kernel
    dropped: int = 0
    duplicated: int = 0
    reordered: int = 0
    corrupted: int = 0
    bytes_forwarded: int = 0

    def as_dict(self) -> dict[str, int]:
        return dict(self.__dict__)


class ImpairedUDPSocket:
    """Wraps a real UDP socket; ``sendto`` passes through the impairment engine.

    Delayed transmissions are executed by a dedicated scheduler thread using a
    monotonic-clock priority queue, so delays/jitter/reordering affect the real
    datagram path. Thread-safe.
    """

    def __init__(self, sock: socket.socket, config: ImpairmentConfig) -> None:
        config.validate()
        self._sock = sock
        self.config = config
        self.stats = ImpairmentStats()
        self._rng = random.Random(config.seed)
        self._lock = threading.Lock()
        self._queue: list[tuple[float, int, bytes, tuple[str, int]]] = []
        self._counter = itertools.count()  # tie-breaker keeps heap stable
        self._cv = threading.Condition(self._lock)
        self._closed = False
        self._link_free_at = 0.0  # token-bucket style serialization point
        self._scheduler = threading.Thread(
            target=self._run_scheduler, name="impairment-scheduler", daemon=True
        )
        self._scheduler.start()

    # -- public API -----------------------------------------------------

    def sendto(self, data: bytes, addr: tuple[str, int]) -> int:
        """Apply impairments, then transmit (possibly later, twice, or never)."""
        cfg, rng = self.config, self._rng
        with self._lock:
            self.stats.offered += 1

            if rng.random() < cfg.loss_rate:
                self.stats.dropped += 1
                logger.debug("impairment: DROP %d bytes -> %s", len(data), addr)
                return len(data)  # swallowed silently, like a lossy link

            if cfg.corruption_rate and rng.random() < cfg.corruption_rate and data:
                i = rng.randrange(len(data))
                data = data[:i] + bytes([data[i] ^ 0xFF]) + data[i + 1:]
                self.stats.corrupted += 1

            send_at = self._departure_time(data, rng)

            if rng.random() < cfg.reorder_rate:
                # Holding one packet back while later ones go ahead produces
                # genuine reordering on the wire.
                send_at += cfg.reorder_extra_delay_ms / 1000.0
                self.stats.reordered += 1

            self._enqueue(send_at, data, addr)

            if rng.random() < cfg.duplicate_rate:
                self.stats.duplicated += 1
                self._enqueue(send_at + 0.001, data, addr)

            self._cv.notify()
        return len(data)

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._cv.notify_all()
        self._scheduler.join(timeout=2.0)

    # -- internals ------------------------------------------------------

    def _departure_time(self, data: bytes, rng: random.Random) -> float:
        """Base departure time = now + delay + jitter + serialization delay."""
        now = time.monotonic()
        delay = self.config.delay_ms / 1000.0
        if self.config.jitter_ms:
            delay += rng.uniform(0, self.config.jitter_ms) / 1000.0
        send_at = now + delay
        if self.config.bandwidth_kbps > 0:
            tx_time = (len(data) * 8) / (self.config.bandwidth_kbps * 1000.0)
            # Packets queue behind one another on the emulated link.
            self._link_free_at = max(self._link_free_at, send_at) + tx_time
            send_at = self._link_free_at
        return send_at

    def _enqueue(self, send_at: float, data: bytes, addr: tuple[str, int]) -> None:
        heapq.heappush(self._queue, (send_at, next(self._counter), data, addr))

    def _run_scheduler(self) -> None:
        while True:
            with self._cv:
                while not self._queue and not self._closed:
                    self._cv.wait()
                if self._closed and not self._queue:
                    return
                send_at, _, data, addr = self._queue[0]
                wait = send_at - time.monotonic()
                if wait > 0:
                    self._cv.wait(timeout=wait)
                    continue
                heapq.heappop(self._queue)
            try:
                self._sock.sendto(data, addr)
                with self._lock:
                    self.stats.forwarded += 1
                    self.stats.bytes_forwarded += len(data)
            except OSError as exc:  # socket closed mid-experiment
                logger.debug("impairment: sendto failed: %s", exc)


class ThrottledTCPRelay:
    """A TCP relay that adds delay/bandwidth limits to a real TCP connection.

    Clients connect to the relay; the relay opens a real TCP connection to the
    target server and forwards bytes in both directions, adding a fixed delay
    and an optional bandwidth cap. This shapes *goodput/latency* of a genuine
    kernel TCP connection. It cannot drop individual TCP segments (the kernel
    owns those), which is documented as a known limitation.
    """

    def __init__(self, target: tuple[str, int], delay_ms: float = 0.0,
                 bandwidth_kbps: float = 0.0, host: str = "127.0.0.1") -> None:
        self.target = target
        self.delay_s = delay_ms / 1000.0
        self.bandwidth_kbps = bandwidth_kbps
        self._listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._listener.bind((host, 0))
        self._listener.listen(8)
        self.address: tuple[str, int] = self._listener.getsockname()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._accept_loop,
                                        name="tcp-relay", daemon=True)
        self._thread.start()

    def _accept_loop(self) -> None:
        self._listener.settimeout(0.2)
        while not self._stop.is_set():
            try:
                client, _ = self._listener.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            try:
                upstream = socket.create_connection(self.target, timeout=5.0)
            except OSError:
                client.close()
                continue
            for a, b in ((client, upstream), (upstream, client)):
                threading.Thread(target=self._pipe, args=(a, b),
                                 daemon=True).start()

    def _pipe(self, src: socket.socket, dst: socket.socket) -> None:
        chunk = 4096
        try:
            while True:
                data = src.recv(chunk)
                if not data:
                    break
                if self.delay_s:
                    time.sleep(self.delay_s)
                if self.bandwidth_kbps > 0:
                    time.sleep((len(data) * 8) / (self.bandwidth_kbps * 1000.0))
                dst.sendall(data)
        except OSError:
            pass
        finally:
            for s in (src, dst):
                try:
                    s.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                s.close()

    def close(self) -> None:
        self._stop.set()
        try:
            self._listener.close()
        except OSError:
            pass
        self._thread.join(timeout=2.0)
