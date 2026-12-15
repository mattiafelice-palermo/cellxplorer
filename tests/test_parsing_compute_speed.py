"""Spec 138.1: the faster parsing and cache-build paths equal the originals.

Each fast path keeps the original beside it (the row loop, the per-field
decode, the per-row regex). These tests compare the two on the edge cases
the fast paths could get wrong, and check that the fast path is the one used.
"""
from __future__ import annotations

import math
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np
import pandas as pd

os.environ.setdefault("CELLXPLORER_DATA", str(Path(__file__).resolve().parents[1] / ".test-cellxplorer"))

from app.services import cache, maccor_records, maccor_text, parsing, protocol  # noqa: E402
from app.services import time_capacity_derived as derived  # noqa: E402
from app.services.import_search_worker import inspect_fact  # noqa: E402
from app.services.source_format_errors import InvalidSourceFormatError  # noqa: E402

_COLUMNS = ["Rec", "Cycle P", "Cycle C", "Step", "TestTime", "StepTime", "Cap. [Ah]", "Ener. [Wh]",
            "Current [A]", "Voltage [V]", "Md", "ES", "DPT Time", "VAR1"]


def _line(rec=1, time="1.5", cap="0.001", md="C", stamp="01/02/2026 10:00:00", var="0.5"):
    return "\t".join([str(rec), "0", "1", "1", time, time, cap, cap, "0.1", "3.7", md, "0", stamp, var]).encode()


def _outcome(call):
    try:
        return "ok", call()
    except Exception as exc:  # noqa: BLE001 -- the comparison is of the exceptions themselves
        return type(exc).__name__, str(exc)


def _assert_same(test, fast, slow):
    test.assertEqual(fast[0], slow[0])
    if fast[0] == "ok":
        if isinstance(fast[1], pd.DataFrame):
            pd.testing.assert_frame_equal(fast[1], slow[1], check_exact=True)
        else:
            pd.testing.assert_series_equal(fast[1], slow[1], check_exact=True)
    else:
        test.assertEqual(fast, slow)


class ProtectionWindowOrder(unittest.TestCase):
    """C1: a missing protection limit beside a number no longer fails the header."""

    @staticmethod
    def _flat(*windows):
        flat = {}
        for number, (lower, upper) in enumerate(windows, 1):
            prefix = f"Step.Step_Info.Step{number}."
            flat[prefix + "Step_Type"] = "1"
            if lower is not None:
                flat[prefix + "Protect.Main.Volt.Lower.Value"] = str(lower)
            if upper is not None:
                flat[prefix + "Protect.Main.Volt.Upper.Value"] = str(upper)
        return flat

    def test_sets_that_sorted_before_keep_their_order(self):
        for windows in ([(2.5, 4.2), (2.0, 4.3), (2.5, 4.1)], [(None, 4.3), (None, 4.2)], [(2.8, None), (2.5, None)]):
            self.assertEqual(sorted(set(windows), key=protocol._protection_window_key), sorted(set(windows)))

    def test_mixed_limits_sort_with_missing_values_last(self):
        windows = {(None, 4.2), (2.5, None), (2.5, 4.2), (2.0, 4.3)}
        with self.assertRaises(TypeError):
            sorted(windows)
        self.assertEqual(sorted(windows, key=protocol._protection_window_key),
                         [(2.0, 4.3), (2.5, 4.2), (2.5, None), (None, 4.2)])

    def test_header_with_mixed_limits_reads(self):
        flat = self._flat((25000, 42000), (None, 43000), (20000, None))
        rebuilt = protocol.reconstruct_protocol(flat, 50.0)
        self.assertIsInstance(rebuilt["summary"], dict)
        with TemporaryDirectory() as folder:
            path = Path(folder) / "mixed.ndax"
            path.write_bytes(b"header")
            with patch.object(parsing, "_read_neware_binary_header_flat", return_value=flat):
                header = parsing.read_header_metadata(path)
        self.assertNotIn("error", header)
        self.assertEqual(header["protection_voltage_lower_v"], 2.5)


class HeaderReadsForSearch(unittest.TestCase):
    """C6: search skips the protocol, and its facts are unchanged."""

    FLAT = {**ProtectionWindowOrder._flat((25000, 42000)), "head_info.barcode": "B-1",
            "Step.Step_Info.Step1.Limit.Main.Volt.Value": "36500", "head_info.MultCap.Value": "180000"}

    def test_without_protocol_only_the_protocol_keys_are_left_out(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "source.ndax"
            path.write_bytes(b"header")
            with patch.object(parsing, "_read_neware_binary_header_flat", side_effect=lambda _: dict(self.FLAT)), \
                    patch.object(protocol, "reconstruct_protocol", wraps=protocol.reconstruct_protocol) as rebuild:
                full = parsing.read_header_metadata(path)
                self.assertEqual(rebuild.call_count, 1)
                lean = parsing.read_header_metadata(path, include_protocol=False)
                self.assertEqual(rebuild.call_count, 1)
        self.assertEqual(set(full) - set(lean), {"charge_cutoff_v", "discharge_cutoff_v"})
        self.assertEqual({key: full[key] for key in lean}, lean)

    def test_search_fact_is_unchanged(self):
        real = parsing.read_header_metadata

        def with_protocol(path, **kwargs):
            kwargs["include_protocol"] = True
            return real(path, **kwargs)

        with TemporaryDirectory() as folder:
            path = Path(folder) / "source.ndax"
            path.write_bytes(b"header")
            stat = path.stat()
            fact = dict(path=str(path), extension=".ndax", recognition="recognized", size=stat.st_size,
                        mtime_ns=stat.st_mtime_ns)
            with patch.object(parsing, "_read_neware_binary_header_flat", side_effect=lambda _: dict(self.FLAT)):
                lean = inspect_fact(dict(fact), True)
                with patch.object(parsing, "read_header_metadata", with_protocol):
                    full = inspect_fact(dict(fact), True)
        self.assertEqual(lean["metadata_state"], "ready")
        self.assertEqual(lean, full)


class MaccorTextChunks(unittest.TestCase):
    """C2: one decode per chunk, with every rejection still the per-field reader's."""

    ACCEPTED = {
        "plain, exponent, spaces and quote": [_line(1), _line(2, time="2.5", cap=" 1e-3"), _line(3, var="-2.5E+1 "),
                                              _line(4, md='"C')],
        "comma decimals": [_line(1, time="1,5", cap="0,002"), _line(2)],
    }
    # Values the one-pass reading must hand to the per-field reader. Whatever
    # that reader then returns or raises is the result, by construction.
    HANDED_OVER = {
        "nan text": [_line(1, cap="nan")],
        "infinite": [_line(1, cap="inf")],
        "empty value": [_line(1, cap="")],
        "negative record": [_line(-1)],
        "fractional record": [_line(1).replace(b"1\t0", b"1.5\t0", 1)],
        "bad time": [_line(1, stamp="31/02/2026 10:00:00")],
        "carriage return": [_line(1, md="C\r")],
        "non-ascii": [_line(1).replace(b"\tC\t", b"\t\xe9\t")],
    }

    def test_accepted_chunks_decode_like_the_per_field_reader(self):
        for name, lines in self.ACCEPTED.items():
            with self.subTest(name), \
                    patch.object(maccor_text, "_decode_columns", side_effect=AssertionError("handed over")):
                fast = maccor_text._decode_lines(lines, _COLUMNS)
            slow = maccor_text._decode_columns([line.split(b"\t") for line in lines], _COLUMNS)
            pd.testing.assert_frame_equal(fast, slow, check_exact=True)

    def test_doubtful_chunks_go_to_the_per_field_reader(self):
        handed = object()
        for name, lines in self.HANDED_OVER.items():
            with self.subTest(name), patch.object(maccor_text, "_decode_columns", return_value=handed) as reader:
                self.assertIs(maccor_text._decode_lines(lines, _COLUMNS), handed)
                reader.assert_called_once_with([line.split(b"\t") for line in lines], _COLUMNS)

    def test_field_count_matches_the_split_rule(self):
        for line in (b"a\tb\tc", b"a\tb\tc\t", b"a\tb\tc\t\t", b"a\tb", b"a\tb\tc\td", b"a\tb\tc\t\td", b"\t\t", b""):
            values = line.split(b"\t")
            expected = None if len(values) < 3 or any(values[3:]) else b"\t".join(values[:3])
            self.assertEqual(maccor_text._first_fields(line, 3), expected, line)

    def test_file_rows_and_errors(self):
        header = (b"Name:\tsynthetic.001\r\nTester\tMaccor #2\r\n\r\n"
                  + b"\t".join(c.encode() for c in _COLUMNS) + b"\r\n")
        with TemporaryDirectory() as folder:
            good = Path(folder) / "good.txt"
            good.write_bytes(header + b"\r\n".join([_line(1), b"", _line(2) + b"\t\t"]) + b"\r\n")
            short = Path(folder) / "short.txt"
            short.write_bytes(header + _line(1) + b"\r\n" + b"1\t2\r\n")
            self.assertEqual(maccor_text._read_records(good)["Rec"].tolist(), [1, 2])
            with self.assertRaisesRegex(InvalidSourceFormatError, "line 2 has the wrong field count"):
                maccor_text._read_records(short)


class MaccorDurations(unittest.TestCase):
    """C3: columnar day-and-clock durations equal the per-row reading."""

    def test_durations_equal_the_row_reading(self):
        cases = {
            "plain": ["0d 00:00:01.5", "1d 23:59:59.999", "12d 03:04:05", " 2d 01:00:00 "],
            "hour 24": ["0d 24:00:00"],
            "unmatched": ["0d 00:00:01", "garbage"],
            "unicode digit": ["١d 00:00:01"],
            "indexed": pd.Series(["0d 00:00:02", "3d 10:00:00.25"], index=[7, 3]),
        }
        for name, values in cases.items():
            with self.subTest(name):
                series = values if isinstance(values, pd.Series) else pd.Series(values)
                _assert_same(self, _outcome(lambda: maccor_records._duration_minutes(series)),
                             _outcome(lambda: maccor_records._duration_minutes_rows(series)))

    def test_matched_column_skips_the_row_reading(self):
        series = pd.Series(["0d 00:01:00", "1d 00:00:00"])
        with patch.object(maccor_records, "_duration_minutes_rows", side_effect=AssertionError("row path")):
            self.assertEqual(maccor_records._duration_minutes(series).tolist(), [1.0, 1440.0])


class PhaseCapacity(unittest.TestCase):
    """C4: the columnar step-capacity carry equals the row loop."""

    @staticmethod
    def _arrays(columns):
        frame = pd.DataFrame(columns)
        cycles = frame["cycle"].to_numpy() if "cycle" in frame else np.zeros(len(frame), dtype="int64")
        return frame["capacity"].to_numpy(dtype=float), cycles, np.asarray(frame["phase"].to_numpy(), dtype=object)

    def _check(self, columns, *, columnar=True):
        raw, cycles, phases = self._arrays(columns)
        fast = derived._phase_capacity_columnar(raw, cycles, phases)
        slow = derived._phase_capacity_rows(raw, cycles, phases)
        if fast is None:
            self.assertFalse(columnar, "expected the columnar path")
            return
        np.testing.assert_array_equal(fast, slow)
        self.assertTrue(np.array_equal(np.signbit(fast), np.signbit(slow)))

    def test_loop_semantics_are_pinned(self):
        frame = pd.DataFrame({"cycle": [1] * 6 + [2] * 2, "charge_capacity_mah": [1.0, 2.0, 0.5, 0.6, 0.55, 0.1, 3.0, 1.0]})
        frame["phase"] = "charge"
        expected = [1.0, 2.0, 2.5, 2.6, 2.55, 2.65, 3.0, 4.0]
        with patch.object(derived, "capacity_phases", return_value=["charge"] * 8):
            self.assertEqual(derived.phase_capacity(frame, ["charge"]).tolist(), expected)
            with patch.object(derived, "_phase_capacity_rows", side_effect=AssertionError("row loop")):
                self.assertEqual(derived.phase_capacity(frame, ["charge"]).tolist(), expected)

    def test_edges_equal_the_row_loop(self):
        nan = math.nan
        cases = {
            "nan cycles never continue": {"cycle": [nan, nan, nan], "phase": ["c"] * 3, "capacity": [2.0, 0.5, 0.1]},
            "repeated segment": {"cycle": [1, 1, 2, 1, 1], "phase": ["c"] * 5, "capacity": [2.0, 0.5, 1.0, 3.0, 1.0]},
            "reset across nan capacity": {"cycle": [1] * 4, "phase": ["c"] * 4, "capacity": [2.0, nan, 0.5, -0.0]},
            "negative zero": {"cycle": [1, 1], "phase": ["c", "c"], "capacity": [-0.0, -0.0]},
            "phase change": {"cycle": [1] * 4, "phase": ["c", "c", "d", "d"], "capacity": [2.0, 0.5, 2.0, 0.5]},
            "float cycles": {"cycle": [1.0, 1.0, 1.5, 1.5], "phase": ["c"] * 4, "capacity": [4.0, 1.0, 4.0, 1.0]},
            "no cycle column": {"phase": ["c"] * 3, "capacity": [4.0, 1.0, 0.2]},
            "many resets": {"cycle": [1] * 7, "phase": ["c"] * 7, "capacity": [0.3, 0.1, 0.7, 0.2, 0.9, 0.1, 0.05]},
            "all capacity missing": {"cycle": [1, 1], "phase": ["c", "c"], "capacity": [nan, nan]},
        }
        for name, columns in cases.items():
            with self.subTest(name):
                self._check(columns)

    def test_unusual_inputs_keep_the_row_loop(self):
        for columns in ({"cycle": pd.array([1, 1, None], dtype="Int64"), "phase": ["c"] * 3, "capacity": [4.0, 1.0, 0.2]},
                        {"cycle": [1, 1, 1], "phase": ["c", None, None], "capacity": [4.0, 1.0, 0.2]},
                        {"cycle": ["a", "a", "b"], "phase": ["c"] * 3, "capacity": [4.0, 1.0, 0.2]},
                        {"cycle": [1], "phase": ["c"], "capacity": [1.0]}):
            self._check(columns, columnar=False)

    def test_random_frames_equal_the_row_loop(self):
        generator = np.random.default_rng(138)
        for _ in range(20):
            size = int(generator.integers(2, 200))
            capacity = generator.random(size) * 3
            capacity[generator.random(size) < 0.1] = np.nan
            self._check({"cycle": generator.integers(0, 3, size), "phase": generator.choice(["c", "d"], size),
                         "capacity": capacity})


class ConsecutiveTimeCycles(unittest.TestCase):
    """C5: first rows of each integer cycle, as the set-based loop found them."""

    @staticmethod
    def _loop(cycles):
        found, seen = [], set()
        for index, value in enumerate(cycles):
            if not math.isfinite(float(value)) or not float(value).is_integer():
                continue
            if int(value) not in seen:
                seen.add(int(value))
                found.append((index, int(value)))
        return found

    def test_first_rows_equal_the_loop(self):
        cases = [
            [1, 1, 2, 1, 3, 2], [3.0, np.nan, 2.0, np.inf, 1.5, 2.0, -0.0, 0.0], [], [np.nan],
            [2.0 ** 60, 1.0, 2.0 ** 60], [-(2.0 ** 53), 5.0],
        ]
        for values in cases:
            with self.subTest(values):
                cycles = np.asarray(values, dtype=float)
                self.assertEqual(cache._first_integer_cycles(cycles), self._loop(cycles))


if __name__ == "__main__":
    unittest.main()
