"""Custom Reliable UDP (RUDP) protocol - Selective Repeat ARQ over real UDP.

This is the heart of the project: a reliability layer implemented entirely in
user space on top of real UDP sockets, so every mechanism that the kernel
hides for TCP is visible and loggable here.

Design (and why):

* **Selective Repeat ARQ** - the receiver buffers out-of-order packets inside
  its window and acknowledges *each packet individually*; the sender
  retransmits only the packets whose ACK timed out. Compared to
  Go-Back-N this wastes far less bandwidth on lossy links, at the cost of
  receiver buffering - a classic textbook trade-off we can now demonstrate.
* **Sequence numbers** - 32-bit, per packet (not per byte like TCP), carried
  in our custom header (:mod:`transportsim.core.packet`).
* **Acknowledgements** - ACK packets echo the data packet's seq in the ``ack``
  field and advertise the receiver's remaining buffer space in ``window``
  (flow control). Duplicated data is ACKed again, because a duplicate usually
  means our previous ACK was lost.
* **Timeout & retransmission** - per-packet retransmission timer; on expiry
  the packet is resent (up to MAX_RETRANSMISSIONS, then the transfer aborts).
* **Duplicate detection** - any seq below the receive base or already buffered
  is a duplicate and is dropped (but re-ACKed).
* **Ordering & reassembly** - the receiver releases data strictly in sequence
  order; the reassembled byte stream is what the application sees.
* **Connection teardown** - FIN / FIN-ACK with retries, loosely modelled on
  TCP's termination.

Differences from TCP (honest comparison for the viva):
no byte-oriented sequence space, no congestion control (window is fixed +
receiver-limited), no RTT-adaptive RTO (fixed timeout), no SACK blocks
(each ACK is an individual ack), 20-byte custom header instead of TCP's.

Both the data path and the ACK path run through the impairment engine, so
lost ACKs correctly cause retransmissions and duplicates at the receiver.
"""

from __future__ import annotations

import logging
import socket
import threading
import time
from dataclasses import dataclass, field

from transportsim.config import (DEFAULT_TIMEOUT_S, DEFAULT_WINDOW_SIZE,
                                 MAX_DATAGRAM_SIZE, MAX_RETRANSMISSIONS)
from transportsim.core.impairment import ImpairedUDPSocket, ImpairmentConfig
from transportsim.core.packet import Packet, PacketError, PacketType

logger = logging.getLogger(__name__)


@dataclass
class ProtocolEvent:
    """One observable protocol action, for packet-level visualization."""

    t: float          # seconds since experiment start
    side: str         # "sender" | "receiver"
    event: str        # SEND / RETRANSMIT / ACK_SENT / ACK_RECV / DATA_RECV /
                      # DUPLICATE / BUFFERED / DELIVERED / FIN / TIMEOUT
    seq: int
    detail: str = ""


@dataclass
class RUDPResult:
    """Everything a run produced - all measured, nothing synthesized."""

    ok: bool
    data_packets: int = 0
    transmissions: int = 0           # first sends + retransmissions
    retransmissions: int = 0
    acks_received: int = 0
    duplicate_data_at_receiver: int = 0
    out_of_order_buffered: int = 0
    corrupted_dropped: int = 0
    bytes_delivered: int = 0
    duration_s: float = 0.0
    received_data: bytes = b""
    events: list[ProtocolEvent] = field(default_factory=list)
    impairment_stats: dict[str, int] = field(default_factory=dict)
    error: str = ""

    @property
    def throughput_kbps(self) -> float:
        if self.duration_s <= 0:
            return 0.0
        return (self.bytes_delivered * 8) / (self.duration_s * 1000.0)

    @property
    def efficiency(self) -> float:
        """Useful packets / total transmissions (1.0 = no waste)."""
        return self.data_packets / self.transmissions if self.transmissions else 0.0


class RUDPReceiver:
    """Selective Repeat receiver: buffers out-of-order data, ACKs every packet,
    delivers the byte stream strictly in order."""

    def __init__(self, buffer_capacity: int = 64, host: str = "127.0.0.1",
                 port: int = 0, ack_impairment: ImpairmentConfig | None = None,
                 clock_zero: float | None = None) -> None:
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._sock.bind((host, port))
        self.address: tuple[str, int] = self._sock.getsockname()
        self.buffer_capacity = buffer_capacity
        self._ack_channel = ImpairedUDPSocket(
            self._sock, ack_impairment or ImpairmentConfig())
        self._base = 0                       # next in-order seq expected
        self._buffer: dict[int, bytes] = {}  # out-of-order packets
        self._delivered = bytearray()
        self._lock = threading.Lock()
        self.events: list[ProtocolEvent] = []
        self.duplicates = 0
        self.out_of_order_buffered = 0
        self.corrupted = 0
        self.finished = threading.Event()
        self._t0 = clock_zero if clock_zero is not None else time.perf_counter()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._recv_loop,
                                        name="rudp-receiver", daemon=True)
        self._thread.start()

    # -- helpers ---------------------------------------------------------

    def _now(self) -> float:
        return time.perf_counter() - self._t0

    def _log(self, event: str, seq: int, detail: str = "") -> None:
        self.events.append(ProtocolEvent(self._now(), "receiver", event, seq, detail))

    def _advertised_window(self) -> int:
        return max(0, self.buffer_capacity - len(self._buffer))

    # -- receive path ----------------------------------------------------

    def _recv_loop(self) -> None:
        self._sock.settimeout(0.1)
        while not self._stop.is_set():
            try:
                data, addr = self._sock.recvfrom(MAX_DATAGRAM_SIZE + 64)
            except socket.timeout:
                continue
            except OSError:
                return
            try:
                pkt = Packet.decode(data)
            except PacketError:
                self.corrupted += 1
                self._log("CORRUPT_DROPPED", -1, "checksum/format failure")
                continue
            if pkt.ptype is PacketType.DATA:
                self._handle_data(pkt, addr)
            elif pkt.ptype is PacketType.FIN:
                self._log("FIN_RECV", pkt.seq)
                ack = Packet(PacketType.FIN_ACK, ack=pkt.seq)
                self._ack_channel.sendto(ack.encode(), addr)
                self.finished.set()

    def _handle_data(self, pkt: Packet, addr: tuple[str, int]) -> None:
        with self._lock:
            if pkt.seq < self._base or pkt.seq in self._buffer:
                # Duplicate: our earlier ACK was probably lost. Re-ACK it.
                self.duplicates += 1
                self._log("DUPLICATE", pkt.seq, "re-ACKing")
            elif pkt.seq >= self._base + self.buffer_capacity:
                # Outside our window: no room. Do NOT ack (sender must retry
                # later) - this is flow control protecting the buffer.
                self._log("WINDOW_FULL_DROPPED", pkt.seq)
                return
            else:
                self._buffer[pkt.seq] = pkt.payload
                if pkt.seq != self._base:
                    self.out_of_order_buffered += 1
                    self._log("BUFFERED", pkt.seq,
                              f"waiting for {self._base}")
                else:
                    self._log("DATA_RECV", pkt.seq)
                # Deliver every in-order prefix now available.
                while self._base in self._buffer:
                    self._delivered.extend(self._buffer.pop(self._base))
                    self._log("DELIVERED", self._base)
                    self._base += 1
            window = self._advertised_window()
        ack = Packet(PacketType.ACK, ack=pkt.seq, window=window)
        self._ack_channel.sendto(ack.encode(), addr)
        self._log("ACK_SENT", pkt.seq, f"rwnd={window}")

    # -- results ----------------------------------------------------------

    @property
    def delivered_data(self) -> bytes:
        with self._lock:
            return bytes(self._delivered)

    def close(self) -> None:
        self._stop.set()
        self._thread.join(timeout=2.0)
        self._ack_channel.close()
        self._sock.close()


class RUDPSender:
    """Selective Repeat sender with a configurable window, per-packet timers,
    retransmission and receiver-window (flow-control) respect."""

    def __init__(self, receiver_addr: tuple[str, int],
                 window_size: int = DEFAULT_WINDOW_SIZE,
                 timeout_s: float = DEFAULT_TIMEOUT_S,
                 impairment: ImpairmentConfig | None = None,
                 payload_size: int = 1024,
                 clock_zero: float | None = None) -> None:
        self.receiver_addr = receiver_addr
        self.window_size = window_size
        self.timeout_s = timeout_s
        self.payload_size = payload_size
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._sock.bind(("127.0.0.1", 0))
        self._channel = ImpairedUDPSocket(self._sock,
                                          impairment or ImpairmentConfig())
        self.events: list[ProtocolEvent] = []
        self._t0 = clock_zero if clock_zero is not None else time.perf_counter()
        self._closed = False

    def _now(self) -> float:
        return time.perf_counter() - self._t0

    def _log(self, event: str, seq: int, detail: str = "") -> None:
        self.events.append(ProtocolEvent(self._now(), "sender", event, seq, detail))

    def send_data(self, data: bytes) -> RUDPResult:
        """Transfer ``data`` reliably. Blocks until done or aborted."""
        chunks = [data[i:i + self.payload_size]
                  for i in range(0, len(data), self.payload_size)] or [b""]
        total = len(chunks)
        result = RUDPResult(ok=False, data_packets=total)

        base = 0                      # lowest unacked seq
        next_seq = 0                  # next never-sent seq
        acked: set[int] = set()
        in_flight: dict[int, tuple[float, int]] = {}  # seq -> (last_send, retries)
        advertised_rwnd = self.window_size
        self._sock.settimeout(0.01)
        t_start = time.perf_counter()

        def transmit(seq: int, retransmit: bool) -> None:
            pkt = Packet(PacketType.DATA, seq=seq, payload=chunks[seq])
            self._channel.sendto(pkt.encode(), self.receiver_addr)
            _, retries = in_flight.get(seq, (0.0, 0))
            in_flight[seq] = (time.perf_counter(), retries + (1 if retransmit else 0))
            result.transmissions += 1
            if retransmit:
                result.retransmissions += 1
                self._log("RETRANSMIT", seq, f"attempt {retries + 1}")
            else:
                self._log("SEND", seq)

        try:
            while base < total:
                # 1) Fill the window (bounded by both our window and the
                #    receiver's advertised window - flow control).
                effective = min(self.window_size, max(advertised_rwnd, 1))
                while next_seq < total and len(in_flight) < effective:
                    transmit(next_seq, retransmit=False)
                    next_seq += 1

                # 2) Collect ACKs for a short interval.
                try:
                    raw, _ = self._sock.recvfrom(256)
                    pkt = Packet.decode(raw)
                    if pkt.ptype is PacketType.ACK:
                        result.acks_received += 1
                        advertised_rwnd = pkt.window or self.window_size
                        self._log("ACK_RECV", pkt.ack, f"rwnd={pkt.window}")
                        if pkt.ack not in acked:
                            acked.add(pkt.ack)
                            in_flight.pop(pkt.ack, None)
                            while base in acked:  # slide the window
                                base += 1
                except (socket.timeout, PacketError):
                    pass

                # 3) Retransmit anything whose timer expired.
                now = time.perf_counter()
                for seq, (sent_at, retries) in list(in_flight.items()):
                    if now - sent_at >= self.timeout_s:
                        if retries >= MAX_RETRANSMISSIONS:
                            result.error = (f"packet {seq} abandoned after "
                                            f"{retries} retransmissions")
                            self._log("ABORT", seq, result.error)
                            result.duration_s = time.perf_counter() - t_start
                            return result
                        self._log("TIMEOUT", seq)
                        transmit(seq, retransmit=True)

            # 4) Teardown: FIN with retries until FIN-ACK (or give up quietly).
            fin = Packet(PacketType.FIN, seq=total)
            for _ in range(10):
                self._channel.sendto(fin.encode(), self.receiver_addr)
                self._log("FIN", total)
                try:
                    raw, _ = self._sock.recvfrom(256)
                    if Packet.decode(raw).ptype is PacketType.FIN_ACK:
                        self._log("FIN_ACK_RECV", total)
                        break
                except (socket.timeout, PacketError):
                    continue

            result.ok = True
            result.duration_s = time.perf_counter() - t_start
            return result
        finally:
            result.events.extend(self.events)
            result.impairment_stats = self._channel.stats.as_dict()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._channel.close()  # drains any still-queued (delayed) datagrams
        self._sock.close()


def run_rudp_transfer(data: bytes, window_size: int = DEFAULT_WINDOW_SIZE,
                      timeout_s: float = DEFAULT_TIMEOUT_S,
                      payload_size: int = 1024,
                      receiver_buffer: int = 64,
                      impairment: ImpairmentConfig | None = None,
                      impair_acks: bool = True) -> RUDPResult:
    """Run a complete RUDP transfer in-process and verify delivery.

    The returned result contains the receiver's reassembled bytes, so callers
    (tests, dashboard, file benchmark) can verify integrity themselves.
    """
    impairment = impairment or ImpairmentConfig()
    ack_cfg = None
    if impair_acks and not impairment.is_passthrough:
        # Same conditions on the reverse path, decorrelated RNG stream.
        ack_cfg = ImpairmentConfig(**{**impairment.__dict__})
        if ack_cfg.seed is not None:
            ack_cfg.seed += 7919
    clock_zero = time.perf_counter()
    receiver = RUDPReceiver(buffer_capacity=receiver_buffer,
                            ack_impairment=ack_cfg, clock_zero=clock_zero)
    sender = RUDPSender(receiver.address, window_size=window_size,
                        timeout_s=timeout_s, impairment=impairment,
                        payload_size=payload_size, clock_zero=clock_zero)
    try:
        result = sender.send_data(data)
        # Close the sender channel first: this flushes every still-queued
        # (delayed/duplicated/reordered) datagram onto the wire, so the
        # receiver's final counters reflect everything that was sent.
        sender.close()
        settle = 0.1 + (impairment.delay_ms + impairment.jitter_ms
                        + impairment.reorder_extra_delay_ms) / 1000.0
        time.sleep(settle)
        deadline = time.time() + 2.0
        while time.time() < deadline and len(receiver.delivered_data) < len(data):
            time.sleep(0.05)
        result.impairment_stats = sender._channel.stats.as_dict()
        result.received_data = receiver.delivered_data
        result.bytes_delivered = len(result.received_data)
        result.duplicate_data_at_receiver = receiver.duplicates
        result.out_of_order_buffered = receiver.out_of_order_buffered
        result.corrupted_dropped = receiver.corrupted
        result.events.extend(receiver.events)
        result.events.sort(key=lambda e: e.t)
        if result.ok and result.received_data != data:
            result.ok = False
            result.error = "delivered data does not match sent data"
        return result
    finally:
        sender.close()
        receiver.close()
