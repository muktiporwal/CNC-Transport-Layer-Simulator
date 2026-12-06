"""Real TCP communication using the operating system's TCP implementation.

What is REAL here: the three-way handshake (SYN, SYN-ACK, ACK), sequence
numbers, acknowledgements, retransmission, flow control and congestion control
are all performed by the OS kernel the moment we use ``SOCK_STREAM``. They are
visible in Wireshark, not in Python - Python's socket API deliberately hides
them. What we measure at application level: connection setup time, round-trip
times, throughput, and bytes transferred. We also read back the socket's
address four-tuple so a Wireshark capture can be correlated with a run.

Message framing: TCP is a byte stream with no message boundaries, so we prefix
every application message with a 4-byte big-endian length (a classic
length-prefix protocol). This is itself a demonstration point: UDP preserves
datagram boundaries, TCP does not.
"""

from __future__ import annotations

import logging
import socket
import struct
import threading
import time
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)

_LEN = struct.Struct("!I")


def send_msg(sock: socket.socket, payload: bytes) -> None:
    """Send one length-prefixed message over a TCP stream."""
    sock.sendall(_LEN.pack(len(payload)) + payload)


def recv_msg(sock: socket.socket) -> bytes | None:
    """Receive one length-prefixed message; None on orderly peer close."""
    header = _recv_exact(sock, _LEN.size)
    if header is None:
        return None
    (length,) = _LEN.unpack(header)
    return _recv_exact(sock, length)


def _recv_exact(sock: socket.socket, n: int) -> bytes | None:
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(min(65536, n - len(buf)))
        if not chunk:
            return None
        buf.extend(chunk)
    return bytes(buf)


@dataclass
class TCPStats:
    """Application-level statistics for one TCP client session."""

    connect_time_ms: float = 0.0
    messages_sent: int = 0
    bytes_sent: int = 0
    bytes_received: int = 0
    rtts_ms: list[float] = field(default_factory=list)
    duration_s: float = 0.0
    local_addr: tuple[str, int] | None = None
    peer_addr: tuple[str, int] | None = None

    @property
    def avg_rtt_ms(self) -> float:
        return sum(self.rtts_ms) / len(self.rtts_ms) if self.rtts_ms else 0.0

    @property
    def throughput_kbps(self) -> float:
        if self.duration_s <= 0:
            return 0.0
        return (self.bytes_sent * 8) / (self.duration_s * 1000.0)


class TCPEchoServer:
    """A threaded TCP echo server (echo => the client can measure RTT)."""

    def __init__(self, host: str = "127.0.0.1", port: int = 0) -> None:
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind((host, port))
        self._sock.listen(16)
        self.address: tuple[str, int] = self._sock.getsockname()
        self.connections_accepted = 0
        self.bytes_echoed = 0
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._serve, name="tcp-server",
                                        daemon=True)
        self._thread.start()
        logger.info("TCP echo server listening on %s:%d", *self.address)

    def _serve(self) -> None:
        self._sock.settimeout(0.2)
        while not self._stop.is_set():
            try:
                conn, addr = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            self.connections_accepted += 1
            threading.Thread(target=self._handle, args=(conn, addr),
                             daemon=True).start()

    def _handle(self, conn: socket.socket, addr: tuple[str, int]) -> None:
        logger.info("TCP connection from %s:%d", *addr)
        try:
            with conn:
                while True:
                    msg = recv_msg(conn)
                    if msg is None:  # orderly shutdown => FIN exchange
                        break
                    send_msg(conn, msg)
                    self.bytes_echoed += len(msg)
        except OSError as exc:
            logger.info("TCP connection %s closed abruptly: %s", addr, exc)

    def close(self) -> None:
        self._stop.set()
        try:
            self._sock.close()
        except OSError:
            pass
        self._thread.join(timeout=2.0)


class TCPClient:
    """TCP client that measures connect time, per-message RTT and throughput."""

    def __init__(self, server: tuple[str, int], timeout_s: float = 5.0) -> None:
        self.server = server
        self.timeout_s = timeout_s
        self.stats = TCPStats()
        self._sock: socket.socket | None = None

    def connect(self) -> None:
        """Open a connection. The kernel performs the 3-way handshake here;
        the measured time covers SYN -> SYN-ACK -> ACK (plus syscall cost)."""
        t0 = time.perf_counter()
        self._sock = socket.create_connection(self.server, timeout=self.timeout_s)
        self.stats.connect_time_ms = (time.perf_counter() - t0) * 1000.0
        self._sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.stats.local_addr = self._sock.getsockname()
        self.stats.peer_addr = self._sock.getpeername()

    def send_and_wait_echo(self, payload: bytes) -> float:
        """Send one message, wait for its echo, return RTT in milliseconds."""
        if self._sock is None:
            raise RuntimeError("not connected")
        t0 = time.perf_counter()
        send_msg(self._sock, payload)
        echoed = recv_msg(self._sock)
        rtt_ms = (time.perf_counter() - t0) * 1000.0
        if echoed != payload:
            raise OSError("echo mismatch - connection corrupted or closed")
        self.stats.messages_sent += 1
        self.stats.bytes_sent += len(payload)
        self.stats.bytes_received += len(echoed)
        self.stats.rtts_ms.append(rtt_ms)
        return rtt_ms

    def close(self) -> None:
        """Orderly close: triggers TCP's FIN/ACK termination sequence."""
        if self._sock is not None:
            try:
                self._sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            self._sock.close()
            self._sock = None


def run_tcp_experiment(message_count: int = 20, payload_size: int = 1024,
                       server_addr: tuple[str, int] | None = None,
                       relay_addr: tuple[str, int] | None = None) -> TCPStats:
    """Run a complete self-contained TCP experiment and return real stats.

    If ``relay_addr`` is given, the client connects through a
    :class:`~transportsim.core.impairment.ThrottledTCPRelay` for shaping.
    """
    own_server: TCPEchoServer | None = None
    if server_addr is None:
        own_server = TCPEchoServer()
        server_addr = own_server.address
    client = TCPClient(relay_addr or server_addr)
    try:
        t0 = time.perf_counter()
        client.connect()
        payload = b"x" * payload_size
        for _ in range(message_count):
            client.send_and_wait_echo(payload)
        client.stats.duration_s = time.perf_counter() - t0
        return client.stats
    finally:
        client.close()
        if own_server is not None:
            own_server.close()
