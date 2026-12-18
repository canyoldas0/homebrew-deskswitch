#pragma once
// Desk layout. Serials and input codes were verified on the real hardware (see "Desk Switch Controller â€” Plan.md").

#define DS_HOSTNAME "deskswitch"   // -> ws://deskswitch.local/ws
#define DS_WS_PORT 80

// 1 = panel mounted upside down: rotate the picture and the touch coordinates by 180 degrees.
// Off: the panel looks better from above in its normal orientation (viewing angle).
#define DISPLAY_ROTATE_180 0

// KVM front-panel button, driven through an optocoupler (PC817: GPIO -> 330R -> LED, transistor across the button).
#define KVM_PIN 38                 // CrowPanel 7" GPIO_D header â€” verify on the board
#define KVM_ACTIVE_HIGH 1
#define KVM_PULSE_MS 150
#define KVM_VERIFY_MS 4000         // wait this long for an agent to report the KVM devices

#define AGENT_TIMEOUT_MS 15000     // no message for this long -> agent offline
#define CMD_TIMEOUT_MS 20000       // set_input waits up to 12 s on the agent side
#define SYNC_TIMEOUT_MS 5000       // get_status at the end of a plan

struct MonitorCfg {
  const char* key;     // "main" / "side"
  const char* name;
  const char* serial;  // EDID serial: the key shared with the agents
  int inputPc;         // VCP 0x60 value
  int inputMac;
};

static const MonitorCfg MONITORS[] = {
    {"main", "ASUS PG32UCDP", "S7LMQS054402", 15, 26},
    {"side", "Gigabyte M27Q X", "22210B010697", 15, 17},
};
static constexpr int MONITOR_COUNT = sizeof(MONITORS) / sizeof(MONITORS[0]);

#if __has_include("secrets.h")
#include "secrets.h"
#else
#include "secrets.example.h"
#endif
