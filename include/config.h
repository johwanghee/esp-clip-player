#pragma once

#include <Arduino.h>

// ============================================================================
// 0. Firmware Metadata
// ============================================================================
#define FW_VERSION   "2.0.0"
#define BOARD_NAME   "esp32-c3-supermini"

// ============================================================================
// 1. Hardware Pin Mapping (ESP32-C3 SuperMini <-> ST7735 SPI LCD)
// ============================================================================
#define PIN_LCD_SCK   4
#define PIN_LCD_MOSI  6
#define PIN_LCD_MISO  -1   // Not used (write-only LCD)
#define PIN_LCD_CS    7
#define PIN_LCD_DC    3
#define PIN_LCD_RST   10

// Backlight / GPIO power pin: -1 when wired directly to 3.3V.
// Set a valid GPIO number here for firmware PWM brightness/power control.
#define PIN_BLK               1
#define LCD_BLK_DEFAULT_PCT   70      // Default power duty cycle (0..100%)
#define LCD_BLK_PWM_FREQ      5000UL  // 5 kHz flicker-free PWM
#define LCD_BLK_PWM_RES_BITS  10      // 10-bit resolution (0..1023)

// On-board BOOT button (Active LOW with internal pull-up)
#define PIN_BOOT_BTN  9

// ============================================================================
// 2. Display Geometry & ST7735 Tuning Parameters
// ============================================================================
#define LCD_WIDTH        128
#define LCD_HEIGHT       160
#define LCD_ROTATION     0          // 0, 1, 2, 3

// SPI clock frequency in Hz (default 27 MHz; lower to 20000000 if wiring is noisy)
#define LCD_SPI_FREQ     27000000UL

// Panel-specific color / offset calibration (adjust if display is shifted or inverted)
// - LCD_IPS: set true if colors appear inverted (white <-> black)
// - LCD_BGR: toggle true/false if Red and Blue channels are swapped
// - COL/ROW offsets: typical green-tab ST7735 panels need col=2, row=1
#define LCD_IPS          false
#define LCD_BGR          false
#define LCD_COL_OFFSET1  0
#define LCD_ROW_OFFSET1  0
#define LCD_COL_OFFSET2  0
#define LCD_ROW_OFFSET2  0

// ============================================================================
// 3. Filesystem, NVS & USB Web Serial Upload Constants
// ============================================================================
#define GIF_FILE_PATH            "/animation.gif"
#define GIF_TMP_PATH             "/animation.gif.tmp"
#define GIF_MAX_UPLOAD_BYTES     (2500UL * 1024UL)  // Fits inside 2.56 MB LittleFS
#define FS_SAFETY_MARGIN_BYTES   16384UL            // Reserve 16 KB for LittleFS metadata

#define SERIAL_RX_BUF_SIZE       8192
#define SERIAL_TX_BUF_SIZE       2048
#define SERIAL_CHUNK_MAX         4096
#define SERIAL_CHUNK_TIMEOUT_MS  6000UL

#define NVS_NAMESPACE            "clipplayer"
#define NVS_KEY_BLK_PCT          "blk_pct"

#define BOOT_BTN_HOLD_MS         2000UL
