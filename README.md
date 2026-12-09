# ESP32-C3 SuperMini + ST7735 USB Web Serial GIF Player

ESP32-C3 SuperMini와 128×160 ST7735 SPI LCD로 GIF 애니메이션을 무한 반복 재생하고, **Wi-Fi 없이 GitHub Pages 웹페이지(Web Serial API)** 에서 GIF 선택·변환·업로드, 백라이트 밝기 조절, 웹 펌웨어 업데이트까지 한 번에 처리할 수 있는 오픈소스 프로젝트입니다.

## 주요 특징
- **Wi-Fi 완전 제거 & 초경량 펌웨어**: Wi-Fi/BT 스택을 제거해 펌웨어 크기를 ~487KB로 줄이고 발열과 소비전력을 최소화했습니다.
- **초저메모리 스트리밍 재생**: PSRAM이 없는 ESP32-C3에서 전체 프레임 버퍼 없이 LittleFS(`/animation.gif`)에서 1스캔라인(RGB565, 최대 320B)씩 디코딩해 LCD로 전송합니다.
- **GitHub Pages Web Serial Studio (`docs/`)**:
  - **GIF 갤러리 선택**: 저장소(`docs/gifs/`)에 등록된 제작 GIF와 브라우저 보관함(IndexedDB)에 저장한 GIF를 미리보고 원클릭 전송.
  - **직접 업로드 & 128×160 브라우저 변환**: GIF, 이미지(PNG/JPG/WebP), 동영상(MP4/WebM)을 서버 없이 브라우저에서 바로 128×160 GIF89a로 리사이징·압축·디더링.
  - **GPIO 1 백라이트 PWM 실시간 제어**: 0~100% 슬라이더로 즉시 밝기 조절 및 ESP32 NVS 영구 저장(기본 70%, 5 kHz 10-bit PWM).
  - **웹 펌웨어 업데이트(`esptool-js`)**: 브라우저에서 공식 `.bin` 또는 직접 빌드한 `.bin`을 바로 플래싱(앱만 업데이트 시 기존 GIF 유지).
- **안정적인 청크 전송 + CRC32 검증**: 4KB 청크별 CRC32/ACK 및 전체 CRC32 검증 후 `/animation.gif.tmp` → `/animation.gif` 원자적 교체.
- **4MB 커스텀 파티션**: OTA 제거 → 앱 1.375MB + LittleFS **2.56MB** 확보.

---

## 실물 샘플 & 3D 프린팅 케이스

이 펌웨어와 배선을 그대로 적용해 제작한 3D 프린팅 미니 스탠드 실물 구동 샘플입니다.

<p align="center">
  <a href="https://makerworld.com/models/3778009-esp32-c3-st7735-mini-stand-feat-money-pocket#profileId-4351545">
    <img src="docs/images/sample-stand.gif" alt="ESP32-C3 ST7735 Mini Stand (feat. Money Pocket) 실물 구동 샘플" width="380">
  </a>
</p>

- **모델명**: **ESP32-C3 ST7735 Mini Stand (feat. Money Pocket)**
- **MakerWorld 링크**: [MakerWorld에서 3D 모델 다운로드 / 상세 보기](https://makerworld.com/models/3778009-esp32-c3-st7735-mini-stand-feat-money-pocket#profileId-4351545)

---

## 하드웨어 핀맵 (ESP32-C3 SuperMini ↔ ST7735)

![ESP32-C3 SuperMini ↔ ST7735 128×160 SPI LCD 배선도](docs/images/wiring-diagram.png)

| ST7735 핀 | ESP32-C3 GPIO | 비고 |
|---|---|---|
| `SCK` (SCL) | GPIO 4 | SPI 클럭 (기본 27MHz) |
| `MOSI` (SDA) | GPIO 6 | SPI 데이터 |
| `CS` | GPIO 7 | Chip Select |
| `DC` (A0 / RS) | GPIO 3 | Data/Command |
| `RST` (RES) | GPIO 10 | Reset |
| `BLK` (LED) | **GPIO 1** | PWM 밝기 제어 (기본 70%, 5 kHz, NVS 저장) |
| `VCC` / `GND` | 3.3V / GND | 전원 |
| `BOOT` 버튼 | GPIO 9 | 내장 버튼 (`INPUT_PULLUP`, 2초 길게 누르면 USB 대기 화면 전환) |

---

## GitHub Pages 배포 방법

1. 이 저장소를 GitHub에 공개(Public)로 푸시합니다.
2. GitHub 저장소의 **Settings → Pages**로 이동합니다.
3. **Source**: `Deploy from a branch`, **Branch**: `main` / 폴더: **`/docs`** 를 선택하고 **Save**를 누릅니다.
4. 잠시 후 발급되는 `https://<username>.github.io/<repo>/` 주소에 **데스크톱 Chrome 또는 Edge**로 접속합니다.
   *(로컬 테스트: `python3 -m http.server 8080 --directory docs` 실행 후 `http://localhost:8080` 접속)*

---

## 갤러리에 새 제작 GIF 추가하기

1. 128×160 최적화 GIF 파일을 `docs/gifs/` 폴더에 넣습니다. (예: `docs/gifs/my-clip.gif`)
2. `docs/gifs/manifest.json`의 `gifs` 배열에 항목을 추가합니다:

```json
{
  "id": "my-clip",
  "title": "내 애니메이션",
  "description": "128×160 커스텀 클립",
  "file": "gifs/my-clip.gif",
  "width": 128,
  "height": 160,
  "sizeBytes": 420000,
  "tags": ["커스텀", "128x160"]
}
```

3. GitHub에 푸시하면 GitHub Pages의 **GIF 갤러리**에 자동으로 표시됩니다.

---

## PlatformIO 빌드 및 USB 펌웨어 업로드

```bash
# 1. 펌웨어 빌드
pio run

# 2. 보드 연결 후 USB 플래싱 (ESP32-C3 USB CDC)
pio run -t upload

# 3. 웹 플래셔(docs/firmware/)용 바이너리 갱신
cp .pio/build/esp32-c3-devkitm-1/firmware.bin docs/firmware/firmware.bin
```

---

## USB Web Serial 프로토콜 요약 (115200 bps / USB CDC)

모든 명령과 응답은 `@`로 시작하는 줄 단위 ASCII 프레임입니다.

| 명령 (Host → ESP32) | 응답 (ESP32 → Host) | 설명 |
|---|---|---|
| `@PING` | `@PONG` | 연결 확인 |
| `@INFO` | `@INFO {...json...}` | 펌웨어 버전, 화면 크기, GPIO1 밝기, LittleFS 용량, GIF 상태 조회 |
| `@BLK <0..100>` | `@BLK <pct> 0` | GPIO 1 PWM 밝기 실시간 미리보기 (NVS 미저장) |
| `@BLK <0..100> SAVE` | `@BLK <pct> 1` | GPIO 1 PWM 밝기 적용 및 NVS 영구 저장 |
| `@UPLOAD <size> <crc32_hex>` | `@READY 4096` → `@CHUNK <off> <len> <crc>` + raw → `@ACK <off>` → `@OK <size>` | CRC32 검증 청크 업로드 및 원자적 파일 교체 |
| `@DELETE` | `@OK deleted` | `/animation.gif` 삭제 및 USB 대기 화면 전환 |
| `@REBOOT` | `@OK rebooting` | ESP32-C3 재부팅 |

---

## ST7735 화면 밀림 / 색반전 튜닝 (`include/config.h`)

| 증상 | 수정할 상수 (`include/config.h`) | 권장 변경값 |
|---|---|---|
| 흰색 ↔ 검은색 반전 | `LCD_IPS` | `false` ↔ `true` 토글 |
| 빨간색 ↔ 파란색 뒤바뀜 | `LCD_BGR` | `false` ↔ `true` 토글 |
| 가장자리 1~2px 노이즈/밀림 | `LCD_COL_OFFSET1`, `LCD_ROW_OFFSET1` | Green Tab 기준 `2`, `1` 시도 |
| 화면 방향 회전 | `LCD_ROTATION` | `0`, `1`, `2`, `3` 중 선택 |
| SPI 노이즈 / 깨짐 | `LCD_SPI_FREQ` | `27000000UL` → `20000000UL` 또는 `16000000UL` |
