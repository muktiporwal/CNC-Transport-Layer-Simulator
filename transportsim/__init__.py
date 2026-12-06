"""transportsim - Intelligent Transport Layer Simulator and Performance Analyzer.

A teaching/benchmarking toolkit that demonstrates Transport Layer (OSI L4)
concepts through real socket programming:

- Real TCP and UDP communication (OS kernel protocol stack).
- A custom Reliable UDP protocol (Selective Repeat ARQ) built in user space.
- A network impairment engine (loss, delay, jitter, reordering, duplication,
  bandwidth limits) that acts on the actual datagram path.
- Educational simulations of sliding-window flow control and TCP-style
  congestion control (Slow Start / Congestion Avoidance / Fast Recovery).
"""

__version__ = "1.0.0"
