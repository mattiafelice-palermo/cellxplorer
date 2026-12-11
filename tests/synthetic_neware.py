"""Tiny synthetic Neware ``.ndax`` sources for tests (Spec 134 Part D).

A test that needs "some valid Neware source" uses one of these instead of a
1–2 MB golden file: a few dozen records in a version-5 ``data.ndc`` member plus
small generic ``Step.xml``, ``TestInfo.xml`` and ``VersionInfo.xml`` headers.
The production parser reads it like any recording; ``test_synthetic_neware``
proves the parsed cycles and capacities are the ones written here.

Each cycle is a rest, a constant-current charge and a constant-current
discharge. Neware's capacity counters reset at every step, as in real files.
Nothing here names a real instrument, person, folder or experiment.
"""

from __future__ import annotations

import struct
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path


PAGE_SIZE = 4096
RECORD_SIZE = 87
PAYLOAD_OFFSET = 125
TRAILER_SIZE = 56
RECORDS_PER_PAGE = (PAGE_SIZE - PAYLOAD_OFFSET - TRAILER_SIZE) // RECORD_SIZE

# Current range code 100: current and capacity counters scale by 0.01.
CURRENT_RANGE = 100
CURRENT_SCALE = 0.01
VOLTAGE_SCALE = 10000

REST, CC_CHARGE, CC_DISCHARGE = 4, 1, 2
START = datetime(2026, 1, 1, 8, 0, 0)


@dataclass(frozen=True)
class Plan:
    """What a synthetic source contains, so tests can assert the parsed values."""

    cycles: int = 3
    points: int = 6  # records per step
    current_ma: float = 1.0
    step_seconds: float = 60.0  # between records
    rest_v: float = 3.0
    top_v: float = 4.2
    start: datetime = START
    active_mass_mg: float = 10.0  # Neware's SCQ header field, in µg
    remark: str = "synthetic"
    # Discharge capacity fraction of charge per cycle (a little below 1, like a real cell).
    efficiency: tuple[float, ...] = field(default=())

    def charge_mah(self, cycle: int) -> float:
        """Charge capacity of one cycle: current times the step's elapsed time."""
        return self.current_ma * self.step_seconds * (self.points - 1) / 3600.0

    def discharge_mah(self, cycle: int) -> float:
        fraction = self.efficiency[cycle] if cycle < len(self.efficiency) else 1.0
        return self.charge_mah(cycle) * fraction


def records(plan: Plan = Plan()) -> list[dict]:
    """The records of ``plan``, in file order, with raw Neware units."""
    rows: list[dict] = []
    index = 1
    moment = plan.start
    for cycle in range(plan.cycles):
        fraction = plan.efficiency[cycle] if cycle < len(plan.efficiency) else 1.0
        for step_offset, status in enumerate((REST, CC_CHARGE, CC_DISCHARGE)):
            step_index = step_offset + 1
            for point in range(plan.points):
                elapsed = point * plan.step_seconds
                progress = point / max(1, plan.points - 1)
                current = 0.0
                charge = discharge = 0.0
                if status == REST:
                    voltage = plan.rest_v
                elif status == CC_CHARGE:
                    voltage = plan.rest_v + (plan.top_v - plan.rest_v) * progress
                    current = plan.current_ma
                    charge = plan.current_ma * elapsed / 3600.0
                else:
                    voltage = plan.top_v - (plan.top_v - plan.rest_v) * progress
                    current = -plan.current_ma * fraction
                    discharge = plan.current_ma * fraction * elapsed / 3600.0
                rows.append(
                    {
                        "index": index,
                        "cycle": cycle,
                        "step_index": step_index,
                        "status_code": status,
                        "time_ms": int(round(elapsed * 1000)),
                        "voltage_raw": int(round(voltage * VOLTAGE_SCALE)),
                        "current_raw": int(round(current / CURRENT_SCALE)),
                        "charge_capacity_raw": int(round(charge * 3600 / CURRENT_SCALE)),
                        "discharge_capacity_raw": int(round(discharge * 3600 / CURRENT_SCALE)),
                        "charge_energy_raw": int(round(charge * voltage * 3600 / CURRENT_SCALE)),
                        "discharge_energy_raw": int(round(discharge * voltage * 3600 / CURRENT_SCALE)),
                        "timestamp": moment,
                        "current_range": CURRENT_RANGE,
                    }
                )
                index += 1
                moment += timedelta(seconds=plan.step_seconds)
    return rows


def encode_record(row: dict) -> bytes:
    record = bytearray(RECORD_SIZE)
    record[7] = int(row.get("valid", 0x55))
    struct.pack_into(
        "<IIBB", record, 8, int(row["index"]), int(row["cycle"]), int(row["step_index"]), int(row["status_code"])
    )
    struct.pack_into("<Qii", record, 23, int(row["time_ms"]), int(row["voltage_raw"]), int(row["current_raw"]))
    struct.pack_into(
        "<qqqq",
        record,
        43,
        int(row["charge_capacity_raw"]),
        int(row["discharge_capacity_raw"]),
        int(row["charge_energy_raw"]),
        int(row["discharge_energy_raw"]),
    )
    stamp: datetime = row["timestamp"]
    struct.pack_into(
        "<HBBBBB", record, 75, stamp.year, stamp.month, stamp.day, stamp.hour, stamp.minute, stamp.second
    )
    struct.pack_into("<i", record, 82, int(row["current_range"]))
    return bytes(record)


def ndc_bytes(rows: list[dict], *, slots: int | None = None) -> bytes:
    """A version-5 ``data.ndc``: header page, then pages of records.

    ``slots`` pads the last page to that many record slots in all (zeroed,
    invalid), as a file that is still being written keeps its later slots empty.
    """
    header = bytearray(PAGE_SIZE)
    header[0] = 1  # filetype
    header[2] = 5  # NDC version
    total = max(len(rows), slots or 0)
    page_count = max(1, -(-total // RECORDS_PER_PAGE))
    body = bytearray(PAGE_SIZE * page_count)
    for position, row in enumerate(rows):
        page, slot = divmod(position, RECORDS_PER_PAGE)
        start = page * PAGE_SIZE + PAYLOAD_OFFSET + slot * RECORD_SIZE
        body[start : start + RECORD_SIZE] = encode_record(row)
    return bytes(header) + bytes(body)


def _xml(body: str) -> bytes:
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<root>\n' + body + "</root>\n").encode("utf-8")


def step_xml(plan: Plan) -> bytes:
    current_a = plan.current_ma / 1000.0
    steps = (
        '      <Step1 Step_ID="1" Step_Type="4">\n'
        '        <Limit><Main><Time Value="{rest_ms}" /></Main></Limit>\n'
        "      </Step1>\n"
        '      <Step2 Step_ID="2" Step_Type="1">\n'
        '        <Limit><Main><Curr Value="{current}" /><Volt Value="{top}" /></Main></Limit>\n'
        "      </Step2>\n"
        '      <Step3 Step_ID="3" Step_Type="2">\n'
        '        <Limit><Main><Curr Value="{current}" /><Volt Value="{rest}" /></Main></Limit>\n'
        "      </Step3>\n"
        '      <Step4 Step_ID="4" Step_Type="5">\n'
        '        <Limit><Other><Start_Step Value="1" /><Cycle_Count Value="{cycles}" /></Other></Limit>\n'
        "      </Step4>\n"
        '      <Step5 Step_ID="5" Step_Type="6" />\n'
    ).format(
        rest_ms=int(plan.step_seconds * (plan.points - 1) * 1000),
        current=current_a,
        top=plan.top_v,
        rest=plan.rest_v,
        cycles=plan.cycles,
    )
    return _xml(
        '  <config type="Step File" version="17" client_version="synthetic" date="20260101" Guid="synthetic">\n'
        "    <Head_Info>\n"
        '      <Operate Value="66" />\n'
        '      <Scale Value="1" />\n'
        '      <Start_Step Value="1" Hide_Ctrl_Step="0" />\n'
        f'      <Remark Value="{plan.remark}" />\n'
        '      <RateType Value="103" />\n'
        f'      <SCQ Value="{plan.active_mass_mg * 1000:g}" />\n'
        "    </Head_Info>\n"
        '    <Step_Info Num="5">\n' + steps + "    </Step_Info>\n"
        "  </config>\n"
    )


def test_info_xml(plan: Plan) -> bytes:
    start = plan.start.strftime("%Y-%m-%d %H:%M:%S")
    return _xml(
        '  <config type="Test Info" version="1" SortVersion="1" date="20260101">\n'
        '    <TestInfo SvrIP="127.0.0.1" DevType="24" DevID="1" UnitID="1" ChlID="1" TestID="1" '
        f'TestGuid="synthetic" CurrRange="{CURRENT_RANGE}" VoltRange="5" SN="" StepName="synthetic.xml" '
        f'StartTime="{start}" EndTime="{start}" ModifyCount="0" ModifyIndex="0" AuxCount="0" />\n'
        "  </config>\n"
    )


def version_info_xml() -> bytes:
    return _xml(
        '  <config type="Version Info" version="1" SortVersion="1" date="20260101" Is9s="0">\n'
        '    <ZwjVersion SvrVer="8.0.0" CurrClientVer="8.0.0" ZwjVersion="1" MainXwjVer="1" AuxXwjCount="0" />\n'
        "  </config>\n"
    )


def write_ndax(
    path: Path,
    plan: Plan = Plan(),
    *,
    rows: list[dict] | None = None,
    slots: int | None = None,
    comment: bytes = b"",
) -> Path:
    """Write ``plan`` (or explicit ``rows``) as a complete ``.ndax`` at ``path``."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = ndc_bytes(records(plan) if rows is None else rows, slots=slots)
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.comment = comment
        archive.writestr("Step.xml", step_xml(plan))
        archive.writestr("TestInfo.xml", test_info_xml(plan))
        archive.writestr("VersionInfo.xml", version_info_xml())
        archive.writestr("data.ndc", data)
    return path


def write_cells(folder: Path, names: dict[str, Plan]) -> dict[str, Path]:
    """Several synthetic sources in one folder: ``{file name: plan}``."""
    return {name: write_ndax(Path(folder) / name, plan) for name, plan in names.items()}
