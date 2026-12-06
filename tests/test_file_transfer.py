"""File-transfer benchmark and integrity tests, plus results store tests."""

import random

from transportsim.benchmark.file_transfer import (run_benchmark, sha256_hex,
                                                  transfer_file_rudp,
                                                  transfer_file_tcp,
                                                  transfer_file_udp)
from transportsim.core.impairment import ImpairmentConfig
from transportsim.metrics.collector import ExperimentRecord, ResultsStore


def _payload(size_kb: int, seed: int = 0) -> bytes:
    return bytes(random.Random(seed).getrandbits(8) for _ in range(size_kb * 1024))


def test_tcp_file_transfer_integrity():
    data = _payload(128)
    res = transfer_file_tcp(data)
    assert res.intact
    assert res.bytes_received == len(data)
    assert res.throughput_kbps > 0


def test_udp_file_transfer_clean_path_intact():
    data = _payload(32)
    res = transfer_file_udp(data)
    assert res.intact
    assert res.packets_lost == 0


def test_udp_file_transfer_breaks_under_loss():
    data = _payload(32, seed=1)
    res = transfer_file_udp(data, impairment=ImpairmentConfig(loss_rate=0.2,
                                                              seed=10))
    assert res.packets_lost > 0
    assert not res.intact                     # the key demonstration


def test_rudp_file_transfer_survives_loss():
    data = _payload(32, seed=2)
    res = transfer_file_rudp(data, timeout_s=0.1,
                             impairment=ImpairmentConfig(loss_rate=0.2, seed=10))
    assert res.intact                          # sha256 matches despite loss
    assert res.retransmissions > 0


def test_full_benchmark_comparison():
    results = run_benchmark(size_kb=16, timeout_s=0.1,
                            impairment=ImpairmentConfig(loss_rate=0.15, seed=5))
    by_proto = {r.protocol: r for r in results}
    assert by_proto["TCP"].intact
    assert not by_proto["UDP"].intact
    assert by_proto["Reliable UDP"].intact
    assert by_proto["Reliable UDP"].retransmissions > 0


def test_sha256_helper():
    assert sha256_hex(b"") == ("e3b0c44298fc1c149afbf4c8996fb924"
                               "27ae41e4649b934ca495991b7852b855")


def test_results_store_roundtrip_and_csv(tmp_path):
    store = ResultsStore(directory=tmp_path)
    store.save(ExperimentRecord(protocol="TCP", experiment="unit",
                                config={"n": 5, "seed": 1},
                                metrics={"throughput_kbps": 123.4}))
    store.save(ExperimentRecord(protocol="UDP", experiment="unit",
                                config={"n": 5}, metrics={"lost": 2}))
    records = store.load()
    assert len(records) == 2
    assert records[0].protocol == "TCP"
    csv_path = store.export_csv()
    text = csv_path.read_text()
    assert "cfg_seed" in text and "m_throughput_kbps" in text
    assert "123.4" in text
