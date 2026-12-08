// Browser-side Media (GIF / Image / Video) -> 128x160 ST7735 GIF89a Converter
// Uses native ImageDecoder (for animated GIF), createImageBitmap (for images),
// HTML5 <video> frame capture (for MP4/WebM/MOV), and pure-JS encodeGif().

import { encodeGif } from './gif-encoder.js';

export const TARGET_WIDTH = 128;
export const TARGET_HEIGHT = 160;

export function inspectGifHeader(bytes) {
  if (!bytes || bytes.length < 14) return null;
  const sig = String.fromCharCode(...bytes.subarray(0, 6));
  if (sig !== 'GIF87a' && sig !== 'GIF89a') return null;
  const width = bytes[6] | (bytes[7] << 8);
  const height = bytes[8] | (bytes[9] << 8);
  return { signature: sig, width, height, size: bytes.length };
}

function drawTransformedFrame(ctx, source, srcW, srcH, targetW, targetH, { fit = 'cover', rotation = 0, bg = '#000000' }) {
  ctx.save();
  ctx.fillStyle = bg;
  ctx.fillRect(0, 0, targetW, targetH);

  ctx.translate(targetW / 2, targetH / 2);
  const rad = ((rotation % 360) * Math.PI) / 180;
  ctx.rotate(rad);

  const rotated90 = rotation % 180 !== 0;
  const boxW = rotated90 ? targetH : targetW;
  const boxH = rotated90 ? targetW : targetH;

  const scale = fit === 'contain'
    ? Math.min(boxW / srcW, boxH / srcH)
    : Math.max(boxW / srcW, boxH / srcH);

  const drawW = srcW * scale;
  const drawH = srcH * scale;
  ctx.imageSmoothingEnabled = true;
  ctx.imageSmoothingQuality = 'high';
  ctx.drawImage(source, -drawW / 2, -drawH / 2, drawW, drawH);
  ctx.restore();
}

async function decodeGifFrames(arrayBuffer, opts, onProgress) {
  const { fps = 12, maxFrames = 120, fit = 'cover', rotation = 0, width = TARGET_WIDTH, height = TARGET_HEIGHT } = opts;

  if (typeof ImageDecoder === 'undefined') {
    throw new Error('이 브라우저는 ImageDecoder API를 지원하지 않아 GIF 재인코딩을 할 수 없습니다. 최신 Chrome/Edge를 사용해 주세요.');
  }

  const decoder = new ImageDecoder({ data: arrayBuffer, type: 'image/gif' });
  await decoder.tracks.ready;
  const track = decoder.tracks.selectedTrack;
  const totalSrcFrames = Math.max(1, track.frameCount || 1);

  const canvas = document.createElement('canvas');
  canvas.width = width;
  canvas.height = height;
  const ctx = canvas.getContext('2d', { willReadFrequently: true });

  const minIntervalMs = fps > 0 ? Math.round(1000 / fps) : 0;
  const frames = [];
  let accumDelayMs = 0;

  for (let i = 0; i < totalSrcFrames; i++) {
    const res = await decoder.decode({ frameIndex: i });
    const vf = res.image;
    const rawDurationMs = Math.max(20, Math.round((vf.duration || 80000) / 1000));
    accumDelayMs += rawDurationMs;

    const shouldKeep = (frames.length === 0) || (minIntervalMs === 0) || (accumDelayMs >= minIntervalMs) || (i === totalSrcFrames - 1);
    if (shouldKeep && frames.length < maxFrames) {
      drawTransformedFrame(ctx, vf, vf.displayWidth, vf.displayHeight, width, height, { fit, rotation });
      const imgData = ctx.getImageData(0, 0, width, height);
      frames.push({
        rgba: new Uint8ClampedArray(imgData.data),
        delayMs: Math.max(minIntervalMs || 20, accumDelayMs),
      });
      accumDelayMs = 0;
    }

    vf.close();
    if (onProgress) {
      onProgress((i + 1) / totalSrcFrames * 0.5);
    }
    if (frames.length >= maxFrames) break;
  }

  decoder.close();
  return frames;
}

async function decodeStaticImage(file, opts) {
  const { fit = 'cover', rotation = 0, width = TARGET_WIDTH, height = TARGET_HEIGHT } = opts;
  const bitmap = await createImageBitmap(file);
  const canvas = document.createElement('canvas');
  canvas.width = width;
  canvas.height = height;
  const ctx = canvas.getContext('2d', { willReadFrequently: true });

  drawTransformedFrame(ctx, bitmap, bitmap.width, bitmap.height, width, height, { fit, rotation });
  const imgData = ctx.getImageData(0, 0, width, height);
  bitmap.close();

  return [{
    rgba: new Uint8ClampedArray(imgData.data),
    delayMs: 1000,
  }];
}

async function decodeVideoFrames(file, opts, onProgress) {
  const {
    fps = 12,
    startSec = 0,
    durationSec = 5,
    maxFrames = 120,
    fit = 'cover',
    rotation = 0,
    width = TARGET_WIDTH,
    height = TARGET_HEIGHT,
  } = opts;

  const url = URL.createObjectURL(file);
  const video = document.createElement('video');
  video.muted = true;
  video.playsInline = true;
  video.preload = 'auto';
  video.src = url;

  try {
    await new Promise((resolve, reject) => {
      video.onloadedmetadata = () => resolve();
      video.onerror = () => reject(new Error('동영상 메타데이터를 읽을 수 없습니다.'));
    });

    const totalDur = Number.isFinite(video.duration) && video.duration > 0 ? video.duration : 5;
    const clampedStart = Math.max(0, Math.min(startSec, Math.max(0, totalDur - 0.1)));
    const actualDur = Math.min(Math.max(0.2, durationSec), Math.max(0.2, totalDur - clampedStart));
    const stepSec = 1 / Math.max(1, fps);
    const frameCount = Math.min(maxFrames, Math.max(1, Math.floor(actualDur * fps)));
    const delayMs = Math.round(1000 / Math.max(1, fps));

    const canvas = document.createElement('canvas');
    canvas.width = width;
    canvas.height = height;
    const ctx = canvas.getContext('2d', { willReadFrequently: true });

    const frames = [];
    for (let i = 0; i < frameCount; i++) {
      const targetTime = Math.min(totalDur - 0.02, clampedStart + i * stepSec);
      await new Promise((resolve, reject) => {
        const onSeeked = () => {
          video.removeEventListener('seeked', onSeeked);
          video.removeEventListener('error', onErr);
          resolve();
        };
        const onErr = () => {
          video.removeEventListener('seeked', onSeeked);
          video.removeEventListener('error', onErr);
          reject(new Error('동영상 프레임 탐색 실패'));
        };
        video.addEventListener('seeked', onSeeked, { once: true });
        video.addEventListener('error', onErr, { once: true });
        video.currentTime = targetTime;
      });

      drawTransformedFrame(ctx, video, video.videoWidth, video.videoHeight, width, height, { fit, rotation });
      const imgData = ctx.getImageData(0, 0, width, height);
      frames.push({
        rgba: new Uint8ClampedArray(imgData.data),
        delayMs,
      });

      if (onProgress) {
        onProgress((i + 1) / frameCount * 0.5);
      }
    }

    return frames;
  } finally {
    URL.revokeObjectURL(url);
  }
}

/**
 * Convert a File or Blob (GIF, Image, or Video) to an ESP32-ready 128x160 GIF89a.
 */
export async function convertMediaToGif(file, opts = {}, onProgress = null) {
  const width = opts.width || TARGET_WIDTH;
  const height = opts.height || TARGET_HEIGHT;
  const mime = (file.type || '').toLowerCase();
  const name = (file.name || '').toLowerCase();

  let frames;
  if (mime === 'image/gif' || name.endsWith('.gif')) {
    const ab = await file.arrayBuffer();
    frames = await decodeGifFrames(ab, { ...opts, width, height }, onProgress);
  } else if (mime.startsWith('video/') || /\.(mp4|webm|mov|m4v)$/.test(name)) {
    frames = await decodeVideoFrames(file, { ...opts, width, height }, onProgress);
  } else {
    frames = await decodeStaticImage(file, { ...opts, width, height });
    if (onProgress) onProgress(0.5);
  }

  const gifBytes = encodeGif(frames, width, height, {
    maxColors: opts.colors || 64,
    dither: opts.dither !== false,
    onProgress: (p) => {
      if (onProgress) onProgress(0.5 + p * 0.5);
    },
  });

  const totalDurationMs = frames.reduce((acc, f) => acc + (f.delayMs || 80), 0);
  const blob = new Blob([gifBytes], { type: 'image/gif' });
  const blobUrl = URL.createObjectURL(blob);

  return {
    bytes: gifBytes,
    blobUrl,
    width,
    height,
    frameCount: frames.length,
    durationMs: totalDurationMs,
  };
}
