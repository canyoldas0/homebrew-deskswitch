#include "orchestrator.h"

#include <Preferences.h>
#include <WiFi.h>
#include <WiFiUdp.h>

#include "config.h"
#include "hub.h"

namespace {

// ---- plan ----------------------------------------------------------------------------------------

enum class StepType : uint8_t { Cmd, Ddc, KvmPulse, KvmVerify, Wol, Sync };

struct Step {
  explicit Step(StepType t = StepType::Cmd) : type(t) {}
  StepType type;
  Role role = Role::None;      // Cmd: agent; Ddc: preferred sender; KvmVerify: where the KVM should be
  Role fallback = Role::None;  // Ddc: second choice
  const char* op = nullptr;
  int monitor = -1;
  int value = -1;
  bool optional = false;       // skip silently if the agent is offline
  bool retried = false;        // KvmVerify: second pulse already sent
  String desc;
};

constexpr int MAX_STEPS = 16;
Step plan[MAX_STEPS];
int planLen = 0;
int planPos = 0;
bool stepStarted = false;
uint32_t stepDeadline = 0;
uint32_t pendingId = 0;
Role pendingRole = Role::None;

bool ddcFailed[2] = {false, false};  // per monitor in the current plan: don't disable it on the giver then

Preset queued = Preset::None;
bool queuedUsbToggle = false;
bool queuedSync = false;
Preset running = Preset::None;
bool runningUsbToggle = false;

View v;
Preferences prefs;
uint32_t kvmPulseEnd = 0;

void bump() {
  v.version++;
  hub::broadcastState(v);
}

void setError(const String& e) {
  Serial.printf("[orch] error: %s\n", e.c_str());
  v.error = e;
  bump();
}

const char* trRole(Role r) { return r == Role::Pc ? "PC" : r == Role::Mac ? "Mac" : "?"; }

// ---- observed state ------------------------------------------------------------------------------

Role observedOwner(int m) {
  const MonitorCfg& cfg = MONITORS[m];
  // a live read from a computer that has the display enabled beats a last-known value for a disabled one
  for (bool needEnabled : {true, false}) {
    for (Role r : {Role::Pc, Role::Mac}) {
      Agent* a = hub::agentFor(r);
      if (!a) continue;
      const DisplayStatus* d = a->display(cfg.serial);
      if (!d || d->input < 0 || (needEnabled && !d->enabled)) continue;
      if (d->input == cfg.inputPc) return Role::Pc;
      if (d->input == cfg.inputMac) return Role::Mac;
    }
  }
  return Role::None;
}

const DisplayStatus* reported(Role r, int m) {
  Agent* a = hub::agentFor(r);
  const DisplayStatus* d = a ? a->display(MONITORS[m].serial) : nullptr;
  return d && d->attached ? d : nullptr;
}

// The preset the desk is actually in, or None if it matches none of them (e.g. after a failed step).
Preset derivePreset() {
  Role own[2];
  for (int m = 0; m < 2; m++) {
    own[m] = m < MONITOR_COUNT ? observedOwner(m) : Role::None;
    if (own[m] == Role::None) own[m] = v.owner[m];
    if (own[m] == Role::None) return Preset::None;
  }
  const bool split = own[0] != own[1];
  // a split can only be confirmed when both computers report (the giver must have dropped the monitor)
  if (split && (!hub::agentFor(Role::Pc) || !hub::agentFor(Role::Mac))) return Preset::None;
  for (int m = 0; m < 2; m++) {
    const DisplayStatus* d = reported(own[m], m);  // the owner must show it on its desktop
    if (d && !d->enabled) return Preset::None;
    if (split) {  // and in a split, the other computer must have dropped it
      d = reported(otherRole(own[m]), m);
      if (d && d->enabled) return Preset::None;
    }
  }
  if (!split) return own[0] == Role::Pc ? Preset::AllPc : Preset::AllMac;
  return own[0] == Role::Mac ? Preset::SplitA : Preset::SplitB;
}

int observedInput(int m) {
  for (Role r : {Role::Pc, Role::Mac}) {
    Agent* a = hub::agentFor(r);
    const DisplayStatus* d = a ? a->display(MONITORS[m].serial) : nullptr;
    if (d && d->enabled && d->input >= 0) return d->input;
  }
  return -1;
}

Role observedUsb() {
  Agent* pc = hub::agentFor(Role::Pc);
  Agent* mac = hub::agentFor(Role::Mac);
  if (pc && pc->haveStatus && pc->kvmHere) return Role::Pc;
  if (mac && mac->haveStatus && mac->kvmHere) return Role::Mac;
  return Role::None;
}

void refreshObserved() {
  bool changed = false;
  for (int m = 0; m < MONITOR_COUNT && m < 2; m++) {
    Role o = observedOwner(m);
    if (o != Role::None && o != v.owner[m]) { v.owner[m] = o; changed = true; }
  }
  Role u = observedUsb();
  if (u != Role::None && u != v.usb) { v.usb = u; changed = true; }
  bool pc = hub::agentFor(Role::Pc) != nullptr, mac = hub::agentFor(Role::Mac) != nullptr;
  if (pc != v.pcOnline || mac != v.macOnline) { v.pcOnline = pc; v.macOnline = mac; changed = true; }
  if (!v.busy) {  // while a plan runs the selection stays put; it is re-derived from the final status
    Preset p = derivePreset();
    if (p != v.active) {
      Serial.printf("[orch] state matches: %s\n", presetId(p));
      v.active = p;
      changed = true;
    }
  }
  if (changed) bump();
}

// ---- planning ------------------------------------------------------------------------------------

void add(const Step& s) {
  if (planLen < MAX_STEPS) plan[planLen++] = s;
}

void planUsb(Role target) {
  if (target == Role::None) return;
  Role cur = observedUsb();
  if (cur == Role::None) cur = v.usb;
  if (cur == target) return;
  Step p{StepType::KvmPulse};
  p.desc = String("USB -> ") + trRole(target);
  add(p);
  Step verify{StepType::KvmVerify};
  verify.role = target;
  verify.desc = p.desc;
  add(verify);
}

// Ask every connected agent for a fresh status (with DDC reads) so the screen shows what really happened.
void planSync() {
  for (Role r : {Role::Pc, Role::Mac}) {
    Step s{StepType::Sync};
    s.role = r;
    s.desc = "Durum okunuyor";
    add(s);
  }
}

void planPreset(Preset preset) {
  planLen = planPos = 0;
  ddcFailed[0] = ddcFailed[1] = false;
  stepStarted = false;
  Role target[2];
  Role usb = Role::None;
  bool split = false;
  switch (preset) {
    case Preset::AllPc: target[0] = target[1] = usb = Role::Pc; break;
    case Preset::AllMac: target[0] = target[1] = usb = Role::Mac; break;
    case Preset::SplitA: target[0] = Role::Mac; target[1] = Role::Pc; split = true; break;
    case Preset::SplitB: target[0] = Role::Pc; target[1] = Role::Mac; split = true; break;
    default: return;
  }

  // wake the PC if it is needed and not connected (non-blocking: DDC can still be sent by the Mac)
  bool needPc = target[0] == Role::Pc || target[1] == Role::Pc || usb == Role::Pc;
  if (needPc && !hub::agentFor(Role::Pc)) {
    Step w{StepType::Wol};
    w.desc = "PC uyandırılıyor";
    add(w);
  }

  for (int m = 0; m < MONITOR_COUNT && m < 2; m++) {
    const MonitorCfg& cfg = MONITORS[m];
    Role to = target[m];
    Role from = observedOwner(m);
    if (from == Role::None) from = v.owner[m];

    Step en{StepType::Cmd};  // the new owner must have it on its desktop (no-op if already enabled)
    en.role = to;
    en.op = "display_enable";
    en.monitor = m;
    en.optional = true;
    en.desc = String(cfg.name) + " " + trRole(to) + "'de açılıyor";
    add(en);

    // Switch the input unless an agent has just confirmed it is already right. Our remembered owner can be
    // stale (a monitor can change input by itself, e.g. its auto-source scan), so don't trust from == to alone.
    const int want = to == Role::Pc ? cfg.inputPc : cfg.inputMac;
    if (from != to || observedInput(m) != want) {
      Step ddc{StepType::Ddc};
      ddc.role = from == Role::None ? otherRole(to) : from;  // the giver sends DDC; the taker is the fallback
      ddc.fallback = to;
      ddc.monitor = m;
      ddc.value = to == Role::Pc ? cfg.inputPc : cfg.inputMac;
      ddc.desc = String(cfg.name) + " -> " + trRole(to);
      add(ddc);
    }

    if (split) {  // the other computer drops this monitor from its desktop
      Step dis{StepType::Cmd};
      dis.role = otherRole(to);
      dis.op = "display_disable";
      dis.monitor = m;
      dis.optional = false;  // a split needs both computers: report it instead of silently leaving it enabled
      dis.desc = String(cfg.name) + " " + trRole(otherRole(to)) + "'de kapatılıyor";
      add(dis);
    }
  }
  planUsb(usb);
  planSync();
}

// ---- execution -----------------------------------------------------------------------------------

void sendWol() {
  const uint8_t mac[6] = PC_WOL_MAC;
  bool any = false;
  for (uint8_t b : mac) any |= b != 0;
  if (!any || WiFi.status() != WL_CONNECTED) return;
  uint8_t pkt[102];
  memset(pkt, 0xFF, 6);
  for (int i = 0; i < 16; i++) memcpy(pkt + 6 + i * 6, mac, 6);
  WiFiUDP udp;
  for (IPAddress ip : {WiFi.broadcastIP(), IPAddress(255, 255, 255, 255)}) {
    udp.beginPacket(ip, 9);
    udp.write(pkt, sizeof(pkt));
    udp.endPacket();
  }
  Serial.println("[orch] Wake-on-LAN sent");
}

void kvmPulse() {
  digitalWrite(KVM_PIN, KVM_ACTIVE_HIGH ? HIGH : LOW);
  kvmPulseEnd = millis() + KVM_PULSE_MS;
  if (!kvmPulseEnd) kvmPulseEnd = 1;
}

void finishPlan() {
  Serial.printf("[orch] done %s\n", presetId(running));
  prefs.putUChar("usb", (uint8_t)v.usb);
  running = Preset::None;
  runningUsbToggle = false;
  planLen = planPos = 0;
  v.busy = false;
  v.step = "";
  v.active = derivePreset();  // selected = what the agents report, not what was requested
  Serial.printf("[orch] state matches: %s\n", presetId(v.active));
  bump();
}

void nextStep() {
  planPos++;
  stepStarted = false;
  pendingId = 0;
}

void startStep(Step& s) {
  stepStarted = true;
  v.step = s.desc;
  bump();
  Serial.printf("[orch] step %d/%d: %s\n", planPos + 1, planLen, s.desc.c_str());
  switch (s.type) {
    case StepType::Wol:
      sendWol();
      nextStep();
      return;
    case StepType::KvmPulse:
      kvmPulse();
      v.usb = otherRole(v.usb);  // best guess until an agent confirms
      nextStep();
      return;
    case StepType::KvmVerify:
      stepDeadline = millis() + KVM_VERIFY_MS;
      return;
    case StepType::Sync:
      pendingRole = s.role;
      pendingId = hub::sendCmd(s.role, "get_status");
      if (!pendingId) nextStep();  // agent offline
      else stepDeadline = millis() + SYNC_TIMEOUT_MS;
      return;
    case StepType::Cmd: {
      const char* serial = MONITORS[s.monitor].serial;
      Agent* a = hub::agentFor(s.role);
      if (!strcmp(s.op, "display_disable") && ddcFailed[s.monitor]) {
        Serial.println("[orch] input switch failed: keeping the display enabled");
        nextStep();
        return;
      }
      // Send even if the agent doesn't list the display: a Mac drops a display it disabled from its list, and
      // display_enable is exactly what brings it back. An unknown display answers display_not_found.
      if (!a) {
        if (!s.optional) setError(String(trRole(s.role)) + " bağlı değil: " + s.desc);
        nextStep();
        return;
      }
      pendingRole = s.role;
      pendingId = hub::sendCmd(s.role, s.op, serial);
      stepDeadline = millis() + CMD_TIMEOUT_MS;
      return;
    }
    case StepType::Ddc: {
      Role who = hub::agentFor(s.role) ? s.role : hub::agentFor(s.fallback) ? s.fallback : Role::None;
      if (who == Role::None) {
        ddcFailed[s.monitor] = true;
        setError(String("DDC gönderecek bilgisayar yok: ") + s.desc);
        nextStep();
        return;
      }
      pendingRole = who;
      pendingId = hub::sendCmd(who, "set_input", MONITORS[s.monitor].serial, s.value);
      stepDeadline = millis() + CMD_TIMEOUT_MS;
      return;
    }
  }
}

void tickStep() {
  Step& s = plan[planPos];
  if (!stepStarted) {
    startStep(s);
    return;
  }
  if (s.type == StepType::KvmVerify) {
    Agent* a = hub::agentFor(s.role);
    Agent* other = hub::agentFor(otherRole(s.role));
    bool here = a && a->kvmHere;
    bool unverifiable = !a && !other;
    if (here || unverifiable) {
      v.usb = s.role;
      nextStep();
    } else if ((int32_t)(millis() - stepDeadline) > 0) {
      if (!s.retried) {
        s.retried = true;  // one more press (the KVM may have been mid-boot or we guessed its state wrong)
        kvmPulse();
        stepDeadline = millis() + KVM_VERIFY_MS;
      } else {
        setError(String("USB doğrulanamadı: ") + s.desc);
        nextStep();
      }
    }
    return;
  }
  if (pendingId && (int32_t)(millis() - stepDeadline) > 0) {
    if (s.type == StepType::Sync) {  // not an error: the selection just uses what we already know
      nextStep();
      return;
    }
    if (s.type == StepType::Ddc) ddcFailed[s.monitor] = true;
    setError(String("Zaman aşımı: ") + s.desc);
    nextStep();
  }
}

void startNext() {
  if (queued != Preset::None) {
    running = queued;
    queued = Preset::None;
    planPreset(running);
  } else if (queuedUsbToggle) {
    queuedUsbToggle = false;
    runningUsbToggle = true;
    planLen = planPos = 0;
    stepStarted = false;
    Role cur = observedUsb();
    if (cur == Role::None) cur = v.usb;
    planUsb(cur == Role::Pc ? Role::Mac : Role::Pc);
    planSync();
  } else if (queuedSync) {  // the refresh button: just re-read both computers
    queuedSync = false;
    planLen = planPos = 0;
    stepStarted = false;
    planSync();
  } else {
    return;
  }
  v.busy = true;
  v.error = "";
  Serial.printf("[orch] start %s: %d steps\n", runningUsbToggle ? "usb_toggle" : presetId(running), planLen);
  bump();
  if (planLen == 0) finishPlan();
}

}  // namespace

// ---- hub hooks -----------------------------------------------------------------------------------

namespace hub {

void onResult(uint32_t id, bool ok, const char* error, const char* detail) {
  if (!pendingId || id != pendingId) return;
  Step& s = plan[planPos];
  if (s.type == StepType::Sync) {
    nextStep();
    return;
  }
  if (ok) {
    if (s.type == StepType::Ddc) {
      v.owner[s.monitor] = s.fallback;  // fallback == new owner
      prefs.putUChar(s.monitor == 0 ? "own0" : "own1", (uint8_t)s.fallback);
    }
  } else {
    if (s.type == StepType::Ddc) ddcFailed[s.monitor] = true;
    if (s.optional && !strcmp(error, "display_not_found")) {  // e.g. enable on a computer that never saw it
      Serial.printf("[orch] %s: display not on that computer, skipped\n", s.desc.c_str());
      nextStep();
      return;
    }
    setError(s.desc + ": " + error + (strlen(detail) ? String(" (") + detail + ")" : String("")));
  }
  nextStep();
}

void onEvent(const char* action, const char* preset) {
  if (!strcmp(action, "preset")) orch::requestPreset(presetFromId(preset));
  else if (!strcmp(action, "usb_toggle")) orch::requestUsbToggle();
}

void onAgentsChanged() {
  refreshObserved();
  v.network = WiFi.status() == WL_CONNECTED ? WiFi.localIP().toString() : String(strlen(WIFI_SSID) ? "Wi-Fi bağlanıyor" : "Wi-Fi ayarı yok");
  v.version++;
}

}  // namespace hub

// ---- public --------------------------------------------------------------------------------------

namespace orch {

void begin() {
  pinMode(KVM_PIN, OUTPUT);
  digitalWrite(KVM_PIN, KVM_ACTIVE_HIGH ? LOW : HIGH);
  prefs.begin("deskswitch", false);
  v.owner[0] = (Role)prefs.getUChar("own0", 0);
  v.owner[1] = (Role)prefs.getUChar("own1", 0);
  v.usb = (Role)prefs.getUChar("usb", 0);
  v.network = strlen(WIFI_SSID) ? "Wi-Fi bağlanıyor" : "Wi-Fi ayarı yok";
  v.active = derivePreset();  // from the remembered owners until the agents report
}

void loop() {
  if (kvmPulseEnd && (int32_t)(millis() - kvmPulseEnd) >= 0) {
    digitalWrite(KVM_PIN, KVM_ACTIVE_HIGH ? LOW : HIGH);
    kvmPulseEnd = 0;
  }
  if (kvmPulseEnd) return;  // never start a step while the button is held
  if (planPos < planLen) tickStep();
  // the last step may also complete in hub::onResult, outside this loop
  if (v.busy && planPos >= planLen) finishPlan();
  else if (!v.busy) startNext();
}

void requestPreset(Preset p) {
  if (p == Preset::None) return;
  queued = p;  // last request wins; picked up when the current plan finishes
  queuedUsbToggle = false;
}

void requestUsbToggle() {
  if (queued == Preset::None) queuedUsbToggle = true;
}

void requestSync() {
  if (!v.busy) queuedSync = true;  // a running plan ends with a sync anyway
}

const View& view() { return v; }

}  // namespace orch
