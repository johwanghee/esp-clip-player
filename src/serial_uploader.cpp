#include "serial_uploader.h"

#include <Arduino.h>
#include <LittleFS.h>
#include <cstdio>
#include <cstdlib>
#include <cstring>

#include "config.h"
#include "display_gif.h"

namespace {

char s_cmdBuf[160];
size_t s_cmdLen = 0;

// Reusable 4 KB static chunk buffer (avoids heap churn during streaming upload)
uint8_t s_chunkBuf[SERIAL_CHUNK_MAX];

uint32_t crc32Update(uint32_t crc, const uint8_t *data, size_t len) {
    crc = ~crc;
    for (size_t i = 0; i < len; ++i) {
        crc ^= data[i];
        for (int b = 0; b < 8; ++b) {
            crc = (crc >> 1) ^ (0xEDB88320UL & (-(crc & 1UL)));
        }
    }
    return ~crc;
}

void sendLine(const char *line) {
    Serial.println(line);
    Serial.flush();
}

void sendInfo() {
    const size_t total = LittleFS.totalBytes();
    const size_t used = LittleFS.usedBytes();
    const size_t freeBytes = (total > used) ? (total - used) : 0;
    const size_t gifSize = gifPlayerGetFileSize();
    const bool gifExists = (gifSize > 0);
    const bool playing = gifPlayerIsOpen();

    char out[256];
    snprintf(out, sizeof(out),
             "@INFO {\"fw\":\"%s\",\"board\":\"%s\",\"w\":%d,\"h\":%d,"
             "\"blkPin\":%d,\"blk\":%u,\"fsTotal\":%u,\"fsUsed\":%u,\"fsFree\":%u,"
             "\"gifExists\":%s,\"gifSize\":%u,\"playing\":%s}",
             FW_VERSION,
             BOARD_NAME,
             LCD_WIDTH,
             LCD_HEIGHT,
             PIN_BLK,
             static_cast<unsigned>(displayGetBacklightPercent()),
             static_cast<unsigned>(total),
             static_cast<unsigned>(used),
             static_cast<unsigned>(freeBytes),
             gifExists ? "true" : "false",
             static_cast<unsigned>(gifSize),
             playing ? "true" : "false");
    sendLine(out);
}

bool readLineWithTimeout(char *buf, size_t cap, uint32_t timeoutMs) {
    size_t len = 0;
    const uint32_t startMs = millis();

    while (millis() - startMs < timeoutMs) {
        while (Serial.available() > 0) {
            const int c = Serial.read();
            if (c < 0) {
                break;
            }
            if (c == '\r') {
                continue;
            }
            if (c == '\n') {
                if (len == 0) {
                    continue;  // Ignore empty leading lines
                }
                buf[len] = '\0';
                return true;
            }
            if (len + 1 < cap) {
                buf[len++] = static_cast<char>(c);
            } else {
                // Overflowed line buffer
                buf[0] = '\0';
                return false;
            }
        }
        yield();
        delay(1);
    }
    return false;
}

bool readExactBytes(uint8_t *dst, size_t len, uint32_t timeoutMs) {
    size_t got = 0;
    uint32_t lastRxMs = millis();

    while (got < len) {
        const int avail = Serial.available();
        if (avail > 0) {
            const size_t want = len - got;
            const size_t toRead = (static_cast<size_t>(avail) < want)
                                ? static_cast<size_t>(avail)
                                : want;
            const size_t n = Serial.read(dst + got, toRead);
            if (n > 0) {
                got += n;
                lastRxMs = millis();
            }
        } else {
            if (millis() - lastRxMs >= timeoutMs) {
                return false;
            }
            yield();
            delay(1);
        }
    }
    return true;
}

void restoreDisplayAfterAbort() {
    if (LittleFS.exists(GIF_FILE_PATH) && gifPlayerOpen(GIF_FILE_PATH)) {
        return;
    }
    displayShowUsbReady();
}

void handleUploadSession(uint32_t totalSize, uint32_t expectedTotalCrc) {
    if (totalSize < 14 || totalSize > GIF_MAX_UPLOAD_BYTES) {
        sendLine("@ERR invalid_size");
        return;
    }

    const size_t fsTotal = LittleFS.totalBytes();
    const size_t fsUsed = LittleFS.usedBytes();
    const size_t fsFree = (fsTotal > fsUsed) ? (fsTotal - fsUsed) : 0;

    if (static_cast<size_t>(totalSize) + FS_SAFETY_MARGIN_BYTES > fsFree) {
        char msg[64];
        snprintf(msg, sizeof(msg), "@ERR no_space %u", static_cast<unsigned>(fsFree));
        sendLine(msg);
        return;
    }

    // Stop playback to release SPI bus & file handle
    gifPlayerClose();

    if (LittleFS.exists(GIF_TMP_PATH)) {
        LittleFS.remove(GIF_TMP_PATH);
    }

    File tmpFile = LittleFS.open(GIF_TMP_PATH, "w");
    if (!tmpFile) {
        sendLine("@ERR fs_open_failed");
        restoreDisplayAfterAbort();
        return;
    }

    char sizeInfo[32];
    snprintf(sizeInfo, sizeof(sizeInfo), "%.1f KB", totalSize / 1024.0f);
    displayShowProgress("USB Upload", 0, sizeInfo, "Receiving...");

    char readyMsg[32];
    snprintf(readyMsg, sizeof(readyMsg), "@READY %d", SERIAL_CHUNK_MAX);
    sendLine(readyMsg);

    uint32_t received = 0;
    uint32_t runningCrc = 0;
    uint8_t lastShownPct = 0;
    char hdrLine[96];

    while (received < totalSize) {
        if (!readLineWithTimeout(hdrLine, sizeof(hdrLine), SERIAL_CHUNK_TIMEOUT_MS)) {
            tmpFile.close();
            LittleFS.remove(GIF_TMP_PATH);
            sendLine("@ERR timeout");
            restoreDisplayAfterAbort();
            return;
        }

        if (strcmp(hdrLine, "@ABORT") == 0) {
            tmpFile.close();
            LittleFS.remove(GIF_TMP_PATH);
            sendLine("@ERR aborted");
            restoreDisplayAfterAbort();
            return;
        }

        unsigned long chunkOffset = 0;
        unsigned long chunkLen = 0;
        unsigned long chunkCrc = 0;
        if (sscanf(hdrLine, "@CHUNK %lu %lu %lx", &chunkOffset, &chunkLen, &chunkCrc) != 3) {
            tmpFile.close();
            LittleFS.remove(GIF_TMP_PATH);
            sendLine("@ERR bad_chunk_header");
            restoreDisplayAfterAbort();
            return;
        }

        if (chunkOffset != received || chunkLen == 0 || chunkLen > SERIAL_CHUNK_MAX ||
            (received + chunkLen) > totalSize) {
            tmpFile.close();
            LittleFS.remove(GIF_TMP_PATH);
            sendLine("@ERR bad_chunk_range");
            restoreDisplayAfterAbort();
            return;
        }

        if (!readExactBytes(s_chunkBuf, static_cast<size_t>(chunkLen), SERIAL_CHUNK_TIMEOUT_MS)) {
            tmpFile.close();
            LittleFS.remove(GIF_TMP_PATH);
            sendLine("@ERR data_timeout");
            restoreDisplayAfterAbort();
            return;
        }

        const uint32_t actualChunkCrc = crc32Update(0, s_chunkBuf, static_cast<size_t>(chunkLen));
        if (actualChunkCrc != static_cast<uint32_t>(chunkCrc)) {
            char nakMsg[48];
            snprintf(nakMsg, sizeof(nakMsg), "@NAK %lu crc", static_cast<unsigned long>(received));
            sendLine(nakMsg);
            continue;
        }

        // Validate GIF magic header on the very first chunk
        if (received == 0) {
            if (chunkLen < 6 ||
                (memcmp(s_chunkBuf, "GIF87a", 6) != 0 && memcmp(s_chunkBuf, "GIF89a", 6) != 0)) {
                tmpFile.close();
                LittleFS.remove(GIF_TMP_PATH);
                sendLine("@ERR invalid_gif");
                restoreDisplayAfterAbort();
                return;
            }
        }

        const size_t written = tmpFile.write(s_chunkBuf, static_cast<size_t>(chunkLen));
        if (written != static_cast<size_t>(chunkLen)) {
            tmpFile.close();
            LittleFS.remove(GIF_TMP_PATH);
            sendLine("@ERR write_failed");
            restoreDisplayAfterAbort();
            return;
        }

        runningCrc = crc32Update(runningCrc, s_chunkBuf, static_cast<size_t>(chunkLen));
        received += static_cast<uint32_t>(chunkLen);

        const uint8_t pct = static_cast<uint8_t>((static_cast<uint64_t>(received) * 100ULL) / totalSize);
        if (pct >= lastShownPct + 5 || received == totalSize) {
            lastShownPct = pct;
            char progLine[32];
            snprintf(progLine, sizeof(progLine), "%.1f / %.1f KB",
                     received / 1024.0f, totalSize / 1024.0f);
            displayShowProgress("USB Upload", pct, progLine, "Writing LittleFS");
        }

        char ackMsg[32];
        snprintf(ackMsg, sizeof(ackMsg), "@ACK %lu", static_cast<unsigned long>(received));
        sendLine(ackMsg);
    }

    tmpFile.flush();
    tmpFile.close();

    if (runningCrc != expectedTotalCrc) {
        LittleFS.remove(GIF_TMP_PATH);
        sendLine("@ERR total_crc_mismatch");
        restoreDisplayAfterAbort();
        return;
    }

    // Atomic replacement of /animation.gif
    if (LittleFS.exists(GIF_FILE_PATH)) {
        LittleFS.remove(GIF_FILE_PATH);
    }
    if (!LittleFS.rename(GIF_TMP_PATH, GIF_FILE_PATH)) {
        LittleFS.remove(GIF_TMP_PATH);
        sendLine("@ERR rename_failed");
        restoreDisplayAfterAbort();
        return;
    }

    char okMsg[32];
    snprintf(okMsg, sizeof(okMsg), "@OK %lu", static_cast<unsigned long>(totalSize));
    sendLine(okMsg);

    // Immediately resume playback with the new GIF while keeping USB connected
    if (!gifPlayerOpen(GIF_FILE_PATH)) {
        displayShowMessage("GIF Error", "Saved file could", "not be decoded.");
    }
}

void handleCommand(const char *cmd) {
    if (strcmp(cmd, "@PING") == 0) {
        sendLine("@PONG");
        return;
    }

    if (strcmp(cmd, "@INFO") == 0) {
        sendInfo();
        return;
    }

    if (strncmp(cmd, "@BLK ", 5) == 0) {
        int pct = -1;
        char flag[16] = {0};
        const int parsed = sscanf(cmd + 5, "%d %15s", &pct, flag);
        if (parsed < 1 || pct < 0 || pct > 100) {
            sendLine("@ERR invalid_blk");
            return;
        }
        const bool persist = (parsed >= 2 && strcmp(flag, "SAVE") == 0);
        displaySetBacklightPercent(static_cast<uint8_t>(pct), persist);

        // Update idle screen text if not playing a GIF
        if (!gifPlayerIsOpen()) {
            displayShowUsbReady();
        }

        char out[32];
        snprintf(out, sizeof(out), "@BLK %u %d",
                 static_cast<unsigned>(displayGetBacklightPercent()),
                 persist ? 1 : 0);
        sendLine(out);
        return;
    }

    if (strcmp(cmd, "@DELETE") == 0) {
        gifPlayerClose();
        if (LittleFS.exists(GIF_TMP_PATH)) {
            LittleFS.remove(GIF_TMP_PATH);
        }
        if (LittleFS.exists(GIF_FILE_PATH)) {
            LittleFS.remove(GIF_FILE_PATH);
        }
        displayShowUsbReady();
        sendLine("@OK deleted");
        return;
    }

    if (strcmp(cmd, "@REBOOT") == 0) {
        sendLine("@OK rebooting");
        delay(120);
        ESP.restart();
        return;
    }

    if (strncmp(cmd, "@UPLOAD ", 8) == 0) {
        unsigned long totalSize = 0;
        unsigned long expectedCrc = 0;
        if (sscanf(cmd + 8, "%lu %lx", &totalSize, &expectedCrc) != 2) {
            sendLine("@ERR bad_upload_args");
            return;
        }
        handleUploadSession(static_cast<uint32_t>(totalSize),
                            static_cast<uint32_t>(expectedCrc));
        return;
    }

    sendLine("@ERR unknown_cmd");
}

}  // namespace

void serialUploaderPoll() {
    while (Serial.available() > 0) {
        const int c = Serial.read();
        if (c < 0) {
            break;
        }
        if (c == '\r') {
            continue;
        }
        if (c == '\n') {
            if (s_cmdLen > 0) {
                s_cmdBuf[s_cmdLen] = '\0';
                s_cmdLen = 0;
                handleCommand(s_cmdBuf);
                // Return after handling one command so caller can react to state changes
                return;
            }
            continue;
        }

        // Only start capturing when command begins with '@'
        if (s_cmdLen == 0 && c != '@') {
            continue;
        }

        if (s_cmdLen + 1 < sizeof(s_cmdBuf)) {
            s_cmdBuf[s_cmdLen++] = static_cast<char>(c);
        } else {
            s_cmdLen = 0;
        }
    }
}
