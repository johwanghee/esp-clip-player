#include "display_gif.h"

#include <AnimatedGIF.h>
#include <LittleFS.h>
#include <Preferences.h>
#include "config.h"

namespace {

constexpr int16_t kMaxLinePixels = (LCD_WIDTH > LCD_HEIGHT) ? LCD_WIDTH : LCD_HEIGHT;

Arduino_DataBus *g_bus = nullptr;
Arduino_GFX *g_gfx = nullptr;
AnimatedGIF g_gif;
File g_gifFile;

bool g_gifOpened = false;
uint32_t g_gifGeneration = 0;
size_t g_gifFileSize = 0;
int16_t g_screenW = LCD_WIDTH;
int16_t g_screenH = LCD_HEIGHT;
int16_t g_xOffset = 0;
int16_t g_yOffset = 0;

uint8_t g_blkPercent = LCD_BLK_DEFAULT_PCT;
bool g_blkInitialized = false;

// Single-line RGB565 buffer (max 160 * 2 = 320 bytes RAM) — zero full-frame buffering
uint16_t g_lineBuf[kMaxLinePixels];

uint8_t clampPercent(int value) {
    if (value < 0) {
        return 0;
    }
    if (value > 100) {
        return 100;
    }
    return static_cast<uint8_t>(value);
}

uint8_t loadStoredBacklightPercent() {
    Preferences prefs;
    uint8_t pct = clampPercent(LCD_BLK_DEFAULT_PCT);
    if (prefs.begin(NVS_NAMESPACE, true)) {
        if (prefs.isKey(NVS_KEY_BLK_PCT)) {
            pct = clampPercent(prefs.getUChar(NVS_KEY_BLK_PCT, pct));
        }
        prefs.end();
    }
    return pct;
}

void saveStoredBacklightPercent(uint8_t pct) {
    Preferences prefs;
    if (prefs.begin(NVS_NAMESPACE, false)) {
        const uint8_t prev = prefs.getUChar(NVS_KEY_BLK_PCT, 255);
        if (prev != pct) {
            prefs.putUChar(NVS_KEY_BLK_PCT, pct);
        }
        prefs.end();
    }
}

void applyBacklightPwm(uint8_t pct) {
    if (PIN_BLK < 0) {
        return;
    }
    const uint32_t maxDuty = (1UL << LCD_BLK_PWM_RES_BITS) - 1UL;
    const uint32_t duty = (maxDuty * static_cast<uint32_t>(pct) + 50UL) / 100UL;

#if defined(ESP_ARDUINO_VERSION_MAJOR) && (ESP_ARDUINO_VERSION_MAJOR >= 3)
    if (!g_blkInitialized) {
        ledcAttach(PIN_BLK, LCD_BLK_PWM_FREQ, LCD_BLK_PWM_RES_BITS);
        g_blkInitialized = true;
    }
    ledcWrite(PIN_BLK, duty);
#else
    constexpr uint8_t kBlkLedcChannel = 0;
    if (!g_blkInitialized) {
        ledcSetup(kBlkLedcChannel, LCD_BLK_PWM_FREQ, LCD_BLK_PWM_RES_BITS);
        ledcAttachPin(PIN_BLK, kBlkLedcChannel);
        g_blkInitialized = true;
    }
    ledcWrite(kBlkLedcChannel, duty);
#endif
}

void *gifOpenFile(const char *fname, int32_t *pSize) {
    g_gifFile = LittleFS.open(fname, "r");
    if (!g_gifFile || g_gifFile.isDirectory()) {
        Serial.printf("[GIF] Failed to open %s\n", fname);
        return nullptr;
    }
    g_gifFileSize = g_gifFile.size();
    *pSize = static_cast<int32_t>(g_gifFileSize);
    return static_cast<void *>(&g_gifFile);
}

void gifCloseFile(void *pHandle) {
    File *f = static_cast<File *>(pHandle);
    if (f && *f) {
        f->close();
    }
}

int32_t gifReadFile(GIFFILE *pFile, uint8_t *pBuf, int32_t iLen) {
    File *f = static_cast<File *>(pFile->fHandle);
    if (!f || !(*f)) {
        return 0;
    }
    int32_t bytesToRead = iLen;
    if ((pFile->iSize - pFile->iPos) < bytesToRead) {
        bytesToRead = pFile->iSize - pFile->iPos;
    }
    if (bytesToRead <= 0) {
        return 0;
    }
    int32_t bytesRead = static_cast<int32_t>(f->read(pBuf, static_cast<size_t>(bytesToRead)));
    pFile->iPos = static_cast<int32_t>(f->position());
    return bytesRead;
}

int32_t gifSeekFile(GIFFILE *pFile, int32_t iPosition) {
    File *f = static_cast<File *>(pFile->fHandle);
    if (!f || !(*f)) {
        return 0;
    }
    if (iPosition < 0) {
        iPosition = 0;
    } else if (iPosition >= pFile->iSize) {
        iPosition = pFile->iSize - 1;
    }
    f->seek(static_cast<uint32_t>(iPosition));
    pFile->iPos = static_cast<int32_t>(f->position());
    return pFile->iPos;
}

// Stream each decoded scanline directly to ST7735 in RGB565
void gifDrawCallback(GIFDRAW *pDraw) {
    if (!g_gfx || !pDraw) {
        return;
    }

    int16_t screenY = g_yOffset + pDraw->iY + pDraw->y;
    if (screenY < 0 || screenY >= g_screenH) {
        return;
    }

    int16_t destX = g_xOffset + pDraw->iX;
    int16_t srcStart = 0;
    int16_t drawW = pDraw->iWidth;

    if (destX < 0) {
        srcStart = -destX;
        drawW -= srcStart;
        destX = 0;
    }
    if (destX + drawW > g_screenW) {
        drawW = g_screenW - destX;
    }
    if (drawW <= 0 || drawW > kMaxLinePixels) {
        return;
    }

    const uint8_t *s = pDraw->pPixels + srcStart;
    const uint16_t *palette = pDraw->pPalette;

    // Handle disposal method 2 (restore transparent pixels to background color)
    if (pDraw->ucDisposalMethod == 2 && pDraw->ucHasTransparency) {
        const uint8_t transparentIdx = pDraw->ucTransparent;
        const uint16_t bgColor = palette[pDraw->ucBackground];
        for (int16_t i = 0; i < drawW; ++i) {
            g_lineBuf[i] = (s[i] == transparentIdx) ? bgColor : palette[s[i]];
        }
        g_gfx->draw16bitRGBBitmap(destX, screenY, g_lineBuf, drawW, 1);
        return;
    }

    // Standard transparency: draw only contiguous opaque runs to preserve previous frame pixels
    if (pDraw->ucHasTransparency) {
        const uint8_t transparentIdx = pDraw->ucTransparent;
        int16_t i = 0;
        while (i < drawW) {
            while (i < drawW && s[i] == transparentIdx) {
                ++i;
            }
            if (i >= drawW) {
                break;
            }
            const int16_t runStart = i;
            int16_t runLen = 0;
            while (i < drawW && s[i] != transparentIdx) {
                g_lineBuf[runLen++] = palette[s[i++]];
            }
            g_gfx->draw16bitRGBBitmap(destX + runStart, screenY, g_lineBuf, runLen, 1);
        }
        return;
    }

    // Fully opaque scanline
    for (int16_t i = 0; i < drawW; ++i) {
        g_lineBuf[i] = palette[s[i]];
    }
    g_gfx->draw16bitRGBBitmap(destX, screenY, g_lineBuf, drawW, 1);
}

}  // namespace

bool displayInit() {
    g_blkPercent = loadStoredBacklightPercent();
    if (PIN_BLK >= 0) {
        applyBacklightPwm(g_blkPercent);
        Serial.printf("[LCD] Backlight PWM on GPIO %d: %u%% (%luHz)\n",
                      PIN_BLK, g_blkPercent,
                      static_cast<unsigned long>(LCD_BLK_PWM_FREQ));
    }

    g_bus = new Arduino_ESP32SPI(
        PIN_LCD_DC,
        PIN_LCD_CS,
        PIN_LCD_SCK,
        PIN_LCD_MOSI,
        PIN_LCD_MISO
    );

    g_gfx = new Arduino_ST7735(
        g_bus,
        PIN_LCD_RST,
        LCD_ROTATION,
        LCD_IPS,
        LCD_WIDTH,
        LCD_HEIGHT,
        LCD_COL_OFFSET1,
        LCD_ROW_OFFSET1,
        LCD_COL_OFFSET2,
        LCD_ROW_OFFSET2,
        LCD_BGR
    );

    if (!g_gfx->begin(LCD_SPI_FREQ)) {
        Serial.println("[LCD] Failed to initialize ST7735!");
        return false;
    }

    g_screenW = g_gfx->width();
    g_screenH = g_gfx->height();
    g_gfx->fillScreen(RGB565_BLACK);

    Serial.printf("[LCD] ST7735 initialized (%dx%d, rot=%d, spi=%luHz)\n",
                  g_screenW, g_screenH, LCD_ROTATION,
                  static_cast<unsigned long>(LCD_SPI_FREQ));
    return true;
}

Arduino_GFX *displayGetGfx() {
    return g_gfx;
}

void displaySetBacklightPercent(uint8_t pct, bool persist) {
    g_blkPercent = clampPercent(pct);
    applyBacklightPwm(g_blkPercent);
    if (persist) {
        saveStoredBacklightPercent(g_blkPercent);
    }
}

uint8_t displayGetBacklightPercent() {
    return g_blkPercent;
}

void displayClear(uint16_t color) {
    if (g_gfx) {
        g_gfx->fillScreen(color);
    }
}

void displayShowMessage(const char *title,
                        const char *line1,
                        const char *line2,
                        const char *line3) {
    if (!g_gfx) {
        return;
    }

    g_gfx->fillScreen(RGB565_BLACK);
    g_gfx->fillRect(0, 0, g_screenW, 20, RGB565_NAVY);
    g_gfx->setTextWrap(false);
    g_gfx->setTextSize(1);
    g_gfx->setTextColor(RGB565_WHITE);
    g_gfx->setCursor(4, 6);
    g_gfx->print(title ? title : "Status");

    g_gfx->setTextWrap(true);
    g_gfx->setTextColor(RGB565_LIGHTGREY);

    int16_t y = 32;
    if (line1) {
        g_gfx->setCursor(4, y);
        g_gfx->print(line1);
        y += 22;
    }
    if (line2) {
        g_gfx->setCursor(4, y);
        g_gfx->print(line2);
        y += 22;
    }
    if (line3) {
        g_gfx->setCursor(4, y);
        g_gfx->print(line3);
    }
}

void displayShowProgress(const char *title,
                         uint8_t percent,
                         const char *detail1,
                         const char *detail2) {
    if (!g_gfx) {
        return;
    }
    if (percent > 100) {
        percent = 100;
    }

    g_gfx->fillScreen(RGB565_BLACK);
    g_gfx->fillRect(0, 0, g_screenW, 20, RGB565_NAVY);
    g_gfx->setTextWrap(false);
    g_gfx->setTextSize(1);
    g_gfx->setTextColor(RGB565_WHITE);
    g_gfx->setCursor(4, 6);
    g_gfx->print(title ? title : "USB Upload");

    // Large percentage text
    char pctBuf[8];
    snprintf(pctBuf, sizeof(pctBuf), "%u%%", percent);
    g_gfx->setTextSize(2);
    g_gfx->setTextColor(RGB565_CYAN);
    g_gfx->setCursor(40, 44);
    g_gfx->print(pctBuf);

    // Progress bar
    const int16_t barX = 10;
    const int16_t barY = 74;
    const int16_t barW = g_screenW - 20;
    const int16_t barH = 14;
    g_gfx->drawRect(barX, barY, barW, barH, RGB565_WHITE);
    const int16_t fillW = static_cast<int16_t>(((barW - 4) * percent) / 100);
    if (fillW > 0) {
        g_gfx->fillRect(barX + 2, barY + 2, fillW, barH - 4, RGB565_CYAN);
    }

    g_gfx->setTextSize(1);
    g_gfx->setTextColor(RGB565_LIGHTGREY);
    if (detail1) {
        g_gfx->setCursor(8, 102);
        g_gfx->print(detail1);
    }
    if (detail2) {
        g_gfx->setCursor(8, 120);
        g_gfx->print(detail2);
    }
}

void displayShowUsbReady() {
    char blkLine[32];
    snprintf(blkLine, sizeof(blkLine), "GPIO%d Power: %u%%", PIN_BLK, g_blkPercent);
    displayShowMessage("USB Ready v" FW_VERSION,
                       "Connect USB to PC",
                       "Open Web Uploader",
                       blkLine);
}

bool gifPlayerInit() {
    g_gif.begin(GIF_PALETTE_RGB565_LE);
    return true;
}

bool gifPlayerOpen(const char *path) {
    gifPlayerClose();

    if (!LittleFS.exists(path)) {
        Serial.printf("[GIF] File not found: %s\n", path);
        return false;
    }

    if (!g_gif.open(path, gifOpenFile, gifCloseFile, gifReadFile, gifSeekFile, gifDrawCallback)) {
        Serial.printf("[GIF] Failed to parse GIF: %s (err=%d)\n", path, g_gif.getLastError());
        g_gifFileSize = 0;
        return false;
    }

    g_gifOpened = true;
    ++g_gifGeneration;
    const int16_t canvasW = g_gif.getCanvasWidth();
    const int16_t canvasH = g_gif.getCanvasHeight();
    g_xOffset = (g_screenW - canvasW) / 2;
    g_yOffset = (g_screenH - canvasH) / 2;

    if (g_gfx) {
        g_gfx->fillScreen(RGB565_BLACK);
    }

    Serial.printf("[GIF] Opened %s (%dx%d, %u bytes, offset=%d,%d)\n",
                  path, canvasW, canvasH, static_cast<unsigned>(g_gifFileSize),
                  g_xOffset, g_yOffset);
    return true;
}

void gifPlayerClose() {
    if (g_gifOpened) {
        g_gif.close();
        g_gifOpened = false;
    }
    if (g_gifFile) {
        g_gifFile.close();
    }
    g_gifFileSize = 0;
}

bool gifPlayerIsOpen() {
    return g_gifOpened;
}

uint32_t gifPlayerGetGeneration() {
    return g_gifGeneration;
}

size_t gifPlayerGetFileSize() {
    if (g_gifOpened) {
        return g_gifFileSize;
    }
    if (!LittleFS.exists(GIF_FILE_PATH)) {
        return 0;
    }
    File f = LittleFS.open(GIF_FILE_PATH, "r");
    if (!f) {
        return 0;
    }
    const size_t sz = f.size();
    f.close();
    return sz;
}

bool gifPlayerStep(AbortCheckCallback abortFn) {
    if (!g_gifOpened) {
        return false;
    }

    int frameDelayMs = 0;
    const uint32_t frameStartMs = millis();

    // Decode and draw one frame without internal blocking delay
    const int rc = g_gif.playFrame(false, &frameDelayMs);
    if (rc < 0) {
        Serial.printf("[GIF] Decode error (%d)\n", g_gif.getLastError());
        return false;
    }

    // Enforce minimum sane delay if GIF specifies 0ms
    if (frameDelayMs <= 0) {
        frameDelayMs = 20;
    }

    // Wait remaining frame time while polling USB serial & BOOT button
    while (true) {
        if (abortFn && abortFn()) {
            return false;
        }
        const uint32_t elapsed = millis() - frameStartMs;
        if (elapsed >= static_cast<uint32_t>(frameDelayMs)) {
            break;
        }
        const uint32_t remaining = static_cast<uint32_t>(frameDelayMs) - elapsed;
        delay(remaining > 8 ? 8 : remaining);
    }

    // rc == 0 means the final frame was just displayed -> rewind to loop infinitely
    if (rc == 0) {
        g_gif.reset();
    }

    return true;
}
