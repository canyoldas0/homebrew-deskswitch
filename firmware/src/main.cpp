// DeskSwitch panel: WebSocket hub for the PC/Mac agents + touch UI for presets.
#include <Arduino.h>
#include <lvgl.h>

#include "board.h"
#include "hub.h"
#include "orchestrator.h"
#include "ui.h"

static uint32_t shownVersion = UINT32_MAX;

void setup() {
  Serial.begin(115200);
  Serial.println("\n[main] DeskSwitch panel starting");
  board::begin();
  orch::begin();
  ui::begin();
  hub::begin();
}

void loop() {
  hub::loop();
  orch::loop();
  const View& v = orch::view();
  if (v.version != shownVersion) {
    shownVersion = v.version;
    ui::update(v);
  }
  lv_timer_handler();
  delay(2);
}
