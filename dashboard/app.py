"""Intelligent Transport Layer Simulator and Performance Analyzer - dashboard.

Every number displayed here is measured from a live experiment executed by the
transportsim backend when you press a Run button. Nothing is hardcoded.

Run with:  streamlit run dashboard/app.py
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from transportsim.benchmark.file_transfer import run_benchmark
from transportsim.core.impairment import ImpairmentConfig, ThrottledTCPRelay
from transportsim.metrics.collector import ExperimentRecord, ResultsStore
from transportsim.protocols.reliable_udp import run_rudp_transfer
from transportsim.protocols.tcp_transport import TCPEchoServer, run_tcp_experiment
from transportsim.protocols.udp_transport import run_udp_experiment
from transportsim.simulation.congestion_control import simulate_congestion_control
from transportsim.simulation.flow_control import simulate_flow_control

st.set_page_config(page_title="Transport Layer Simulator", page_icon="🌐",
                   layout="wide")

store = ResultsStore()


# --------------------------------------------------------------- helpers --

def impairment_controls(key: str, defaults: dict | None = None) -> ImpairmentConfig:
    """Shared sidebar-style impairment controls; returns a validated config."""
    d = defaults or {}
    c1, c2, c3 = st.columns(3)
    with c1:
        loss = st.slider("Packet loss %", 0, 90, d.get("loss", 0), key=f"{key}_loss")
        dup = st.slider("Duplicate %", 0, 90, d.get("dup", 0), key=f"{key}_dup")
    with c2:
        delay = st.slider("Delay (ms)", 0, 500, d.get("delay", 0), key=f"{key}_delay")
        jitter = st.slider("Jitter (ms)", 0, 200, d.get("jitter", 0), key=f"{key}_jit")
    with c3:
        reorder = st.slider("Reorder %", 0, 90, d.get("reorder", 0), key=f"{key}_re")
        bw = st.slider("Bandwidth limit (kbps, 0=off)", 0, 5000,
                       d.get("bw", 0), step=50, key=f"{key}_bw")
    seed = st.number_input("Random seed (reproducibility)", 0, 10_000,
                           d.get("seed", 42), key=f"{key}_seed")
    return ImpairmentConfig(loss_rate=loss / 100, duplicate_rate=dup / 100,
                            reorder_rate=reorder / 100, delay_ms=delay,
                            jitter_ms=jitter, bandwidth_kbps=bw, seed=int(seed))


def save_record(protocol: str, experiment: str, config: dict, metrics: dict) -> None:
    store.save(ExperimentRecord(protocol=protocol, experiment=experiment,
                                config=config, metrics=metrics))
    st.caption("✅ Result saved to the experiment log (see *Experiment Reports*).")


def impairment_dict(cfg: ImpairmentConfig) -> dict:
    return {k: v for k, v in cfg.__dict__.items() if v}


# ------------------------------------------------------------------ pages --

def page_home() -> None:
    st.title("🌐 Intelligent Transport Layer Simulator & Performance Analyzer")
    st.markdown("""
This application demonstrates **OSI Layer 4 (Transport Layer)** concepts through
**real socket programming** — not canned animations. Three transport strategies
are implemented and compared:

| | **TCP** | **UDP** | **Custom Reliable UDP** |
|---|---|---|---|
| Implemented by | OS kernel (`SOCK_STREAM`) | OS kernel (`SOCK_DGRAM`) | **This project**, in user space over UDP |
| Connection | 3-way handshake (SYN, SYN-ACK, ACK) | None | SYN-less; FIN/FIN-ACK teardown |
| Reliability | Yes (seq/ack/retransmit) | No | Yes — **Selective Repeat ARQ** |
| Ordering | Yes | No | Yes (receiver reassembly buffer) |
| Flow control | Advertised window | No | Advertised window in every ACK |
| Congestion control | Yes (CUBIC/BBR in modern OSes) | No | No (fixed window — by design) |
| Boundaries | Byte stream | Datagrams | Datagrams |

### What is real vs. simulated (we are explicit about this)
- **Real:** all TCP/UDP/RUDP traffic uses real sockets over loopback. The RUDP
  mechanisms (sequence numbers, ACKs, timeouts, retransmission, duplicate
  detection, reassembly, sliding window) run in our own code and are logged
  packet-by-packet.
- **Emulated:** network impairments (loss, delay, jitter, reordering,
  duplication, bandwidth) are injected on the *actual datagram path* by the
  impairment engine — a dropped packet is never handed to the kernel.
- **Simulated:** the Flow Control and Congestion Control visualization pages are
  controlled educational simulations, because the kernel does not expose TCP's
  internal cwnd to applications. They are labelled as such.

### OSI context
`Application → Presentation → Session → ` **`Transport (this project)`**
` → Network → Data Link → Physical`

The Transport Layer provides end-to-end, process-to-process delivery
(addressed by **ports**), segmentation/reassembly, and — depending on the
protocol — reliability, ordering, flow control and congestion control.
    """)


def page_tcp() -> None:
    st.title("TCP Experiment (real kernel TCP)")
    st.markdown("""
Runs a real TCP echo server and client over loopback. The kernel performs the
**three-way handshake** when the client connects and the **FIN/ACK teardown**
when it closes — capture on Wireshark's loopback adapter to see them
(filter: `tcp.port == <port shown below>`).
""")
    c1, c2, c3 = st.columns(3)
    msgs = c1.number_input("Messages", 1, 500, 20)
    size = c2.number_input("Payload size (bytes)", 16, 65536, 1024)
    relay_delay = c3.number_input("Relay delay ms (0 = direct)", 0, 500, 0,
                                  help="Routes the connection through a TCP relay "
                                       "that adds latency — shapes a REAL TCP "
                                       "connection. (User-space code cannot drop "
                                       "individual TCP segments; the kernel owns "
                                       "retransmission.)")
    if st.button("▶ Run TCP experiment", type="primary"):
        with st.spinner("Running real TCP transfer..."):
            server = TCPEchoServer()
            relay = None
            try:
                if relay_delay:
                    relay = ThrottledTCPRelay(server.address, delay_ms=relay_delay)
                stats = run_tcp_experiment(int(msgs), int(size),
                                           server_addr=server.address,
                                           relay_addr=relay.address if relay else None)
            finally:
                if relay:
                    relay.close()
                server.close()
        a, b, c, d = st.columns(4)
        a.metric("Connect time (handshake)", f"{stats.connect_time_ms:.2f} ms")
        b.metric("Avg RTT", f"{stats.avg_rtt_ms:.2f} ms")
        c.metric("Throughput", f"{stats.throughput_kbps:,.0f} kbps")
        d.metric("Bytes echoed", f"{stats.bytes_received:,}")
        st.info(f"**Socket four-tuple for Wireshark:** "
                f"{stats.local_addr[0]}:{stats.local_addr[1]} ⇄ "
                f"{stats.peer_addr[0]}:{stats.peer_addr[1]}  "
                f"(filter: `tcp.port == {stats.peer_addr[1]}`)")
        fig = go.Figure(go.Scatter(y=stats.rtts_ms, mode="lines+markers",
                                   name="RTT"))
        fig.update_layout(title="Per-message round-trip time",
                          xaxis_title="message #", yaxis_title="RTT (ms)",
                          height=350)
        st.plotly_chart(fig, width="stretch")
        save_record("TCP", "echo", {"messages": int(msgs), "payload": int(size),
                                    "relay_delay_ms": int(relay_delay)},
                    {"connect_ms": round(stats.connect_time_ms, 3),
                     "avg_rtt_ms": round(stats.avg_rtt_ms, 3),
                     "throughput_kbps": round(stats.throughput_kbps, 1),
                     "bytes": stats.bytes_sent})


def page_udp() -> None:
    st.title("UDP Experiment (real kernel UDP, impaired path)")
    st.markdown("UDP is **connectionless and best-effort**: whatever the network "
                "drops, reorders or duplicates simply stays that way. The receiver "
                "below reports exactly what arrived.")
    c1, c2 = st.columns(2)
    count = c1.number_input("Datagrams to send", 1, 2000, 60)
    size = c2.number_input("Payload size (bytes)", 16, 1400, 512)
    st.subheader("Network conditions (applied to the real datagram path)")
    cfg = impairment_controls("udp", {"loss": 20, "reorder": 10})
    if st.button("▶ Run UDP experiment", type="primary"):
        with st.spinner("Sending datagrams..."):
            res = run_udp_experiment(int(count), int(size), impairment=cfg)
        a, b, c, d, e = st.columns(5)
        a.metric("Sent", res.sent)
        b.metric("Delivered (unique)", res.receiver.unique_received,
                 delta=f"-{res.lost} lost", delta_color="inverse")
        c.metric("Out of order", res.receiver.out_of_order)
        d.metric("Duplicates", res.receiver.duplicates)
        e.metric("Avg latency", f"{res.receiver.avg_latency_ms:.1f} ms")
        st.caption(f"Impairment engine ground truth: {res.impairment} — compare "
                   "with what the receiver observed above.")
        received = res.receiver.received_seqs
        fig = go.Figure()
        fig.add_bar(x=list(range(res.sent)),
                    y=[1 if s in received else 0 for s in range(res.sent)],
                    marker_color=["#2ca02c" if s in received else "#d62728"
                                  for s in range(res.sent)])
        fig.update_layout(title="Delivery map (green = arrived, red = lost; "
                                "UDP never retransmits)",
                          xaxis_title="sequence number", yaxis_visible=False,
                          height=250)
        st.plotly_chart(fig, width="stretch")
        if res.receiver.arrivals:
            order = [seq for seq, _ in res.receiver.arrivals]
            fig2 = go.Figure(go.Scatter(y=order, mode="markers",
                                        marker=dict(size=5)))
            fig2.update_layout(title="Arrival order (a monotone line = in order; "
                                     "dips = reordering)",
                               xaxis_title="arrival #", yaxis_title="seq",
                               height=300)
            st.plotly_chart(fig2, width="stretch")
        save_record("UDP", "datagram-burst",
                    {"count": int(count), "payload": int(size),
                     **impairment_dict(cfg)},
                    {"delivered": res.receiver.unique_received, "lost": res.lost,
                     "out_of_order": res.receiver.out_of_order,
                     "duplicates": res.receiver.duplicates,
                     "avg_latency_ms": round(res.receiver.avg_latency_ms, 2),
                     "delivery_ratio": round(res.delivery_ratio, 3),
                     "throughput_kbps": round(res.throughput_kbps, 1)})


def page_rudp() -> None:
    st.title("Reliable UDP Experiment (our Selective Repeat ARQ)")
    st.markdown("""
Our custom protocol adds to raw UDP: **20-byte header with sequence numbers &
CRC32**, per-packet **ACKs**, **timeout + retransmission**, **duplicate
detection**, **in-order reassembly**, and a **sliding sender window** bounded
by the receiver's advertised window. ACKs travel through the same impaired
network, so a lost ACK genuinely causes a retransmission and a duplicate.
""")
    c1, c2, c3, c4 = st.columns(4)
    size_kb = c1.number_input("Data size (KB)", 1, 512, 16)
    window = c2.number_input("Sender window (packets)", 1, 64, 8)
    timeout = c3.number_input("Timeout / RTO (ms)", 10, 2000, 150)
    chunk = c4.number_input("Payload per packet (bytes)", 64, 1380, 1024)
    st.subheader("Network conditions")
    cfg = impairment_controls("rudp", {"loss": 20, "reorder": 10})
    if st.button("▶ Run Reliable UDP transfer", type="primary"):
        import random as _r
        data = bytes(_r.Random(int(cfg.seed or 0)).getrandbits(8)
                     for _ in range(int(size_kb) * 1024))
        with st.spinner("Transferring with Selective Repeat ARQ..."):
            res = run_rudp_transfer(data, window_size=int(window),
                                    timeout_s=timeout / 1000,
                                    payload_size=int(chunk), impairment=cfg)
        if res.ok:
            st.success(f"✅ Transfer complete and verified: all "
                       f"{res.bytes_delivered:,} bytes delivered intact.")
        else:
            st.error(f"Transfer failed: {res.error}")
        a, b, c, d, e = st.columns(5)
        a.metric("Data packets", res.data_packets)
        b.metric("Transmissions", res.transmissions,
                 delta=f"+{res.retransmissions} retx", delta_color="inverse")
        c.metric("Duplicates discarded", res.duplicate_data_at_receiver)
        d.metric("Efficiency", f"{res.efficiency * 100:.0f} %")
        e.metric("Throughput", f"{res.throughput_kbps:,.0f} kbps")
        # Packet-level timeline.
        ev = pd.DataFrame([e.__dict__ for e in res.events])
        if not ev.empty:
            shown = ev[ev.event.isin(["SEND", "RETRANSMIT", "ACK_RECV",
                                      "DUPLICATE", "DELIVERED", "BUFFERED"])]
            colors = {"SEND": "#1f77b4", "RETRANSMIT": "#d62728",
                      "ACK_RECV": "#2ca02c", "DUPLICATE": "#ff7f0e",
                      "DELIVERED": "#9467bd", "BUFFERED": "#8c564b"}
            fig = go.Figure()
            for name, grp in shown.groupby("event"):
                fig.add_scatter(x=grp.t, y=grp.seq, mode="markers", name=name,
                                marker=dict(color=colors.get(name), size=7))
            fig.update_layout(title="Packet-level protocol timeline "
                                    "(every marker = one real protocol event)",
                              xaxis_title="time (s)",
                              yaxis_title="sequence number", height=450)
            st.plotly_chart(fig, width="stretch")
            with st.expander("Raw event log"):
                st.dataframe(ev, width="stretch", height=300)
        save_record("RUDP", "reliable-transfer",
                    {"size_kb": int(size_kb), "window": int(window),
                     "timeout_ms": int(timeout), **impairment_dict(cfg)},
                    {"ok": res.ok, "transmissions": res.transmissions,
                     "retransmissions": res.retransmissions,
                     "duplicates": res.duplicate_data_at_receiver,
                     "efficiency": round(res.efficiency, 3),
                     "throughput_kbps": round(res.throughput_kbps, 1),
                     "duration_s": round(res.duration_s, 3)})


def page_netsim() -> None:
    st.title("Network Condition Simulator")
    st.markdown("""
The impairment engine intercepts datagrams **before they reach the kernel** and
drops / delays / duplicates / reorders / throttles them for real — then the
UDP and RUDP pages run their protocols over this path. This page exercises the
engine directly so you can verify that the configured conditions actually occur.

**Reproducibility:** decisions come from a seeded RNG, so the same seed gives
the same loss/duplication pattern on every run. *(These are emulated
impairments at the sender's application layer — honest substitute for a lossy
physical network, with identical observable effects on the protocols.)*
""")
    count = st.number_input("Probe datagrams", 10, 2000, 100)
    cfg = impairment_controls("sim", {"loss": 25, "dup": 10, "reorder": 15,
                                      "delay": 30, "jitter": 20})
    if st.button("▶ Probe the network path", type="primary"):
        with st.spinner("Probing..."):
            res = run_udp_experiment(int(count), 256, impairment=cfg)
        eng = res.impairment
        a, b, c, d = st.columns(4)
        a.metric("Offered → forwarded", f"{eng['offered']} → {eng['forwarded']}")
        b.metric("Dropped by engine", eng["dropped"])
        c.metric("Duplicated / reordered", f"{eng['duplicated']} / {eng['reordered']}")
        d.metric("Observed avg latency", f"{res.receiver.avg_latency_ms:.1f} ms")
        st.markdown("**Cross-check (engine ground truth vs. receiver observation):**")
        df = pd.DataFrame({
            "Metric": ["Lost", "Duplicates", "Out-of-order arrivals"],
            "Engine did": [eng["dropped"], eng["duplicated"], eng["reordered"]],
            "Receiver observed": [res.lost, res.receiver.duplicates,
                                  res.receiver.out_of_order],
        })
        st.dataframe(df, width="stretch", hide_index=True)
        st.caption("Reordered counts can differ slightly: holding a packet back "
                   "only causes visible reordering if another packet overtakes "
                   "it, and one held packet can overtake several.")
        if res.receiver.arrivals:
            lat = [l for _, l in res.receiver.arrivals]
            fig = go.Figure(go.Histogram(x=lat, nbinsx=40))
            fig.update_layout(title="One-way latency distribution "
                                    "(delay + jitter visible here)",
                              xaxis_title="latency (ms)", height=300)
            st.plotly_chart(fig, width="stretch")


def page_flow() -> None:
    st.title("Flow Control — Sliding Window (educational simulation)")
    st.markdown("""
Shows how the **advertised receive window (rwnd)** throttles the sender so the
receiver's buffer never overflows. The same mechanism runs live in our RUDP
protocol (every ACK advertises `buffer_capacity − buffered`); this page uses a
step-by-step simulation so producer/consumer rates are exactly controllable.
""")
    c1, c2, c3, c4 = st.columns(4)
    total = c1.number_input("Packets to transfer", 10, 500, 80)
    swnd = c2.number_input("Sender window", 1, 32, 8)
    buf = c3.number_input("Receiver buffer (packets)", 2, 64, 10)
    rate = c4.number_input("App consume rate (pkts/step)", 0.1, 10.0, 0.8,
                           step=0.1)
    if st.button("▶ Simulate", type="primary"):
        res = simulate_flow_control(int(total), int(swnd), int(buf),
                                    float(rate), seed=42)
        df = pd.DataFrame([s.__dict__ for s in res.steps])
        a, b, c = st.columns(3)
        a.metric("Steps to finish", len(res.steps))
        b.metric("Sender blocked (rwnd=0)", f"{res.blocked_steps} steps")
        c.metric("Max buffer fill", f"{res.max_buffer_used}/{int(buf)} "
                                    f"{'(no overflow ✅)' if not res.overflowed else '(OVERFLOW!)'}")
        fig = go.Figure()
        fig.add_scatter(x=df.step, y=df.buffer_used, name="receiver buffer used",
                        fill="tozeroy")
        fig.add_scatter(x=df.step, y=df.rwnd, name="advertised window (rwnd)")
        fig.add_scatter(x=df.step, y=df.in_flight, name="packets in flight")
        fig.add_hline(y=int(buf), line_dash="dot",
                      annotation_text="buffer capacity")
        blocked = df[df.sender_blocked]
        if not blocked.empty:
            fig.add_scatter(x=blocked.step, y=[0] * len(blocked),
                            mode="markers", name="sender BLOCKED",
                            marker=dict(symbol="x", color="red", size=9))
        fig.update_layout(title="Sliding-window flow control over time",
                          xaxis_title="time step", yaxis_title="packets",
                          height=450)
        st.plotly_chart(fig, width="stretch")
        st.markdown("Reduce the consume rate or buffer size and re-run: rwnd "
                    "collapses to 0 and the sender stalls — **flow control "
                    "protecting a slow receiver**.")


def page_congestion() -> None:
    st.title("Congestion Control (educational simulation of classic TCP)")
    st.warning("Simulates the **textbook algorithms** — Slow Start, Congestion "
               "Avoidance (AIMD), Fast Recovery (Reno), timeout fallback. "
               "Modern kernels use CUBIC/BBR, which this does not claim to "
               "reproduce; the kernel also never exposes cwnd to applications, "
               "which is why this is a simulation.")
    c1, c2, c3, c4, c5 = st.columns(5)
    rounds = c1.number_input("RTT rounds", 20, 1000, 150)
    cap = c2.number_input("Bottleneck capacity (segments/RTT)", 4, 200, 24)
    bufsz = c3.number_input("Router buffer (segments)", 0, 64, 6)
    loss = c4.number_input("Random loss %", 0.0, 20.0, 0.0, step=0.5)
    variant = c5.selectbox("Variant", ["reno", "tahoe"])
    if st.button("▶ Simulate", type="primary"):
        res = simulate_congestion_control(int(rounds), int(cap), int(bufsz),
                                          loss / 100, variant=variant, seed=7)
        df = pd.DataFrame([{**r.__dict__, "phase": r.phase.value,
                            "event": r.event.value} for r in res.rounds])
        a, b, c, d = st.columns(4)
        a.metric("Loss events", res.loss_events)
        b.metric("Timeouts", res.timeouts)
        c.metric("Avg cwnd", f"{res.avg_cwnd:.1f} MSS")
        d.metric("Delivered / sent", f"{res.total_delivered}/{res.total_sent}")
        fig = go.Figure()
        fig.add_scatter(x=df.round_no, y=df.cwnd, name="cwnd",
                        line=dict(width=2))
        fig.add_scatter(x=df.round_no, y=df.ssthresh, name="ssthresh",
                        line=dict(dash="dash"))
        fig.add_hline(y=int(cap), line_dash="dot",
                      annotation_text="bottleneck capacity")
        dups = df[df.event == "triple_dup_ack"]
        tos = df[df.event == "timeout"]
        fig.add_scatter(x=dups.round_no, y=dups.cwnd, mode="markers",
                        name="3-dup-ACK (halve)", marker=dict(color="orange",
                                                              size=10, symbol="triangle-down"))
        fig.add_scatter(x=tos.round_no, y=tos.cwnd, mode="markers",
                        name="timeout (cwnd→1)", marker=dict(color="red",
                                                             size=10, symbol="x"))
        fig.update_layout(title=f"Congestion window evolution ({variant.upper()}) "
                                "— the classic sawtooth",
                          xaxis_title="RTT round", yaxis_title="segments (MSS)",
                          height=450)
        st.plotly_chart(fig, width="stretch")
        fig2 = go.Figure()
        fig2.add_bar(x=df.round_no, y=df.delivered, name="delivered")
        fig2.add_bar(x=df.round_no, y=df.lost, name="lost",
                     marker_color="#d62728")
        fig2.update_layout(barmode="stack", height=250,
                           title="Per-round transmission outcome",
                           xaxis_title="RTT round", yaxis_title="segments")
        st.plotly_chart(fig2, width="stretch")


def page_compare() -> None:
    st.title("Performance Comparison — TCP vs UDP vs Reliable UDP")
    st.markdown("Transfers the **same file** over all three protocols under the "
                "same network conditions (TCP runs over clean loopback — see "
                "note), then verifies integrity with **SHA-256**.")
    c1, c2, c3 = st.columns(3)
    size_kb = c1.number_input("File size (KB)", 4, 1024, 64)
    window = c2.number_input("RUDP window", 1, 64, 8)
    timeout = c3.number_input("RUDP timeout (ms)", 10, 1000, 100)
    st.subheader("Network conditions (applied to UDP & RUDP datagram paths)")
    st.caption("Kernel TCP cannot be packet-impaired from user space; it runs "
               "on clean loopback and serves as the reliability baseline.")
    cfg = impairment_controls("cmp", {"loss": 15})
    if st.button("▶ Run benchmark", type="primary"):
        with st.spinner("Transferring the file three times..."):
            results = run_benchmark(int(size_kb), impairment=cfg,
                                    window_size=int(window),
                                    timeout_s=timeout / 1000,
                                    seed=int(cfg.seed or 42))
        rows = []
        for r in results:
            rows.append({
                "Protocol": r.protocol,
                "Integrity (SHA-256)": "✅ intact" if r.intact else "❌ CORRUPTED",
                "Time (s)": round(r.duration_s, 3),
                "Throughput (kbps)": round(r.throughput_kbps, 1),
                "Bytes received": r.bytes_received,
                "Lost chunks": r.packets_lost,
                "Retransmissions": r.retransmissions,
            })
        st.dataframe(pd.DataFrame(rows), width="stretch",
                     hide_index=True)
        cA, cB = st.columns(2)
        with cA:
            fig = go.Figure(go.Bar(x=[r.protocol for r in results],
                                   y=[r.throughput_kbps for r in results],
                                   marker_color=["#1f77b4", "#ff7f0e", "#2ca02c"]))
            fig.update_layout(title="Throughput (kbps)", height=350)
            st.plotly_chart(fig, width="stretch")
        with cB:
            fig = go.Figure(go.Bar(x=[r.protocol for r in results],
                                   y=[r.duration_s for r in results],
                                   marker_color=["#1f77b4", "#ff7f0e", "#2ca02c"]))
            fig.update_layout(title="Transfer time (s)", height=350)
            st.plotly_chart(fig, width="stretch")
        for r in results:
            with st.expander(f"{r.protocol}: checksums & details"):
                st.code(f"sent     SHA-256: {r.sha_sent}\n"
                        f"received SHA-256: {r.sha_received}\n"
                        f"match: {r.intact}\nextra: {r.extra}")
        for r in results:
            save_record(r.protocol, "file-benchmark",
                        {"size_kb": int(size_kb), **impairment_dict(cfg)},
                        {"intact": r.intact, "time_s": round(r.duration_s, 3),
                         "throughput_kbps": round(r.throughput_kbps, 1),
                         "lost": r.packets_lost,
                         "retransmissions": r.retransmissions})


def page_reports() -> None:
    st.title("Experiment Reports")
    records = store.load()
    if not records:
        st.info("No experiments saved yet. Run any experiment and it is logged "
                "here automatically, together with its full configuration "
                "(including the random seed) so it can be reproduced.")
        return
    st.metric("Saved experiments", len(records))
    df = pd.DataFrame([r.flat() for r in records])
    protos = st.multiselect("Filter protocols",
                            sorted(df.protocol.unique()),
                            default=list(sorted(df.protocol.unique())))
    view = df[df.protocol.isin(protos)]
    st.dataframe(view, width="stretch", height=400)
    c1, c2 = st.columns(2)
    with c1:
        st.download_button("⬇ Export CSV", view.to_csv(index=False),
                           "experiments.csv", "text/csv")
    with c2:
        if st.button("🗑 Clear experiment log"):
            store.clear()
            st.rerun()
    if "m_throughput_kbps" in view.columns:
        tp = view.dropna(subset=["m_throughput_kbps"])
        if not tp.empty:
            fig = go.Figure()
            for proto, grp in tp.groupby("protocol"):
                fig.add_box(y=grp.m_throughput_kbps, name=proto)
            fig.update_layout(title="Throughput across all saved runs",
                              yaxis_title="kbps", height=400)
            st.plotly_chart(fig, width="stretch")


PAGES = {
    "🏠 Home / Overview": page_home,
    "🔌 TCP Experiment": page_tcp,
    "📨 UDP Experiment": page_udp,
    "🛡️ Reliable UDP Experiment": page_rudp,
    "🌩️ Network Simulator": page_netsim,
    "🪟 Flow Control": page_flow,
    "📈 Congestion Control": page_congestion,
    "⚖️ Performance Comparison": page_compare,
    "📋 Experiment Reports": page_reports,
}

choice = st.sidebar.radio("Navigate", list(PAGES))
st.sidebar.markdown("---")
st.sidebar.caption("All statistics are measured live from real socket "
                   "experiments run by the transportsim backend. "
                   "Simulated pages are labelled explicitly.")
PAGES[choice]()
