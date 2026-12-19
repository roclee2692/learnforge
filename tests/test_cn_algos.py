"""cn 求解器测试：边界校验 + 与独立参考实现对拍（ipaddress、整数模 2 除法、Floyd-Warshall）。"""
import ipaddress
import random
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from learnforge.verifiers import cn_algos as cn  # noqa: E402
from learnforge import verifiers  # noqa: E402


def ref_crc_remainder(bits: str, gen: str) -> str:
    """独立参考：把比特串当整数做多项式模 2 除法。"""
    g = int(gen, 2)
    r = len(gen) - 1
    v = int(bits, 2)
    gl = len(gen)
    for shift in range(len(bits) - gl, -1, -1):
        if v >> (shift + r) & 1:
            v ^= g << shift
    return format(v & ((1 << r) - 1), f"0{r}b")


def ref_floyd(nodes, edges, source):
    """独立参考：Floyd-Warshall 全源最短路（无负环时与 dijkstra/dv 对拍）。"""
    d = {u: {v: (0 if u == v else float("inf")) for v in nodes} for u in nodes}
    for u, v, w in edges:
        d[u][v] = min(d[u][v], w)
    for k in nodes:
        for i in nodes:
            for j in nodes:
                if d[i][k] + d[k][j] < d[i][j]:
                    d[i][j] = d[i][k] + d[k][j]
    return {v: (None if d[source][v] == float("inf") else d[source][v]) for v in nodes}


class Subnet(unittest.TestCase):
    def test_equal_split_reference(self):
        r = cn.subnet("192.168.1.0/24", 4)
        nets = list(ipaddress.ip_network("192.168.1.0/24").subnets(new_prefix=26))
        self.assertEqual(r["mode"], "fixed")
        self.assertEqual([s["network"] for s in r["subnets"]], [str(n.network_address) for n in nets])
        self.assertEqual([s["broadcast"] for s in r["subnets"]], [str(n.broadcast_address) for n in nets])
        self.assertEqual([s["mask"] for s in r["subnets"]], ["255.255.255.192"] * 4)
        self.assertEqual([s["usable_hosts"] for s in r["subnets"]], [62] * 4)
        self.assertEqual(r["subnets"][0]["first_host"], "192.168.1.1")
        self.assertEqual(r["subnets"][0]["last_host"], "192.168.1.62")

    def test_non_power_of_two_count(self):
        r = cn.subnet("10.0.0.0/8", 3)  # 借 2 位，取前 3 个 /10
        self.assertEqual(r["borrowed_bits"], 2)
        self.assertEqual([s["prefix"] for s in r["subnets"]], [10, 10, 10])
        self.assertEqual(r["subnets"][2]["network"], "10.128.0.0")

    def test_vlsm_reference(self):
        r = cn.subnet("192.168.10.0/24", [100, 50, 25, 10])
        self.assertEqual(r["mode"], "vlsm")
        self.assertEqual([s["need"] for s in r["subnets"]], [100, 50, 25, 10])
        self.assertEqual([s["prefix"] for s in r["subnets"]], [25, 26, 27, 28])
        self.assertEqual([s["network"] for s in r["subnets"]],
                         ["192.168.10.0", "192.168.10.128", "192.168.10.192", "192.168.10.224"])
        for s in r["subnets"]:
            self.assertGreaterEqual(s["usable_hosts"], s["need"])
            net = ipaddress.ip_network(f"{s['network']}/{s['prefix']}")
            self.assertEqual(s["broadcast"], str(net.broadcast_address))

    def test_vlsm_unsorted_input(self):
        r = cn.subnet("10.0.0.0/24", [10, 100])
        self.assertEqual([s["need"] for s in r["subnets"]], [100, 10])

    def test_host_bits_normalized(self):
        r = cn.subnet("192.168.1.77/24", 2)
        self.assertEqual(r["network"], "192.168.1.0")

    def test_capacity_and_invalid(self):
        with self.assertRaises(ValueError):
            cn.subnet("192.168.1.0/24", 512)  # /24 放不下 512 个 /33
        with self.assertRaises(ValueError):
            cn.subnet("192.168.1.0/24", [200, 200])
        with self.assertRaises(ValueError):
            cn.subnet("192.168.1.0/24", [300])
        for bad in ("192.168.1.0", "192.168.1.256/24", "192.168.1.0/33", "1.2.3/24", "abc/24"):
            with self.assertRaises(ValueError):
                cn.subnet(bad, 2)
        for bad in (0, -1, [], [0], [1.5]):
            with self.assertRaises(ValueError):
                cn.subnet("10.0.0.0/8", bad)

    def test_31_32_no_hosts(self):
        r = cn.subnet("10.0.0.0/31", 2)
        self.assertEqual([s["usable_hosts"] for s in r["subnets"]], [0, 0])
        self.assertIsNone(r["subnets"][0]["first_host"])


class CRC(unittest.TestCase):
    def test_textbook_example(self):
        # 教材经典例：数据 101001，生成多项式 x^3+x^2+1（1101）
        r = cn.crc("101001", "1101")
        self.assertEqual(r["fcs"], ref_crc_remainder("101001000", "1101"))
        self.assertEqual(r["codeword"], "101001" + r["fcs"])
        self.assertFalse(cn.crc("101001", "1101", r["codeword"])["error_detected"])

    def test_random_reference(self):
        rng = random.Random(7)
        for _ in range(60):
            data = "".join(rng.choice("01") for _ in range(rng.randint(1, 40)))
            gen = "1" + "".join(rng.choice("01") for _ in range(rng.randint(1, 8)))
            r = cn.crc(data, gen)
            self.assertEqual(r["fcs"], ref_crc_remainder(data + "0" * (len(gen) - 1), gen))
            # 码字必被整除
            self.assertEqual(ref_crc_remainder(r["codeword"], gen), "0" * (len(gen) - 1))
            self.assertFalse(cn.crc(data, gen, r["codeword"])["error_detected"])

    def test_error_detection(self):
        r = cn.crc("1101011011", "10011")
        cw = r["codeword"]
        flipped = cw[:3] + ("0" if cw[3] == "1" else "1") + cw[4:]
        chk = cn.crc("1101011011", "10011", flipped)
        self.assertTrue(chk["error_detected"])
        self.assertEqual(chk["received_remainder"], ref_crc_remainder(flipped, "10011"))

    def test_invalid_bits(self):
        for bad in ("", "102", "abc", "10 1", None):
            with self.assertRaises(ValueError):
                cn.crc(bad, "1101")
        with self.assertRaises(ValueError):
            cn.crc("1010", "0101")
        with self.assertRaises(ValueError):
            cn.crc("1010", "1")
        with self.assertRaises(ValueError):
            cn.crc("1010", "1101", "10x1")

    def test_short_received(self):
        r = cn.crc("1010", "1101", "11")
        self.assertEqual(r["received_remainder"], "011")
        self.assertTrue(r["error_detected"])


class SlidingWindow(unittest.TestCase):
    def test_stop_and_wait_formula(self):
        # 帧 1000 bit，带宽 1 Mbps，RTT 20 ms：t_trans=1ms，U=1/(1+20)=0.0476
        r = cn.sliding_window(1000, 1e6, 0.02, protocol="SW")
        self.assertEqual(r["t_trans"], 0.001)
        self.assertEqual(r["t_prop"], 0.01)
        self.assertAlmostEqual(r["utilization"], round(1 / 21, 4))

    def test_gbn_window(self):
        r = cn.sliding_window(1000, 1e6, 0.02, window_size=7, protocol="GBN", seq_bits=3)
        self.assertEqual(r["max_window"], 7)
        self.assertAlmostEqual(r["utilization"], round(7 / 21, 4))

    def test_window_clamped_to_max(self):
        r = cn.sliding_window(1000, 1e6, 0.02, window_size=8, protocol="GBN", seq_bits=3)
        self.assertEqual(r["effective_window"], 7)
        self.assertEqual(r["max_window"], 7)
        r = cn.sliding_window(1000, 1e6, 0.02, window_size=8, protocol="SR", seq_bits=3)
        self.assertEqual(r["max_window"], 4)
        self.assertEqual(r["effective_window"], 4)

    def test_utilization_capped_at_one(self):
        r = cn.sliding_window(1000, 1e6, 0.001, window_size=100, protocol="GBN")
        self.assertEqual(r["utilization"], 1.0)
        r0 = cn.sliding_window(1000, 1e6, 0, window_size=1, protocol="SW")
        self.assertEqual(r0["utilization"], 1.0)

    def test_invalid(self):
        with self.assertRaises(ValueError):
            cn.sliding_window(0, 1e6, 0.02)
        with self.assertRaises(ValueError):
            cn.sliding_window(1000, 0, 0.02)
        with self.assertRaises(ValueError):
            cn.sliding_window(1000, 1e6, -1)
        with self.assertRaises(ValueError):
            cn.sliding_window(1000, 1e6, 0.02, window_size=2, protocol="SW")
        with self.assertRaises(ValueError):
            cn.sliding_window(1000, 1e6, 0.02, protocol="XYZ")
        with self.assertRaises(ValueError):
            cn.sliding_window(1000, 1e6, 0.02, seq_bits=0)


class Routing(unittest.TestCase):
    NODES = ["A", "B", "C", "D", "E"]
    EDGES = [["A", "B", 2], ["A", "C", 5], ["B", "C", 1], ["B", "D", 4],
             ["C", "D", 1], ["D", "E", 3], ["C", "E", 7]]

    def test_dijkstra_reference(self):
        r = cn.routing(self.NODES, self.EDGES, "A")
        self.assertEqual(r["dist"], ref_floyd(self.NODES, self.EDGES, "A"))
        self.assertEqual(r["dist"], {"A": 0, "B": 2, "C": 3, "D": 4, "E": 7})
        self.assertEqual(r["prev"]["C"], "B")
        self.assertTrue(r["trace"])

    def test_dv_matches_dijkstra(self):
        dv = cn.routing(self.NODES, self.EDGES, "A", algo="dv")
        dj = cn.routing(self.NODES, self.EDGES, "A")
        self.assertEqual(dv["dist"], dj["dist"])
        self.assertTrue(dv["converged"])
        self.assertFalse(dv["negative_cycle"])
        self.assertGreaterEqual(len(dv["rounds"]), 2)

    def test_random_graphs_reference(self):
        rng = random.Random(11)
        for _ in range(40):
            nodes = [f"N{i}" for i in range(rng.randint(2, 7))]
            edges = [[u, v, rng.randint(0, 20)] for u in nodes for v in nodes
                     if u != v and rng.random() < 0.4]
            src = rng.choice(nodes)
            ref = ref_floyd(nodes, edges, src)
            self.assertEqual(cn.routing(nodes, edges, src)["dist"], ref)
            self.assertEqual(cn.routing(nodes, edges, src, algo="dv")["dist"], ref)

    def test_unreachable(self):
        r = cn.routing(["A", "B"], [["A", "B", 1]], "B")
        self.assertIsNone(r["dist"]["A"])
        self.assertIsNone(r["prev"]["A"])

    def test_dv_negative_edge_converges(self):
        r = cn.routing(["A", "B", "C"], [["A", "B", 4], ["A", "C", 5], ["B", "C", -3]], "A", algo="dv")
        self.assertEqual(r["dist"]["C"], 1)
        self.assertFalse(r["negative_cycle"])
        self.assertTrue(r["converged"])

    def test_dv_negative_cycle(self):
        edges = [["A", "B", 1], ["B", "C", -2], ["C", "A", -1]]
        r = cn.routing(["A", "B", "C"], edges, "A", algo="dv")
        self.assertTrue(r["negative_cycle"])
        self.assertFalse(r["converged"])

    def test_dijkstra_rejects_negative(self):
        with self.assertRaises(ValueError):
            cn.routing(["A", "B"], [["A", "B", -1]], "A")

    def test_invalid_args(self):
        with self.assertRaises(ValueError):
            cn.routing([], [], "A")
        with self.assertRaises(ValueError):
            cn.routing(["A", "A"], [], "A")
        with self.assertRaises(ValueError):
            cn.routing(["A"], [], "B")
        with self.assertRaises(ValueError):
            cn.routing(["A", "B"], [["A", "X", 1]], "A")
        with self.assertRaises(ValueError):
            cn.routing(["A", "B"], [["A", "B"]], "A")
        with self.assertRaises(ValueError):
            cn.routing(["A"], [], "A", algo="ospf")


class TcpCongestion(unittest.TestCase):
    def test_classic_reno_trace(self):
        # 谢希仁经典曲线：ssthresh=16，慢开始 1,2,4,8,16 后拥塞避免 17,18...
        events = ["ack"] * 6
        r = cn.tcp_congestion(16, events)
        self.assertEqual([t["cwnd"] for t in r["trace"]], [2, 4, 8, 16, 17, 18])

    def test_timeout_then_slow_start(self):
        r = cn.tcp_congestion(16, ["ack"] * 6 + ["timeout"] + ["ack"] * 3)
        t = r["trace"]
        self.assertEqual(t[6]["cwnd"], 1)          # 18 -> timeout
        self.assertEqual(t[6]["ssthresh"], 9)      # 18 // 2
        self.assertEqual([x["cwnd"] for x in t[7:]], [2, 4, 8])

    def test_reno_vs_tahoe_3dup(self):
        events = ["ack"] * 6 + ["3dup"]
        reno = cn.tcp_congestion(16, events, algo="reno")
        tahoe = cn.tcp_congestion(16, events, algo="tahoe")
        self.assertEqual(reno["cwnd"], 9)          # 快恢复：cwnd = 新 ssthresh
        self.assertEqual(reno["ssthresh"], 9)
        self.assertEqual(tahoe["cwnd"], 1)         # tahoe 回到慢开始
        self.assertEqual(tahoe["ssthresh"], 9)
        self.assertEqual(reno["trace"][-1]["phase"], "congestion_avoidance")
        self.assertEqual(tahoe["trace"][-1]["phase"], "slow_start")

    def test_cwnd_floor(self):
        r = cn.tcp_congestion(8, ["timeout"], init_cwnd=1)
        self.assertEqual(r["ssthresh"], 1)
        self.assertEqual(r["cwnd"], 1)

    def test_invalid(self):
        with self.assertRaises(ValueError):
            cn.tcp_congestion(0, ["ack"])
        with self.assertRaises(ValueError):
            cn.tcp_congestion(16, ["ack"], init_cwnd=0)
        with self.assertRaises(ValueError):
            cn.tcp_congestion(16, ["loss"])
        with self.assertRaises(ValueError):
            cn.tcp_congestion(16, ["ack"], algo="vegas")


class Registry(unittest.TestCase):
    def test_registered(self):
        for name in ("cn.subnet", "cn.crc", "cn.sliding_window", "cn.routing", "cn.tcp_congestion"):
            self.assertIn(name, verifiers.REGISTRY)
        self.assertGreaterEqual(len(verifiers.REGISTRY), 34)  # 29 既有 + 5 网络（后续学科只增不减）


if __name__ == "__main__":
    unittest.main()