"""Educational TCP congestion-control simulation (Tahoe and Reno).

HONESTY NOTE (repeated in the UI and docs): this module simulates the
*classic textbook algorithms* - Slow Start, Congestion Avoidance (AIMD),
Fast Retransmit/Fast Recovery (Reno) and timeout fallback (Tahoe behaviour).
Modern operating systems use more advanced variants (CUBIC on Linux/Windows,
BBR, ...) with pacing, SACK and RTT estimation; we do NOT claim to reproduce
those. The point is to visualize how cwnd/ssthresh evolve and why the famous
"sawtooth" appears. Real TCP congestion control cannot be observed from
Python's socket API at all - the kernel owns it - which is exactly why a
controlled simulation is the right teaching tool here.

Model: time advances in RTT-sized rounds. Each round the sender transmits
``cwnd`` segments through a bottleneck link of ``capacity`` segments/round
with a small buffer; exceeding capacity+buffer causes loss (plus optional
random loss). Loss detected by triple-duplicate-ACK (probabilistic, Reno)
halves cwnd; a timeout resets cwnd to 1 MSS.
"""

from __future__ import annotations

import enum
import random
from dataclasses import dataclass, field


class CCPhase(str, enum.Enum):
    SLOW_START = "slow_start"
    CONGESTION_AVOIDANCE = "congestion_avoidance"
    FAST_RECOVERY = "fast_recovery"


class CCEvent(str, enum.Enum):
    NONE = "none"
    TRIPLE_DUP_ACK = "triple_dup_ack"   # multiplicative decrease
    TIMEOUT = "timeout"                 # back to cwnd = 1


@dataclass
class CCRound:
    """One RTT round of the simulation."""

    round_no: int
    cwnd: float            # segments (MSS units)
    ssthresh: float
    phase: CCPhase
    sent: int
    delivered: int
    lost: int
    event: CCEvent


@dataclass
class CCResult:
    rounds: list[CCRound] = field(default_factory=list)
    variant: str = "reno"
    total_sent: int = 0
    total_delivered: int = 0
    total_lost: int = 0
    loss_events: int = 0
    timeouts: int = 0

    @property
    def avg_cwnd(self) -> float:
        return (sum(r.cwnd for r in self.rounds) / len(self.rounds)
                if self.rounds else 0.0)


def simulate_congestion_control(rounds: int = 120,
                                capacity: int = 32,
                                buffer_size: int = 8,
                                random_loss_rate: float = 0.0,
                                initial_ssthresh: float = 24.0,
                                variant: str = "reno",
                                timeout_probability: float = 0.15,
                                seed: int | None = 7) -> CCResult:
    """Simulate ``rounds`` RTTs of a single flow through a bottleneck.

    variant: "reno" (fast recovery on 3 dup ACKs) or "tahoe" (every loss is
    treated like a timeout: cwnd -> 1).
    ``timeout_probability``: chance that a given loss event manifests as a
    full timeout rather than triple-dup-ACK (e.g. when a whole window tail
    is lost and no dup ACKs can be generated).
    """
    if variant not in ("reno", "tahoe"):
        raise ValueError(f"unknown variant {variant!r}")
    rng = random.Random(seed)
    result = CCResult(variant=variant)

    cwnd = 1.0
    ssthresh = float(initial_ssthresh)
    phase = CCPhase.SLOW_START

    for rnd in range(1, rounds + 1):
        sent = max(1, int(cwnd))
        # Bottleneck: everything beyond capacity + buffer is dropped.
        overflow = max(0, sent - (capacity + buffer_size))
        random_losses = sum(1 for _ in range(sent - overflow)
                            if rng.random() < random_loss_rate)
        lost = overflow + random_losses
        delivered = sent - lost
        event = CCEvent.NONE

        if lost > 0:
            result.loss_events += 1
            is_timeout = (rng.random() < timeout_probability) or variant == "tahoe"
            ssthresh = max(cwnd / 2.0, 2.0)
            if is_timeout:
                event = CCEvent.TIMEOUT
                result.timeouts += 1
                cwnd = 1.0
                phase = CCPhase.SLOW_START
            else:  # Reno fast retransmit + fast recovery
                event = CCEvent.TRIPLE_DUP_ACK
                cwnd = ssthresh  # multiplicative decrease (halving)
                phase = CCPhase.FAST_RECOVERY
        else:
            if phase is CCPhase.FAST_RECOVERY:
                phase = CCPhase.CONGESTION_AVOIDANCE
            if phase is CCPhase.SLOW_START:
                cwnd *= 2.0  # exponential growth: +1 MSS per ACK
                if cwnd >= ssthresh:
                    cwnd = ssthresh
                    phase = CCPhase.CONGESTION_AVOIDANCE
            else:  # additive increase: +1 MSS per RTT
                cwnd += 1.0

        result.total_sent += sent
        result.total_delivered += delivered
        result.total_lost += lost
        result.rounds.append(CCRound(
            round_no=rnd, cwnd=round(cwnd, 2), ssthresh=round(ssthresh, 2),
            phase=phase, sent=sent, delivered=delivered, lost=lost,
            event=event,
        ))
    return result
