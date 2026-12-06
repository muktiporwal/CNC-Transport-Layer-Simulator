"""File transfer benchmark: TCP vs plain UDP vs Reliable UDP.

Transfers the same payload over all three protocols and verifies integrity
with SHA-256. Expected (and demonstrable) outcomes:

* TCP        - always intact (kernel reliability), loss handled invisibly.
* plain UDP  - integrity FAILS as soon as any datagram is lost/reordered.
* RUDP       - intact even under loss, at the cost of retransmissions.
"""

from __future__ import annotations

import hashlib
import socket
import struct
import threading
import time
from dataclasses import dataclass, field

from transportsim.config import MAX_DATAGRAM_SIZE
from transportsim.core.impairment import ImpairedUDPSocket, ImpairmentConfig
from transportsim.core.packet import Packet, PacketError, PacketType
from transportsim.protocols.reliable_udp import run_rudp_transfer
from transportsim.protocols.tcp_transport import recv_msg, send_msg


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@dataclass
class TransferResult:
    protocol: str
    bytes_sent: int
    bytes_received: int
    duration_s: float
    sha_sent: str
    sha_received: str
    retransmissions: int = 0
    packets_lost: int = 0
    extra: dict = field(default_factory=dict)

    @property
    def intact(self) -> bool:
        return self.sha_sent == self.sha_received

    @property
    def throughput_kbps(self) -> float:
        if self.duration_s <= 0:
            return 0.0
        return (self.bytes_received * 8) / (self.duration_s * 1000.0)


# ---------------------------------------------------------------- TCP ----

def transfer_file_tcp(data: bytes,
                      relay_addr: tuple[str, int] | None = None) -> TransferResult:
    """One-shot TCP file transfer to an in-process sink server."""
    received: list[bytes] = []
    done = threading.Event()

    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    addr = listener.getsockname()

    def sink() -> None:
        try:
            conn, _ = listener.accept()
            with conn:
                msg = recv_msg(conn)
                if msg is not None:
                    received.append(msg)
        except OSError:
            pass
        finally:
            done.set()

    threading.Thread(target=sink, daemon=True).start()
    t0 = time.perf_counter()
    try:
        with socket.create_connection(relay_addr or addr, timeout=10.0) as cs:
            send_msg(cs, data)
        done.wait(timeout=30.0)
    finally:
        listener.close()
    duration = time.perf_counter() - t0
    got = received[0] if received else b""
    return TransferResult("TCP", len(data), len(got), duration,
                          sha256_hex(data), sha256_hex(got))


# ---------------------------------------------------------------- UDP ----

def transfer_file_udp(data: bytes, chunk_size: int = 1024,
                      impairment: ImpairmentConfig | None = None,
                      settle_s: float = 0.6) -> TransferResult:
    """Best-effort UDP file transfer: chunks are numbered so the receiver can
    reassemble what DID arrive, but nothing is retransmitted. Under loss the
    checksum will not match - that is the demonstration."""
    impairment = impairment or ImpairmentConfig()
    chunks = [data[i:i + chunk_size] for i in range(0, len(data), chunk_size)]
    received: dict[int, bytes] = {}

    rsock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    rsock.bind(("127.0.0.1", 0))
    raddr = rsock.getsockname()
    stop = threading.Event()

    def receiver() -> None:
        rsock.settimeout(0.1)
        while not stop.is_set():
            try:
                raw, _ = rsock.recvfrom(MAX_DATAGRAM_SIZE + 64)
                pkt = Packet.decode(raw)
                if pkt.ptype is PacketType.DATA:
                    received.setdefault(pkt.seq, pkt.payload)
            except (socket.timeout, PacketError):
                continue
            except OSError:
                return

    rthread = threading.Thread(target=receiver, daemon=True)
    rthread.start()

    ssock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    channel = ImpairedUDPSocket(ssock, impairment)
    t0 = time.perf_counter()
    try:
        for seq, chunk in enumerate(chunks):
            channel.sendto(Packet(PacketType.DATA, seq=seq,
                                  payload=chunk).encode(), raddr)
        drain = settle_s + (impairment.delay_ms + impairment.jitter_ms
                            + impairment.reorder_extra_delay_ms) / 1000.0
        time.sleep(drain)
        duration = time.perf_counter() - t0 - settle_s
    finally:
        channel.close()
        ssock.close()
        stop.set()
        rthread.join(timeout=2.0)
        rsock.close()

    # Reassemble in order; missing chunks simply leave gaps (data corruption).
    got = b"".join(received[i] for i in sorted(received))
    return TransferResult(
        "UDP", len(data), len(got), max(duration, 1e-6),
        sha256_hex(data), sha256_hex(got),
        packets_lost=len(chunks) - len(received),
        extra={"chunks_sent": len(chunks), "chunks_received": len(received)},
    )


# ---------------------------------------------------------------- RUDP ---

def transfer_file_rudp(data: bytes, chunk_size: int = 1024,
                       window_size: int = 8, timeout_s: float = 0.25,
                       impairment: ImpairmentConfig | None = None) -> TransferResult:
    result = run_rudp_transfer(data, window_size=window_size,
                               timeout_s=timeout_s, payload_size=chunk_size,
                               impairment=impairment)
    return TransferResult(
        "Reliable UDP", len(data), len(result.received_data),
        max(result.duration_s, 1e-6),
        sha256_hex(data), sha256_hex(result.received_data),
        retransmissions=result.retransmissions,
        extra={"transmissions": result.transmissions,
               "efficiency": round(result.efficiency, 3),
               "duplicates_at_receiver": result.duplicate_data_at_receiver,
               "ok": result.ok, "error": result.error},
    )


def run_benchmark(size_kb: int = 64, impairment: ImpairmentConfig | None = None,
                  window_size: int = 8, timeout_s: float = 0.25,
                  seed: int | None = 42) -> list[TransferResult]:
    """Transfer the same pseudo-random payload over all three protocols."""
    import random as _random
    payload = bytes(_random.Random(seed).getrandbits(8)
                    for _ in range(size_kb * 1024))
    return [
        transfer_file_tcp(payload),
        transfer_file_udp(payload, impairment=impairment),
        transfer_file_rudp(payload, window_size=window_size,
                           timeout_s=timeout_s, impairment=impairment),
    ]
