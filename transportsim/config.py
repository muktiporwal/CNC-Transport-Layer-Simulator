"""Central configuration for transportsim.

All ports/hosts are defaults only; every API accepts explicit overrides.
Port 0 means "let the OS pick an ephemeral port" and is what the test suite
and the dashboard use to avoid collisions.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

# Loopback is used for all experiments so that they are self-contained and
# reproducible on a single machine.
DEFAULT_HOST: str = "127.0.0.1"

# Default fixed ports (used only when the user explicitly wants stable port
# numbers, e.g. for a Wireshark capture session).
DEFAULT_TCP_PORT: int = 5400
DEFAULT_UDP_PORT: int = 5401
DEFAULT_RUDP_PORT: int = 5402

# Protocol parameters.
MAX_DATAGRAM_SIZE: int = 1400          # keep below typical 1500-byte MTU
DEFAULT_PAYLOAD_SIZE: int = 1024       # bytes of payload per packet
DEFAULT_WINDOW_SIZE: int = 8           # Selective Repeat sender window
DEFAULT_TIMEOUT_S: float = 0.25        # retransmission timeout (RTO)
MAX_RETRANSMISSIONS: int = 30          # per-packet give-up threshold

# Where experiment results (CSV/JSON) are stored.
PROJECT_ROOT: Path = Path(__file__).resolve().parent.parent
RESULTS_DIR: Path = PROJECT_ROOT / "results"


@dataclass(frozen=True)
class Endpoint:
    """A host/port pair used by clients and servers."""

    host: str = DEFAULT_HOST
    port: int = 0

    def as_tuple(self) -> tuple[str, int]:
        return (self.host, self.port)
