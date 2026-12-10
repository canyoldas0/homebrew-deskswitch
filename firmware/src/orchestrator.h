#pragma once
// Preset logic (protocol/PROTOCOL.md "Preset'ler ve orkestrasyon"). Non-blocking: call loop() often.
#include "model.h"

namespace orch {

void begin();
void loop();
void requestPreset(Preset p);
void requestUsbToggle();
const View& view();

}  // namespace orch
