import json
import unittest
from pathlib import Path

import protocol as p

FIXTURES = json.loads(Path(__file__).with_name("payloads.json").read_text())


class ProtocolTests(unittest.TestCase):
    def test_time_variants_and_preserved_fields(self):
        for f in FIXTURES["time"]:
            with self.subTest(f=f):
                state = p.parse_time_payload(bytes.fromhex(f["hex"]))
                self.assertEqual(state._asdict(), {k: v for k, v in f.items() if k != "hex"})
                self.assertEqual(p.parse_time_payload(p.pack_time_payload(*state)), state)

    def test_sensor(self):
        for f in FIXTURES["sensor"]:
            self.assertEqual(p.parse_sensor(bytes.fromhex(f["hex"])), (f["temp"], f["hum"]))

    def test_comfort_wire_order(self):
        for f in FIXTURES["comfort"]:
            raw = bytes.fromhex(f["hex"])
            state = p.parse_comfort(raw)
            self.assertEqual(state, (f["tempMin"], f["tempMax"], f["humMin"], f["humMax"]))
            self.assertEqual(p.pack_comfort(*state), raw)

    def test_history(self):
        for f in FIXTURES["history"]:
            r = p.parse_history_record(bytes.fromhex(f["hex"]))
            self.assertEqual(r.index, f["index"])
            self.assertEqual(r.timestamp.timestamp(), f["timestamp"])
            self.assertEqual(r[2:], (f["tempA"], f["humA"], f["tempB"], f["humB"]))

    def test_history_counts(self):
        f = FIXTURES["counts"]
        self.assertEqual(p.parse_history_count(bytes.fromhex(f["hex"])), (f["readIndex"], f["latestIndex"]))

    def test_every_truncated_length(self):
        for parser, size in [
            (p.parse_time_payload, 4),
            (p.parse_sensor, 3),
            (p.parse_comfort, 6),
            (p.parse_history_record, 14),
            (p.parse_history_count, 8),
        ]:
            for length in range(size):
                with self.subTest(parser=parser.__name__, length=length), self.assertRaises(ValueError):
                    parser(bytes(length))

    def test_invalid_comfort(self):
        for args in [(30, 20, 0, 100), (-31, 20, 0, 100), (0, 61, 0, 100), (0, 20, 101, 100), (0, 20, 0, 101), (float("nan"), 20, 0, 100)]:
            with self.subTest(args=args), self.assertRaises(ValueError):
                p.pack_comfort(*args)
