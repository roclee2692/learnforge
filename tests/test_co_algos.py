"""co 求解器测试：IEEE754 与 struct.pack 对拍、海明码全比特位单错/双错遍历、
Booth 与 Python 算术对拍、Cache 独立模拟对拍、流水线时序性质、边界校验。"""
import math
import random
import struct
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from learnforge.verifiers import co_algos as co  # noqa: E402
from learnforge import verifiers  # noqa: E402


class IEEE754(unittest.TestCase):
    def test_encode_vs_struct_single(self):
        rng = random.Random(1)
        vals = [0.0, -0.0, 1.0, -2.5, 0.1, 3.14159, 1e-40, 1e38,
                float("inf"), float("-inf"), 1.1754943508222875e-38]
        vals += [rng.uniform(-1e6, 1e6) for _ in range(150)]
        vals += [rng.uniform(-1, 1) * 2.0 ** rng.randint(-140, 120) for _ in range(150)]
        for v in vals:
            r = co.ieee754(value=v, precision="single")
            self.assertEqual(r["hex"][2:].lower(), struct.pack(">f", v).hex(), f"single {v}")

    def test_encode_vs_struct_double(self):
        rng = random.Random(2)
        vals = [0.0, -0.0, 0.1, 5e-324, 2.2250738585072014e-308, 1.7976931348623157e308,
                float("inf"), float("-inf")]
        vals += [rng.uniform(-1, 1) * 2.0 ** rng.randint(-1070, 1020) for _ in range(200)]
        for v in vals:
            r = co.ieee754(value=v, precision="double")
            self.assertEqual(r["hex"][2:].lower(), struct.pack(">d", v).hex(), f"double {v}")

    def test_special_classes(self):
        self.assertEqual(co.ieee754(value=0.0)["class"], "zero")
        self.assertEqual(co.ieee754(value="-0")["sign"], 1)
        self.assertEqual(co.ieee754(value="inf")["class"], "inf")
        self.assertEqual(co.ieee754(value="nan")["class"], "nan")
        self.assertEqual(co.ieee754(value=1e-40, precision="single")["class"], "subnormal")
        self.assertEqual(co.ieee754(value=1e38, precision="single")["class"], "normalized")
        self.assertEqual(co.ieee754(value=1e40, precision="single")["class"], "inf")  # 上溢

    def test_decode_roundtrip(self):
        for v in (1.5, -0.25, 3.14159, 1e-30):
            enc = co.ieee754(value=v, precision="single")
            dec = co.ieee754(bits=enc["bits"], precision="single")
            self.assertEqual(dec["value"], struct.unpack(">f", struct.pack(">f", v))[0])
        dec = co.ieee754(bits="0x40490FDB", precision="single")
        self.assertAlmostEqual(dec["value"], 3.1415927410125732, places=6)

    def test_add_vs_struct(self):
        rng = random.Random(3)
        for _ in range(200):
            a, b = rng.uniform(-1000, 1000), rng.uniform(-1000, 1000)
            fa = struct.unpack(">f", struct.pack(">f", a))[0]
            fb = struct.unpack(">f", struct.pack(">f", b))[0]
            ref = struct.unpack(">f", struct.pack(">f", fa + fb))[0]
            r = co.ieee754(value=a, other=b, op="add", precision="single")
            self.assertEqual(r["value"], ref, f"{a}+{b}")
            rs = co.ieee754(value=a, other=b, op="sub", precision="single")
            refs = struct.unpack(">f", struct.pack(">f", fa - fb))[0]
            self.assertEqual(rs["value"], refs)

    def test_add_special_and_trace(self):
        r = co.ieee754(value="inf", other="-inf", op="add")
        self.assertEqual(r["class"], "nan")
        r = co.ieee754(value=1.0, other=2.0, op="add", precision="single")
        steps = [t["step"] for t in r["trace"]]
        for need in ("decode_operands", "align", "add_significands", "normalize", "encode_result"):
            self.assertIn(need, steps)
        self.assertEqual(r["value"], 3.0)

    def test_invalid(self):
        with self.assertRaises(ValueError):
            co.ieee754(value=1.0, precision="half")
        with self.assertRaises(ValueError):
            co.ieee754(bits="0101")
        with self.assertRaises(ValueError):
            co.ieee754()
        with self.assertRaises(ValueError):
            co.ieee754(value=1.0, op="mul", other=2.0)


class Booth(unittest.TestCase):
    def test_booth_vs_python(self):
        rng = random.Random(4)
        for _ in range(200):
            n = rng.randint(2, 12)
            m = rng.randint(-(1 << (n - 1)), (1 << (n - 1)) - 1)
            q = rng.randint(-(1 << (n - 1)), (1 << (n - 1)) - 1)
            r = co.booth(m, q, bits=n, algo="booth")
            self.assertEqual(r["product"], m * q)
            self.assertEqual(int(r["product_binary"], 2), (m * q) & ((1 << (2 * n)) - 1))

    def test_original_vs_python(self):
        rng = random.Random(5)
        for _ in range(200):
            n = rng.randint(2, 12)
            lim = (1 << (n - 1)) - 1
            m, q = rng.randint(-lim, lim), rng.randint(-lim, lim)
            self.assertEqual(co.booth(m, q, bits=n, algo="original")["product"], m * q)

    def test_restore_vs_python(self):
        rng = random.Random(6)
        for _ in range(200):
            n = rng.randint(2, 10)
            lim = (1 << (n - 1)) - 1
            q = rng.randint(-lim, lim)
            if q == 0:
                continue
            m = rng.randint(-lim * abs(q), lim * abs(q))
            r = co.booth(m, q, bits=n, algo="restore")
            exp_q = abs(m) // abs(q) * (1 if (m < 0) == (q < 0) else -1)
            exp_r = abs(m) % abs(q) * (-1 if m < 0 else 1)
            self.assertEqual((r["quotient"], r["remainder"]), (exp_q, exp_r))

    def test_textbook_booth(self):
        # [x]补=0011 (+3), [y]补=1101 (-3) 4位 → -9
        r = co.booth(3, -3, bits=4, algo="booth")
        self.assertEqual(r["product"], -9)
        self.assertEqual(len(r["trace"]), 5)  # 初始化 + 4 轮

    def test_invalid(self):
        with self.assertRaises(ValueError):
            co.booth(8, 1, bits=4)  # 超出 4 位补码
        with self.assertRaises(ValueError):
            co.booth(1, 0, bits=4, algo="restore")
        with self.assertRaises(ValueError):
            co.booth(1, 1, bits=4, algo="nope")


class Hamming(unittest.TestCase):
    def test_single_error_full_sweep(self):
        rng = random.Random(7)
        for k in range(1, 13):
            for parity in ("even", "odd"):
                for sec in (False, True):
                    data = "".join(rng.choice("01") for _ in range(k))
                    cw = co.hamming(data, parity=parity, sec_ded=sec)["codeword"]
                    self.assertEqual(co.hamming(data, parity=parity, sec_ded=sec,
                                                received_bits=cw)["decoded_data"], data)
                    for pos in range(len(cw)):
                        flip = cw[:pos] + ("0" if cw[pos] == "1" else "1") + cw[pos + 1:]
                        r = co.hamming(data, parity=parity, sec_ded=sec, received_bits=flip)
                        self.assertTrue(r["correctable"], f"k={k} {parity} sec={sec} pos={pos}")
                        self.assertEqual(r["decoded_data"], data)

    def test_double_error_sec_ded(self):
        rng = random.Random(8)
        for k in range(2, 9):
            for parity in ("even", "odd"):
                data = "".join(rng.choice("01") for _ in range(k))
                cw = co.hamming(data, parity=parity, sec_ded=True)["codeword"]
                for p1 in range(len(cw)):
                    for p2 in range(p1 + 1, len(cw)):
                        f = list(cw)
                        f[p1] = "0" if f[p1] == "1" else "1"
                        f[p2] = "0" if f[p2] == "1" else "1"
                        r = co.hamming(data, parity=parity, sec_ded=True, received_bits="".join(f))
                        self.assertTrue(r["double_error"])
                        self.assertFalse(r["correctable"])

    def test_parity_positions(self):
        r = co.hamming("1011")
        self.assertEqual(r["parity_positions"], [1, 2, 4])
        self.assertEqual(r["redundant_bits"], 3)

    def test_invalid(self):
        with self.assertRaises(ValueError):
            co.hamming("102")
        with self.assertRaises(ValueError):
            co.hamming("101", parity="x")
        with self.assertRaises(ValueError):
            co.hamming("101", received_bits="10")


class Cache(unittest.TestCase):
    @staticmethod
    def _ref(addrs, nb, ways, off, policy):
        ns = nb // ways
        sets = [[] for _ in range(ns)]
        h = 0
        for a in addrs:
            b = a >> off
            idx, tag = b % ns, b // ns
            if tag in sets[idx]:
                h += 1
                if policy == "LRU":
                    sets[idx].remove(tag)
                    sets[idx].append(tag)
            else:
                if len(sets[idx]) >= ways:
                    sets[idx].pop(0)
                sets[idx].append(tag)
        return h

    def test_vs_reference(self):
        rng = random.Random(9)
        for _ in range(150):
            bs = rng.choice([4, 8, 16])
            cs = bs * rng.choice([2, 4, 8])
            mapping = rng.choice(["direct", "full", "set"])
            ways = 1 if mapping == "direct" else (cs // bs if mapping == "full" else rng.choice([2, 4]))
            if mapping == "set" and (cs // bs) % ways:
                continue
            addrs = [rng.randrange(1 << 12) for _ in range(20)]
            pol = rng.choice(["LRU", "FIFO"])
            r = co.cache(address_bits=12, cache_size=cs, block_size=bs, mapping=mapping,
                         ways=ways, addresses=addrs, policy=pol)
            self.assertEqual(r["hits"], self._ref(addrs, cs // bs, ways, bs.bit_length() - 1, pol))

    def test_address_split(self):
        r = co.cache(address_bits=32, cache_size=1024, block_size=16, mapping="direct")
        self.assertEqual((r["tag_bits"], r["index_bits"], r["offset_bits"]), (22, 6, 4))
        r = co.cache(address_bits=32, cache_size=1024, block_size=16, mapping="set", ways=4)
        self.assertEqual((r["tag_bits"], r["index_bits"], r["offset_bits"]), (24, 4, 4))
        r = co.cache(address_bits=32, cache_size=1024, block_size=16, mapping="full")
        self.assertEqual(r["index_bits"], 0)

    def test_amat(self):
        r = co.cache(addresses=[0, 16, 0, 16], cache_size=64, block_size=16,
                     hit_time_ns=2, miss_penalty_ns=100)
        self.assertEqual(r["hits"], 2)
        self.assertEqual(r["amat_ns"], 2 + 0.5 * 100)

    def test_invalid(self):
        with self.assertRaises(ValueError):
            co.cache(block_size=10)
        with self.assertRaises(ValueError):
            co.cache(cache_size=64, block_size=16, mapping="set", ways=3)
        with self.assertRaises(ValueError):
            co.cache(policy="random")


class Pipeline(unittest.TestCase):
    def test_forwarding_timing(self):
        ins = [{"dst": "R1", "src": ["R2", "R3"], "op": "add"},
               {"dst": "R4", "src": ["R1", "R5"], "op": "add"}]
        self.assertEqual((co.pipeline(ins, True)["total_cycles"], co.pipeline(ins, True)["stalls"]), (6, 0))
        self.assertEqual((co.pipeline(ins, False)["total_cycles"], co.pipeline(ins, False)["stalls"]), (8, 2))

    def test_load_use(self):
        ins = [{"dst": "R1", "src": ["R2"], "op": "load"},
               {"dst": "R3", "src": ["R1", "R4"], "op": "add"}]
        self.assertEqual(co.pipeline(ins, True)["stalls"], 1)
        self.assertEqual(co.pipeline(ins, False)["stalls"], 2)

    def test_no_hazard(self):
        ins = [{"dst": f"R{i}", "src": [f"R{i+10}"], "op": "add"} for i in range(4)]
        r = co.pipeline(ins, True)
        self.assertEqual(r["stalls"], 0)
        self.assertEqual(r["total_cycles"], 8)  # 4 + 4
        self.assertEqual(r["cpi"], 2.0)

    def test_war_waw_detected_no_stall(self):
        ins = [{"dst": "R1", "src": ["R2"], "op": "add"},
               {"dst": "R2", "src": ["R3"], "op": "add"},   # WAR on R2
               {"dst": "R1", "src": ["R4"], "op": "add"}]   # WAW on R1
        r = co.pipeline(ins, True)
        kinds = {h["type"] for h in r["hazards"]}
        self.assertIn("WAR", kinds)
        self.assertIn("WAW", kinds)
        self.assertEqual(r["stalls"], 0)

    def test_invalid(self):
        with self.assertRaises(ValueError):
            co.pipeline([])
        with self.assertRaises(ValueError):
            co.pipeline([{"src": ["R1"]}])


class Storage(unittest.TestCase):
    def test_expand(self):
        r = co.storage(chip_words=1024, chip_bits=4, target_words=4096, target_bits=8)
        self.assertEqual(r["chips_total"], 8)
        self.assertEqual(r["word_groups"], 4)
        self.assertEqual(r["bit_groups"], 2)
        self.assertEqual(r["chip_address_bits"], 10)
        self.assertIn("2-4", r["decoder"])

    def test_interleave_low(self):
        r = co.storage(mode="interleave", banks=4, cycle_ns=200, bus_ns=50,
                       scheme="low", words=4, word_bits=32)
        self.assertEqual(r["time_ns"], 350)  # 200 + 3*50
        self.assertTrue(r["pipelined"])
        self.assertAlmostEqual(r["bandwidth_bps"], 128 / (350e-9), places=0)

    def test_interleave_high(self):
        r = co.storage(mode="interleave", banks=4, cycle_ns=200, bus_ns=50,
                       scheme="high", words=4, word_bits=32)
        self.assertEqual(r["time_ns"], 800)
        self.assertFalse(r["pipelined"])

    def test_invalid(self):
        with self.assertRaises(ValueError):
            co.storage(chip_words=1000, chip_bits=4, target_words=4096, target_bits=8)
        with self.assertRaises(ValueError):
            co.storage(chip_words=1024, chip_bits=4, target_words=4096, target_bits=7)
        with self.assertRaises(ValueError):
            co.storage(mode="nope")


class Registry(unittest.TestCase):
    def test_registered(self):
        for name in ("co.ieee754", "co.booth", "co.hamming", "co.cache", "co.pipeline", "co.storage"):
            self.assertIn(name, verifiers.REGISTRY)


if __name__ == "__main__":
    unittest.main()