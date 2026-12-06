"""Tests for the flow-control and congestion-control simulations."""

import pytest

from transportsim.simulation.congestion_control import (
    CCEvent, CCPhase, simulate_congestion_control)
from transportsim.simulation.flow_control import simulate_flow_control


# ------------------------------------------------------------- flow ctrl --

def test_flow_control_completes_and_never_overflows():
    res = simulate_flow_control(total_packets=60, sender_window=8,
                                buffer_capacity=12, consume_rate=1.0, seed=42)
    assert res.steps[-1].send_base == 60
    assert res.max_buffer_used <= 12        # flow control protected the buffer
    assert not res.overflowed


def test_slow_consumer_blocks_sender():
    res = simulate_flow_control(total_packets=80, sender_window=8,
                                buffer_capacity=6, consume_rate=0.2,
                                network_per_step=6, seed=1)
    assert res.blocked_steps > 0            # rwnd reached 0 at least once
    assert any(s.rwnd == 0 for s in res.steps)
    assert res.max_buffer_used <= 6


def test_fast_consumer_never_blocks():
    res = simulate_flow_control(total_packets=60, sender_window=4,
                                buffer_capacity=20, consume_rate=6.0, seed=2)
    assert res.blocked_steps == 0


def test_window_respects_rwnd():
    res = simulate_flow_control(total_packets=50, sender_window=10,
                                buffer_capacity=5, consume_rate=0.5, seed=3)
    for s in res.steps:
        assert s.effective_window <= 10
        assert s.buffer_used <= s.buffer_capacity


# ------------------------------------------------------------ congestion --

def test_slow_start_doubles_until_ssthresh():
    res = simulate_congestion_control(rounds=20, capacity=1000,
                                      buffer_size=100, initial_ssthresh=16,
                                      random_loss_rate=0.0, seed=1)
    cwnds = [r.cwnd for r in res.rounds[:5]]
    assert cwnds == [2.0, 4.0, 8.0, 16.0, 17.0]  # 2x growth, then CA (+1)
    assert res.rounds[3].phase is CCPhase.CONGESTION_AVOIDANCE


def test_loss_triggers_multiplicative_decrease():
    res = simulate_congestion_control(rounds=100, capacity=24, buffer_size=4,
                                      variant="reno", timeout_probability=0.0,
                                      seed=2)
    assert res.loss_events > 0
    for i, r in enumerate(res.rounds):
        if r.event is CCEvent.TRIPLE_DUP_ACK:
            prev = res.rounds[i - 1].cwnd if i else 1.0
            assert r.cwnd == pytest.approx(max(prev / 2.0, 2.0))
            break
    else:
        pytest.fail("no triple-dup-ack event found")


def test_tahoe_resets_to_one_on_loss():
    res = simulate_congestion_control(rounds=80, capacity=16, buffer_size=2,
                                      variant="tahoe", seed=3)
    loss_rounds = [r for r in res.rounds if r.event is not CCEvent.NONE]
    assert loss_rounds
    assert all(r.cwnd == 1.0 for r in loss_rounds)


def test_sawtooth_pattern_exists():
    """cwnd must rise and fall repeatedly under a constrained bottleneck."""
    res = simulate_congestion_control(rounds=150, capacity=20, buffer_size=4,
                                      seed=4)
    cwnds = [r.cwnd for r in res.rounds]
    rises = sum(1 for a, b in zip(cwnds, cwnds[1:]) if b > a)
    falls = sum(1 for a, b in zip(cwnds, cwnds[1:]) if b < a)
    assert rises > 10 and falls > 2


def test_invalid_variant_rejected():
    with pytest.raises(ValueError):
        simulate_congestion_control(variant="cubic")
