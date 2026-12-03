import { sanitizeExportFilename } from "../../../../exportFilenames.ts";

// Spec 125 D8: several exported images in one ZIP, written in the app.
// Entries are stored, not compressed: PNG and PDF are already compressed and
// SVG is small, so compression would cost time for little gain and would need
// a new dependency. Without ZIP64 an archive must stay under 4 GiB.

export const ZIP_MAX_BYTES = 0xffff_ffff;
export const ZIP_MAX_ENTRIES = 0xffff;

export interface ZipEntry {
  name: string;
  data: Uint8Array;
  modified?: Date;
}

let crcTable: Uint32Array | null = null;

function table(): Uint32Array {
  if (crcTable) return crcTable;
  crcTable = new Uint32Array(256);
  for (let n = 0; n < 256; n += 1) {
    let c = n;
    for (let bit = 0; bit < 8; bit += 1) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
    crcTable[n] = c >>> 0;
  }
  return crcTable;
}

export function crc32(bytes: Uint8Array): number {
  const lookup = table();
  let crc = 0xffffffff;
  for (let i = 0; i < bytes.length; i += 1) crc = lookup[(crc ^ bytes[i]) & 0xff] ^ (crc >>> 8);
  return (crc ^ 0xffffffff) >>> 0;
}

function dosDateTime(date: Date): { time: number; day: number } {
  const year = Math.min(2107, Math.max(1980, date.getFullYear()));
  return {
    time: (date.getHours() << 11) | (date.getMinutes() << 5) | Math.floor(date.getSeconds() / 2),
    day: ((year - 1980) << 9) | ((date.getMonth() + 1) << 5) | date.getDate(),
  };
}

/** Bytes an archive of these entries will take, to refuse a too-large one early. */
export function storedZipSize(entries: readonly { name: string; size: number }[]): number {
  const encoder = new TextEncoder();
  let total = 22;
  for (const entry of entries) {
    const nameLength = encoder.encode(entry.name).length;
    total += 30 + nameLength + entry.size + 46 + nameLength;
  }
  return total;
}

export function buildStoredZip(entries: readonly ZipEntry[]): Blob {
  if (entries.length > ZIP_MAX_ENTRIES) throw new Error(`A ZIP file can hold at most ${ZIP_MAX_ENTRIES} files.`);
  const encoder = new TextEncoder();
  const parts: BlobPart[] = [];
  const central: Uint8Array[] = [];
  let offset = 0;
  for (const entry of entries) {
    const name = encoder.encode(entry.name);
    const { time, day } = dosDateTime(entry.modified ?? new Date());
    const crc = crc32(entry.data);
    const size = entry.data.length;
    const local = new Uint8Array(30 + name.length);
    const header = new DataView(local.buffer);
    header.setUint32(0, 0x04034b50, true);
    header.setUint16(4, 20, true);
    header.setUint16(6, 0x0800, true); // names are UTF-8
    header.setUint16(8, 0, true); // stored
    header.setUint16(10, time, true);
    header.setUint16(12, day, true);
    header.setUint32(14, crc, true);
    header.setUint32(18, size, true);
    header.setUint32(22, size, true);
    header.setUint16(26, name.length, true);
    header.setUint16(28, 0, true);
    local.set(name, 30);

    const record = new Uint8Array(46 + name.length);
    const directory = new DataView(record.buffer);
    directory.setUint32(0, 0x02014b50, true);
    directory.setUint16(4, 20, true);
    directory.setUint16(6, 20, true);
    directory.setUint16(8, 0x0800, true);
    directory.setUint16(10, 0, true);
    directory.setUint16(12, time, true);
    directory.setUint16(14, day, true);
    directory.setUint32(16, crc, true);
    directory.setUint32(20, size, true);
    directory.setUint32(24, size, true);
    directory.setUint16(28, name.length, true);
    directory.setUint32(42, offset, true);
    record.set(name, 46);

    parts.push(local as BlobPart, entry.data as BlobPart);
    central.push(record);
    offset += local.length + size;
    if (offset > ZIP_MAX_BYTES) throw new Error("The images add up to more than 4 GB, which one ZIP file cannot hold.");
  }
  const directorySize = central.reduce((sum, record) => sum + record.length, 0);
  if (offset + directorySize + 22 > ZIP_MAX_BYTES) {
    throw new Error("The images add up to more than 4 GB, which one ZIP file cannot hold.");
  }
  const end = new Uint8Array(22);
  const trailer = new DataView(end.buffer);
  trailer.setUint32(0, 0x06054b50, true);
  trailer.setUint16(8, entries.length, true);
  trailer.setUint16(10, entries.length, true);
  trailer.setUint32(12, directorySize, true);
  trailer.setUint32(16, offset, true);
  return new Blob([...parts, ...(central as BlobPart[]), end as BlobPart], { type: "application/zip" });
}

const RESERVED_WINDOWS_NAMES = /^(con|prn|aux|nul|com[1-9]|lpt[1-9])(\..*)?$/i;

/**
 * Windows-safe, case-insensitively unique file names: `<name>.<ext>`, then
 * `<name> (2).<ext>`, `<name> (3).<ext>` for repeats.
 */
export function uniqueFileNamesFor(
  items: readonly { name: string; extension: string }[],
  fallback = "plot",
): string[] {
  const used = new Set<string>();
  return items.map(({ name, extension }) => {
    let base = sanitizeExportFilename(name, fallback).slice(0, 120).replace(/[. ]+$/g, "") || fallback;
    if (RESERVED_WINDOWS_NAMES.test(base)) base = `${base}_`;
    let candidate = `${base}.${extension}`;
    for (let n = 2; used.has(candidate.toLowerCase()); n += 1) candidate = `${base} (${n}).${extension}`;
    used.add(candidate.toLowerCase());
    return candidate;
  });
}

export function uniqueFileNames(names: readonly string[], extension: string, fallback = "plot"): string[] {
  return uniqueFileNamesFor(names.map((name) => ({ name, extension })), fallback);
}
