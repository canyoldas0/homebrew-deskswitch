#pragma once
// WebSocket server + agent registry (protocol/PROTOCOL.md).
#include "model.h"

namespace hub {

void begin();
void loop();

Agent* agentFor(Role r);  // online agent holding that role, or nullptr
// Sends a cmd to the agent holding `r`; returns the command id, 0 if that agent is offline.
uint32_t sendCmd(Role r, const char* op, const char* serial = nullptr, int value = -1);
void broadcastState(const View& v);

// hooks implemented by the orchestrator
void onResult(uint32_t id, bool ok, const char* error, const char* detail);
void onEvent(const char* action, const char* preset);
void onAgentsChanged();

}  // namespace hub
