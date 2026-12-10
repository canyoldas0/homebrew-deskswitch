#pragma once
#include <Arduino.h>

enum class Role : uint8_t { None, Pc, Mac };
enum class Preset : uint8_t { None, AllPc, AllMac, SplitA, SplitB };

inline const char* roleName(Role r) { return r == Role::Pc ? "pc" : r == Role::Mac ? "mac" : "none"; }
inline Role otherRole(Role r) { return r == Role::Pc ? Role::Mac : r == Role::Mac ? Role::Pc : Role::None; }

inline const char* presetId(Preset p) {
  switch (p) {
    case Preset::AllPc: return "all_pc";
    case Preset::AllMac: return "all_mac";
    case Preset::SplitA: return "split_a";
    case Preset::SplitB: return "split_b";
    default: return "none";
  }
}
inline Preset presetFromId(const char* s) {
  if (!s) return Preset::None;
  if (!strcmp(s, "all_pc")) return Preset::AllPc;
  if (!strcmp(s, "all_mac")) return Preset::AllMac;
  if (!strcmp(s, "split_a")) return Preset::SplitA;
  if (!strcmp(s, "split_b")) return Preset::SplitB;
  return Preset::None;
}

struct DisplayStatus {
  String serial;
  bool attached = false;
  bool enabled = false;
  int input = -1;  // -1 = unknown
};

constexpr int MAX_DISPLAYS = 4;

struct Agent {
  bool used = false;
  uint8_t client = 0;
  String agentId, host, os;
  Role role = Role::None;  // assigned by the hub; None = standby
  uint32_t lastSeen = 0;
  uint32_t helloAt = 0;
  bool haveStatus = false;
  DisplayStatus displays[MAX_DISPLAYS];
  uint8_t nDisplays = 0;
  bool kvmHere = false;

  const DisplayStatus* display(const char* serial) const {
    for (int i = 0; i < nDisplays; i++)
      if (displays[i].serial == serial) return &displays[i];
    return nullptr;
  }
};

// What the UI shows.
struct View {
  Preset active = Preset::None;
  Role owner[2] = {Role::None, Role::None};  // main, side
  Role usb = Role::None;
  bool busy = false;
  bool pcOnline = false, macOnline = false;
  String step;      // current step description while busy
  String error;     // last error, empty if none
  String network;   // IP / Wi-Fi state
  uint32_t version = 0;  // bumps on every change
};
