# Intelligent Transport Layer Simulator and Performance Analyzer
### BTech Computer Science — Computer Networks Project Report

---

## Abstract

Transport-layer protocols decide whether networked applications receive data
reliably, in order, and at a sustainable rate. This project implements and
compares three transport strategies on a single, reproducible testbed: the
operating system's TCP, the operating system's UDP, and a custom Reliable UDP
(RUDP) protocol implementing Selective Repeat ARQ in user space. A
deterministic network-impairment engine injects packet loss, delay, jitter,
reordering, duplication and bandwidth limits directly into the datagram path,
so protocol behaviour under adverse conditions is observed, not described. An
interactive dashboard visualizes handshakes, per-packet protocol events,
sliding-window flow control, congestion-window dynamics and a file-transfer
benchmark with SHA-256 integrity verification. All displayed statistics are
measured live; a 58-test automated suite validates every mechanism.

## 1. Introduction

The Transport Layer (OSI Layer 4) provides end-to-end, process-to-process
communication on top of the Network Layer's host-to-host, best-effort packet
delivery. Its two dominant Internet protocols embody opposite philosophies:
TCP (connection-oriented, reliable byte stream) and UDP (connectionless,
best-effort datagrams). Understanding *why* TCP needs sequence numbers,
acknowledgements, retransmission timers, sliding windows and congestion
control is best achieved by building those mechanisms oneself and watching
them fail or succeed under controlled network conditions — which is what this
project does.

## 2. Problem statement

Standard networking courses teach ARQ, flow control and congestion control on
paper; standard student projects implement a TCP/UDP chat that demonstrates
none of them. There is a gap: a tool that (a) uses real sockets, (b) makes
every reliability mechanism observable packet-by-packet, (c) subjects
protocols to reproducible adverse conditions, and (d) quantifies the
resulting trade-offs.

## 3. Objectives

1. Demonstrate real TCP connection management (handshake, teardown) and
   measure its application-visible performance.
2. Demonstrate UDP's best-effort nature: observed loss, reordering,
   duplication with no recovery.
3. Design and implement a reliable transport protocol over UDP (custom header,
   sequence numbers, ACKs, timeout/retransmission, duplicate detection,
   reassembly, sliding window with receiver-advertised flow control).
4. Build a configurable, seeded network-impairment engine acting on the real
   datagram path.
5. Visualize sliding-window flow control and classic TCP congestion control.
6. Benchmark TCP vs UDP vs RUDP (throughput, latency, loss, retransmissions,
   delivery ratio, transfer time, file integrity via SHA-256).
7. Verify protocol behaviour with Wireshark captures and automated tests.

## 4. Existing systems and limitations

- **Packet Tracer / GNS3**: excellent for routing/switching topology study;
  do not expose transport-protocol internals or allow custom protocol design.
- **ns-2/ns-3**: research-grade simulators; steep learning curve, simulation
  only — no real sockets, no live demonstration value.
- **Mininet + netem**: real network emulation, Linux-only, requires root, and
  treats transport protocols as black boxes.
- **Typical chat-app projects**: real sockets but demonstrate no Layer-4
  mechanism beyond "connect and send".

**Proposed system** combines real sockets with a user-space reliability
implementation and a transparent impairment engine, on any OS, with every
mechanism instrumented.

## 5. Transport Layer background (summary)

**Services**: process addressing via 16-bit ports; segmentation/reassembly;
multiplexing/demultiplexing; optionally reliability, ordering, flow control,
congestion control.

**TCP**: connection-oriented. Three-way handshake (SYN → SYN-ACK → ACK)
synchronizes initial sequence numbers; data bytes are numbered; cumulative
(and with SACK, selective) acknowledgements; retransmission on timeout (RTO
from estimated RTT, Jacobson's algorithm) or fast retransmit on 3 duplicate
ACKs; flow control via the receiver's advertised window; congestion control
via cwnd (Slow Start, Congestion Avoidance/AIMD, Fast Recovery in Reno;
CUBIC/BBR in modern stacks); teardown via FIN/ACK pairs; byte-stream
abstraction (no message boundaries).

**UDP**: connectionless. 8-byte header (source port, destination port,
length, checksum). Preserves datagram boundaries; provides nothing else.
Favoured where latency beats completeness (DNS, VoIP, games, QUIC's
substrate).

**ARQ strategies**: Stop-and-Wait (1 packet/RTT), Go-Back-N (sender window,
cumulative ACKs, full-window retransmit on loss), Selective Repeat (both-side
windows, individual ACKs, selective retransmission — our choice; §Architecture
gives the justification).

## 6. System architecture, modules, algorithms

See [ARCHITECTURE.md](ARCHITECTURE.md) for the full layered diagram, module
descriptions, the RUDP data-flow walkthrough, and design-decision rationale.

### Selective Repeat sender (pseudocode, as implemented)

```
base ← 0; next ← 0; acked ← ∅; in_flight ← {}
while base < N:
    while next < N and |in_flight| < min(W, rwnd):
        send DATA(next); in_flight[next] ← now; next++
    if ACK(a, rwnd') received within poll interval:
        rwnd ← rwnd'; acked ← acked ∪ {a}; delete in_flight[a]
        while base ∈ acked: base++            # slide window
    for seq in in_flight where now − sent(seq) ≥ RTO:
        if retries(seq) ≥ MAX: abort
        resend DATA(seq)                      # selective retransmission
send FIN until FIN-ACK (bounded retries)
```

### Selective Repeat receiver

```
base ← 0; buffer ← {}
on DATA(seq, payload):
    if seq < base or seq ∈ buffer:  duplicate → discard, re-ACK
    elif seq ≥ base + capacity:     window full → drop, NO ack
    else: buffer[seq] ← payload
          while base ∈ buffer: deliver(buffer.pop(base)); base++
    send ACK(seq, rwnd = capacity − |buffer|)
```

## 7. Experimental methodology

Every experiment is parameterized (counts, sizes, window, RTO) plus an
impairment configuration **including a random seed**; the seed fixes the
impairment pattern, making runs reproducible. Each run is appended to
`results/experiments.jsonl` with its full configuration and measured metrics,
exportable to CSV. Latency uses `time.perf_counter()` (sender and receiver
share one process clock); throughput = delivered bits / measured transfer
time; integrity = SHA-256(sent) vs SHA-256(received).

## 8. Test cases and results

58 automated tests (pytest), all passing. Representative cases:

| # | Scenario | Expected | Observed |
|---|---|---|---|
| 1 | TCP echo, 10×256 B | all echoed, RTT > 0, stats consistent | pass |
| 2 | TCP connect to dead port | exception raised | pass |
| 3 | TCP client vanishes mid-message | server keeps serving others | pass |
| 4 | UDP, 30 datagrams, clean | 100% delivery | pass |
| 5 | UDP, 30% seeded loss | delivered = sent − engine drops; no recovery | pass |
| 6 | UDP reordering 40% | out-of-order arrivals observed, none lost | pass |
| 7 | UDP duplication 100% | every datagram seen twice, dedupe counts 15 | pass |
| 8 | RUDP, 25% loss | bytes identical to sent; retransmissions > 0 | pass |
| 9 | RUDP reordering | in-order delivery via reassembly buffer | pass |
| 10 | RUDP duplicates | discarded and re-ACKed | pass |
| 11 | RUDP corruption 20% | CRC32 rejects; data still intact after retx | pass |
| 12 | RUDP 100% loss | aborts gracefully with error after max retries | pass |
| 13 | Flow control, slow consumer | rwnd hits 0, sender blocks, no overflow | pass |
| 14 | Congestion sim | cwnd doubles in Slow Start; halves on 3-dup-ACK; cwnd=1 on timeout; sawtooth | pass |
| 15 | File benchmark under 15% loss | TCP intact, UDP corrupted, RUDP intact with retx | pass |
| 16 | SHA-256 known vector | matches published digest | pass |

Reproduce with: `python -m pytest -v`.

### Observed behaviour (qualitative, from dashboard runs)

- Under loss, plain UDP throughput stays high but delivery ratio drops
  proportionally; RUDP maintains a 100% delivery ratio at the cost of
  `retransmissions ≈ loss_rate × transmissions / (1 − loss_rate)` and reduced
  goodput; TCP on clean loopback is fastest (kernel-optimized).
- Shrinking RUDP's window toward 1 collapses throughput toward stop-and-wait;
  enlarging it past the receiver's buffer does nothing — the advertised window
  caps it (flow control working).
- Raising RTO under loss hurts completion time (idle waiting); lowering it
  too far causes spurious retransmissions — the classic RTO tension.

## 9. Limitations

Listed in [ARCHITECTURE.md](ARCHITECTURE.md) §Known limitations: emulated (not
physical) impairments; no packet-level TCP impairment from user space; fixed
RTO and no congestion control in RUDP; classic (not modern) congestion
algorithms in the simulation; loopback-scale absolute numbers.

## 10. Future scope

Adaptive RTO (Jacobson/Karn), congestion control for RUDP (AIMD → it would
then approximate TCP over UDP, i.e., the QUIC idea), SACK-style block ACKs,
two-host operation across a real LAN, netem/Mininet integration on Linux,
pcap parsing to auto-annotate Wireshark captures.

## 11. Conclusion

The project demonstrates, with running code and measurable results, why each
transport-layer mechanism exists: sequence numbers to detect loss and
reordering, ACKs and timers to recover, buffers and advertised windows to
protect receivers, and congestion windows to protect the network. The custom
RUDP protocol delivers byte-perfect files over paths that corrupt plain UDP
transfers, at a quantified retransmission cost — the central trade-off of
reliable transport.

## 12. References

1. A. S. Tanenbaum, N. Feamster, D. Wetherall, *Computer Networks*, 6th ed.
2. J. F. Kurose, K. W. Ross, *Computer Networking: A Top-Down Approach*, 8th ed.
3. RFC 9293 — Transmission Control Protocol (TCP).
4. RFC 768 — User Datagram Protocol.
5. RFC 5681 — TCP Congestion Control.
6. RFC 2018 — TCP Selective Acknowledgment Options.
7. V. Jacobson, "Congestion Avoidance and Control", SIGCOMM '88.
8. Python Software Foundation, *socket — Low-level networking interface*.
