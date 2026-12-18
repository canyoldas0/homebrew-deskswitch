// Pin map and timings follow Elecrow's CrowPanel 7.0" examples. UNVERIFIED on the real board — see firmware/README.md.
#include "board.h"

#include "config.h"

#include <Arduino.h>
#include <Wire.h>

#include <algorithm>
#define LGFX_USE_V1
#include <LovyanGFX.hpp>
#include <lgfx/v1/platforms/esp32s3/Bus_RGB.hpp>
#include <lgfx/v1/platforms/esp32s3/Panel_RGB.hpp>

namespace {

constexpr int kWidth = 800;
constexpr int kHeight = 480;
constexpr int kI2cSda = 19;
constexpr int kI2cScl = 20;
constexpr uint8_t kPca9557Addr = 0x18;  // v3.0: IO expander driving GT911 RST (IO0) / INT (IO1)

class LGFX : public lgfx::LGFX_Device {
 public:
  lgfx::Bus_RGB bus;
  lgfx::Panel_RGB panel;
  lgfx::Light_PWM light;

  LGFX() {
    {
      auto cfg = panel.config();
      cfg.memory_width = kWidth;
      cfg.memory_height = kHeight;
      cfg.panel_width = kWidth;
      cfg.panel_height = kHeight;
      cfg.offset_x = 0;
      cfg.offset_y = 0;
      panel.config(cfg);
    }
    {
      auto cfg = panel.config_detail();
      cfg.use_psram = 1;
      panel.config_detail(cfg);
    }
    {
      auto cfg = bus.config();
      cfg.panel = &panel;
      cfg.pin_d0 = GPIO_NUM_15;   // B0
      cfg.pin_d1 = GPIO_NUM_7;    // B1
      cfg.pin_d2 = GPIO_NUM_6;    // B2
      cfg.pin_d3 = GPIO_NUM_5;    // B3
      cfg.pin_d4 = GPIO_NUM_4;    // B4
      cfg.pin_d5 = GPIO_NUM_9;    // G0
      cfg.pin_d6 = GPIO_NUM_46;   // G1
      cfg.pin_d7 = GPIO_NUM_3;    // G2
      cfg.pin_d8 = GPIO_NUM_8;    // G3
      cfg.pin_d9 = GPIO_NUM_16;   // G4
      cfg.pin_d10 = GPIO_NUM_1;   // G5
      cfg.pin_d11 = GPIO_NUM_14;  // R0
      cfg.pin_d12 = GPIO_NUM_21;  // R1
      cfg.pin_d13 = GPIO_NUM_47;  // R2
      cfg.pin_d14 = GPIO_NUM_48;  // R3
      cfg.pin_d15 = GPIO_NUM_45;  // R4
      cfg.pin_henable = GPIO_NUM_41;
      cfg.pin_vsync = GPIO_NUM_40;
      cfg.pin_hsync = GPIO_NUM_39;
      cfg.pin_pclk = GPIO_NUM_0;
      cfg.freq_write = 15000000;
      cfg.hsync_polarity = 0;
      cfg.hsync_front_porch = 40;
      cfg.hsync_pulse_width = 48;
      cfg.hsync_back_porch = 40;
      cfg.vsync_polarity = 0;
      cfg.vsync_front_porch = 1;
      cfg.vsync_pulse_width = 31;
      cfg.vsync_back_porch = 13;
      cfg.pclk_active_neg = 1;
      cfg.de_idle_high = 0;
      cfg.pclk_idle_high = 0;
      bus.config(cfg);
    }
    panel.setBus(&bus);
    {
      auto cfg = light.config();
      cfg.pin_bl = GPIO_NUM_2;
      light.config(cfg);
    }
    panel.light(&light);
    // touch: read directly over Arduino Wire (LovyanGFX's GT911 driver got no data on this board)
    setPanel(&panel);
  }
};

LGFX tft;
lv_disp_draw_buf_t drawBuf;
lv_disp_drv_t dispDrv;
lv_indev_drv_t indevDrv;

void pcaWrite(uint8_t reg, uint8_t val) {
  Wire.beginTransmission(kPca9557Addr);
  Wire.write(reg);
  Wire.write(val);
  Wire.endTransmission();
}

// v3.0 boards reset the GT911 through a PCA9557 (IO0 = RST, IO1 = INT). INT low during reset -> address 0x5D.
void resetTouchViaExpander() {
  Wire.begin(kI2cSda, kI2cScl);
  Wire.beginTransmission(kPca9557Addr);
  if (Wire.endTransmission() != 0) {
    Serial.println("[board] no PCA9557 at 0x18 (pre-v3 board?) - skipping touch reset");
    return;
  }
  pcaWrite(0x02, 0x00);  // polarity: normal
  pcaWrite(0x01, 0x00);  // outputs low (RST, INT)
  pcaWrite(0x03, 0xFC);  // IO0, IO1 outputs
  delay(20);
  pcaWrite(0x01, 0x01);  // release RST, INT still low
  delay(100);
  pcaWrite(0x03, 0xFE);  // IO1 (INT) back to input
  delay(50);
  Serial.println("[board] GT911 reset via PCA9557");
}

// ---- GT911 over Wire ----------------------------------------------------------------------------

uint8_t gtAddr = 0;

bool gtRead(uint16_t reg, uint8_t* buf, uint8_t len) {
  Wire.beginTransmission(gtAddr);
  Wire.write(reg >> 8);
  Wire.write(reg & 0xFF);
  if (Wire.endTransmission(false) != 0) return false;
  if (Wire.requestFrom(gtAddr, len) != len) return false;
  for (uint8_t i = 0; i < len; i++) buf[i] = Wire.read();
  return true;
}

void gtWrite(uint16_t reg, uint8_t val) {
  Wire.beginTransmission(gtAddr);
  Wire.write(reg >> 8);
  Wire.write(reg & 0xFF);
  Wire.write(val);
  Wire.endTransmission();
}

void gtBegin() {
  for (uint8_t addr : {0x5D, 0x14}) {
    gtAddr = addr;
    uint8_t id[4] = {0};
    if (gtRead(0x8140, id, 4) && id[0] == '9') {
      uint8_t res[4];
      gtRead(0x8048, res, 4);  // configured x/y resolution
      Serial.printf("[board] GT911 at 0x%02X, %ux%u\n", addr, res[0] | (res[1] << 8), res[2] | (res[3] << 8));
      return;
    }
  }
  gtAddr = 0;
  Serial.println("[board] GT911 not found");
}

bool gtTouch(uint16_t* x, uint16_t* y) {
  static bool last = false;
  static uint16_t lx, ly;
  static uint32_t lastPoll = 0;
  if (!gtAddr) return false;
  if (millis() - lastPoll < 15) {  // the controller updates at ~100 Hz; don't hammer the bus
    *x = lx; *y = ly;
    return last;
  }
  lastPoll = millis();
  uint8_t status;
  if (!gtRead(0x814E, &status, 1)) return last = false;
  if (!(status & 0x80)) {  // no new data: keep the previous state
    *x = lx; *y = ly;
    return last;
  }
  uint8_t n = status & 0x0F;
  if (n > 0) {
    uint8_t p[4];
    if (gtRead(0x8150, p, 4)) {
      lx = min<uint16_t>(p[0] | (p[1] << 8), kWidth - 1);
      ly = min<uint16_t>(p[2] | (p[3] << 8), kHeight - 1);
    }
  }
  gtWrite(0x814E, 0);
  last = n > 0;
  *x = lx; *y = ly;
  return last;
}

void flush(lv_disp_drv_t* drv, const lv_area_t* area, lv_color_t* px) {
  const int w = area->x2 - area->x1 + 1;
  const int h = area->y2 - area->y1 + 1;
  int x = area->x1, y = area->y1;
#if DISPLAY_ROTATE_180
  // 180 degrees: reversing the block's pixels rotates it; it lands at the mirrored position
  std::reverse(px, px + w * h);
  x = kWidth - 1 - area->x2;
  y = kHeight - 1 - area->y2;
#endif
  tft.pushImageDMA(x, y, w, h, reinterpret_cast<lgfx::rgb565_t*>(&px->full));
  lv_disp_flush_ready(drv);
}

void readTouch(lv_indev_drv_t*, lv_indev_data_t* data) {
  uint16_t x, y;
  static bool wasDown = false;
  if (gtTouch(&x, &y)) {
    data->state = LV_INDEV_STATE_PR;
#if DISPLAY_ROTATE_180
    x = kWidth - 1 - x;
    y = kHeight - 1 - y;
#endif
    data->point.x = x;
    data->point.y = y;
    if (!wasDown) Serial.printf("[touch] down %u,%u\n", x, y);
    wasDown = true;
  } else {
    wasDown = false;
    data->state = LV_INDEV_STATE_REL;
  }
}

}  // namespace

namespace board {

void begin() {
  resetTouchViaExpander();  // leaves Wire running (port 0, SDA 19 / SCL 20)
  gtBegin();  // default 100 kHz: 400 kHz timed out on this board
  tft.begin();
  tft.fillScreen(TFT_BLACK);
  tft.setBrightness(255);

  lv_init();
  const size_t bufPx = kWidth * 60;  // 60 lines, internal RAM
  auto* buf = static_cast<lv_color_t*>(heap_caps_malloc(bufPx * sizeof(lv_color_t), MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT));
  if (!buf) buf = static_cast<lv_color_t*>(ps_malloc(bufPx * sizeof(lv_color_t)));
  lv_disp_draw_buf_init(&drawBuf, buf, nullptr, bufPx);

  lv_disp_drv_init(&dispDrv);
  dispDrv.hor_res = kWidth;
  dispDrv.ver_res = kHeight;
  dispDrv.flush_cb = flush;
  dispDrv.draw_buf = &drawBuf;
  lv_disp_drv_register(&dispDrv);

  lv_indev_drv_init(&indevDrv);
  indevDrv.type = LV_INDEV_TYPE_POINTER;
  indevDrv.read_cb = readTouch;
  lv_indev_drv_register(&indevDrv);
}

void setBrightness(uint8_t level) { tft.setBrightness(level); }

}  // namespace board
