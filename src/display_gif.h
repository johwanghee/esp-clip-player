#pragma once

#include <Arduino.h>
#include <Arduino_GFX_Library.h>

// Callback type polled during GIF frame delays; return true to abort playback.
typedef bool (*AbortCheckCallback)();

// Initialize SPI bus, ST7735 LCD, and GPIO backlight PWM (loaded from NVS).
bool displayInit();

// Access the active Arduino_GFX instance.
Arduino_GFX *displayGetGfx();

// Backlight PWM control on PIN_BLK (0..100%). Set persist=true to save to NVS.
void displaySetBacklightPercent(uint8_t pct, bool persist);
uint8_t displayGetBacklightPercent();

// Fill entire screen with an RGB565 color.
void displayClear(uint16_t color = 0x0000);

// Show a simple status message on the LCD.
void displayShowMessage(const char *title,
                        const char *line1,
                        const char *line2 = nullptr,
                        const char *line3 = nullptr);

// Show a progress bar screen during USB GIF upload.
void displayShowProgress(const char *title,
                         uint8_t percent,
                         const char *detail1 = nullptr,
                         const char *detail2 = nullptr);

// Show the idle USB-ready screen when no GIF is playing.
void displayShowUsbReady();

// Initialize AnimatedGIF decoder engine.
bool gifPlayerInit();

// Open a GIF file stored on LittleFS for streaming playback.
bool gifPlayerOpen(const char *path);

// Close currently opened GIF file and release file handle.
void gifPlayerClose();

// Query playback state, generation counter & current GIF file size (bytes).
bool gifPlayerIsOpen();
uint32_t gifPlayerGetGeneration();
size_t gifPlayerGetFileSize();

// Render next frame and wait for its frame delay while polling abortFn.
// Loops seamlessly when reaching the final frame.
// Returns true to continue playback, false if aborted or on unrecoverable decode error.
bool gifPlayerStep(AbortCheckCallback abortFn);
