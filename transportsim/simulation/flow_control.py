"""Sliding-window flow-control simulation (discrete time steps).

This is an *educational simulation* (clearly labelled as such in the UI): a
step-by-step model of a sender, a receiver buffer and an application consuming
from that buffer, showing how the advertised receive window (rwnd) throttles
the sender and prevents buffer overflow - the same mechanism our real RUDP
implementation uses (its receiver advertises ``buffer_capacity - buffered``
in every ACK) and that TCP implements with the window field in its header.

Why a simulation here rather than live sockets: flow control is easiest to
*see* when producer and consumer rates are exactly controllable per time step.
The live counterpart is demonstrated in the RUDP experiment with a small
receiver buffer.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field


@dataclass
class FlowControlStep:
    """State of the whole system after one time step."""

    step: int
    send_base: int            # oldest unacked packet
    next_seq: int             # next packet the sender may create
    effective_window: int     # min(sender window, advertised rwnd)
    in_flight: int
    sent_this_step: int
    acked_this_step: int
    buffer_used: int
    buffer_capacity: int
    rwnd: int                 # window the receiver advertises
    consumed_this_step: int
    sender_blocked: bool      # True when rwnd throttled the sender to zero


@dataclass
class FlowControlResult:
    steps: list[FlowControlStep] = field(default_factory=list)
    total_packets: int = 0
    blocked_steps: int = 0
    max_buffer_used: int = 0

    @property
    def overflowed(self) -> bool:
        return self.max_buffer_used > (self.steps[0].buffer_capacity
                                       if self.steps else 0)


def simulate_flow_control(total_packets: int = 60,
                          sender_window: int = 8,
                          buffer_capacity: int = 12,
                          consume_rate: float = 1.0,
                          network_per_step: int = 4,
                          seed: int | None = 42) -> FlowControlResult:
    """Simulate a transfer step by step.

    Per step: the sender may transmit up to ``min(sender_window, rwnd)``
    outstanding packets (the network carries at most ``network_per_step`` of
    them into the buffer per step), the application consumes about
    ``consume_rate`` packets from the buffer, and the receiver ACKs what
    entered the buffer, advertising ``buffer_capacity - buffer_used``.
    A slow consumer therefore visibly closes the window and blocks the sender.
    """
    rng = random.Random(seed)
    result = FlowControlResult(total_packets=total_packets)

    send_base = 0
    next_seq = 0
    in_flight = 0
    buffer_used = 0
    rwnd = buffer_capacity
    consume_acc = 0.0
    step = 0

    while send_base < total_packets and step < 10_000:
        step += 1

        # --- sender side: fill the effective window --------------------
        effective = min(sender_window, rwnd)
        sent = 0
        while (next_seq < total_packets and in_flight < effective):
            next_seq += 1
            in_flight += 1
            sent += 1

        # --- network delivers up to network_per_step packets ------------
        deliverable = min(in_flight, network_per_step,
                          buffer_capacity - buffer_used)
        buffer_used += deliverable
        acked = deliverable
        in_flight -= deliverable
        send_base += deliverable

        # --- application consumes from the buffer ----------------------
        consume_acc += consume_rate * rng.uniform(0.8, 1.2)
        consumed = min(int(consume_acc), buffer_used)
        consume_acc -= consumed
        buffer_used -= consumed

        # --- receiver advertises remaining space ------------------------
        rwnd = buffer_capacity - buffer_used
        blocked = (min(sender_window, rwnd) <= in_flight) and rwnd <= 0

        result.max_buffer_used = max(result.max_buffer_used, buffer_used)
        if blocked:
            result.blocked_steps += 1
        result.steps.append(FlowControlStep(
            step=step, send_base=send_base, next_seq=next_seq,
            effective_window=effective, in_flight=in_flight,
            sent_this_step=sent, acked_this_step=acked,
            buffer_used=buffer_used, buffer_capacity=buffer_capacity,
            rwnd=rwnd, consumed_this_step=consumed, sender_blocked=blocked,
        ))
    return result
