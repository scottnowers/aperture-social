/**
 * A zip file made in the browser, for handing several files over as one.
 * Files are stored as they are, not compressed: PNGs already are and the rest
 * is small, and it keeps the app free of a zip library.
 */

const TABLE = Uint32Array.from({ length: 256 }, (_, n) => {
  let c = n;
  for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
  return c >>> 0;
});

function crc32(bytes: Uint8Array): number {
  let c = 0xffffffff;
  for (const b of bytes) c = TABLE[(c ^ b) & 0xff] ^ (c >>> 8);
  return (c ^ 0xffffffff) >>> 0;
}

export type ZipEntry = { name: string; data: Uint8Array | string };

export function zip(entries: ZipEntry[], at = new Date()): Blob {
  const text = new TextEncoder();
  const time = (at.getHours() << 11) | (at.getMinutes() << 5) | (at.getSeconds() >> 1);
  const date = (Math.max(at.getFullYear() - 1980, 0) << 9) | ((at.getMonth() + 1) << 5) | at.getDate();
  const parts: Uint8Array[] = [];
  const directory: Uint8Array[] = [];
  let offset = 0;

  for (const entry of entries) {
    const name = text.encode(entry.name);
    const data = typeof entry.data === 'string' ? text.encode(entry.data) : entry.data;
    // What both headers share: version, UTF-8 names, stored, when, checksum, sizes.
    const shared = new DataView(new ArrayBuffer(26));
    shared.setUint16(0, 20, true);
    shared.setUint16(2, 0x0800, true);
    shared.setUint16(4, 0, true);
    shared.setUint16(6, time, true);
    shared.setUint16(8, date, true);
    shared.setUint32(10, crc32(data), true);
    shared.setUint32(14, data.length, true);
    shared.setUint32(18, data.length, true);
    shared.setUint16(22, name.length, true);
    shared.setUint16(24, 0, true);

    const local = new Uint8Array(30 + name.length);
    new DataView(local.buffer).setUint32(0, 0x04034b50, true);
    local.set(new Uint8Array(shared.buffer), 4);
    local.set(name, 30);

    const listed = new Uint8Array(46 + name.length);
    const view = new DataView(listed.buffer);
    view.setUint32(0, 0x02014b50, true);
    view.setUint16(4, 20, true);
    listed.set(new Uint8Array(shared.buffer), 6);
    view.setUint32(42, offset, true);
    listed.set(name, 46);

    parts.push(local, data);
    directory.push(listed);
    offset += local.length + data.length;
  }

  const size = directory.reduce((n, d) => n + d.length, 0);
  const end = new DataView(new ArrayBuffer(22));
  end.setUint32(0, 0x06054b50, true);
  end.setUint16(8, entries.length, true);
  end.setUint16(10, entries.length, true);
  end.setUint32(12, size, true);
  end.setUint32(16, offset, true);
  return new Blob([...parts, ...directory, new Uint8Array(end.buffer)] as BlobPart[], { type: 'application/zip' });
}
