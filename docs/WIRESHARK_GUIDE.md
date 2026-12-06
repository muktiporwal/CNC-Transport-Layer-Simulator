# Wireshark Verification Guide

Goal: show that the project's traffic is real OS-level TCP/UDP, and identify
handshake, teardown, retransmissions and our RUDP datagrams in a capture.

## Setup (Windows)

1. Install Wireshark with **Npcap**, ticking *"Support loopback traffic"*.
2. Start Wireshark → double-click **"Adapter for loopback traffic capture"**.
3. All project traffic uses 127.0.0.1, so everything appears on this adapter.

## Capturing the TCP experiment

1. Start the capture, then run the dashboard's **TCP Experiment**.
2. The page prints the socket pair, e.g. `127.0.0.1:52514 ⇄ 127.0.0.1:52513`.
   Apply filter:

   ```
   tcp.port == 52513
   ```

3. What to identify (in order):

   | Packet | Flags column | Meaning |
   |---|---|---|
   | 1 | `[SYN]` | client → server: synchronize, carries client ISN |
   | 2 | `[SYN, ACK]` | server → client: its ISN + ack of client's | 
   | 3 | `[ACK]` | client → server: handshake complete |
   | ... | `[PSH, ACK]` | the length-prefixed application messages |
   | end | `[FIN, ACK]` ×2 + ACKs | orderly bidirectional termination |

4. Useful views:
   - *Statistics → Flow Graph* (TCP flow): the handshake as a ladder diagram.
   - Seq/Ack columns: Wireshark shows **relative** sequence numbers starting
     at 0 (Preferences → Protocols → TCP to see raw ISNs).
   - `tcp.analysis.retransmission` as a filter: on clean loopback it should be
     empty — a talking point (loopback rarely drops; real loss recovery is
     demonstrated in our RUDP timeline instead).

## Capturing UDP / Reliable UDP

1. Capture during the **UDP** or **Reliable UDP** experiment with filter:

   ```
   udp and ip.addr == 127.0.0.1
   ```

2. Each datagram shows the 8-byte UDP header (src port, dst port, length,
   checksum) — compare with TCP's 20+ bytes.
3. Click a RUDP datagram → the payload begins with our header: bytes
   `52 55` ("RU" magic), then version `01`, type (`00` DATA / `01` ACK), then
   4-byte seq — readable directly in the hex pane. Small 20-byte datagrams
   flowing backwards are our ACKs.
4. During a lossy RUDP run, the same seq value appears in multiple datagrams:
   genuine retransmissions, matching the dashboard's red RETRANSMIT markers.

## Points worth making to an examiner

- UDP datagrams under loss simply *stop appearing* at the receiver — no
  recovery traffic follows, unlike the RUDP capture where retransmissions and
  ACKs are visible.
- The kernel decided TCP's segmentation: one `send_msg` call may appear as
  multiple segments (or several messages coalesce) — the byte-stream nature.
- Our impairment engine drops datagrams *before* the kernel, so a dropped
  packet does not appear in the capture at all — consistent with a router
  dropping it before the destination host.
