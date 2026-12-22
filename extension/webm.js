// Chrome's recorder leaves the length out of its WebM files, and the server needs it
// (ffprobe says "Could not work out how long this video is"). This writes it in.
//
// A WebM file is a list of parts: an ID, a size, then the part's data. The length is a part
// called Duration inside the part called Info. We add one at the end of Info.
// Only for files like the recorder's: a Segment of unknown size, written as it went.
// Adding bytes moves everything after Info, so an index of byte positions (SeekHead) would
// point at the wrong places. If there is one, it becomes blank filler (Void) of the same size:
// players don't need it and find the parts by reading on.

const SEGMENT = 0x18538067, INFO = 0x1549a966, DURATION = 0x4489, SCALE = 0x2ad7b1;
const SEEK_HEAD = 0x114d9b74, VOID = 0xec;

function addWebmDuration(bytes, seconds) {
  const segment = readHeader(bytes, skip(bytes, 0));  // the first part is the EBML header
  if (segment.id !== SEGMENT || segment.size !== null) return bytes;
  let pos = segment.start;
  while (pos < bytes.length) {
    const part = readHeader(bytes, pos);
    if (part.id === SEEK_HEAD) bytes = blankOut(bytes, pos, part.start + part.size);
    if (part.id === INFO) return withDuration(bytes, part, seconds);
    if (part.size === null) return bytes;  // a Cluster of unknown size: Info never came
    pos = part.start + part.size;
  }
  return bytes;
}

function withDuration(bytes, info, seconds) {
  let scale = 1_000_000;  // nanoseconds per tick, WebM's default
  for (let pos = info.start; pos < info.start + info.size;) {
    const part = readHeader(bytes, pos);
    if (part.id === DURATION) return bytes;  // already there
    if (part.id === SCALE) scale = readUint(bytes, part.start, part.size);
    pos = part.start + part.size;
  }
  const duration = new Uint8Array(11);
  duration.set([0x44, 0x89, 0x88]);  // the ID, then "8 bytes follow"
  new DataView(duration.buffer).setFloat64(3, seconds * 1e9 / scale);  // in ticks, big-endian

  const end = info.start + info.size;
  return concat(
    bytes.subarray(0, info.idEnd),
    sizeBytes(info.size + duration.length),
    bytes.subarray(info.start, end),
    duration,
    bytes.subarray(end),
  );
}

function blankOut(bytes, from, to) {  // a Void part filling exactly from..to, so nothing moves
  const copy = bytes.slice();
  copy.fill(0, from, to);
  copy[from] = VOID;
  copy.set(sizeBytes(to - from - 9), from + 1);  // 1 byte of ID + 8 of size
  return copy;
}

// IDs keep their first bit as a length marker; sizes drop it. All ones means "unknown size".
function readHeader(bytes, pos) {
  const idLength = lengthOf(bytes[pos]);
  let id = 0;
  for (let i = 0; i < idLength; i++) id = id * 256 + bytes[pos + i];
  const idEnd = pos + idLength;
  const sizeLength = lengthOf(bytes[idEnd]);
  let size = bytes[idEnd] & (0xff >> sizeLength), allOnes = size === 0xff >> sizeLength;
  for (let i = 1; i < sizeLength; i++) {
    size = size * 256 + bytes[idEnd + i];
    allOnes = allOnes && bytes[idEnd + i] === 0xff;
  }
  return { id, idEnd, start: idEnd + sizeLength, size: allOnes ? null : size };
}

const lengthOf = (first) => Math.clz32(first) - 23;  // 1 + zeros before the first 1 bit
const skip = (bytes, pos) => { const part = readHeader(bytes, pos); return part.start + part.size; };

function readUint(bytes, pos, length) {
  let value = 0;
  for (let i = 0; i < length; i++) value = value * 256 + bytes[pos + i];
  return value;
}

function sizeBytes(size) {  // always 8 bytes long: 0x01, then the size in 7 bytes
  const out = new Uint8Array(8);
  out[0] = 0x01;
  for (let i = 7; i >= 1; i--, size = Math.floor(size / 256)) out[i] = size % 256;
  return out;
}

function concat(...parts) {
  const out = new Uint8Array(parts.reduce((total, p) => total + p.length, 0));
  let pos = 0;
  for (const p of parts) { out.set(p, pos); pos += p.length; }
  return out;
}
