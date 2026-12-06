"""Integration tests for the custom Reliable UDP (Selective Repeat) protocol."""

import os
import random

from transportsim.core.impairment import ImpairmentConfig
from transportsim.protocols.reliable_udp import run_rudp_transfer


def _payload(size: int, seed: int = 0) -> bytes:
    return bytes(random.Random(seed).getrandbits(8) for _ in range(size))


def test_rudp_clean_transfer():
    data = _payload(16 * 1024)
    res = run_rudp_transfer(data, payload_size=1024)
    assert res.ok
    assert res.received_data == data
    assert res.retransmissions == 0
    assert res.data_packets == 16
    assert res.efficiency == 1.0


def test_rudp_recovers_from_heavy_loss():
    data = _payload(8 * 1024, seed=1)
    cfg = ImpairmentConfig(loss_rate=0.25, seed=11)
    res = run_rudp_transfer(data, impairment=cfg, timeout_s=0.1)
    assert res.ok, res.error
    assert res.received_data == data          # full integrity despite loss
    assert res.retransmissions > 0            # recovery actually happened
    assert res.efficiency < 1.0


def test_rudp_handles_reordering():
    data = _payload(12 * 1024, seed=2)
    cfg = ImpairmentConfig(reorder_rate=0.4, reorder_extra_delay_ms=50, seed=4)
    res = run_rudp_transfer(data, impairment=cfg, timeout_s=0.3)
    assert res.ok, res.error
    assert res.received_data == data          # reassembled in order
    assert res.out_of_order_buffered > 0      # receiver really buffered


def test_rudp_duplicate_detection():
    data = _payload(6 * 1024, seed=3)
    cfg = ImpairmentConfig(duplicate_rate=0.8, seed=5)
    res = run_rudp_transfer(data, impairment=cfg)
    assert res.ok, res.error
    assert res.received_data == data
    assert res.duplicate_data_at_receiver > 0  # dupes detected and discarded


def test_rudp_survives_corruption_via_checksum():
    data = _payload(8 * 1024, seed=4)
    cfg = ImpairmentConfig(corruption_rate=0.2, seed=6)
    res = run_rudp_transfer(data, impairment=cfg, timeout_s=0.1)
    assert res.ok, res.error
    assert res.received_data == data
    assert res.corrupted_dropped > 0          # bad checksums were rejected
    assert res.retransmissions > 0            # and the data was resent


def test_rudp_combined_hostile_network():
    data = _payload(10 * 1024, seed=5)
    cfg = ImpairmentConfig(loss_rate=0.15, duplicate_rate=0.1,
                           reorder_rate=0.2, jitter_ms=10, seed=99)
    res = run_rudp_transfer(data, impairment=cfg, timeout_s=0.15)
    assert res.ok, res.error
    assert res.received_data == data


def test_rudp_aborts_on_total_blackout():
    data = _payload(2 * 1024, seed=6)
    cfg = ImpairmentConfig(loss_rate=1.0, seed=1)
    res = run_rudp_transfer(data, impairment=cfg, timeout_s=0.02,
                            impair_acks=False)
    assert not res.ok
    assert "abandoned" in res.error


def test_rudp_window_one_behaves_like_stop_and_wait():
    data = _payload(4 * 1024, seed=7)
    res = run_rudp_transfer(data, window_size=1)
    assert res.ok
    assert res.received_data == data
    # With W=1 at most one packet is ever in flight; events must alternate
    # SEND -> ACK_RECV for consecutive sequence numbers.
    sends = [e.seq for e in res.events
             if e.side == "sender" and e.event == "SEND"]
    assert sends == sorted(sends)


def test_rudp_event_log_is_consistent():
    data = _payload(4 * 1024, seed=8)
    res = run_rudp_transfer(data, impairment=ImpairmentConfig(loss_rate=0.2,
                                                              seed=2),
                            timeout_s=0.1)
    assert res.ok
    kinds = {e.event for e in res.events}
    assert {"SEND", "ACK_RECV", "DELIVERED"} <= kinds
    delivered = [e.seq for e in res.events if e.event == "DELIVERED"]
    assert delivered == sorted(delivered)     # strictly in-order delivery


def test_rudp_empty_payload():
    res = run_rudp_transfer(b"")
    assert res.ok
    assert res.received_data == b""
