import { SerialClipClient } from './serial-client.js';
import { convertMediaToGif, inspectGifHeader } from './media-processor.js';
import { flashEsp32Firmware } from './web-flasher.js';

const $ = (id) => document.getElementById(id);
const FS_SAFETY_MARGIN = 16384;

// ============================================================================
// IndexedDB Helper for Browser-Saved GIF Library
// ============================================================================
const DB_NAME = 'esp-clip-player-library';
const DB_STORE = 'gifs';

function openLibraryDb() {
  return new Promise((resolve, reject) => {
    const req = indexedDB.open(DB_NAME, 1);
    req.onupgradeneeded = () => {
      const db = req.result;
      if (!db.objectStoreNames.contains(DB_STORE)) {
        db.createObjectStore(DB_STORE, { keyPath: 'id' });
      }
    };
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
}

async function listLocalLibraryGifs() {
  const db = await openLibraryDb();
  return new Promise((resolve, reject) => {
    const tx = db.transaction(DB_STORE, 'readonly');
    const req = tx.objectStore(DB_STORE).getAll();
    req.onsuccess = () => {
      const items = (req.result || []).sort((a, b) => (b.createdAt || 0) - (a.createdAt || 0));
      resolve(items);
    };
    req.onerror = () => reject(req.error);
  });
}

async function saveLocalLibraryGif(entry) {
  const db = await openLibraryDb();
  return new Promise((resolve, reject) => {
    const tx = db.transaction(DB_STORE, 'readwrite');
    tx.objectStore(DB_STORE).put(entry);
    tx.oncomplete = () => resolve();
    tx.onerror = () => reject(tx.error);
  });
}

async function deleteLocalLibraryGif(id) {
  const db = await openLibraryDb();
  return new Promise((resolve, reject) => {
    const tx = db.transaction(DB_STORE, 'readwrite');
    tx.objectStore(DB_STORE).delete(id);
    tx.oncomplete = () => resolve();
    tx.onerror = () => reject(tx.error);
  });
}

// ============================================================================
// App State
// ============================================================================
const state = {
  deviceInfo: null,
  busy: false,
  builtinGifs: [],
  localGifs: [],
  localThumbUrls: new Map(),
  galleryFilter: 'all',
  galleryQuery: '',
  selectedGif: null, // { id, title, bytes: Uint8Array, previewUrl, width, height, frameCount, source: 'builtin'|'local'|'upload', revocable }
  pendingFile: null, // Raw File from direct upload input
  fwManifest: null,
  customBinFile: null,
  blkThrottleTimer: null,
  blkQueuedVal: null,
};

function fmtBytes(n) {
  if (!Number.isFinite(n)) return '-';
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / (1024 * 1024)).toFixed(2)} MB`;
}

function appendLog(msg) {
  const el = $('consoleLog');
  const ts = new Date().toLocaleTimeString('ko-KR', { hour12: false });
  el.textContent += `[${ts}] ${msg}\n`;
  if (el.textContent.length > 35000) {
    el.textContent = el.textContent.slice(-25000);
  }
  el.scrollTop = el.scrollHeight;
}

function showBanner(type, text) {
  const el = $('globalBanner');
  if (!text) {
    el.className = 'banner';
    el.textContent = '';
    return;
  }
  el.className = `banner show ${type}`;
  el.textContent = text;
}

// ============================================================================
// Serial Client Instance
// ============================================================================
const client = new SerialClipClient({
  onLog: (line) => appendLog(line),
  onDisconnect: () => {
    state.deviceInfo = null;
    updateDeviceUi();
    showBanner('warn', 'ESP32-C3 USB 연결이 해제되었습니다.');
  },
});

function updateDeviceUi() {
  const connected = client.connected && state.deviceInfo !== null;
  const info = state.deviceInfo;

  $('connBadge').className = connected ? 'pill connected' : 'pill';
  $('connText').textContent = connected
    ? `연결됨 · v${info.fw}`
    : '미연결';
  $('connectBtn').classList.toggle('hidden', connected);
  $('disconnectBtn').classList.toggle('hidden', !connected);

  // Device controls tab
  $('blkSlider').disabled = !connected || state.busy;
  document.querySelectorAll('.blk-preset').forEach((b) => {
    b.disabled = !connected || state.busy;
  });
  $('refreshInfoBtn').disabled = !connected || state.busy;
  $('deleteGifBtn').disabled = !connected || state.busy || !info?.gifExists;
  $('rebootBtn').disabled = !connected || state.busy;

  if (connected && info) {
    $('blkSlider').value = String(info.blk);
    $('blkVal').textContent = `${info.blk}%`;
    $('devFw').textContent = `v${info.fw} (${info.board})`;
    $('devHw').textContent = `${info.w}×${info.h} · GPIO ${info.blkPin} (${info.blk}%)`;
    $('devGif').textContent = info.gifExists
      ? `${fmtBytes(info.gifSize)} (${info.playing ? '재생 중' : '대기'})`
      : '없음 (USB 대기 화면)';

    const usedPct = info.fsTotal > 0 ? Math.min(100, Math.round((info.fsUsed / info.fsTotal) * 100)) : 0;
    $('devFs').textContent = `${fmtBytes(info.fsUsed)} / ${fmtBytes(info.fsTotal)} (여유 ${fmtBytes(info.fsFree)})`;
    $('devFsBar').style.width = `${usedPct}%`;
    $('selDeviceFree').textContent = fmtBytes(info.fsFree);
  } else {
    $('devFw').textContent = '-';
    $('devHw').textContent = '-';
    $('devGif').textContent = '-';
    $('devFs').textContent = '-';
    $('devFsBar').style.width = '0%';
    $('selDeviceFree').textContent = '미연결';
  }

  updateSendButtonState();
}

function updateSendButtonState() {
  const canSend = client.connected && !state.busy && state.selectedGif && state.selectedGif.bytes;
  $('sendGifBtn').disabled = !canSend;

  // Update gallery quick-send buttons
  document.querySelectorAll('[data-quick-send]').forEach((btn) => {
    btn.disabled = !client.connected || state.busy;
  });
}

function setSelectedGif(item) {
  if (state.selectedGif && state.selectedGif.revocable && state.selectedGif.previewUrl) {
    URL.revokeObjectURL(state.selectedGif.previewUrl);
  }
  state.selectedGif = item;

  if (!item) {
    $('previewImg').classList.add('hidden');
    $('previewEmpty').classList.remove('hidden');
    $('selectedSourceTag').textContent = '선택 안 됨';
    $('selName').textContent = '-';
    $('selDim').textContent = '-';
    $('selSize').textContent = '-';
    $('saveToLibraryBtn').classList.add('hidden');
    $('downloadGifBtn').classList.add('hidden');
  } else {
    $('previewImg').src = item.previewUrl;
    $('previewImg').classList.remove('hidden');
    $('previewEmpty').classList.add('hidden');

    const srcLabel = item.source === 'builtin'
      ? '갤러리 (기본)'
      : item.source === 'local'
        ? '내 보관함'
        : '직접 선택/변환';
    $('selectedSourceTag').textContent = srcLabel;
    $('selName').textContent = item.title;
    $('selName').title = item.title;
    const dimTxt = item.width && item.height ? `${item.width}×${item.height}` : '-';
    $('selDim').textContent = item.frameCount ? `${dimTxt} · ${item.frameCount}f` : dimTxt;
    $('selSize').textContent = fmtBytes(item.bytes.length);

    $('saveToLibraryBtn').classList.toggle('hidden', item.source !== 'upload');
    $('downloadGifBtn').href = item.previewUrl;
    $('downloadGifBtn').download = `${(item.title || 'animation').replace(/\.[^.]+$/, '')}.gif`;
    $('downloadGifBtn').classList.toggle('hidden', item.source !== 'upload');
  }

  renderGallery();
  updateSendButtonState();
}

// ============================================================================
// GIF Gallery (Built-in Repo Manifest + IndexedDB Local Library)
// ============================================================================
async function loadGallery() {
  try {
    const res = await fetch('./gifs/manifest.json', { cache: 'no-cache' });
    if (res.ok) {
      const json = await res.json();
      state.builtinGifs = (json.gifs || []).map((g) => ({
        ...g,
        source: 'builtin',
        previewUrl: `./${g.file.replace(/^\.?\//, '')}`,
      }));
    }
  } catch (err) {
    appendLog(`[WARN] 기본 GIF 목록 로드 실패: ${err.message}`);
    state.builtinGifs = [];
  }

  await refreshLocalLibrary();
}

async function refreshLocalLibrary() {
  try {
    const rows = await listLocalLibraryGifs();
    // Clean up old blob URLs
    for (const url of state.localThumbUrls.values()) {
      URL.revokeObjectURL(url);
    }
    state.localThumbUrls.clear();

    state.localGifs = rows.map((row) => {
      const bytes = row.bytes instanceof Uint8Array ? row.bytes : new Uint8Array(row.bytes);
      const url = URL.createObjectURL(new Blob([bytes], { type: 'image/gif' }));
      state.localThumbUrls.set(row.id, url);
      return {
        ...row,
        bytes,
        source: 'local',
        previewUrl: url,
      };
    });
  } catch (err) {
    appendLog(`[WARN] 브라우저 보관함 로드 실패: ${err.message}`);
    state.localGifs = [];
  }
  renderGallery();
}

function getFilteredGalleryItems() {
  let items = [];
  if (state.galleryFilter === 'all' || state.galleryFilter === 'builtin') {
    items = items.concat(state.builtinGifs);
  }
  if (state.galleryFilter === 'all' || state.galleryFilter === 'local') {
    items = items.concat(state.localGifs);
  }

  const q = state.galleryQuery.trim().toLowerCase();
  if (q) {
    items = items.filter((it) => {
      const hay = `${it.title || ''} ${it.description || ''} ${(it.tags || []).join(' ')}`.toLowerCase();
      return hay.includes(q);
    });
  }
  return items;
}

function renderGallery() {
  const grid = $('galleryGrid');
  const items = getFilteredGalleryItems();
  grid.innerHTML = '';

  if (items.length === 0) {
    const empty = document.createElement('div');
    empty.className = 'empty-state';
    empty.style.gridColumn = '1 / -1';
    empty.textContent = state.galleryFilter === 'local'
      ? '아직 브라우저 보관함에 저장된 GIF가 없습니다. "직접 업로드 / 변환"에서 GIF를 저장해 보세요.'
      : '표시할 GIF가 없습니다.';
    grid.appendChild(empty);
    return;
  }

  for (const item of items) {
    const card = document.createElement('div');
    card.className = 'gif-card' + (state.selectedGif?.id === item.id ? ' selected' : '');

    const thumbWrap = document.createElement('div');
    thumbWrap.className = 'gif-thumb-wrap';

    const img = document.createElement('img');
    img.src = item.previewUrl;
    img.alt = item.title;
    img.loading = 'lazy';
    thumbWrap.appendChild(img);

    const badge = document.createElement('span');
    badge.className = 'gif-badge' + (item.source === 'local' ? ' local' : '');
    badge.textContent = item.source === 'local' ? '내 보관함' : '기본 제공';
    thumbWrap.appendChild(badge);

    const meta = document.createElement('div');
    meta.className = 'gif-meta';

    const title = document.createElement('div');
    title.className = 'gif-title';
    title.textContent = item.title;
    title.title = item.title;

    const desc = document.createElement('div');
    desc.className = 'gif-desc';
    const dim = item.width && item.height ? `${item.width}×${item.height}` : 'GIF';
    desc.textContent = `${dim} · ${fmtBytes(item.sizeBytes || item.bytes?.length || 0)}`;

    const actions = document.createElement('div');
    actions.className = 'gif-card-actions';

    const quickBtn = document.createElement('button');
    quickBtn.type = 'button';
    quickBtn.className = 'btn btn-pri btn-sm';
    quickBtn.style.flex = '1';
    quickBtn.textContent = '바로 전송';
    quickBtn.dataset.quickSend = item.id;
    quickBtn.disabled = !client.connected || state.busy;
    quickBtn.addEventListener('click', async (e) => {
      e.stopPropagation();
      await selectGalleryItem(item);
      await startGifUpload();
    });
    actions.appendChild(quickBtn);

    if (item.source === 'local') {
      const delBtn = document.createElement('button');
      delBtn.type = 'button';
      delBtn.className = 'btn btn-danger btn-sm';
      delBtn.textContent = '삭제';
      delBtn.addEventListener('click', async (e) => {
        e.stopPropagation();
        if (!confirm(`"${item.title}"을(를) 브라우저 보관함에서 삭제할까요?`)) return;
        await deleteLocalLibraryGif(item.id);
        if (state.selectedGif?.id === item.id) {
          setSelectedGif(null);
        }
        await refreshLocalLibrary();
      });
      actions.appendChild(delBtn);
    }

    meta.append(title, desc, actions);
    card.append(thumbWrap, meta);

    card.addEventListener('click', () => selectGalleryItem(item));
    grid.appendChild(card);
  }
}

async function selectGalleryItem(item) {
  try {
    showBanner('', '');
    let bytes = item.bytes;
    if (!bytes) {
      const res = await fetch(item.previewUrl);
      if (!res.ok) throw new Error(`GIF 파일 다운로드 실패 (${res.status})`);
      bytes = new Uint8Array(await res.arrayBuffer());
    }
    const hdr = inspectGifHeader(bytes);
    setSelectedGif({
      id: item.id,
      title: item.title,
      bytes,
      previewUrl: item.previewUrl,
      width: hdr?.width || item.width || 128,
      height: hdr?.height || item.height || 160,
      frameCount: item.frameCount || null,
      source: item.source,
      revocable: false,
    });
  } catch (err) {
    showBanner('err', `GIF 불러오기 실패: ${err.message}`);
  }
}

// ============================================================================
// Direct Upload & 128x160 Converter
// ============================================================================
async function handleMediaFileSelected(file) {
  if (!file) return;
  state.pendingFile = file;
  $('mediaFileLabel').textContent = `${file.name} (${fmtBytes(file.size)})`;
  showBanner('', '');

  const lower = file.name.toLowerCase();
  const isGif = file.type === 'image/gif' || lower.endsWith('.gif');
  const isVideo = file.type.startsWith('video/') || /\.(mp4|webm|mov|m4v)$/.test(lower);

  document.querySelectorAll('.video-only').forEach((el) => {
    el.classList.toggle('hidden', !isVideo);
  });

  if (isGif) {
    const bytes = new Uint8Array(await file.arrayBuffer());
    const hdr = inspectGifHeader(bytes);
    if (!hdr) {
      showBanner('err', '유효한 GIF 파일이 아닙니다.');
      return;
    }

    $('gifOriginalRow').classList.remove('hidden');
    $('originalGifInfo').textContent = `원본: ${hdr.width}×${hdr.height}, ${fmtBytes(hdr.size)}`;

    const fitsNative = hdr.width <= 128 && hdr.height <= 160 && hdr.size <= 2 * 1024 * 1024;
    $('useOriginalGif').checked = fitsNative;
    $('convertControls').classList.toggle('hidden', fitsNative);

    if (fitsNative) {
      const url = URL.createObjectURL(new Blob([bytes], { type: 'image/gif' }));
      setSelectedGif({
        id: `upload-${Date.now()}`,
        title: file.name,
        bytes,
        previewUrl: url,
        width: hdr.width,
        height: hdr.height,
        frameCount: null,
        source: 'upload',
        revocable: true,
      });
      showBanner('info', '이미 128×160 이하 GIF이므로 원본 그대로 선택되었습니다. 압축/편집하려면 체크를 해제하세요.');
    } else {
      await runBrowserConversion();
    }
  } else {
    $('gifOriginalRow').classList.add('hidden');
    $('useOriginalGif').checked = false;
    $('convertControls').classList.remove('hidden');
    await runBrowserConversion();
  }
}

async function runBrowserConversion() {
  if (!state.pendingFile) return;

  const convertBtn = $('convertBtn');
  const progWrap = $('convertProgWrap');
  const progBar = $('convertProgBar');
  const progPct = $('convertProgPct');

  convertBtn.disabled = true;
  progWrap.classList.remove('hidden');
  progBar.style.width = '5%';
  progPct.textContent = '5%';
  showBanner('info', '브라우저에서 128×160 GIF로 변환하는 중입니다...');

  try {
    const opts = {
      fit: $('optFit').value,
      rotation: parseInt($('optRotate').value, 10) || 0,
      fps: parseInt($('optFps').value, 10) || 12,
      colors: parseInt($('optColors').value, 10) || 64,
      dither: $('optDither').checked,
      startSec: parseFloat($('optStartSec').value) || 0,
      durationSec: parseFloat($('optDurationSec').value) || 4,
    };

    const result = await convertMediaToGif(state.pendingFile, opts, (p) => {
      const pct = Math.min(100, Math.round(p * 100));
      progBar.style.width = `${pct}%`;
      progPct.textContent = `${pct}%`;
    });

    const baseName = state.pendingFile.name.replace(/\.[^.]+$/, '');
    setSelectedGif({
      id: `upload-${Date.now()}`,
      title: `${baseName}_128x160.gif`,
      bytes: result.bytes,
      previewUrl: result.blobUrl,
      width: result.width,
      height: result.height,
      frameCount: result.frameCount,
      source: 'upload',
      revocable: true,
    });

    showBanner(
      'ok',
      `변환 완료! (${result.width}×${result.height}, ${result.frameCount}프레임, ${fmtBytes(result.bytes.length)})`,
    );
  } catch (err) {
    showBanner('err', `변환 실패: ${err.message}`);
    appendLog(`[ERR] 미디어 변환 실패: ${err.message}`);
  } finally {
    convertBtn.disabled = false;
    progWrap.classList.add('hidden');
  }
}

// ============================================================================
// Upload GIF to ESP32-C3 over Web Serial
// ============================================================================
async function startGifUpload() {
  if (!client.connected || !state.selectedGif?.bytes || state.busy) return;

  const gifBytes = state.selectedGif.bytes;
  const needed = gifBytes.length + FS_SAFETY_MARGIN;

  try {
    // Refresh device info first to verify current free space
    state.deviceInfo = await client.getInfo();
    updateDeviceUi();

    if (needed > state.deviceInfo.fsFree) {
      const freeIfDeleted = state.deviceInfo.fsFree + (state.deviceInfo.gifSize || 0);
      if (state.deviceInfo.gifExists && needed <= freeIfDeleted) {
        const ok = confirm(
          `현재 남은 공간(${fmtBytes(state.deviceInfo.fsFree)})이 부족해 기존 GIF(${fmtBytes(state.deviceInfo.gifSize)})를 먼저 삭제해야 합니다.\n기존 GIF를 삭제하고 새 GIF(${fmtBytes(gifBytes.length)})를 업로드할까요?`,
        );
        if (!ok) return;
        showBanner('info', '기존 GIF를 삭제하고 공간을 확보하는 중...');
        await client.deleteGif();
        state.deviceInfo = await client.getInfo();
        updateDeviceUi();
      } else {
        showBanner(
          'err',
          `용량 초과: 파일 크기(${fmtBytes(gifBytes.length)})가 LittleFS 여유 공간(${fmtBytes(state.deviceInfo.fsFree)})보다 큽니다. 색상 수나 FPS를 낮춰 다시 변환해 주세요.`,
        );
        return;
      }
    }

    state.busy = true;
    updateDeviceUi();
    $('uploadProgWrap').classList.remove('hidden');
    $('cancelUploadBtn').classList.remove('hidden');
    $('uploadProgBar').style.width = '0%';
    $('uploadProgPct').textContent = '0%';
    $('uploadSpeedTxt').textContent = '전송 시작...';
    showBanner('info', `"${state.selectedGif.title}" 전송 중... USB 케이블을 분리하지 마세요.`);

    await client.uploadGif(gifBytes, {
      onProgress: ({ percent, kbps, sent, total }) => {
        $('uploadProgBar').style.width = `${percent}%`;
        $('uploadProgPct').textContent = `${percent}%`;
        $('uploadSpeedTxt').textContent = `${fmtBytes(sent)} / ${fmtBytes(total)} · ${kbps.toFixed(1)} KB/s`;
      },
    });

    state.deviceInfo = await client.getInfo();
    showBanner('ok', `업로드 완료! ESP32-C3에서 "${state.selectedGif.title}" 재생이 시작되었습니다.`);
  } catch (err) {
    showBanner('err', `업로드 실패: ${err.message}`);
    appendLog(`[ERR] GIF 업로드 실패: ${err.message}`);
    if (client.connected) {
      state.deviceInfo = await client.getInfo().catch(() => state.deviceInfo);
    }
  } finally {
    state.busy = false;
    $('uploadProgWrap').classList.add('hidden');
    $('cancelUploadBtn').classList.add('hidden');
    updateDeviceUi();
  }
}

// ============================================================================
// GPIO 1 Backlight Live Slider (Throttled preview + NVS save on release)
// ============================================================================
function queueBacklightPreview(val) {
  state.blkQueuedVal = val;
  if (state.blkThrottleTimer) return;

  state.blkThrottleTimer = setTimeout(async () => {
    state.blkThrottleTimer = null;
    const target = state.blkQueuedVal;
    state.blkQueuedVal = null;
    if (target === null || !client.connected || state.busy) return;
    try {
      await client.setBacklight(target, false);
    } catch (_) {}
  }, 60);
}

async function saveBacklightValue(val) {
  if (!client.connected || state.busy) return;
  try {
    const saved = await client.setBacklight(val, true);
    if (state.deviceInfo) {
      state.deviceInfo.blk = saved;
    }
    $('blkSlider').value = String(saved);
    $('blkVal').textContent = `${saved}%`;
    updateDeviceUi();
    showBanner('ok', `GPIO 1 백라이트 전력을 ${saved}%로 적용 및 NVS 저장했습니다.`);
  } catch (err) {
    showBanner('err', `밝기 저장 실패: ${err.message}`);
  }
}

// ============================================================================
// Web Firmware Flasher (esptool-js)
// ============================================================================
async function loadFirmwareManifest() {
  try {
    const res = await fetch('./firmware/manifest.json', { cache: 'no-cache' });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const manifest = await res.json();
    state.fwManifest = manifest;
    $('fwManifestVer').textContent = `v${manifest.version}`;
    $('fwManifestBoard').textContent = manifest.board;
    $('fwManifestDesc').textContent = manifest.description || '';
  } catch (err) {
    $('fwManifestVer').textContent = '매니페스트 없음';
    $('flashOfficialBtn').disabled = true;
    appendLog(`[WARN] firmware/manifest.json 로드 실패: ${err.message}`);
  }
}

async function runWebFlash(files) {
  if (state.busy) return;

  // Release normal Web Serial port before handing port to esptool-js
  if (client.connected) {
    appendLog('[FLASH] 기존 시리얼 연결을 해제하고 플래셔로 전환합니다...');
    await client.disconnect();
    state.deviceInfo = null;
    updateDeviceUi();
  }

  state.busy = true;
  $('flashOfficialBtn').disabled = true;
  $('flashCustomBtn').disabled = true;
  $('flashProgCard').classList.remove('hidden');
  $('flashProgBar').style.width = '0%';
  $('flashProgPct').textContent = '0%';
  $('flashStatusTxt').textContent = 'ESP32-C3 USB 포트 선택 대기 중...';
  showBanner('info', '브라우저 팝업에서 ESP32-C3 포트를 선택해 주세요. 플래싱 중 USB를 분리하지 마세요.');

  try {
    await flashEsp32Firmware({
      files,
      showAllPorts: $('showAllPorts').checked,
      onLog: (msg) => appendLog(msg),
      onProgress: ({ fileName, overallPercent }) => {
        $('flashStatusTxt').textContent = `기록 중: ${fileName}`;
        $('flashProgBar').style.width = `${overallPercent}%`;
        $('flashProgPct').textContent = `${overallPercent}%`;
      },
    });

    $('flashStatusTxt').textContent = '플래싱 완료! 기기가 재부팅되었습니다.';
    $('flashProgBar').style.width = '100%';
    $('flashProgPct').textContent = '100%';
    showBanner('ok', '펌웨어 업데이트가 완료되었습니다! 상단의 "USB 기기 연결" 버튼을 눌러 다시 연결할 수 있습니다.');
  } catch (err) {
    showBanner('err', `펌웨어 업데이트 실패: ${err.message}`);
    appendLog(`[ERR] 웹 플래셔 오류: ${err.message}`);
  } finally {
    state.busy = false;
    $('flashOfficialBtn').disabled = !state.fwManifest;
    $('flashCustomBtn').disabled = !state.customBinFile;
    updateDeviceUi();
  }
}

// ============================================================================
// Event Bindings & Bootstrap
// ============================================================================
function bindEvents() {
  // Tabs
  document.querySelectorAll('.tab-btn').forEach((btn) => {
    btn.addEventListener('click', () => {
      document.querySelectorAll('.tab-btn').forEach((b) => b.classList.remove('active'));
      document.querySelectorAll('.tab-panel').forEach((p) => p.classList.remove('active'));
      btn.classList.add('active');
      $(btn.dataset.tab).classList.add('active');
    });
  });

  // Sub-mode toggle: Gallery vs Direct Upload
  $('modeGalleryBtn').addEventListener('click', () => {
    $('modeGalleryBtn').classList.add('active');
    $('modeUploadBtn').classList.remove('active');
    $('galleryPanel').classList.remove('hidden');
    $('uploadPanel').classList.add('hidden');
  });

  $('modeUploadBtn').addEventListener('click', () => {
    $('modeUploadBtn').classList.add('active');
    $('modeGalleryBtn').classList.remove('active');
    $('uploadPanel').classList.remove('hidden');
    $('galleryPanel').classList.add('hidden');
  });

  // Gallery filter & search
  document.querySelectorAll('[data-gallery-filter]').forEach((btn) => {
    btn.addEventListener('click', () => {
      document.querySelectorAll('[data-gallery-filter]').forEach((b) => b.classList.remove('active'));
      btn.classList.add('active');
      state.galleryFilter = btn.dataset.galleryFilter;
      renderGallery();
    });
  });

  $('gallerySearch').addEventListener('input', (e) => {
    state.galleryQuery = e.target.value;
    renderGallery();
  });

  // Connect / Disconnect
  $('connectBtn').addEventListener('click', async () => {
    try {
      showBanner('info', 'ESP32-C3 USB 포트에 연결 중...');
      state.deviceInfo = await client.connect({ showAllPorts: $('showAllPorts').checked });
      updateDeviceUi();
      showBanner('ok', `ESP32-C3 (v${state.deviceInfo.fw})에 연결되었습니다.`);
    } catch (err) {
      await client.disconnect();
      state.deviceInfo = null;
      updateDeviceUi();
      if (err.name === 'NotFoundError') {
        showBanner('', '');
      } else {
        showBanner('err', `연결 실패: ${err.message}`);
      }
    }
  });

  $('disconnectBtn').addEventListener('click', async () => {
    await client.disconnect();
    state.deviceInfo = null;
    updateDeviceUi();
    showBanner('info', '연결을 해제했습니다.');
  });

  // Direct file upload & drag-drop
  $('mediaFileInput').addEventListener('change', (e) => {
    handleMediaFileSelected(e.target.files?.[0]);
  });

  const dz = $('mediaDropzone');
  ['dragenter', 'dragover'].forEach((ev) => {
    dz.addEventListener(ev, (e) => {
      e.preventDefault();
      dz.classList.add('dragover');
    });
  });
  ['dragleave', 'drop'].forEach((ev) => {
    dz.addEventListener(ev, (e) => {
      e.preventDefault();
      dz.classList.remove('dragover');
    });
  });
  dz.addEventListener('drop', (e) => {
    const file = e.dataTransfer?.files?.[0];
    if (file) handleMediaFileSelected(file);
  });

  $('useOriginalGif').addEventListener('change', async (e) => {
    const useOrig = e.target.checked;
    $('convertControls').classList.toggle('hidden', useOrig);
    if (useOrig && state.pendingFile) {
      const bytes = new Uint8Array(await state.pendingFile.arrayBuffer());
      const hdr = inspectGifHeader(bytes);
      const url = URL.createObjectURL(new Blob([bytes], { type: 'image/gif' }));
      setSelectedGif({
        id: `upload-${Date.now()}`,
        title: state.pendingFile.name,
        bytes,
        previewUrl: url,
        width: hdr?.width || 128,
        height: hdr?.height || 160,
        frameCount: null,
        source: 'upload',
        revocable: true,
      });
    } else if (!useOrig && state.pendingFile) {
      await runBrowserConversion();
    }
  });

  $('convertBtn').addEventListener('click', runBrowserConversion);

  // Send / Cancel / Save to Browser Library
  $('sendGifBtn').addEventListener('click', startGifUpload);
  $('cancelUploadBtn').addEventListener('click', () => client.cancelUpload());

  $('saveToLibraryBtn').addEventListener('click', async () => {
    if (!state.selectedGif?.bytes) return;
    const defaultName = state.selectedGif.title.replace(/\.gif$/i, '');
    const title = prompt('보관함에 저장할 GIF 이름을 입력하세요:', defaultName);
    if (!title || !title.trim()) return;

    const id = `local-${Date.now()}`;
    await saveLocalLibraryGif({
      id,
      title: title.trim(),
      description: '브라우저에서 추가한 GIF',
      width: state.selectedGif.width || 128,
      height: state.selectedGif.height || 160,
      sizeBytes: state.selectedGif.bytes.length,
      frameCount: state.selectedGif.frameCount || null,
      bytes: state.selectedGif.bytes.buffer.slice(
        state.selectedGif.bytes.byteOffset,
        state.selectedGif.bytes.byteOffset + state.selectedGif.bytes.byteLength,
      ),
      tags: ['내 보관함'],
      createdAt: Date.now(),
    });

    await refreshLocalLibrary();
    showBanner('ok', `"${title.trim()}"이(가) 브라우저 보관함에 저장되었습니다. GIF 갤러리에서 언제든 선택할 수 있습니다.`);
  });

  // Device controls
  $('blkSlider').addEventListener('input', (e) => {
    const val = parseInt(e.target.value, 10);
    $('blkVal').textContent = `${val}%`;
    queueBacklightPreview(val);
  });

  $('blkSlider').addEventListener('change', (e) => {
    const val = parseInt(e.target.value, 10);
    saveBacklightValue(val);
  });

  document.querySelectorAll('.blk-preset').forEach((btn) => {
    btn.addEventListener('click', () => {
      const val = parseInt(btn.dataset.blk, 10);
      saveBacklightValue(val);
    });
  });

  $('refreshInfoBtn').addEventListener('click', async () => {
    if (!client.connected) return;
    try {
      state.deviceInfo = await client.getInfo();
      updateDeviceUi();
    } catch (err) {
      showBanner('err', `상태 조회 실패: ${err.message}`);
    }
  });

  $('deleteGifBtn').addEventListener('click', async () => {
    if (!client.connected || state.busy) return;
    if (!confirm('ESP32에 저장된 /animation.gif를 삭제할까요?')) return;
    try {
      await client.deleteGif();
      state.deviceInfo = await client.getInfo();
      updateDeviceUi();
      showBanner('ok', '저장된 GIF를 삭제했습니다.');
    } catch (err) {
      showBanner('err', `삭제 실패: ${err.message}`);
    }
  });

  $('rebootBtn').addEventListener('click', async () => {
    if (!client.connected || state.busy) return;
    try {
      await client.reboot();
      state.deviceInfo = null;
      updateDeviceUi();
      showBanner('info', '재부팅 명령을 전송했습니다. 부팅 완료 후 다시 연결해 주세요.');
    } catch (err) {
      showBanner('err', `재부팅 실패: ${err.message}`);
    }
  });

  // Web Flasher
  $('flashOfficialBtn').addEventListener('click', async () => {
    if (!state.fwManifest) return;
    const mode = $('flashModeSelect').value;
    const entries = state.fwManifest[mode];
    if (!entries || entries.length === 0) {
      showBanner('err', '선택한 플래싱 모드에 펌웨어 세그먼트가 없습니다.');
      return;
    }

    try {
      showBanner('info', '펌웨어 바이너리를 불러오는 중...');
      const files = [];
      for (const entry of entries) {
        const res = await fetch(`./${entry.path.replace(/^\.?\//, '')}`, { cache: 'no-cache' });
        if (!res.ok) throw new Error(`${entry.name} 다운로드 실패 (HTTP ${res.status})`);
        files.push({
          name: entry.name,
          address: entry.address,
          data: new Uint8Array(await res.arrayBuffer()),
        });
      }
      await runWebFlash(files);
    } catch (err) {
      showBanner('err', `펌웨어 준비 실패: ${err.message}`);
    }
  });

  $('customBinInput').addEventListener('change', (e) => {
    const f = e.target.files?.[0] || null;
    state.customBinFile = f;
    $('customBinLabel').textContent = f ? `${f.name} (${fmtBytes(f.size)})` : '선택된 파일 없음';
    $('flashCustomBtn').disabled = !f || state.busy;
  });

  $('flashCustomBtn').addEventListener('click', async () => {
    if (!state.customBinFile) return;
    const addr = parseInt($('customFlashAddr').value, 16);
    const data = new Uint8Array(await state.customBinFile.arrayBuffer());
    await runWebFlash([
      {
        name: state.customBinFile.name,
        address: addr,
        data,
      },
    ]);
  });

  // Console clear
  $('clearLogBtn').addEventListener('click', (e) => {
    e.preventDefault();
    e.stopPropagation();
    $('consoleLog').textContent = '';
  });
}

async function init() {
  bindEvents();
  updateDeviceUi();

  if (!SerialClipClient.isSupported()) {
    showBanner(
      'warn',
      '현재 브라우저는 Web Serial API를 지원하지 않습니다. 기기 연결/업로드는 데스크톱 Chrome 또는 Edge(HTTPS 환경)에서 이용해 주세요. (GIF 갤러리 및 변환 기능은 미리 사용해 볼 수 있습니다.)',
    );
    $('connectBtn').disabled = true;
    $('flashOfficialBtn').disabled = true;
  }

  await Promise.all([loadGallery(), loadFirmwareManifest()]);

  // Auto-select first built-in GIF so preview is immediately visible
  if (state.builtinGifs.length > 0 && !state.selectedGif) {
    await selectGalleryItem(state.builtinGifs[0]);
  }
}

init();
