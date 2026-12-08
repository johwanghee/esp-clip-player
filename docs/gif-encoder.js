// Pure-JS GIF89a Encoder (Median-Cut Global Palette + Floyd-Steinberg Dithering + Delta Transparency + LZW)
// Zero external dependencies; tailored for 128x160 ESP32-C3 ST7735 playback.

function buildGlobalPalette(frames, maxColors) {
  // 5-bit per channel RGB histogram (32,768 buckets max)
  const counts = new Uint32Array(32768);
  const sumR = new Float64Array(32768);
  const sumG = new Float64Array(32768);
  const sumB = new Float64Array(32768);

  const stride = Math.max(1, Math.floor(frames.length / 40));
  for (let f = 0; f < frames.length; f += stride) {
    const data = frames[f].rgba;
    for (let i = 0; i < data.length; i += 4) {
      if (data[i + 3] < 128) continue;
      const r = data[i];
      const g = data[i + 1];
      const b = data[i + 2];
      const key = ((r >> 3) << 10) | ((g >> 3) << 5) | (b >> 3);
      counts[key]++;
      sumR[key] += r;
      sumG[key] += g;
      sumB[key] += b;
    }
  }

  const entries = [];
  for (let key = 0; key < 32768; key++) {
    const c = counts[key];
    if (c > 0) {
      entries.push({
        r: Math.round(sumR[key] / c),
        g: Math.round(sumG[key] / c),
        b: Math.round(sumB[key] / c),
        count: c,
      });
    }
  }

  if (entries.length === 0) {
    return [[0, 0, 0], [255, 255, 255]];
  }

  function makeBox(list) {
    let minR = 255, maxR = 0, minG = 255, maxG = 0, minB = 255, maxB = 0;
    let total = 0;
    for (let i = 0; i < list.length; i++) {
      const e = list[i];
      if (e.r < minR) minR = e.r;
      if (e.r > maxR) maxR = e.r;
      if (e.g < minG) minG = e.g;
      if (e.g > maxG) maxG = e.g;
      if (e.b < minB) minB = e.b;
      if (e.b > maxB) maxB = e.b;
      total += e.count;
    }
    const rRange = maxR - minR;
    const gRange = maxG - minG;
    const bRange = maxB - minB;
    const maxRange = Math.max(rRange, gRange, bRange);
    const axis = maxRange === gRange ? 'g' : (maxRange === rRange ? 'r' : 'b');
    return { list, total, maxRange, axis, priority: maxRange * Math.log2(total + 1) };
  }

  const boxes = [makeBox(entries)];
  while (boxes.length < maxColors) {
    let bestIdx = -1;
    let bestPriority = -1;
    for (let i = 0; i < boxes.length; i++) {
      if (boxes[i].list.length > 1 && boxes[i].maxRange > 0 && boxes[i].priority > bestPriority) {
        bestPriority = boxes[i].priority;
        bestIdx = i;
      }
    }
    if (bestIdx < 0) break;

    const box = boxes.splice(bestIdx, 1)[0];
    const axis = box.axis;
    box.list.sort((a, b) => a[axis] - b[axis]);

    const half = box.total / 2;
    let acc = 0;
    let split = 1;
    for (let i = 0; i < box.list.length - 1; i++) {
      acc += box.list[i].count;
      split = i + 1;
      if (acc >= half) break;
    }

    const left = box.list.slice(0, split);
    const right = box.list.slice(split);
    boxes.push(makeBox(left), makeBox(right));
  }

  const palette = [];
  for (let i = 0; i < boxes.length; i++) {
    const list = boxes[i].list;
    let sr = 0, sg = 0, sb = 0, tot = 0;
    for (let j = 0; j < list.length; j++) {
      const e = list[j];
      sr += e.r * e.count;
      sg += e.g * e.count;
      sb += e.b * e.count;
      tot += e.count;
    }
    palette.push([
      Math.round(sr / tot),
      Math.round(sg / tot),
      Math.round(sb / tot),
    ]);
  }
  return palette;
}

function createNearestColorFinder(palette) {
  const cache = new Int16Array(32768);
  cache.fill(-1);
  const len = palette.length;

  return function findNearest(r, g, b) {
    const cr = r < 0 ? 0 : (r > 255 ? 255 : r);
    const cg = g < 0 ? 0 : (g > 255 ? 255 : g);
    const cb = b < 0 ? 0 : (b > 255 ? 255 : b);
    const key = ((cr >> 3) << 10) | ((cg >> 3) << 5) | (cb >> 3);
    const cached = cache[key];
    if (cached >= 0) return cached;

    let bestIdx = 0;
    let bestDist = Infinity;
    for (let i = 0; i < len; i++) {
      const p = palette[i];
      const dr = cr - p[0];
      const dg = cg - p[1];
      const db = cb - p[2];
      // Perceptual weighted Euclidean distance
      const dist = dr * dr * 2 + dg * dg * 4 + db * db * 3;
      if (dist < bestDist) {
        bestDist = dist;
        bestIdx = i;
      }
    }
    cache[key] = bestIdx;
    return bestIdx;
  };
}

function quantizeFrame(rgba, width, height, palette, findNearest, dither) {
  const pixelCount = width * height;
  const indices = new Uint8Array(pixelCount);

  if (!dither) {
    for (let i = 0, p = 0; i < pixelCount; i++, p += 4) {
      indices[i] = findNearest(rgba[p], rgba[p + 1], rgba[p + 2]);
    }
    return indices;
  }

  // Floyd-Steinberg error diffusion in float buffer
  const buf = new Float32Array(pixelCount * 3);
  for (let i = 0, p = 0, b = 0; i < pixelCount; i++, p += 4, b += 3) {
    buf[b] = rgba[p];
    buf[b + 1] = rgba[p + 1];
    buf[b + 2] = rgba[p + 2];
  }

  for (let y = 0; y < height; y++) {
    for (let x = 0; x < width; x++) {
      const idx = y * width + x;
      const b = idx * 3;
      const oldR = buf[b];
      const oldG = buf[b + 1];
      const oldB = buf[b + 2];

      const palIdx = findNearest(Math.round(oldR), Math.round(oldG), Math.round(oldB));
      indices[idx] = palIdx;

      const pal = palette[palIdx];
      const errR = (oldR - pal[0]) * 0.75; // Slightly dampened to reduce flicker across frames
      const errG = (oldG - pal[1]) * 0.75;
      const errB = (oldB - pal[2]) * 0.75;

      if (x + 1 < width) {
        const n = b + 3;
        buf[n] += errR * (7 / 16);
        buf[n + 1] += errG * (7 / 16);
        buf[n + 2] += errB * (7 / 16);
      }
      if (y + 1 < height) {
        const rowDown = (idx + width) * 3;
        if (x > 0) {
          const n = rowDown - 3;
          buf[n] += errR * (3 / 16);
          buf[n + 1] += errG * (3 / 16);
          buf[n + 2] += errB * (3 / 16);
        }
        buf[rowDown] += errR * (5 / 16);
        buf[rowDown + 1] += errG * (5 / 16);
        buf[rowDown + 2] += errB * (5 / 16);
        if (x + 1 < width) {
          const n = rowDown + 3;
          buf[n] += errR * (1 / 16);
          buf[n + 1] += errG * (1 / 16);
          buf[n + 2] += errB * (1 / 16);
        }
      }
    }
  }
  return indices;
}

function lzwEncode(indices, minCodeSize) {
  const clearCode = 1 << minCodeSize;
  const eoiCode = clearCode + 1;
  let nextCode = eoiCode + 1;
  let codeSize = minCodeSize + 1;

  // Open-addressing hash table for (prefix << 8 | k) -> code
  const TABLE_SIZE = 8192;
  const TABLE_MASK = TABLE_SIZE - 1;
  const keys = new Int32Array(TABLE_SIZE);
  const vals = new Int16Array(TABLE_SIZE);
  keys.fill(-1);

  const outBytes = [];
  let bitBuf = 0;
  let bitCount = 0;

  function emitCode(code) {
    bitBuf |= (code << bitCount);
    bitCount += codeSize;
    while (bitCount >= 8) {
      outBytes.push(bitBuf & 0xff);
      bitBuf >>>= 8;
      bitCount -= 8;
    }
  }

  function resetTable() {
    keys.fill(-1);
    nextCode = eoiCode + 1;
    codeSize = minCodeSize + 1;
  }

  emitCode(clearCode);
  if (indices.length === 0) {
    emitCode(eoiCode);
    if (bitCount > 0) outBytes.push(bitBuf & 0xff);
    return outBytes;
  }

  let prefix = indices[0];
  for (let i = 1; i < indices.length; i++) {
    const k = indices[i];
    const combined = (prefix << 8) | k;
    let slot = ((prefix << 5) ^ k) & TABLE_MASK;
    let found = -1;

    while (keys[slot] !== -1) {
      if (keys[slot] === combined) {
        found = vals[slot];
        break;
      }
      slot = (slot + 1) & TABLE_MASK;
    }

    if (found !== -1) {
      prefix = found;
    } else {
      emitCode(prefix);
      if (nextCode < 4096) {
        keys[slot] = combined;
        vals[slot] = nextCode++;
        if (nextCode > (1 << codeSize) && codeSize < 12) {
          codeSize++;
        }
      } else {
        emitCode(clearCode);
        resetTable();
      }
      prefix = k;
    }
  }

  emitCode(prefix);
  emitCode(eoiCode);
  if (bitCount > 0) {
    outBytes.push(bitBuf & 0xff);
  }
  return outBytes;
}

class ByteWriter {
  constructor(initialCap = 65536) {
    this.buf = new Uint8Array(initialCap);
    this.pos = 0;
  }
  ensure(extra) {
    if (this.pos + extra <= this.buf.length) return;
    let nextCap = this.buf.length * 2;
    while (nextCap < this.pos + extra) nextCap *= 2;
    const next = new Uint8Array(nextCap);
    next.set(this.buf.subarray(0, this.pos));
    this.buf = next;
  }
  u8(v) {
    this.ensure(1);
    this.buf[this.pos++] = v & 0xff;
  }
  u16(v) {
    this.ensure(2);
    this.buf[this.pos++] = v & 0xff;
    this.buf[this.pos++] = (v >> 8) & 0xff;
  }
  bytes(arr) {
    this.ensure(arr.length);
    this.buf.set(arr, this.pos);
    this.pos += arr.length;
  }
  ascii(str) {
    this.ensure(str.length);
    for (let i = 0; i < str.length; i++) {
      this.buf[this.pos++] = str.charCodeAt(i);
    }
  }
  toUint8Array() {
    return this.buf.slice(0, this.pos);
  }
}

/**
 * Encode an array of RGBA frames into a compact GIF89a Uint8Array.
 * @param {Array<{rgba: Uint8ClampedArray, delayMs: number}>} frames
 * @param {number} width
 * @param {number} height
 * @param {{maxColors?: number, dither?: boolean, onProgress?: (p: number) => void}} [opts]
 * @returns {Uint8Array}
 */
export function encodeGif(frames, width, height, opts = {}) {
  if (!frames || frames.length === 0) {
    throw new Error('인코딩할 프레임이 없습니다.');
  }

  const requestedColors = Math.max(4, Math.min(256, opts.maxColors || 64));
  const dither = opts.dither !== false;
  const onProgress = typeof opts.onProgress === 'function' ? opts.onProgress : null;

  // Reserve 1 slot for delta transparency when encoding multi-frame animations
  const useDeltaTransparency = frames.length > 1;
  const paletteColorBudget = useDeltaTransparency ? Math.min(255, requestedColors) : requestedColors;

  const palette = buildGlobalPalette(frames, paletteColorBudget);
  const transparentIdx = useDeltaTransparency ? palette.length : -1;
  const totalSlotsNeeded = useDeltaTransparency ? palette.length + 1 : palette.length;

  let colorBits = 2;
  while ((1 << colorBits) < totalSlotsNeeded && colorBits < 8) {
    colorBits++;
  }
  const colorTableSize = 1 << colorBits;
  const minCodeSize = Math.max(2, colorBits);

  const findNearest = createNearestColorFinder(palette);
  const out = new ByteWriter(Math.max(32768, frames.length * width * height / 3));

  // 1. GIF89a Header
  out.ascii('GIF89a');

  // 2. Logical Screen Descriptor
  out.u16(width);
  out.u16(height);
  const packedLsd = 0x80 | ((colorBits - 1) << 4) | (colorBits - 1);
  out.u8(packedLsd);
  out.u8(0); // Background color index
  out.u8(0); // Pixel aspect ratio

  // 3. Global Color Table
  for (let i = 0; i < colorTableSize; i++) {
    if (i < palette.length) {
      out.u8(palette[i][0]);
      out.u8(palette[i][1]);
      out.u8(palette[i][2]);
    } else {
      out.u8(0);
      out.u8(0);
      out.u8(0);
    }
  }

  // 4. Netscape 2.0 Infinite Loop Application Extension
  if (frames.length > 1) {
    out.bytes([0x21, 0xff, 0x0b]);
    out.ascii('NETSCAPE2.0');
    out.bytes([0x03, 0x01, 0x00, 0x00, 0x00]);
  }

  // 5. Encode each frame
  let prevIndices = null;
  for (let f = 0; f < frames.length; f++) {
    const frame = frames[f];
    const delayCs = Math.max(2, Math.round((frame.delayMs || 80) / 10));
    const curIndices = quantizeFrame(frame.rgba, width, height, palette, findNearest, dither);

    let left = 0;
    let top = 0;
    let subW = width;
    let subH = height;
    let subPixels = curIndices;
    let hasTrans = false;

    if (useDeltaTransparency && prevIndices !== null) {
      // Find tight bounding box of pixels that changed from previous frame
      let minX = width, minY = height, maxX = -1, maxY = -1;
      for (let y = 0; y < height; y++) {
        const rowOff = y * width;
        for (let x = 0; x < width; x++) {
          const i = rowOff + x;
          if (curIndices[i] !== prevIndices[i]) {
            if (x < minX) minX = x;
            if (x > maxX) maxX = x;
            if (y < minY) minY = y;
            if (y > maxY) maxY = y;
          }
        }
      }

      hasTrans = true;
      if (maxX < minX) {
        // Frame identical to previous: write minimal 1x1 transparent patch
        left = 0;
        top = 0;
        subW = 1;
        subH = 1;
        subPixels = new Uint8Array([transparentIdx]);
      } else {
        left = minX;
        top = minY;
        subW = maxX - minX + 1;
        subH = maxY - minY + 1;
        subPixels = new Uint8Array(subW * subH);
        for (let y = 0; y < subH; y++) {
          const srcRow = (top + y) * width + left;
          const dstRow = y * subW;
          for (let x = 0; x < subW; x++) {
            const c = curIndices[srcRow + x];
            subPixels[dstRow + x] = (c === prevIndices[srcRow + x]) ? transparentIdx : c;
          }
        }
      }
    }

    prevIndices = curIndices;

    // Graphic Control Extension (Disposal=1: Do Not Dispose)
    out.bytes([0x21, 0xf9, 0x04]);
    out.u8((1 << 2) | (hasTrans ? 1 : 0));
    out.u16(delayCs);
    out.u8(hasTrans ? transparentIdx : 0);
    out.u8(0x00);

    // Image Descriptor
    out.u8(0x2c);
    out.u16(left);
    out.u16(top);
    out.u16(subW);
    out.u16(subH);
    out.u8(0x00); // No local color table, not interlaced

    // LZW Image Data
    out.u8(minCodeSize);
    const lzw = lzwEncode(subPixels, minCodeSize);
    for (let off = 0; off < lzw.length; off += 255) {
      const len = Math.min(255, lzw.length - off);
      out.u8(len);
      for (let k = 0; k < len; k++) {
        out.u8(lzw[off + k]);
      }
    }
    out.u8(0x00); // Block terminator

    if (onProgress) {
      onProgress((f + 1) / frames.length);
    }
  }

  // 6. GIF Trailer
  out.u8(0x3b);
  return out.toUint8Array();
}
