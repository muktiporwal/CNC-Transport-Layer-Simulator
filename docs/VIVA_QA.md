# Viva Questions & Answers

## Protocol fundamentals

**Q. Why does the Transport Layer exist when the Network Layer already delivers packets?**
IP delivers host-to-host, best-effort. The transport layer adds
process-to-process delivery (ports), and optionally reliability, ordering,
flow control and congestion control. Different applications need different
subsets — hence multiple transport protocols.

**Q. Why does TCP need a THREE-way handshake — why not two?**
Both sides must know that *their own* initial sequence number was received.
Two ways would confirm only the client's ISN. The third ACK also protects
against historic duplicate SYNs creating half-open connections.

**Q. What exactly are sequence numbers for?**
Loss detection (gaps), duplicate detection (repeats), and reordering
(reassembly key). TCP numbers *bytes*; our RUDP numbers *packets* — simpler,
at the cost of fixed-size retransmission units.

**Q. Difference between flow control and congestion control?**
Flow control protects the *receiver* (its buffer), driven by the advertised
window. Congestion control protects the *network*, driven by inferred loss or
delay (cwnd). TCP sends at min(rwnd, cwnd). Our RUDP implements only flow
control — stated as a design scope decision.

**Q. Why did you choose Selective Repeat over Go-Back-N?**
At our demonstrated loss rates (15–30%), GBN retransmits the entire window on
every loss, wasting bandwidth; SR retransmits only lost packets, at the cost
of receiver buffering and per-packet ACKs. We can show the cost empirically:
efficiency = data_packets / transmissions on the dashboard.

**Q. What happens in your protocol when an ACK is lost?**
The sender's RTO expires and it retransmits; the receiver sees a duplicate
(seq < base or already buffered), discards it, and re-ACKs — because the
duplicate is evidence the first ACK never arrived. Visible as orange
DUPLICATE events in the timeline.

**Q. How do you detect corruption?**
CRC32 over header+payload in our header. A corrupted datagram fails decode,
is dropped without an ACK, and the sender's timeout recovers it. (UDP also
has a 16-bit ones-complement checksum; ours is independent and demonstrable.)

**Q. What is your RTO? Why is choosing it hard?**
Fixed, configurable (default 150–250 ms). Too low ⇒ spurious retransmissions
(duplicates); too high ⇒ idle waiting on each loss. Real TCP estimates it
from smoothed RTT and variance (Jacobson), with Karn's rule ignoring
retransmitted samples — listed as future work; we can demonstrate both
failure modes live by moving the slider.

**Q. Maximum window size for Selective Repeat?**
≤ half the sequence-number space, else a retransmitted old packet is
indistinguishable from a new one. With 32-bit seqs and windows ≤ 64, we are
nowhere near the bound, but the constraint is acknowledged.

## Implementation

**Q. Is your TCP handshake implemented by you?**
No — and that is the honest point. `socket.create_connection()` asks the OS
kernel, which performs SYN/SYN-ACK/ACK; we measure its duration and show the
packets in Wireshark. User space cannot (and should not) reimplement it on a
SOCK_STREAM socket. Reliability mechanisms we *did* implement live in the
RUDP module over SOCK_DGRAM.

**Q. Why can't you show TCP's congestion window from Python?**
The socket API exposes no cwnd. It lives in kernel memory per connection
(Linux exposes some via `ss -i`/TCP_INFO; Windows does not portably). Hence
the congestion page is a clearly-labelled simulation of Tahoe/Reno.

**Q. How do your impairments work, and are the statistics real?**
A wrapper around the real UDP socket decides per datagram (seeded RNG):
drop ⇒ never reaches the kernel; delay/jitter/reorder ⇒ a scheduler thread
hands it to the kernel later; duplicate ⇒ sent twice; bandwidth ⇒ departure
times spaced by bits/rate. Receivers measure effects independently, and the
tests cross-check engine ground truth vs receiver observation.

**Q. Why loopback? Isn't that unrealistic?**
Loopback gives reproducibility, a shared clock for one-way latency, and
self-contained demos; the impairment engine supplies the "network". Packets
still traverse the real OS stack and are Wireshark-visible. The architecture
runs unchanged across two hosts (bind to a LAN IP) — only one-way latency
measurement would then need clock sync.

**Q. How is the transfer verified?**
SHA-256 of sent vs received bytes, computed on both ends of every file
benchmark; plus byte equality assertions in tests.

**Q. Thread safety?**
Sender/receiver/scheduler run in separate threads. Shared state (receiver
buffer+base, impairment queue/stats) is guarded by locks or a condition
variable; sockets have timeouts so threads terminate; `close()` is idempotent.

**Q. TCP is a byte stream — how do you send 'messages' over it?**
4-byte big-endian length prefix framing (`send_msg`/`recv_msg` loop until the
full length is read). UDP needs no framing — datagram boundaries are
preserved. This contrast is itself a transport-layer lesson.

## Performance

**Q. Why is TCP fastest in your benchmark?**
It runs in the kernel (no per-packet Python overhead, no user-space timers)
over clean loopback, with decades of optimization. The benchmark's point is
not absolute speed but the reliability/cost trade-off under identical loss
for UDP vs RUDP.

**Q. Expected retransmissions for loss rate p?**
Each transmission succeeds with ≈(1−p) (data) ×(1−p') (ACK). Expected
transmissions per packet ≈ 1/((1−p)(1−p')); retransmission overhead grows
super-linearly as p→1 — observable by sweeping the loss slider.

**Q. What does window size do to throughput?**
Up to the bandwidth-delay product, throughput ≈ W·MSS/RTT (window-limited).
Beyond receiver buffer or network capacity, more window only adds queueing or
loss. W=1 degenerates to stop-and-wait: one packet per RTT.

**Q. Why does Reno beat Tahoe on average?**
After 3 dup-ACKs Reno resumes from cwnd/2 (fast recovery) instead of 1, so
the sawtooth oscillates between cwnd/2 and capacity rather than repeatedly
restarting from Slow Start. Both pages show measured averages.

**Q. Where would plain UDP still be the right choice?**
Real-time media/games (a late packet is useless — retransmission adds
latency), DNS (single query/response, app-level retry), and as the substrate
of QUIC, which — like our RUDP, but production-grade — rebuilds reliability
in user space to escape kernel TCP's rigidity.
