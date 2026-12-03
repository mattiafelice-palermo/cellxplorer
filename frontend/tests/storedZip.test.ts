import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";

import {
  buildStoredZip,
  crc32,
  storedZipSize,
  uniqueFileNames,
  uniqueFileNamesFor,
} from "../src/features/analyses/editor/plotting/storedZip.ts";

test("crc32 matches the standard check value", () => {
  assert.equal(crc32(new TextEncoder().encode("123456789")), 0xcbf43926);
  assert.equal(crc32(new Uint8Array()), 0);
});

function python(): string | null {
  for (const candidate of [process.env.PYTHON, "python", "python3", "py"]) {
    if (!candidate) continue;
    const probe = spawnSync(candidate, ["-I", "-c", "import zipfile"], { encoding: "utf8" });
    if (probe.status === 0) return candidate;
  }
  return null;
}

test("Python's zipfile reads the archive back byte for byte", async (t) => {
  const interpreter = python();
  if (!interpreter) {
    t.skip("Python is not available");
    return;
  }
  const random = new Uint8Array(70_001);
  for (let i = 0; i < random.length; i += 1) random[i] = (i * 2654435761) >>> 24;
  const entries = [
    { name: "Capacity retention.png", data: random },
    { name: "Größe – µ.svg", data: new TextEncoder().encode("<svg>µ</svg>") },
    { name: "empty.pdf", data: new Uint8Array() },
  ];
  const blob = buildStoredZip(entries.map((entry) => ({ ...entry, modified: new Date(2026, 11, 3, 14, 7, 9) })));
  const bytes = new Uint8Array(await blob.arrayBuffer());
  assert.equal(bytes.length, storedZipSize(entries.map((entry) => ({ name: entry.name, size: entry.data.length }))));
  const dir = mkdtempSync(join(tmpdir(), "cx-zip-"));
  try {
    const path = join(dir, "plots.zip");
    writeFileSync(path, bytes);
    const script = [
      "import hashlib, json, sys, zipfile",
      "z = zipfile.ZipFile(sys.argv[1])",
      "assert z.testzip() is None",
      "print(json.dumps([[i.filename, i.compress_type, i.date_time, hashlib.sha256(z.read(i)).hexdigest()] for i in z.infolist()]))",
    ].join("\n");
    const run = spawnSync(interpreter, ["-I", "-c", script, path], { encoding: "utf8" });
    assert.equal(run.status, 0, run.stderr);
    const listed = JSON.parse(run.stdout) as [string, number, number[], string][];
    const { createHash } = await import("node:crypto");
    assert.deepEqual(
      listed,
      entries.map((entry) => [
        entry.name,
        0,
        [2026, 12, 3, 14, 7, 8],
        createHash("sha256").update(entry.data).digest("hex"),
      ]),
    );
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test("file names are Windows-safe and unique regardless of case", () => {
  assert.deepEqual(
    uniqueFileNames(["Rate: 1C / 2C", "Plot", "plot", "PLOT", "", "con", "LPT1.final", "trailing. "], "png"),
    [
      "Rate 1C 2C.png",
      "Plot.png",
      "plot (2).png",
      "PLOT (3).png",
      "plot (4).png",
      "con_.png",
      "LPT1.final_.png",
      "trailing.png",
    ],
  );
});

test("very long names are shortened before the extension", () => {
  const [name] = uniqueFileNames(["x".repeat(400)], "svg");
  assert.equal(name, `${"x".repeat(120)}.svg`);
});

test("the same name in two formats is not a repeat", () => {
  assert.deepEqual(
    uniqueFileNamesFor([
      { name: "Retention", extension: "png" },
      { name: "Retention", extension: "svg" },
      { name: "retention", extension: "PNG" },
    ]),
    ["Retention.png", "Retention.svg", "retention (2).PNG"],
  );
});
