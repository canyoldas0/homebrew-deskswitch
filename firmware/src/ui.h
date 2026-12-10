#pragma once
#include "model.h"

namespace ui {
void begin();               // build the screen (after board::begin)
void update(const View& v); // refresh labels/colours
}  // namespace ui
