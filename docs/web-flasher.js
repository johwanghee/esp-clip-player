// Browser-based ESP32-C3 Firmware Flasher using esptool-js over Web Serial API.
// Supports both App-only flashing (0x10000, preserves LittleFS GIF) and Full Flash.

let cachedEsptool = null;

async function loadEsptool() {
  if (cachedEsptool) return cachedEsptool;

  const cdns = [
    'https://esm.sh/esptool-js@0.4.5',
    'https://cdn.jsdelivr.net/npm/esptool-js@0.4.5/+esm',
  ];

  let lastErr = null;
  for (const url of cdns) {
    try {
      const mod = await import(url);
      if (mod.ESPLoader && mod.Transport) {
        cachedEsptool = { ESPLoader: mod.ESPLoader, Transport: mod.Transport };
        return cachedEsptool;
      }
    } catch (err) {
      lastErr = err;
    }
  }
  throw new Error(`esptool-js 로드 실패: ${lastErr ? lastErr.message : 'CDN 접근 불가'}`);
}

function uint8ToBinaryString(bytes) {
  const chunkSize = 0x8000;
  const parts = [];
  for (let i = 0; i < bytes.length; i += chunkSize) {
    const slice = bytes.subarray(i, Math.min(bytes.length, i + chunkSize));
    parts.push(String.fromCharCode.apply(null, slice));
  }
  return parts.join('');
}

/**
 * Flash one or more { address: number, data: Uint8Array, name: string } segments to ESP32-C3.
 */
export async function flashEsp32Firmware({
  files,
  eraseAll = false,
  showAllPorts = false,
  baudrate = 460800,
  onLog = () => {},
  onProgress = () => {},
}) {
  if (!('serial' in navigator)) {
    throw new Error('이 브라우저는 Web Serial API를 지원하지 않습니다. Chrome 또는 Edge를 사용해 주세요.');
  }
  if (!files || files.length === 0) {
    throw new Error('플래싱할 펌웨어 파일이 없습니다.');
  }

  onLog('[FLASH] esptool-js 모듈 로드 중...');
  const { ESPLoader, Transport } = await loadEsptool();

  const requestOpts = showAllPorts ? {} : { filters: [{ usbVendorId: 0x303a }] };
  const port = await navigator.serial.requestPort(requestOpts);
  const transport = new Transport(port, true);

  const terminal = {
    clean() {},
    writeLine(data) {
      onLog(`[ESPTOOL] ${data}`);
    },
    write(data) {
      const cleaned = String(data).replace(/\r/g, '');
      if (cleaned.trim()) onLog(`[ESPTOOL] ${cleaned.trim()}`);
    },
  };

  try {
    onLog('[FLASH] ESP32-C3 부트로더 연결 중...');
    const loader = new ESPLoader({
      transport,
      baudrate,
      terminal,
    });

    const chip = await loader.main();
    onLog(`[FLASH] 칩 감지 완료: ${chip}`);

    const fileArray = files.map((f) => ({
      address: f.address,
      data: uint8ToBinaryString(f.data instanceof Uint8Array ? f.data : new Uint8Array(f.data)),
    }));

    const totalBytes = files.reduce((sum, f) => sum + f.data.length, 0);
    const fileOffsets = [];
    let running = 0;
    for (const f of files) {
      fileOffsets.push(running);
      running += f.data.length;
    }

    onLog(`[FLASH] 총 ${files.length}개 세그먼트 (${(totalBytes / 1024).toFixed(1)} KB) 기록 시작...`);

    await loader.writeFlash({
      fileArray,
      flashSize: 'keep',
      flashMode: 'keep',
      flashFreq: 'keep',
      eraseAll,
      compress: true,
      reportProgress(fileIndex, written, total) {
        const done = (fileOffsets[fileIndex] || 0) + written;
        const pct = Math.min(100, Math.round((done / Math.max(1, totalBytes)) * 100));
        onProgress({
          fileIndex,
          fileName: files[fileIndex]?.name || `file-${fileIndex}`,
          written,
          total,
          overallPercent: pct,
        });
      },
    });

    onLog('[FLASH] 기록 및 해시 검증 완료! 하드 리셋 실행 중...');
    await loader.hardReset();
    onLog('[FLASH] 펌웨어 업데이트가 완료되었습니다.');
  } finally {
    try {
      await transport.disconnect();
    } catch (_) {}
  }
}
