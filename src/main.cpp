#include <Arduino.h>
#include <LittleFS.h>

#include "config.h"
#include "display_gif.h"
#include "serial_uploader.h"

namespace {

bool g_bootPressActive = false;
uint32_t g_bootPressStartMs = 0;
uint32_t g_stepStartGeneration = 0;

bool isBootButtonPressed() {
    return digitalRead(PIN_BOOT_BTN) == LOW;
}

// Polled during GIF frame waits; handles USB Web Serial commands live without stopping playback
bool playbackTickCallback() {
    serialUploaderPoll();

    // If a serial command closed or replaced the active GIF, exit playback step immediately
    if (!gifPlayerIsOpen() || gifPlayerGetGeneration() != g_stepStartGeneration) {
        return true;
    }

    // Long-press BOOT button (>= 2s) toggles to USB Ready info screen
    if (isBootButtonPressed()) {
        if (!g_bootPressActive) {
            g_bootPressActive = true;
            g_bootPressStartMs = millis();
        } else if (millis() - g_bootPressStartMs >= BOOT_BTN_HOLD_MS) {
            g_bootPressActive = false;
            gifPlayerClose();
            displayShowUsbReady();
            // Wait for button release so we don't immediately re-trigger
            while (isBootButtonPressed()) {
                serialUploaderPoll();
                delay(15);
            }
            return true;
        }
    } else {
        g_bootPressActive = false;
    }

    return false;
}

}  // namespace

void setup() {
    pinMode(PIN_BOOT_BTN, INPUT_PULLUP);

    Serial.setRxBufferSize(SERIAL_RX_BUF_SIZE);
    Serial.setTxBufferSize(SERIAL_TX_BUF_SIZE);
    Serial.begin(115200);
    const uint32_t serialWaitStart = millis();
    while (!Serial && (millis() - serialWaitStart < 300)) {
        delay(10);
    }

    Serial.println("\n=== ESP32-C3 ST7735 GIF Player (USB Web Serial v" FW_VERSION ") ===");

    if (!displayInit()) {
        Serial.println("[SYS] Display init failed; halting.");
        while (true) {
            serialUploaderPoll();
            delay(20);
        }
    }

    if (!LittleFS.begin(true)) {
        Serial.println("[FS] LittleFS mount failed!");
        displayShowMessage("Filesystem Error", "LittleFS mount", "failed!");
        while (true) {
            serialUploaderPoll();
            delay(20);
        }
    }

    // Clean up any leftover temporary file from an interrupted upload
    if (LittleFS.exists(GIF_TMP_PATH)) {
        LittleFS.remove(GIF_TMP_PATH);
    }

    Serial.printf("[FS] LittleFS mounted (total=%u KB, free=%u KB)\n",
                  static_cast<unsigned>(LittleFS.totalBytes() / 1024),
                  static_cast<unsigned>((LittleFS.totalBytes() - LittleFS.usedBytes()) / 1024));

    gifPlayerInit();
    if (!gifPlayerOpen(GIF_FILE_PATH)) {
        displayShowUsbReady();
        Serial.println("[MODE] USB Ready (no /animation.gif found)");
    } else {
        Serial.println("[MODE] Playback Mode active (USB Serial listening)");
    }
}

void loop() {
    serialUploaderPoll();

    if (gifPlayerIsOpen()) {
        g_stepStartGeneration = gifPlayerGetGeneration();
        if (!gifPlayerStep(playbackTickCallback)) {
            if (!gifPlayerIsOpen() || gifPlayerGetGeneration() != g_stepStartGeneration) {
                // Intentionally closed (@DELETE / BOOT hold) or replaced (@UPLOAD)
                return;
            }
            // Decode error on current GIF
            gifPlayerClose();
            displayShowMessage("GIF Error", "Failed to decode", "/animation.gif", "Re-upload via USB");
        }
    } else {
        // Short-press BOOT button while on USB Ready screen attempts to resume GIF playback
        if (isBootButtonPressed()) {
            delay(30);
            if (isBootButtonPressed()) {
                while (isBootButtonPressed()) {
                    serialUploaderPoll();
                    delay(15);
                }
                if (LittleFS.exists(GIF_FILE_PATH)) {
                    gifPlayerOpen(GIF_FILE_PATH);
                }
            }
        }
        delay(5);
    }
}
