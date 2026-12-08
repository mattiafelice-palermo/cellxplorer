"""Small deterministic MPR builders for semantic adapter tests.

The builders encode the byte offsets documented by Spec 041.1 directly with
``struct.pack_into``.  They intentionally do not construct records through
the production structured dtype, so the tests retain an independent byte
level boundary between the container reader and GCPL mapper.
"""

from __future__ import annotations

from pathlib import Path
import struct
from typing import Mapping, Sequence

from backend.app.services.biologic_mpr import (
    MPR_MAGIC,
    MPR_MODULE_HEADER_SIZE,
    SUPPORTED_GCPL_COLUMN_IDS,
    VMP_DATA_RECORD_OFFSET,
)


def _module(
    *,
    short_name: bytes,
    long_name: bytes,
    payload: bytes,
    version: int,
) -> bytes:
    header = (
        b"MODULE"
        + short_name.ljust(10, b" ")[:10]
        + long_name.ljust(25, b" ")[:25]
        + struct.pack("<IIII", 0xFFFFFFFF, len(payload), 0, version)
        + b"07/10/26"
    )
    assert len(header) == MPR_MODULE_HEADER_SIZE
    return header + payload


_FIXTURE_ORDINARY_FIELDS = {
    131: ("<H", 2, "ns", 1),
    4: ("<d", 8, "total_time_s", 0.0),
    7: ("<d", 8, "raw_dq_mAh", 0.0),
    13: ("<d", 8, "raw_q_minus_q0_mAh", 0.0),
    5: ("<f", 4, "control", 0.0),
    6: ("<f", 4, "ewe_v", 3.5),
    9: ("<f", 4, "ece_v", 0.0),
    39: ("<H", 2, "current_range_code", 10),
    211: ("<d", 8, "q_mAh", 0.0),
    212: ("<I", 4, "half_cycle", 0),
    123: ("<d", 8, "working_charge_energy", 0.0),
    124: ("<d", 8, "working_discharge_energy", 0.0),
    125: ("<d", 8, "charge_capacitance", 0.0),
    126: ("<d", 8, "discharge_capacitance", 0.0),
    182: ("<d", 8, "step_elapsed_time_s", 0.0),
}
_FIXTURE_FLAG_IDS = {1, 2, 3, 21, 31, 65}


def encode_gcpl_records(
    rows: Sequence[Mapping[str, object]],
    *,
    column_ids: Sequence[int] = SUPPORTED_GCPL_COLUMN_IDS,
) -> bytes:
    """Encode semantic rows into a declared column sequence independently."""

    cursor = 0
    for encoded_id in column_ids:
        if encoded_id in _FIXTURE_FLAG_IDS:
            if encoded_id == 1:
                cursor += 1
            continue
        field = _FIXTURE_ORDINARY_FIELDS.get(int(encoded_id) % 256)
        if field is None:
            raise ValueError(f"fixture has no byte definition for column {encoded_id}")
        cursor += field[1]
    record_itemsize = cursor
    records = bytearray(len(rows) * record_itemsize)
    for index, row in enumerate(rows):
        mode = int(row.get("mode", 1))
        flags = mode & 0x03
        if row.get("oxidation_reduction", False):
            flags |= 0x04
        if row.get("error", False):
            flags |= 0x08
        if row.get("control_changed", False):
            flags |= 0x10
        if row.get("ns_changed", index == 0):
            flags |= 0x20
        if row.get("counter_incremented", False):
            flags |= 0x80
        base = index * record_itemsize
        cursor = 0
        for encoded_id in column_ids:
            if encoded_id in _FIXTURE_FLAG_IDS:
                if encoded_id == 1:
                    struct.pack_into("<B", records, base + cursor, flags)
                    cursor += 1
                continue
            format_string, width, key, default = _FIXTURE_ORDINARY_FIELDS[int(encoded_id) % 256]
            value = row.get(key, default)
            if key == "raw_q_minus_q0_mAh":
                value = row.get(key, row.get("q_mAh", default))
            struct.pack_into(
                format_string,
                records,
                base + cursor,
                int(value) if format_string in {"<H", "<I"} else float(value),
            )
            cursor += width
    return bytes(records)


def _pascal_write(payload: bytearray, offset: int, value: str | None) -> None:
    encoded = (value or "").encode("cp1252")
    if len(encoded) > 255:
        raise ValueError("fixture Pascal strings must fit in one byte")
    payload[offset] = len(encoded)
    payload[offset + 1 : offset + 1 + len(encoded)] = encoded


def encode_gcpl_settings(
    sequences: Sequence[Mapping[str, object]],
    *,
    technique_id: int = 0x77,
    comments: str | None = "fixture GCPL",
    active_mass_mg: float = 1.0,
    electrode_area_cm2: float = 1.5,
    reference_electrode: str | None = None,
    battery_capacity: float = 0.0,
    battery_capacity_unit: int = 0,
) -> bytes:
    """Encode a fixture for one registered GCPL settings profile."""

    if not sequences or len(sequences) > 100:
        raise ValueError("fixture sequence count must be in 1..100")
    payload = bytearray(0x1847 + 4 + len(sequences) * 108)
    payload[0] = technique_id
    _pascal_write(payload, 0x0007, comments)
    struct.pack_into("<f", payload, 0x0107, active_mass_mg)
    struct.pack_into("<f", payload, 0x0211, electrode_area_cm2)
    payload[0x0250] = 2  # cm2
    payload[0x0251] = 1  # g (characteristic mass)
    _pascal_write(payload, 0x0215, reference_electrode)
    struct.pack_into("<f", payload, 0x025C, battery_capacity)
    payload[0x0260] = battery_capacity_unit
    struct.pack_into("<HH", payload, 0x1847, len(sequences), 33)
    for index, sequence in enumerate(sequences):
        base = 0x1847 + 4 + index * 108
        struct.pack_into("<B", payload, base, int(sequence.get("set_i_c", 0)))
        struct.pack_into("<f", payload, base + 1, float(sequence.get("current", 0.0)))
        payload[base + 5] = int(sequence.get("current_unit", 1))
        struct.pack_into("<I", payload, base + 6, int(sequence.get("current_vs", 2)))
        struct.pack_into("<f", payload, base + 10, float(sequence.get("c_rate", 1.0)))
        struct.pack_into("<I", payload, base + 14, int(sequence.get("sign_code", 0)))
        struct.pack_into("<f", payload, base + 18, float(sequence.get("t1_s", 0.0)))
        payload[base + 22] = int(sequence.get("current_range", 9))
        payload[base + 23] = int(sequence.get("bandwidth", 5))
        struct.pack_into("<f", payload, base + 24, float(sequence.get("record_delta_mV", 0.0)))
        struct.pack_into("<f", payload, base + 28, float(sequence.get("record_interval_s", 0.0)))
        struct.pack_into("<f", payload, base + 32, float(sequence.get("voltage_limit_v", 0.0)))
        struct.pack_into("<f", payload, base + 36, float(sequence.get("hold_duration_s", 0.0)))
        struct.pack_into("<f", payload, base + 40, float(sequence.get("current_cutoff", 0.0)))
        payload[base + 44] = int(sequence.get("current_cutoff_unit", 1))
        struct.pack_into("<f", payload, base + 50, float(sequence.get("range_lower_v", 0.0)))
        struct.pack_into("<f", payload, base + 54, float(sequence.get("range_upper_v", 5.0)))
        struct.pack_into("<f", payload, base + 58, float(sequence.get("capacity_delta", 0.0)))
        payload[base + 62] = int(sequence.get("capacity_unit", 1))
        struct.pack_into("<f", payload, base + 67, float(sequence.get("capacity_limit", 0.0)))
        payload[base + 71] = int(sequence.get("capacity_limit_unit", 1))
        struct.pack_into("<f", payload, base + 80, float(sequence.get("rest_duration_s", 0.0)))
        struct.pack_into("<f", payload, base + 84, float(sequence.get("rest_slope_mV_per_h", 0.0)))
        struct.pack_into("<f", payload, base + 88, float(sequence.get("rest_delta_mV", 0.0)))
        struct.pack_into("<f", payload, base + 92, float(sequence.get("rest_interval_s", 0.0)))
        struct.pack_into("<f", payload, base + 96, float(sequence.get("final_voltage_v", float("nan"))))
        struct.pack_into("<I", payload, base + 100, int(sequence.get("goto_step", 0)))
        struct.pack_into("<I", payload, base + 104, int(sequence.get("repeat_count", 0)))
    return bytes(payload)


def encode_gcpl_log(
    *,
    ole_timestamp: float | None = 45000.0,
    channel_number: int = 2,
    channel_serial: int = 1234,
    filename: str = "fixture.mpr",
    host: str = "127.0.0.1",
    address: str = "127.0.0.2",
    ec_lab_version: str = "11.60",
    server_version: str = "11.60",
    interpreter_version: str = "11.60",
    device_serial: str = "fixture-device",
) -> bytes:
    """Encode the bounded LOG fields used by Spec 041.3 tests."""

    payload = bytearray(0x03CF + 1 + len(device_serial.encode("cp1252")))
    payload[0x0009] = channel_number
    struct.pack_into("<H", payload, 0x00AB, channel_serial)
    if ole_timestamp is not None:
        struct.pack_into("<d", payload, 0x0249, ole_timestamp)
    for offset, value in (
        (0x0251, filename),
        (0x0351, host),
        (0x0384, address),
        (0x03B7, ec_lab_version),
        (0x03BE, server_version),
        (0x03C5, interpreter_version),
        (0x03CF, device_serial),
    ):
        _pascal_write(payload, offset, value)
    return bytes(payload)


def write_gcpl_mpr(
    path: str | Path,
    rows: Sequence[Mapping[str, object]],
    *,
    settings_payload: bytes = b"\x77settings",
    log_payload: bytes = b"log",
    include_log: bool = False,
    column_ids: Sequence[int] = SUPPORTED_GCPL_COLUMN_IDS,
) -> Path:
    """Write a minimal VMP Set + VMP data MPR fixture."""

    records = encode_gcpl_records(rows, column_ids=column_ids)
    data_payload = (
        struct.pack("<I", len(rows))
        + bytes([len(column_ids)])
        + struct.pack(f">{len(column_ids)}H", *column_ids)
    )
    data_payload = data_payload.ljust(VMP_DATA_RECORD_OFFSET, b"\x00") + records
    modules = (
        _module(
            short_name=b"VMP Set",
            long_name=b"VMP settings",
            payload=settings_payload,
            version=10,
        ),
        _module(
            short_name=b"VMP data",
            long_name=b"VMP data",
            payload=data_payload,
            version=11,
        ),
    )
    if include_log:
        modules = modules + (
            _module(
                short_name=b"VMP LOG",
                long_name=b"VMP LOG",
                payload=log_payload,
                version=10,
            ),
        )
    output = Path(path)
    output.write_bytes(MPR_MAGIC + b"".join(modules))
    return output


def write_raw_mpr_layout(
    path: str | Path,
    *,
    technique_id: int,
    column_ids: Sequence[int],
    record_stride: int,
    datapoints: int = 2,
    log_payload: bytes | None = None,
) -> Path:
    """Write a small structurally valid MPR for technique-layout tests."""

    data_payload = (
        struct.pack("<I", datapoints)
        + bytes([len(column_ids)])
        + struct.pack(f">{len(column_ids)}H", *column_ids)
    )
    data_payload = data_payload.ljust(VMP_DATA_RECORD_OFFSET, b"\x00")
    data_payload += bytes(datapoints * record_stride)
    modules = (
        _module(
            short_name=b"VMP Set",
            long_name=b"VMP settings",
            payload=bytes([technique_id]) + bytes(31),
            version=10,
        ),
        _module(
            short_name=b"VMP data",
            long_name=b"VMP data",
            payload=data_payload,
            version=11,
        ),
    )
    if log_payload is not None:
        modules += (
            _module(
                short_name=b"VMP LOG",
                long_name=b"VMP LOG",
                payload=log_payload,
                version=10,
            ),
        )
    output = Path(path)
    output.write_bytes(MPR_MAGIC + b"".join(modules))
    return output


def write_cp_mpr(path: str | Path, *, times=(0., 10., 20., 30., 40., 50.), shift=0.,
                 loop_indexes: tuple[int, ...] | None = None) -> Path:
    """Independent encoder for the observed 49-byte CP electrode layout."""
    columns = (1, 2, 3, 21, 31, 65, 131, 4, 20, 174, 185, 264, 179, 434, 468, 467, 295)
    records = bytearray(49 * len(times))
    for i, time in enumerate(times):
        base = i * 49
        struct.pack_into('<BHdfff', records, base, 1, 0, time, 0., .25 + shift + i / 100, -1.25 + i / 200)
        struct.pack_into('<fffIdH', records, base + 23, 2. if i < len(times) // 2 else -2., 0., 0., 0, float(i), 10)
    data = (struct.pack('<IB', len(times), len(columns)) + struct.pack(f'>{len(columns)}H', *columns))
    data = data.ljust(VMP_DATA_RECORD_OFFSET, b'\0') + records
    content = MPR_MAGIC + _module(short_name=b'VMP Set', long_name=b'VMP settings',
        payload=b'\x19' + bytes(31), version=10) + _module(short_name=b'VMP data',
        long_name=b'VMP data', payload=data, version=11)
    if loop_indexes is not None:
        payload = struct.pack('<I', len(loop_indexes)) + struct.pack(f'<{len(loop_indexes)}I', *loop_indexes)
        content += _module(short_name=b'VMP loop', long_name=b'VMP expt. loop indexes',
            payload=payload.ljust(280, b'\0'), version=10)
    Path(path).write_bytes(content)
    return Path(path)


def gcpl_cv_hold_rows(
    holds: Sequence[Sequence[float]],
    *,
    interval_s: Sequence[Sequence[float]] | None = None,
    cc_current_ma: float = 1.0,
    cc_rows: int = 4,
    cc_interval_s: float = 30.0,
    discharge_rows: int = 4,
    setpoint_v: float = 1.9,
) -> list[dict[str, object]]:
    """GCPL loop rows: rest, CC charge ending in a CV hold, CC discharge (Spec 131 Part A).

    ``holds[k]`` lists the intended interval-average currents (mA) of hold ``k``; a hold
    of ``n`` values has ``n + 1`` potentiostatic records, so its first interval starts
    at the CC-to-CV transition record. ``interval_s[k]`` gives each interval's elapsed
    seconds (default 10 s). The ID-211 counter is cumulative within each executed step and
    each ``dq`` is the exact difference of that counter, as the instrument writes them.
    """

    rows: list[dict[str, object]] = []
    time_s = 0.0
    carry = 0.0

    def add(mode: int, ns: int, control: float, q: float, dq: float, ewe: float, changed: bool) -> None:
        rows.append({
            "total_time_s": time_s, "ns": ns, "half_cycle": 0, "mode": mode,
            "control": control, "q_mAh": q, "raw_dq_mAh": dq, "ewe_v": ewe, "ece_v": 0.0,
            "ns_changed": changed,
        })

    for index, hold in enumerate(holds):
        add(3, 0, 0.0, carry, 0.0, 1.4, True)
        time_s += 60.0
        add(3, 0, 0.0, carry, 0.0, 1.4, False)
        time_s += 1.0
        q = 0.0
        add(1, 1, cc_current_ma, 0.0, 0.0, 1.6, True)
        for row in range(1, cc_rows):
            time_s += cc_interval_s
            previous, q = q, q + cc_current_ma * cc_interval_s / 3600.0
            add(1, 1, cc_current_ma, q, q - previous, 1.6 + 0.3 * row / cc_rows, False)
        # The transition record: the instrument has switched to the voltage set point.
        time_s += cc_interval_s
        previous, q = q, q + cc_current_ma * cc_interval_s / 3600.0
        add(2, 1, setpoint_v, q, q - previous, setpoint_v, False)
        spans = (interval_s[index] if interval_s is not None else [10.0] * len(hold))
        for current, span in zip(hold, spans, strict=True):
            time_s += span
            previous, q = q, q + current * span / 3600.0
            add(2, 1, setpoint_v, q, q - previous, setpoint_v, False)
        time_s += 1.0
        if not discharge_rows:
            # A charge-only loop never completes a cycle: the Cell has zero summarized cycles.
            carry = q
            continue
        q = 0.0
        add(1, 2, -cc_current_ma, 0.0, 0.0, 1.8, True)
        for row in range(1, discharge_rows):
            time_s += cc_interval_s
            previous, q = q, q - cc_current_ma * cc_interval_s / 3600.0
            add(1, 2, -cc_current_ma, q, q - previous, 1.8 - 0.3 * row / discharge_rows, False)
        carry = q
        time_s += 1.0
    return rows


def gcpl_cv_hold_settings(
    iterations: int, *, cc_current_ma: float = 1.0, setpoint_v: float = 1.9, discharge: bool = True,
) -> bytes:
    """Settings for :func:`gcpl_cv_hold_rows`: rest, charge to a held voltage, discharge, loop.

    With ``discharge=False`` the loop is rest and charge only (``discharge_rows=0``).
    """

    loop = {"goto_step": 0, "repeat_count": max(0, iterations - 1)}
    charge = {"set_i_c": 0, "current": cc_current_ma, "voltage_limit_v": setpoint_v, "hold_duration_s": 36000.0}
    sequences: list[dict[str, object]] = [{"set_i_c": 0, "current": 0.0, "rest_duration_s": 60.0}]
    if discharge:
        sequences += [charge, {"set_i_c": 0, "current": -cc_current_ma, **loop}]
    else:
        sequences.append({**charge, **loop})
    return encode_gcpl_settings(sequences)


# Spec 131 Part A landmark shapes, reconstructed from the backlog entry's independent check of the
# real files (no real data). Cell 217: ten short holds of two intervals each wholly inside CV, all
# final averages below 0.512 mA, hold 2 from about 0.733 to 0.490 mA, hold 10 ending at about
# 0.187 mA over a final interval of about 0.0002 s.
CELL_217_LIKE_HOLDS: tuple[tuple[float, float], ...] = (
    (0.705, 0.471), (0.733, 0.490), (0.690, 0.455), (0.650, 0.420), (0.610, 0.388),
    (0.560, 0.350), (0.500, 0.310), (0.440, 0.270), (0.380, 0.230), (0.300, 0.187),
)
CELL_217_LIKE_INTERVALS: tuple[tuple[float, float], ...] = tuple(
    (10.0, 0.0002) if index == len(CELL_217_LIKE_HOLDS) - 1 else (10.0, 6.0)
    for index in range(len(CELL_217_LIKE_HOLDS))
)


def _cell_219_like_hold(hours: float, start: float, trough: float, final: float,
                        trough_at: float, step_s: float = 120.0) -> list[float]:
    """A taper from ``start`` to ``trough`` at fraction ``trough_at``, then a linear rebound to ``final``."""
    count = max(4, int(round(hours * 3600.0 / step_s)))
    values = []
    for index in range(count):
        fraction = (index + 1) / count
        if fraction <= trough_at:
            values.append(trough + (start - trough) * (1.0 - fraction / trough_at) ** 3)
        else:
            values.append(trough + (final - trough) * (fraction - trough_at) / (1.0 - trough_at))
    values[-1] = final
    return values


def cell_219_like_holds(step_s: float = 120.0) -> list[list[float]]:
    """Cell 219: holds of about 9.43, 10.00, 10.00 and 4.71 h ending at about 5.77, 3.72, 4.26 and
    5.09 mA; holds 1 and 3 rebound after their initial taper."""
    return [
        _cell_219_like_hold(9.43, 25.0, 4.10, 5.77, 0.45, step_s),
        _cell_219_like_hold(10.00, 25.0, 3.72, 3.72, 1.0, step_s),
        _cell_219_like_hold(10.00, 25.0, 3.05, 4.26, 0.40, step_s),
        _cell_219_like_hold(4.71, 25.0, 5.09, 5.09, 1.0, step_s),
    ]


__all__ = [
    "CELL_217_LIKE_HOLDS",
    "CELL_217_LIKE_INTERVALS",
    "cell_219_like_holds",
    "gcpl_cv_hold_rows",
    "gcpl_cv_hold_settings",
    "encode_gcpl_log",
    "encode_gcpl_records",
    "encode_gcpl_settings",
    "write_raw_mpr_layout",
    "write_gcpl_mpr",
]
