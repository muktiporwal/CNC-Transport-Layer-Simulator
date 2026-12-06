# System Architecture

## Layered view

```
┌──────────────────────────────────────────────────────────────┐
│  dashboard/app.py (Streamlit + Plotly)                       │
│  9 pages; every control calls a backend function directly    │
└──────────────┬───────────────────────────────────────────────┘
               │ plain Python function calls (no IPC needed)
┌──────────────┴───────────────────────────────────────────────┐
│  Experiment layer                                            │
│  run_tcp_experiment · run_udp_experiment · run_rudp_transfer │
│  run_benchmark · simulate_flow_control · simulate_congestion │
│  metrics.collector (JSONL log, CSV export)                   │
├──────────────────────────────────────────────────────────────┤
│  Protocol layer                                              │
│  TCPEchoServer/TCPClient      (kernel TCP, SOCK_STREAM)      │
│  UDPReceiver + sender          (kernel UDP, SOCK_DGRAM)      │
│  RUDPSender/RUDPReceiver       (Selective Repeat ARQ)        │
├──────────────────────────────────────────────────────────────┤
│  Core layer                                                  │
│  Packet (20-byte header, struct + CRC32)                     │
│  ImpairedUDPSocket (loss/delay/jitter/reorder/dup/bw/corrupt)│
│  ThrottledTCPRelay (delay/bandwidth shaping of real TCP)     │
├──────────────────────────────────────────────────────────────┤
│  OS kernel: TCP/UDP/IP over loopback (127.0.0.1)             │
└──────────────────────────────────────────────────────────────┘
```

## Key design decisions (and why)

### 1. Impairments at the sender's socket boundary
`ImpairedUDPSocket` wraps a real UDP socket. Its `sendto` decides per
datagram — drop, corrupt, delay (fixed + jitter), hold back (reordering),
duplicate, or queue behind a bandwidth token bucket — and a dedicated
scheduler thread hands the datagram to the kernel at its computed departure
time. Consequences:

- Impairments affect the **actual communication path**. A lost packet never
  reaches the receiver; a delayed one genuinely arrives late. Receivers
  measure effects independently, and tests cross-check the engine's ground
  truth against receiver observations.
- A seeded `random.Random` makes the *pattern* of impairments reproducible.
  Timings vary slightly with OS scheduling, as on real hardware.
- Alternative considered: Mininet/netem. Rejected: not available on Windows,
  heavyweight for a single-host demo, and it would hide the mechanism we want
  to show. clumsy/WinDivert need admin rights. Our approach is portable and
  transparent.

### 2. Selective Repeat ARQ (not Go-Back-N, not Stop-and-Wait)
- Stop-and-Wait wastes the link (one packet per RTT) — shown in the dashboard
  by setting window = 1.
- Go-Back-N retransmits the whole window on a single loss — wasteful under
  the loss rates we demonstrate (15–30%).
- Selective Repeat retransmits only what was actually lost, at the cost of a
  receiver reassembly buffer — the interesting trade-off, and closest to what
  modern TCP achieves with SACK.

### 3. Per-packet ACKs carrying the advertised window
Each ACK echoes the data packet's sequence number (selective acknowledgment)
and advertises `buffer_capacity − buffered` (flow control). Duplicates are
re-ACKed because a duplicate at the receiver usually means the original ACK
was lost. Packets beyond the advertised window are dropped un-ACKed — the
sender must back off, which protects the receiver's buffer.

### 4. Packet format: fixed 20-byte header via `struct`
`magic(2) version(1) type(1) seq(4) ack(4) window(2) len(2) crc32(4)`.
Big-endian ("network byte order"), mirroring how real protocol headers are
specified. CRC32 covers header+payload so corruption is detected at our layer
independently of UDP's 16-bit checksum.

### 5. ACK-path impairment
In `run_rudp_transfer` the reverse (ACK) path is impaired with the same
configuration but a decorrelated seed. This is essential for honesty: lost
ACKs → retransmissions → duplicate detection at the receiver, the full ARQ
story.

### 6. TCP is measured, not reimplemented
Python's socket API cannot observe or control kernel TCP internals (cwnd,
retransmissions). We therefore (a) measure what an application can measure —
connect time, RTT, throughput; (b) point Wireshark at the real packets for
everything else; (c) shape real TCP through `ThrottledTCPRelay` (delay and
bandwidth only — user space cannot drop individual TCP segments, and we say
so). Flow/congestion-control pages are labelled simulations for the same
reason.

### 7. Everything in one process, over loopback
Sender and receiver run as threads in one process. Benefits: one `perf_counter`
clock (valid one-way latency), no firewall prompts, fully self-contained
experiments, and the dashboard can run everything synchronously. Real TCP/UDP
packets still cross the OS loopback interface and are visible to Wireshark.

## Data flow of one RUDP transfer

```
sender.send_data(data)
  ├─ split into ≤1024 B chunks → Packet(DATA, seq=n) → encode()
  ├─ window loop: send while in_flight < min(window, advertised rwnd)
  │     └─ ImpairedUDPSocket.sendto → [drop? dup? delay? reorder? bw?] → kernel
  ├─ ACK loop: recvfrom → Packet.decode (CRC check) → slide window
  ├─ timer scan: now − last_send ≥ RTO → retransmit (count, log)
  └─ FIN ─ FIN-ACK (retried)
receiver thread
  ├─ recvfrom → decode (corrupt ⇒ drop, no ACK ⇒ sender retransmits)
  ├─ seq < base or buffered ⇒ duplicate ⇒ discard + re-ACK
  ├─ in window ⇒ buffer; deliver every in-order prefix (reassembly)
  └─ ACK(seq, rwnd = capacity − buffered) via impaired reverse path
```

Every step appends a `ProtocolEvent(t, side, event, seq)`; the dashboard's
timeline is simply a scatter plot of this log.

## Known limitations (stated, not hidden)

1. Impairments are emulated at the application layer of the sender, not in a
   physical network.
2. TCP experiments cannot include packet-level impairment from user space.
3. RUDP uses a fixed RTO (no RTT estimation à la Jacobson/Karn) and no
   congestion control — deliberate scope, listed as future work.
4. Congestion-control page simulates classic Tahoe/Reno, not modern CUBIC/BBR.
5. Loopback RTTs are microseconds; absolute throughput numbers reflect local
   machine speed, so comparisons between protocols under identical conditions
   are the meaningful output.
