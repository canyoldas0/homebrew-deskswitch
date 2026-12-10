#include "ui.h"

#include <lvgl.h>

#include "orchestrator.h"

extern "C" {
extern const lv_font_t font_tr_18;
extern const lv_font_t font_tr_24;
extern const lv_font_t font_tr_32;
}

namespace {

const lv_color_t kBg = lv_color_hex(0x0B1220);
const lv_color_t kCard = lv_color_hex(0x162033);
const lv_color_t kCardActive = lv_color_hex(0x1E3A2F);
const lv_color_t kText = lv_color_hex(0xE5E7EB);
const lv_color_t kMuted = lv_color_hex(0x8B95A7);
const lv_color_t kAccent = lv_color_hex(0x2FBF71);
const lv_color_t kPc = lv_color_hex(0x3B82F6);
const lv_color_t kMac = lv_color_hex(0xF59E0B);
const lv_color_t kError = lv_color_hex(0xEF4444);

struct PresetBtn {
  Preset preset;
  const char* title;
  const char* subtitle;
  lv_obj_t* obj;
};

PresetBtn presets[] = {
    {Preset::AllPc, "Hepsi PC", "İki ekran ve USB: PC", nullptr},
    {Preset::AllMac, "Hepsi Mac", "İki ekran ve USB: Mac", nullptr},
    {Preset::SplitA, "Bölünmüş A", "Ana: Mac · Yan: PC", nullptr},
    {Preset::SplitB, "Bölünmüş B", "Ana: PC · Yan: Mac", nullptr},
};

lv_obj_t* chipPc;
lv_obj_t* chipMac;
lv_obj_t* netLabel;
lv_obj_t* usbBtn;
lv_obj_t* usbOwner;
lv_obj_t* monMain;
lv_obj_t* monSide;
lv_obj_t* statusLabel;
lv_obj_t* spinner;

lv_color_t roleColor(Role r) { return r == Role::Pc ? kPc : r == Role::Mac ? kMac : kMuted; }
const char* roleText(Role r) { return r == Role::Pc ? "PC" : r == Role::Mac ? "Mac" : "?"; }

lv_obj_t* card(lv_obj_t* parent, int x, int y, int w, int h) {
  lv_obj_t* o = lv_obj_create(parent);
  lv_obj_remove_style_all(o);
  lv_obj_set_pos(o, x, y);
  lv_obj_set_size(o, w, h);
  lv_obj_set_style_bg_color(o, kCard, 0);
  lv_obj_set_style_bg_opa(o, LV_OPA_COVER, 0);
  lv_obj_set_style_radius(o, 16, 0);
  lv_obj_set_style_border_width(o, 3, 0);
  lv_obj_set_style_border_color(o, kCard, 0);
  lv_obj_set_style_pad_all(o, 16, 0);
  lv_obj_clear_flag(o, LV_OBJ_FLAG_SCROLLABLE);
  return o;
}

lv_obj_t* label(lv_obj_t* parent, const lv_font_t* font, lv_color_t color, const char* text) {
  lv_obj_t* l = lv_label_create(parent);
  lv_obj_set_style_text_font(l, font, 0);
  lv_obj_set_style_text_color(l, color, 0);
  lv_label_set_text(l, text);
  return l;
}

lv_obj_t* chip(lv_obj_t* parent, const char* text) {
  lv_obj_t* l = label(parent, &font_tr_18, kText, text);
  lv_obj_set_style_bg_opa(l, LV_OPA_COVER, 0);
  lv_obj_set_style_bg_color(l, kCard, 0);
  lv_obj_set_style_radius(l, 14, 0);
  lv_obj_set_style_pad_hor(l, 12, 0);
  lv_obj_set_style_pad_ver(l, 4, 0);
  return l;
}

void pressFeedback(lv_obj_t* o) {
  lv_obj_set_style_transform_zoom(o, 245, LV_STATE_PRESSED);
  lv_obj_set_style_bg_color(o, lv_color_hex(0x22304A), LV_STATE_PRESSED);
}

void onPreset(lv_event_t* e) {
  auto* p = static_cast<PresetBtn*>(lv_event_get_user_data(e));
  Serial.printf("[ui] preset %s pressed\n", p->title);
  orch::requestPreset(p->preset);
}

void onUsb(lv_event_t*) { orch::requestUsbToggle(); }

void onRefresh(lv_event_t*) {
  Serial.println("[ui] refresh pressed");
  orch::requestSync();
}

void onRefreshLong(lv_event_t*) {  // long press: restart the panel (all agents reconnect)
  Serial.println("[ui] refresh long-pressed: restarting");
  lv_label_set_text(statusLabel, "Panel yeniden başlatılıyor…");
  lv_refr_now(nullptr);
  delay(300);
  ESP.restart();
}

}  // namespace

namespace ui {

void begin() {
  lv_obj_t* scr = lv_scr_act();
  lv_obj_set_style_bg_color(scr, kBg, 0);
  lv_obj_clear_flag(scr, LV_OBJ_FLAG_SCROLLABLE);

  // header
  lv_obj_t* title = label(scr, &font_tr_24, kText, "DeskSwitch");
  lv_obj_set_pos(title, 20, 14);
  chipPc = chip(scr, "PC");
  chipMac = chip(scr, "Mac");
  lv_obj_align(chipMac, LV_ALIGN_TOP_RIGHT, -20, 14);
  lv_obj_align_to(chipPc, chipMac, LV_ALIGN_OUT_LEFT_MID, -8, 0);
  netLabel = label(scr, &font_tr_18, kMuted, "");
  lv_obj_align(netLabel, LV_ALIGN_TOP_MID, 40, 18);

  // presets 2x2
  const int gx = 16, gy = 64, bw = 268, bh = 160, gap = 12;
  for (int i = 0; i < 4; i++) {
    PresetBtn& p = presets[i];
    p.obj = card(scr, gx + (i % 2) * (bw + gap), gy + (i / 2) * (bh + gap), bw, bh);
    lv_obj_add_flag(p.obj, LV_OBJ_FLAG_CLICKABLE);
    pressFeedback(p.obj);
    lv_obj_add_event_cb(p.obj, onPreset, LV_EVENT_CLICKED, &p);
    lv_obj_t* t = label(p.obj, &font_tr_32, kText, p.title);
    lv_obj_align(t, LV_ALIGN_TOP_LEFT, 0, 8);
    lv_obj_t* s = label(p.obj, &font_tr_18, kMuted, p.subtitle);
    lv_obj_align(s, LV_ALIGN_BOTTOM_LEFT, 0, -4);
  }

  // right column: USB + monitor owners
  const int rx = gx + 2 * bw + gap + 12, rw = 800 - rx - 16;
  usbBtn = card(scr, rx, gy, rw, bh);
  lv_obj_add_flag(usbBtn, LV_OBJ_FLAG_CLICKABLE);
  pressFeedback(usbBtn);
  lv_obj_add_event_cb(usbBtn, onUsb, LV_EVENT_CLICKED, nullptr);
  lv_obj_t* usbTitle = label(usbBtn, &font_tr_32, kText, LV_SYMBOL_USB " USB");
  lv_obj_set_style_text_font(usbTitle, &font_tr_24, 0);
  lv_obj_align(usbTitle, LV_ALIGN_TOP_LEFT, 0, 4);
  usbOwner = label(usbBtn, &font_tr_32, kText, "?");
  lv_obj_align(usbOwner, LV_ALIGN_LEFT_MID, 0, 8);
  lv_obj_t* usbHint = label(usbBtn, &font_tr_18, kMuted, "Dokun: değiştir");
  lv_obj_align(usbHint, LV_ALIGN_BOTTOM_LEFT, 0, -4);

  lv_obj_t* mon = card(scr, rx, gy + bh + gap, rw, bh);
  label(mon, &font_tr_18, kMuted, "Ana ekran");
  monMain = label(mon, &font_tr_24, kText, "?");
  lv_obj_align(monMain, LV_ALIGN_TOP_LEFT, 0, 24);
  lv_obj_t* sideTitle = label(mon, &font_tr_18, kMuted, "Yan ekran");
  lv_obj_align(sideTitle, LV_ALIGN_TOP_LEFT, 0, 66);
  monSide = label(mon, &font_tr_24, kText, "?");
  lv_obj_align(monSide, LV_ALIGN_TOP_LEFT, 0, 90);

  // footer status
  spinner = lv_spinner_create(scr, 1000, 60);
  lv_obj_set_size(spinner, 32, 32);
  lv_obj_set_pos(spinner, 20, 424);
  lv_obj_set_style_arc_width(spinner, 4, LV_PART_MAIN);
  lv_obj_set_style_arc_width(spinner, 4, LV_PART_INDICATOR);
  lv_obj_set_style_arc_color(spinner, kAccent, LV_PART_INDICATOR);
  lv_obj_add_flag(spinner, LV_OBJ_FLAG_HIDDEN);
  statusLabel = label(scr, &font_tr_24, kMuted, "Hazır");
  lv_obj_set_width(statusLabel, 610);
  lv_label_set_long_mode(statusLabel, LV_LABEL_LONG_DOT);
  lv_obj_set_pos(statusLabel, 64, 426);

  // refresh: tap = re-read both computers, long press = restart the panel
  lv_obj_t* refresh = card(scr, 800 - 16 - 96, 412, 96, 56);
  lv_obj_set_style_pad_all(refresh, 0, 0);
  lv_obj_add_flag(refresh, LV_OBJ_FLAG_CLICKABLE);
  pressFeedback(refresh);
  lv_obj_add_event_cb(refresh, onRefresh, LV_EVENT_SHORT_CLICKED, nullptr);
  lv_obj_add_event_cb(refresh, onRefreshLong, LV_EVENT_LONG_PRESSED, nullptr);
  lv_obj_t* refreshIcon = label(refresh, &font_tr_24, kText, LV_SYMBOL_REFRESH);
  lv_obj_center(refreshIcon);
}

void update(const View& v) {
  for (auto& p : presets) {
    bool on = p.preset == v.active;
    lv_obj_set_style_border_color(p.obj, on ? kAccent : kCard, 0);
    lv_obj_set_style_bg_color(p.obj, on ? kCardActive : kCard, 0);
  }
  lv_obj_set_style_text_color(chipPc, v.pcOnline ? kBg : kMuted, 0);
  lv_obj_set_style_bg_color(chipPc, v.pcOnline ? kPc : kCard, 0);
  lv_obj_set_style_text_color(chipMac, v.macOnline ? kBg : kMuted, 0);
  lv_obj_set_style_bg_color(chipMac, v.macOnline ? kMac : kCard, 0);
  lv_obj_align_to(chipPc, chipMac, LV_ALIGN_OUT_LEFT_MID, -8, 0);
  lv_label_set_text(netLabel, v.network.c_str());

  lv_label_set_text(usbOwner, roleText(v.usb));
  lv_obj_set_style_text_color(usbOwner, roleColor(v.usb), 0);
  lv_label_set_text(monMain, roleText(v.owner[0]));
  lv_obj_set_style_text_color(monMain, roleColor(v.owner[0]), 0);
  lv_label_set_text(monSide, roleText(v.owner[1]));
  lv_obj_set_style_text_color(monSide, roleColor(v.owner[1]), 0);

  if (v.busy) {
    lv_obj_clear_flag(spinner, LV_OBJ_FLAG_HIDDEN);
    lv_label_set_text(statusLabel, v.step.length() ? v.step.c_str() : "Uygulanıyor…");
    lv_obj_set_style_text_color(statusLabel, kText, 0);
  } else {
    lv_obj_add_flag(spinner, LV_OBJ_FLAG_HIDDEN);
    lv_label_set_text(statusLabel, v.error.length() ? v.error.c_str() : "Hazır");
    lv_obj_set_style_text_color(statusLabel, v.error.length() ? kError : kMuted, 0);
  }
}

}  // namespace ui
