"""Integration tests for real UDP communication under impairments."""

from transportsim.core.impairment import ImpairmentConfig
from transportsim.protocols.udp_transport import run_udp_experiment


def test_udp_clean_path_delivers_all():
    res = run_udp_experiment(datagram_count=30, payload_size=256,
                             settle_s=0.3)
    assert res.sent == 30
    assert res.receiver.unique_received == 30
    assert res.lost == 0
    assert res.delivery_ratio == 1.0
    assert res.receiver.avg_latency_ms >= 0
    assert res.throughput_kbps > 0


def test_udp_loss_is_observed_not_recovered():
    cfg = ImpairmentConfig(loss_rate=0.3, seed=42)
    res = run_udp_experiment(datagram_count=60, impairment=cfg, settle_s=0.3)
    assert res.impairment["dropped"] > 0
    # UDP performs no retransmission: exactly the non-dropped ones arrive.
    assert res.receiver.unique_received == res.sent - res.impairment["dropped"]
    assert res.lost == res.impairment["dropped"]
    assert res.delivery_ratio < 1.0


def test_udp_reordering_observed():
    cfg = ImpairmentConfig(reorder_rate=0.4, reorder_extra_delay_ms=60, seed=7)
    res = run_udp_experiment(datagram_count=40, impairment=cfg, settle_s=0.4)
    assert res.receiver.out_of_order > 0
    assert res.receiver.unique_received == 40  # reordered, not lost


def test_udp_duplicates_detected_at_app_level():
    cfg = ImpairmentConfig(duplicate_rate=1.0, seed=3)
    res = run_udp_experiment(datagram_count=15, impairment=cfg, settle_s=0.3)
    assert res.receiver.duplicates == 15
    assert res.receiver.unique_received == 15


def test_udp_latency_reflects_configured_delay():
    base = run_udp_experiment(datagram_count=10, settle_s=0.2)
    delayed = run_udp_experiment(
        datagram_count=10, settle_s=0.2,
        impairment=ImpairmentConfig(delay_ms=80))
    assert delayed.receiver.avg_latency_ms > base.receiver.avg_latency_ms + 50
