"""报文级 TCP DES、RFC 3021、VLSM 校验器测试：机制断言 + 完成性/重传性质 + 边界。"""
import random
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from learnforge.verifiers import cn_algos as cn  # noqa: E402
from learnforge import verifiers  # noqa: E402


class TcpDES(unittest.TestCase):
    def test_no_loss_slow_start_then_ca(self):
        r = cn.tcp_packet_des(40, 16, losses=())
        self.assertTrue(r["completed"])
        self.assertEqual(r["retransmissions"], 0)
        self.assertEqual(r["timeouts"], 0)
        self.assertGreater(r["cwnd_final"], 16)  # 进入拥塞避免后超过 ssthresh

    def test_reno_fast_recovery_mechanism(self):
        r = cn.tcp_packet_des(40, 16, losses=(15,), algo="reno")
        self.assertTrue(r["completed"])
        self.assertGreaterEqual(r["fast_recovers"], 1)
        enters = [t for t in r["trace"] if t["event"] == "fr_enter"]
        exits = [t for t in r["trace"] if t["event"] == "fr_exit"]
        self.assertTrue(enters and exits)
        # 进入时 cwnd = ssthresh + 3（膨胀），退出时 cwnd = ssthresh（压缩）
        e = enters[0]
        self.assertAlmostEqual(e["cwnd"], e["ssthresh"] + 3, places=3)
        x = exits[0]
        self.assertAlmostEqual(x["cwnd"], x["ssthresh"], places=3)

    def test_newreno_partial_ack(self):
        r = cn.tcp_packet_des(50, 16, losses=(15, 18), algo="newreno")
        self.assertTrue(r["completed"])
        self.assertTrue(any(t["event"] == "newreno_partial_ack" for t in r["trace"]))

    def test_karn_rtt_estimation(self):
        r = cn.tcp_packet_des(30, 16, losses=(), rtt_s=0.2)
        est = r["rtt_estimate"]
        self.assertIsNotNone(est["srtt"])
        self.assertAlmostEqual(est["srtt"], 0.2, delta=0.05)  # 收敛到基础 RTT
        self.assertGreater(est["rto"], est["srtt"])

    def test_completion_and_retrans_property(self):
        rng = random.Random(5)
        for _ in range(40):
            n = rng.randint(10, 60)
            losses = tuple(rng.sample(range(n), rng.randint(0, min(4, n))))
            algo = rng.choice(["reno", "newreno", "tahoe"])
            r = cn.tcp_packet_des(n, 16, losses=losses, algo=algo)
            self.assertTrue(r["completed"], f"n={n} losses={losses} algo={algo}")
            self.assertGreaterEqual(r["retransmissions"], len(set(losses)))
            self.assertLessEqual(r["cwnd_final"], 10000)

    def test_tahoe_vs_reno(self):
        tahoe = cn.tcp_packet_des(40, 16, losses=(15,), algo="tahoe")
        reno = cn.tcp_packet_des(40, 16, losses=(15,), algo="reno")
        self.assertTrue(tahoe["completed"] and reno["completed"])
        self.assertEqual(reno["fast_recovers"], 1)
        self.assertEqual(tahoe["fast_recovers"], 0)  # tahoe 不做快恢复

    def test_mode_routing(self):
        r = cn.tcp_congestion(16, mode="packet_des", total_packets=20, losses=(8,))
        self.assertEqual(r["mode"], "packet_des")
        self.assertTrue(r["completed"])
        t = cn.tcp_congestion(16, ["ack"] * 6)
        self.assertEqual(t["cwnd"], 18)  # 教学模式不变

    def test_invalid(self):
        with self.assertRaises(ValueError):
            cn.tcp_packet_des(0, 16)
        with self.assertRaises(ValueError):
            cn.tcp_packet_des(10, 16, losses=(99,))
        with self.assertRaises(ValueError):
            cn.tcp_packet_des(10, 16, algo="vegas")
        with self.assertRaises(ValueError):
            cn.tcp_congestion(16, mode="bad")


class RFC3021(unittest.TestCase):
    def test_31_point_to_point(self):
        r = cn.subnet("10.0.0.0/31", 1, rfc3021=True)["subnets"][0]
        self.assertEqual(r["usable_hosts"], 2)
        self.assertEqual(r["first_host"], "10.0.0.0")
        self.assertEqual(r["last_host"], "10.0.0.1")

    def test_32_host_route(self):
        r = cn.subnet("10.0.0.5/32", 1, rfc3021=True)["subnets"][0]
        self.assertEqual(r["usable_hosts"], 1)
        self.assertEqual(r["first_host"], "10.0.0.5")

    def test_classic_31_zero(self):
        r = cn.subnet("10.0.0.0/31", 1, rfc3021=False)["subnets"][0]
        self.assertEqual(r["usable_hosts"], 0)
        self.assertIsNone(r["first_host"])

    def test_vlsm_h2_uses_31(self):
        r = cn.subnet("10.0.0.0/24", [2, 2], rfc3021=True)
        self.assertEqual([s["prefix"] for s in r["subnets"]], [31, 31])
        r2 = cn.subnet("10.0.0.0/24", [2, 2], rfc3021=False)
        self.assertEqual([s["prefix"] for s in r2["subnets"]], [30, 30])


class VlsmValidate(unittest.TestCase):
    def test_full_partition_no_waste(self):
        v = cn.vlsm_validate("192.168.1.0/24",
                             [{"network": "192.168.1.0", "prefix": 25},
                              {"network": "192.168.1.128", "prefix": 25}])
        self.assertTrue(v["valid"])
        self.assertEqual(v["wasted_addresses"], 0)

    def test_overlap_detected(self):
        v = cn.vlsm_validate("192.168.1.0/24",
                             [{"network": "192.168.1.0", "prefix": 25},
                              {"network": "192.168.1.64", "prefix": 25}])
        self.assertFalse(v["valid"])
        self.assertTrue(v["overlaps"])

    def test_misaligned(self):
        v = cn.vlsm_validate("192.168.1.0/24", [{"network": "192.168.1.1", "prefix": 25}])
        self.assertFalse(v["valid"])
        self.assertTrue(v["misaligned"])

    def test_out_of_block(self):
        v = cn.vlsm_validate("192.168.1.0/24", [{"network": "192.168.2.0", "prefix": 25}])
        self.assertFalse(v["valid"])
        self.assertTrue(v["out_of_block"])

    def test_waste_proof(self):
        v = cn.vlsm_validate("192.168.1.0/24", [{"network": "192.168.1.0", "prefix": 26}])
        self.assertTrue(v["valid"])
        self.assertEqual(v["used_addresses"], 64)
        self.assertEqual(v["wasted_addresses"], 192)

    def test_generated_partition_valid(self):
        # subnet 生成的 VLSM 划分必通过校验器（自洽）
        r = cn.subnet("172.16.0.0/24", [100, 50, 25, 10])
        alloc = [{"network": s["network"], "prefix": s["prefix"]} for s in r["subnets"]]
        v = cn.vlsm_validate("172.16.0.0/24", alloc)
        self.assertTrue(v["valid"])
        self.assertEqual(v["overlaps"], [])


class Registry(unittest.TestCase):
    def test_registered(self):
        self.assertIn("cn.tcp_packet_des", verifiers.REGISTRY)
        self.assertIn("cn.vlsm_validate", verifiers.REGISTRY)


if __name__ == "__main__":
    unittest.main()