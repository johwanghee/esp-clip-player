// Web Serial Client for ESP32-C3 GIF Player (v2.0.0 protocol)
// Handles line-framed commands (@PING, @INFO, @BLK, @DELETE, @REBOOT, @UPLOAD/@CHUNK) with IEEE CRC32.

const CRC32_TABLE = (() => {
  const tbl = new Uint32Array(256);
  for (let i = 0; i < 256; i++) {
    let c = i;
    for (let b = 0; b < 8; b++) {
      c = (c & 1) ? (0xedb88320 ^ (c >>> 1)) : (c >>> 1);
    }
    tbl[i] = c >>> 0;
  }
  return tbl;
})();

export function crc32(bytes, start = 0, len = bytes.length - start) {
  let crc = 0xffffffff;
  const end = start + len;
  for (let i = start; i < end; i++) {
    crc = CRC32_TABLE[(crc ^ bytes[i]) & 0xff] ^ (crc >>> 8);
  }
  return (crc ^ 0xffffffff) >>> 0;
}

export class SerialClipClient {
  constructor({ onLog, onDisconnect } = {}) {
    this.port = null;
    this.reader = null;
    this.writer = null;
    this.reading = false;
    this.connected = false;
    this.lineBuffer = '';
    this.waiters = [];
    this.uploadCancelled = false;
    this.encoder = new TextEncoder();
    this.decoder = new TextDecoder();
    this.onLog = onLog || (() => {});
    this.onDisconnect = onDisconnect || (() => {});
  }

  static isSupported() {
    return typeof navigator !== 'undefined' && 'serial' in navigator;
  }

  async connect({ showAllPorts = false } = {}) {
    if (!SerialClipClient.isSupported()) {
      throw new Error('이 브라우저는 Web Serial API를 지원하지 않습니다. 데스크톱 Chrome 또는 Edge를 사용해 주세요.');
    }

    const requestOpts = showAllPorts
      ? {}
      : { filters: [{ usbVendorId: 0x303a }] }; // Espressif USB VID

    this.port = await navigator.serial.requestPort(requestOpts);
    await this.port.open({ baudRate: 115200, bufferSize: 16384 });

    this.writer = this.port.writable.getWriter();
    this.reader = this.port.readable.getReader();
    this.connected = true;
    this.reading = true;
    this.lineBuffer = '';

    this._readLoop();

    // Give USB CDC a brief moment to settle, then verify handshake
    await this._sleep(120);
    await this.ping();
    return this.getInfo();
  }

  async disconnect() {
    this.reading = false;
    this.connected = false;
    this._rejectAllWaiters(new Error('연결이 종료되었습니다.'));

    try {
      if (this.reader) {
        await this.reader.cancel().catch(() => {});
        this.reader.releaseLock();
      }
    } catch (_) {}
    this.reader = null;

    try {
      if (this.writer) {
        this.writer.releaseLock();
      }
    } catch (_) {}
    this.writer = null;

    try {
      if (this.port) {
        await this.port.close().catch(() => {});
      }
    } catch (_) {}
    this.port = null;
  }

  async _readLoop() {
    try {
      while (this.reading && this.reader) {
        const { value, done } = await this.reader.read();
        if (done) break;
        if (!value || value.length === 0) continue;

        this.lineBuffer += this.decoder.decode(value, { stream: true });
        let nlIdx;
        while ((nlIdx = this.lineBuffer.indexOf('\n')) !== -1) {
          const line = this.lineBuffer.slice(0, nlIdx).replace(/\r$/, '');
          this.lineBuffer = this.lineBuffer.slice(nlIdx + 1);
          if (line.length > 0) {
            this._handleIncomingLine(line);
          }
        }
      }
    } catch (err) {
      if (this.reading) {
        this.onLog(`[ERR] 시리얼 수신 중단: ${err.message}`);
      }
    } finally {
      const wasConnected = this.connected;
      this.connected = false;
      this.reading = false;
      this._rejectAllWaiters(new Error('디바이스 연결이 끊겼습니다.'));
      if (wasConnected) {
        this.onDisconnect();
      }
    }
  }

  _handleIncomingLine(line) {
    if (!line.startsWith('@ACK ') && !line.startsWith('@PONG')) {
      this.onLog(`<< ${line}`);
    }

    if (line.startsWith('@') && this.waiters.length > 0) {
      for (let i = 0; i < this.waiters.length; i++) {
        const w = this.waiters[i];
        if (w.predicate(line)) {
          this.waiters.splice(i, 1);
          clearTimeout(w.timer);
          w.resolve(line);
          return;
        }
      }
    }
  }

  _waitForLine(predicate, timeoutMs = 4000) {
    return new Promise((resolve, reject) => {
      if (!this.connected) {
        reject(new Error('디바이스가 연결되어 있지 않습니다.'));
        return;
      }
      const entry = {
        predicate,
        resolve,
        reject,
        timer: setTimeout(() => {
          const idx = this.waiters.indexOf(entry);
          if (idx >= 0) this.waiters.splice(idx, 1);
          reject(new Error('디바이스 응답 시간 초과'));
        }, timeoutMs),
      };
      this.waiters.push(entry);
    });
  }

  _rejectAllWaiters(err) {
    while (this.waiters.length > 0) {
      const w = this.waiters.shift();
      clearTimeout(w.timer);
      w.reject(err);
    }
  }

  async _sendRaw(bytes) {
    if (!this.connected || !this.writer) {
      throw new Error('디바이스가 연결되어 있지 않습니다.');
    }
    await this.writer.write(bytes);
  }

  async _sendLine(text, quiet = false) {
    if (!quiet) {
      this.onLog(`>> ${text}`);
    }
    await this._sendRaw(this.encoder.encode(text + '\n'));
  }

  _sleep(ms) {
    return new Promise((r) => setTimeout(r, ms));
  }

  async ping() {
    const wait = this._waitForLine((l) => l === '@PONG' || l.startsWith('@ERR'), 2500);
    await this._sendLine('@PING', true);
    const resp = await wait;
    if (resp !== '@PONG') {
      throw new Error(`핸드셰이크 실패: ${resp}`);
    }
    return true;
  }

  async getInfo() {
    const wait = this._waitForLine((l) => l.startsWith('@INFO ') || l.startsWith('@ERR'), 3000);
    await this._sendLine('@INFO');
    const resp = await wait;
    if (!resp.startsWith('@INFO ')) {
      throw new Error(`상태 조회 실패: ${resp}`);
    }
    return JSON.parse(resp.slice(6));
  }

  async setBacklight(pct, save = false) {
    const clamped = Math.max(0, Math.min(100, Math.round(pct)));
    const wait = this._waitForLine((l) => l.startsWith('@BLK ') || l.startsWith('@ERR'), 2500);
    await this._sendLine(save ? `@BLK ${clamped} SAVE` : `@BLK ${clamped}`, !save);
    const resp = await wait;
    if (!resp.startsWith('@BLK ')) {
      throw new Error(`밝기 설정 실패: ${resp}`);
    }
    return clamped;
  }

  async deleteGif() {
    const wait = this._waitForLine((l) => l.startsWith('@OK') || l.startsWith('@ERR'), 5000);
    await this._sendLine('@DELETE');
    const resp = await wait;
    if (!resp.startsWith('@OK')) {
      throw new Error(`삭제 실패: ${resp}`);
    }
    return true;
  }

  async reboot() {
    const wait = this._waitForLine((l) => l.startsWith('@OK') || l.startsWith('@ERR'), 2500);
    await this._sendLine('@REBOOT');
    await wait.catch(() => {});
    await this.disconnect();
  }

  cancelUpload() {
    this.uploadCancelled = true;
  }

  async uploadGif(gifBytes, { onProgress } = {}) {
    if (!(gifBytes instanceof Uint8Array)) {
      gifBytes = new Uint8Array(gifBytes);
    }
    const totalSize = gifBytes.length;
    if (totalSize < 14) {
      throw new Error('유효한 GIF 파일이 아닙니다.');
    }

    const totalCrcHex = crc32(gifBytes).toString(16).padStart(8, '0');
    this.uploadCancelled = false;

    const readyWait = this._waitForLine(
      (l) => l.startsWith('@READY ') || l.startsWith('@ERR '),
      5000,
    );
    await this._sendLine(`@UPLOAD ${totalSize} ${totalCrcHex}`);
    const readyResp = await readyWait;

    if (readyResp.startsWith('@ERR ')) {
      throw new Error(readyResp.slice(5));
    }

    const chunkSize = Math.min(4096, Math.max(512, parseInt(readyResp.split(' ')[1], 10) || 4096));
    let offset = 0;
    const startTime = performance.now();

    while (offset < totalSize) {
      if (this.uploadCancelled) {
        const abortWait = this._waitForLine((l) => l.startsWith('@ERR'), 2000).catch(() => {});
        await this._sendLine('@ABORT');
        await abortWait;
        throw new Error('사용자가 업로드를 취소했습니다.');
      }

      const len = Math.min(chunkSize, totalSize - offset);
      const chunk = gifBytes.subarray(offset, offset + len);
      const chunkCrcHex = crc32(chunk).toString(16).padStart(8, '0');

      let attempts = 0;
      let chunkOk = false;

      while (attempts < 3 && !chunkOk) {
        attempts++;
        const ackWait = this._waitForLine(
          (l) => l.startsWith('@ACK ') || l.startsWith('@NAK ') || l.startsWith('@ERR '),
          6000,
        );

        await this._sendRaw(this.encoder.encode(`@CHUNK ${offset} ${len} ${chunkCrcHex}\n`));
        await this._sendRaw(chunk);

        const resp = await ackWait;
        if (resp.startsWith('@ACK ')) {
          chunkOk = true;
        } else if (resp.startsWith('@NAK ')) {
          this.onLog(`[WARN] 청크 ${offset} 재전송 (${attempts}/3): ${resp}`);
        } else {
          throw new Error(`업로드 오류: ${resp}`);
        }
      }

      if (!chunkOk) {
        throw new Error(`청크 전송 3회 실패 (offset=${offset})`);
      }

      offset += len;
      if (onProgress) {
        const elapsedSec = Math.max(0.05, (performance.now() - startTime) / 1000);
        onProgress({
          sent: offset,
          total: totalSize,
          percent: Math.round((offset / totalSize) * 100),
          kbps: (offset / 1024) / elapsedSec,
        });
      }
    }

    // Final total CRC & atomic swap confirmation
    const okWait = this._waitForLine((l) => l.startsWith('@OK ') || l.startsWith('@ERR '), 8000);
    const finalResp = await okWait;
    if (!finalResp.startsWith('@OK ')) {
      throw new Error(`마무리 검증 실패: ${finalResp}`);
    }

    return true;
  }
}
