"""Tests proving the impairment engine acts on the REAL datagram path."""

import socket
import time

import pytest

from transportsim.core.impairment import ImpairedUDPSocket, ImpairmentConfig


@pytest.fixture()
def udp_pair():
    recv = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    recv.bind(("127.0.0.1", 0))
    recv.settimeout(1.0)
    send = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    yield send, recv, recv.getsockname()
    send.close()
    recv.close()


def _collect(recv, expected_max, timeout_s=2.0):
    got = []
    deadline = time.time() + timeout_s
    while len(got) < expected_max and time.time() < deadline:
        try:
            data, _ = recv.recvfrom(4096)
            got.append(data)
        except socket.timeout:
            break
    return got


def test_passthrough_delivers_everything(udp_pair):
    send, recv, addr = udp_pair
    ch = ImpairedUDPSocket(send, ImpairmentConfig())
    for i in range(20):
        ch.sendto(f"m{i}".encode(), addr)
    got = _collect(recv, 20)
    ch.close()
    assert len(got) == 20
    assert ch.stats.dropped == 0


def test_total_loss_drops_everything(udp_pair):
    send, recv, addr = udp_pair
    ch = ImpairedUDPSocket(send, ImpairmentConfig(loss_rate=1.0, seed=1))
    for i in range(10):
        ch.sendto(b"x", addr)
    got = _collect(recv, 10, timeout_s=0.5)
    ch.close()
    assert got == []
    assert ch.stats.dropped == 10
    assert ch.stats.forwarded == 0


def test_partial_loss_is_seeded_and_reproducible(udp_pair):
    send, recv, addr = udp_pair
    cfg = ImpairmentConfig(loss_rate=0.4, seed=123)
    ch1 = ImpairedUDPSocket(send, cfg)
    for i in range(50):
        ch1.sendto(bytes([i]), addr)
    time.sleep(0.2)
    dropped_first = ch1.stats.dropped
    ch1.close()
    _collect(recv, 50, timeout_s=0.5)

    ch2 = ImpairedUDPSocket(send, ImpairmentConfig(loss_rate=0.4, seed=123))
    for i in range(50):
        ch2.sendto(bytes([i]), addr)
    time.sleep(0.2)
    ch2.close()
    assert ch2.stats.dropped == dropped_first  # same seed => same pattern
    assert 0 < dropped_first < 50


def test_duplication(udp_pair):
    send, recv, addr = udp_pair
    ch = ImpairedUDPSocket(send, ImpairmentConfig(duplicate_rate=1.0, seed=2))
    for i in range(5):
        ch.sendto(bytes([i]), addr)
    got = _collect(recv, 10)
    ch.close()
    assert len(got) == 10  # every datagram arrives twice
    assert ch.stats.duplicated == 5


def test_delay_is_applied(udp_pair):
    send, recv, addr = udp_pair
    ch = ImpairedUDPSocket(send, ImpairmentConfig(delay_ms=150))
    t0 = time.perf_counter()
    ch.sendto(b"delayed", addr)
    data, _ = recv.recvfrom(4096)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    ch.close()
    assert data == b"delayed"
    assert elapsed_ms >= 120  # generous lower bound for timer slop


def test_reordering_changes_arrival_order(udp_pair):
    send, recv, addr = udp_pair
    cfg = ImpairmentConfig(reorder_rate=0.5, reorder_extra_delay_ms=60, seed=5)
    ch = ImpairedUDPSocket(send, cfg)
    for i in range(20):
        ch.sendto(bytes([i]), addr)
    got = _collect(recv, 20)
    ch.close()
    order = [b[0] for b in got]
    assert len(order) == 20
    assert order != sorted(order)  # genuine out-of-order arrival
    assert ch.stats.reordered > 0


def test_bandwidth_limit_stretches_transmission(udp_pair):
    send, recv, addr = udp_pair
    # 10 datagrams x 1000 B = 80_000 bits at 100 kbps => ~0.8 s minimum.
    ch = ImpairedUDPSocket(send, ImpairmentConfig(bandwidth_kbps=100))
    t0 = time.perf_counter()
    for _ in range(10):
        ch.sendto(b"b" * 1000, addr)
    got = _collect(recv, 10, timeout_s=3.0)
    elapsed = time.perf_counter() - t0
    ch.close()
    assert len(got) == 10
    assert elapsed >= 0.6


def test_corruption_flips_bytes(udp_pair):
    send, recv, addr = udp_pair
    ch = ImpairedUDPSocket(send, ImpairmentConfig(corruption_rate=1.0, seed=9))
    ch.sendto(b"\x00" * 50, addr)
    data, _ = recv.recvfrom(4096)
    ch.close()
    assert data != b"\x00" * 50
    assert len(data) == 50


def test_invalid_config_rejected():
    with pytest.raises(ValueError):
        ImpairmentConfig(loss_rate=1.5).validate()
    with pytest.raises(ValueError):
        ImpairmentConfig(delay_ms=-1).validate()
