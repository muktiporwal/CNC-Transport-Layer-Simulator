"""Custom packet format for the Reliable UDP (RUDP) protocol.

This is an *application-layer* packet carried inside a UDP datagram. It is the
unit on which our Selective Repeat ARQ operates. Wire format (big-endian):

    offset  size  field
    ------  ----  -----------------------------------------------
    0       2     magic   (0x52 0x55 = "RU") - protocol identifier
    2       1     version (currently 1)
    3       1     type    (PacketType)
    4       4     seq     (sequence number of this packet)
    8       4     ack     (sequence number being acknowledged)
    12      2     window  (advertised receive window, in packets)
    14      2     payload length in bytes
    16      4     CRC32 checksum over header(with checksum=0)+payload
    20      -     payload

The checksum lets the receiver detect corruption (UDP's own 16-bit checksum
exists too, but we validate independently so the protocol is self-contained
and so corrupted packets can be demonstrated/counted at application level).
"""

from __future__ import annotations

import enum
import struct
import time
import zlib
from dataclasses import dataclass, field

MAGIC = b"RU"
VERSION = 1
HEADER_FORMAT = "!2sBBIIHHI"  # magic, version, type, seq, ack, window, plen, crc
HEADER_SIZE = struct.calcsize(HEADER_FORMAT)  # 20 bytes


class PacketType(enum.IntEnum):
    """RUDP packet types (mirrors TCP's control-flag roles)."""

    DATA = 0
    ACK = 1
    SYN = 2
    SYN_ACK = 3
    FIN = 4
    FIN_ACK = 5


class PacketError(ValueError):
    """Raised when a datagram cannot be parsed as a valid RUDP packet."""


@dataclass
class Packet:
    """A single RUDP packet."""

    ptype: PacketType
    seq: int = 0
    ack: int = 0
    window: int = 0
    payload: bytes = b""
    # Not serialized; set locally for latency bookkeeping.
    timestamp: float = field(default_factory=time.perf_counter, compare=False)

    def encode(self) -> bytes:
        """Serialize to bytes, computing the CRC32 checksum."""
        if len(self.payload) > 0xFFFF:
            raise PacketError(f"payload too large: {len(self.payload)} bytes")
        header_no_crc = struct.pack(
            HEADER_FORMAT, MAGIC, VERSION, int(self.ptype),
            self.seq, self.ack, self.window, len(self.payload), 0,
        )
        crc = zlib.crc32(header_no_crc + self.payload) & 0xFFFFFFFF
        header = struct.pack(
            HEADER_FORMAT, MAGIC, VERSION, int(self.ptype),
            self.seq, self.ack, self.window, len(self.payload), crc,
        )
        return header + self.payload

    @classmethod
    def decode(cls, data: bytes) -> "Packet":
        """Parse bytes into a Packet, validating magic, version, length, CRC."""
        if len(data) < HEADER_SIZE:
            raise PacketError(f"datagram too short: {len(data)} bytes")
        magic, version, ptype, seq, ack, window, plen, crc = struct.unpack(
            HEADER_FORMAT, data[:HEADER_SIZE]
        )
        if magic != MAGIC:
            raise PacketError(f"bad magic {magic!r}")
        if version != VERSION:
            raise PacketError(f"unsupported version {version}")
        payload = data[HEADER_SIZE:]
        if len(payload) != plen:
            raise PacketError(f"length mismatch: header says {plen}, got {len(payload)}")
        header_no_crc = struct.pack(
            HEADER_FORMAT, magic, version, ptype, seq, ack, window, plen, 0
        )
        if zlib.crc32(header_no_crc + payload) & 0xFFFFFFFF != crc:
            raise PacketError("checksum mismatch (corrupted packet)")
        try:
            pt = PacketType(ptype)
        except ValueError as exc:
            raise PacketError(f"unknown packet type {ptype}") from exc
        return cls(ptype=pt, seq=seq, ack=ack, window=window, payload=payload)

    def __repr__(self) -> str:  # compact, demo-friendly
        return (f"Packet({self.ptype.name} seq={self.seq} ack={self.ack} "
                f"win={self.window} len={len(self.payload)})")
