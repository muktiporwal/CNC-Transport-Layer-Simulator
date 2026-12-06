# Professor Demonstration Guide

Total time ≈ 15–20 minutes. Before starting:

```bat
cd d:\Projects\CNCProject
python -m streamlit run dashboard\app.py
```

Optionally start Wireshark on the loopback adapter (see WIRESHARK_GUIDE.md).

---

## 1. Frame the project (1 min) — *Home page*
Point at the real/emulated/simulated table. Key sentence: *"Nothing on this
dashboard is hardcoded — every number comes from the experiment we run live."*

## 2. TCP three-way handshake (2 min) — *TCP Experiment*
1. Start Wireshark with filter `tcp.port == 5` (refine after the run).
2. Run with 20 messages. Show connect time, RTT chart, throughput.
3. The page prints the exact port pair; set Wireshark filter to it and show
   **SYN → SYN-ACK → ACK** at the top and **FIN/ACK** at the bottom.
4. Say explicitly: these are produced by the OS kernel — Python asked for a
   connection, the kernel did the handshake; that is why reliability must be
   *reimplemented* if one wants it over UDP.
5. Re-run with relay delay = 100 ms: RTT jumps accordingly on a *real* TCP
   connection shaped by our relay.

## 3. UDP best-effort behaviour (2 min) — *UDP Experiment*
1. Run with 0% everything: 100% delivery (loopback is kind).
2. Set loss 20%, reorder 10%: show the red gaps in the delivery map (never
   recovered), the arrival-order dips, duplicate count.
3. Point at the caption comparing the impairment engine's ground truth with
   what the receiver independently observed.

## 4. Reliable UDP recovery (4 min) — *Reliable UDP Experiment* (the core)
1. Run clean: efficiency 100%, no retransmissions.
2. Set loss 25%: transfer still completes **byte-perfect**; show
   retransmissions count and the timeline — blue SEND, red RETRANSMIT, green
   ACK, orange DUPLICATE, purple DELIVERED.
3. Walk one story in the timeline: a SEND with no green ACK → TIMEOUT →
   RETRANSMIT → ACK → DELIVERED.
4. Duplicates: explain they arise from lost ACKs (ACK path is impaired too)
   and are discarded by sequence number.
5. Window-size effect: first set **Delay = 20 ms** (loopback RTT is otherwise
   microseconds and hides the effect), then compare window = 1 vs 16:
   throughput collapses at W=1 (stop-and-wait, ~1 packet per RTT) and scales
   roughly with W (measured: 128 kbps at W=1 vs ~1,500 kbps at W=16 over a
   40 ms RTT).

## 5. Network simulator validation (1 min) — *Network Simulator*
Run a probe; show the ground-truth vs observed cross-check table and the
latency histogram shaped by delay+jitter. Mention the fixed seed ⇒ identical
loss pattern on re-run (re-run to prove it).

## 6. Flow control (2 min) — *Flow Control*
1. Defaults: buffer never exceeds capacity.
2. Set consume rate 0.3, buffer 6: rwnd hits 0, red X marks = sender blocked.
   Sentence: *"The receiver's advertised window throttles the sender — this
   exact mechanism runs live inside our RUDP ACKs."*

## 7. Congestion control (2 min) — *Congestion Control*
1. Run Reno: identify Slow Start (exponential), Congestion Avoidance
   (linear), orange triangles (3-dup-ACK ⇒ halve), red X (timeout ⇒ cwnd=1).
   The sawtooth.
2. Switch to Tahoe: every loss resets to 1 — visibly worse average cwnd.
3. Repeat the honesty disclaimer: textbook algorithms, simulated, because the
   kernel exposes neither cwnd nor its CUBIC/BBR internals.

## 8. Benchmark + integrity (3 min) — *Performance Comparison*
1. 64 KB file, 15% loss. Results: **TCP intact** (kernel reliability),
   **UDP corrupted** (SHA-256 mismatch, lost chunks listed), **RUDP intact**
   with the retransmission bill shown.
2. Open the checksum expanders — two SHA-256 digests per protocol, matching
   or not.

## 9. Reports (1 min) — *Experiment Reports*
Show the accumulated log with full configurations (including seeds), filter
by protocol, export CSV.

## 10. Tests (1 min) — terminal
```bat
python -m pytest -v
```
58 tests covering packets, impairments, TCP, UDP, RUDP, simulations, file
integrity. Offer the professor to pick any scenario from the list.

---

### Pre-demo checklist
- [ ] `python -m pytest` green
- [ ] Dashboard starts, Home renders
- [ ] Wireshark + Npcap loopback capture working (`Adapter for loopback`)
- [ ] Close other Streamlit instances (port clash)
