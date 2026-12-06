"""Unit tests for the custom RUDP packet format."""

import pytest

from transportsim.core.packet import (HEADER_SIZE, Packet, PacketError,
                                      PacketType)


def test_roundtrip_data_packet():
    pkt = Packet(PacketType.DATA, seq=42, ack=7, window=16, payload=b"hello")
    decoded = Packet.decode(pkt.encode())
    assert decoded.ptype is PacketType.DATA
    assert decoded.seq == 42
    assert decoded.ack == 7
    assert decoded.window == 16
    assert decoded.payload == b"hello"


@pytest.mark.parametrize("ptype", list(PacketType))
def test_all_types_roundtrip(ptype):
    decoded = Packet.decode(Packet(ptype, seq=1).encode())
    assert decoded.ptype is ptype


def test_empty_payload():
    decoded = Packet.decode(Packet(PacketType.ACK, ack=5).encode())
    assert decoded.payload == b""
    assert decoded.ack == 5


def test_header_size_is_20_bytes():
    assert HEADER_SIZE == 20
    assert len(Packet(PacketType.DATA, payload=b"ab").encode()) == 22


def test_corruption_detected_by_checksum():
    raw = bytearray(Packet(PacketType.DATA, seq=1, payload=b"payload").encode())
    raw[-1] ^= 0xFF  # flip a payload byte
    with pytest.raises(PacketError, match="checksum"):
        Packet.decode(bytes(raw))


def test_truncated_datagram_rejected():
    with pytest.raises(PacketError):
        Packet.decode(b"\x00\x01\x02")


def test_bad_magic_rejected():
    raw = bytearray(Packet(PacketType.DATA, seq=1).encode())
    raw[0] = 0x00
    with pytest.raises(PacketError, match="magic"):
        Packet.decode(bytes(raw))


def test_length_mismatch_rejected():
    raw = Packet(PacketType.DATA, seq=1, payload=b"abcdef").encode()
    with pytest.raises(PacketError):
        Packet.decode(raw[:-2])  # payload shorter than header claims
