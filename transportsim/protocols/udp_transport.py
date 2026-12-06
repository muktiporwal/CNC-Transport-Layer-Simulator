"""Real UDP communication (connectionless, best-effort).

UDP gives us: datagram boundaries, no handshake, no ACKs, no retransmission,
no ordering. We attach an application-level header (our Packet format with a
sequence number plus a send timestamp in the payload) purely so the RECEIVER
can *observe and report* what the network did: which datagrams were lost,
which arrived out of order, which were duplicated, and the one-way latency.
UDP itself does none of this - that is exactly the demonstration.

Impairments are injected on the real datagram path via ImpairedUDPSocket.
Sender and receiver run in one process (loopback), so ``time.perf_counter``
timestamps are directly comparable for one-way latency.
"""

from __future__ import annotations

import logging
import socket
import struct
import threading
import time
from dataclasses import dataclass, field

from transportsim.config import MAX_DATAGRAM_SIZE
from transportsim.core.impairment import ImpairedUDPSocket, ImpairmentConfig
from transportsim.core.packet import Packet, PacketError, PacketType

logger = logging.getLogger(__name__)

_TS = struct.Struct("!d")  # send timestamp embedded at the start of the payload


@dataclass
class UDPReceiverStats:
    """Ground-truth record of what actually arrived."""

    arrivals: list[tuple[int, float]] = field(default_factory=list)  # (seq, latency_ms)
    received_seqs: set[int] = field(default_factory=set)
    duplicates: int = 0
    out_of_order: int = 0
    corrupted: int = 0
    bytes_received: int = 0
    _max_seq_seen: int = -1

    def record(self, seq: int, latency_ms: float, size: int) -> None:
        if seq in self.received_seqs:
            self.duplicates += 1
        else:
            self.received_seqs.add(seq)
            if seq < self._max_seq_seen:
                self.out_of_order += 1
            self._max_seq_seen = max(self._max_seq_seen, seq)
        self.arrivals.append((seq, latency_ms))
        self.bytes_received += size

    @property
    def unique_received(self) -> int:
        return len(self.received_seqs)

    @property
    def avg_latency_ms(self) -> float:
        if not self.arrivals:
            return 0.0
        return sum(lat for _, lat in self.arrivals) / len(self.arrivals)


class UDPReceiver:
    """Threaded UDP receiver that logs every datagram's seq, order and latency."""

    def __init__(self, host: str = "127.0.0.1", port: int = 0) -> None:
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._sock.bind((host, port))
        self.address: tuple[str, int] = self._sock.getsockname()
        self.stats = UDPReceiverStats()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._recv_loop,
                                        name="udp-receiver", daemon=True)
        self._thread.start()

    def _recv_loop(self) -> None:
        self._sock.settimeout(0.1)
        while not self._stop.is_set():
            try:
                data, _ = self._sock.recvfrom(MAX_DATAGRAM_SIZE + 64)
            except socket.timeout:
                continue
            except OSError:
                return
            now = time.perf_counter()
            try:
                pkt = Packet.decode(data)
                (sent_at,) = _TS.unpack(pkt.payload[:_TS.size])
            except (PacketError, struct.error):
                self.stats.corrupted += 1
                continue
            self.stats.record(pkt.seq, (now - sent_at) * 1000.0, len(data))

    def close(self) -> None:
        self._stop.set()
        self._thread.join(timeout=2.0)
        self._sock.close()


@dataclass
class UDPExperimentResult:
    sent: int
    receiver: UDPReceiverStats
    impairment: dict[str, int]
    duration_s: float
    bytes_sent: int

    @property
    def lost(self) -> int:
        return self.sent - self.receiver.unique_received

    @property
    def delivery_ratio(self) -> float:
        return self.receiver.unique_received / self.sent if self.sent else 0.0

    @property
    def throughput_kbps(self) -> float:
        if self.duration_s <= 0:
            return 0.0
        return (self.receiver.bytes_received * 8) / (self.duration_s * 1000.0)


def run_udp_experiment(datagram_count: int = 50, payload_size: int = 512,
                       impairment: ImpairmentConfig | None = None,
                       send_interval_s: float = 0.002,
                       settle_s: float = 0.5) -> UDPExperimentResult:
    """Send ``datagram_count`` datagrams through the (possibly impaired) path
    and report what genuinely arrived. UDP makes no recovery attempt."""
    impairment = impairment or ImpairmentConfig()
    receiver = UDPReceiver()
    raw = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    channel = ImpairedUDPSocket(raw, impairment)
    filler = b"u" * max(0, payload_size - _TS.size)
    t0 = time.perf_counter()
    bytes_sent = 0
    try:
        for seq in range(datagram_count):
            payload = _TS.pack(time.perf_counter()) + filler
            pkt = Packet(PacketType.DATA, seq=seq, payload=payload)
            encoded = pkt.encode()
            channel.sendto(encoded, receiver.address)
            bytes_sent += len(encoded)
            if send_interval_s:
                time.sleep(send_interval_s)
        # Allow delayed/reordered datagrams to drain before judging loss.
        drain = settle_s + (impairment.delay_ms + impairment.jitter_ms
                            + impairment.reorder_extra_delay_ms) / 1000.0
        time.sleep(drain)
        duration = time.perf_counter() - t0 - drain
    finally:
        channel.close()
        raw.close()
        receiver.close()
    return UDPExperimentResult(sent=datagram_count, receiver=receiver.stats,
                               impairment=channel.stats.as_dict(),
                               duration_s=max(duration, 1e-6),
                               bytes_sent=bytes_sent)
