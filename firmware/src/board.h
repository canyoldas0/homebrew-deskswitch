#pragma once
// CrowPanel ESP32 Display 7.0" v3.0: RGB panel + GT911 touch (via LovyanGFX) and LVGL glue.
#include <lvgl.h>

namespace board {
void begin();          // display, touch, backlight, LVGL driver registration
void setBrightness(uint8_t level);
}  // namespace board
