"""Integration tests for real TCP communication."""

import socket

import pytest

from transportsim.core.impairment import ThrottledTCPRelay
from transportsim.protocols.tcp_transport import (TCPClient, TCPEchoServer,
                                                  run_tcp_experiment)


def test_tcp_echo_roundtrip():
    server = TCPEchoServer()
    client = TCPClient(server.address)
    try:
        client.connect()
        rtt = client.send_and_wait_echo(b"hello transport layer")
        assert rtt > 0
        assert client.stats.messages_sent == 1
        assert client.stats.bytes_sent == len(b"hello transport layer")
        assert client.stats.connect_time_ms > 0
        assert client.stats.peer_addr == server.address
    finally:
        client.close()
        server.close()


def test_tcp_experiment_collects_real_stats():
    stats = run_tcp_experiment(message_count=10, payload_size=256)
    assert stats.messages_sent == 10
    assert stats.bytes_sent == 10 * 256
    assert stats.bytes_received == 10 * 256
    assert len(stats.rtts_ms) == 10
    assert stats.throughput_kbps > 0


def test_tcp_connection_failure_raises():
    # Nothing listens on this port (we bind+close to find a free one).
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    dead_port = probe.getsockname()[1]
    probe.close()
    client = TCPClient(("127.0.0.1", dead_port), timeout_s=1.0)
    with pytest.raises(OSError):
        client.connect()


def test_tcp_through_delaying_relay_increases_rtt():
    server = TCPEchoServer()
    relay = ThrottledTCPRelay(server.address, delay_ms=50)
    try:
        direct = run_tcp_experiment(message_count=5, payload_size=64,
                                    server_addr=server.address)
        shaped = run_tcp_experiment(message_count=5, payload_size=64,
                                    server_addr=server.address,
                                    relay_addr=relay.address)
        # Relay adds >=50 ms each way; loopback RTT is well under 5 ms.
        assert shaped.avg_rtt_ms > direct.avg_rtt_ms + 50
    finally:
        relay.close()
        server.close()


def test_tcp_server_survives_abrupt_client_disconnect():
    server = TCPEchoServer()
    try:
        s = socket.create_connection(server.address)
        s.send(b"\x00\x00\x10\x00partial")  # claim 4096 bytes, send 7
        s.close()  # disappear mid-message
        # Server must still accept and serve new clients afterwards.
        client = TCPClient(server.address)
        client.connect()
        assert client.send_and_wait_echo(b"still alive") > 0
        client.close()
    finally:
        server.close()
