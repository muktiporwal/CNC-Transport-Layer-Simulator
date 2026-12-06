# Intelligent Transport Layer Simulator and Performance Analyzer

A Computer Networks project demonstrating **OSI Layer 4 (Transport Layer)**
concepts through real socket programming: real TCP and UDP communication, a
**custom Reliable UDP protocol (Selective Repeat ARQ)** built in user space, a
**network impairment engine** that acts on the actual datagram path, and
educational simulations of **flow control** and **congestion control** — all
wired into an interactive Streamlit dashboard.

## Quick start (Windows)

```bat
cd d:\Projects\CNCProject
python -m pip install -r requirements.txt
python -m streamlit run dashboard\app.py
```

The dashboard opens at <http://localhost:8501>.

Run the test suite (58 tests):

```bat
python -m pytest
```

## What is real, emulated, and simulated

| Component | Status |
|---|---|
| TCP / UDP communication | **Real** OS kernel sockets over loopback |
| Reliable UDP (seq, ACK, timeout, retransmit, dedupe, reassembly, sliding window) | **Real** — implemented in this project, every event logged |
| Loss / delay / jitter / reorder / duplicate / bandwidth / corruption | **Emulated** on the real datagram path (a dropped packet is never handed to the kernel), seeded ⇒ reproducible |
| Flow-control & congestion-control visualizations | **Labelled educational simulations** (the kernel does not expose TCP's cwnd to applications) |

No statistic in the dashboard is hardcoded; everything is measured from the
experiment you just ran.

## Project structure

```
transportsim/
  config.py                      defaults (hosts, ports, protocol parameters)
  core/packet.py                 custom 20-byte packet header + CRC32 (struct)
  core/impairment.py             impairment engine + throttled TCP relay
  protocols/tcp_transport.py     real TCP echo server/client + metrics
  protocols/udp_transport.py     real UDP sender/receiver + observation
  protocols/reliable_udp.py      Selective Repeat ARQ over UDP (the core)
  simulation/flow_control.py     sliding-window flow-control simulation
  simulation/congestion_control.py  Slow Start / AIMD / Reno / Tahoe simulation
  metrics/collector.py           experiment log (JSONL) + CSV export
  benchmark/file_transfer.py     TCP vs UDP vs RUDP file benchmark + SHA-256
dashboard/app.py                 Streamlit dashboard (9 pages)
tests/                           pytest unit + integration tests
docs/                            report, demo guide, Wireshark guide, viva Q&A
results/                         experiment logs (created at runtime)
```

## Documentation

- [docs/PROJECT_REPORT.md](docs/PROJECT_REPORT.md) — full project report
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — system architecture & design decisions
- [docs/DEMO_GUIDE.md](docs/DEMO_GUIDE.md) — step-by-step professor demonstration
- [docs/WIRESHARK_GUIDE.md](docs/WIRESHARK_GUIDE.md) — capturing & reading the handshake
- [docs/VIVA_QA.md](docs/VIVA_QA.md) — likely viva questions with answers

## Requirements

Python 3.10+ (developed on 3.12), Windows/Linux/macOS. Wireshark optional,
for the packet-capture demonstration (install Npcap with loopback support on
Windows).
