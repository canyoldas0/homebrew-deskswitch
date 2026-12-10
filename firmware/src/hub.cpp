#include "hub.h"

#include <ArduinoJson.h>
#include <ESPmDNS.h>
#include <Preferences.h>
#include <WebSocketsServer.h>
#include <WiFi.h>

#include "config.h"

namespace {

WebSocketsServer ws(DS_WS_PORT);
constexpr int MAX_AGENTS = WEBSOCKETS_SERVER_CLIENT_MAX;
Agent agents[MAX_AGENTS];
uint32_t nextCmdId = 1;
bool mdnsStarted = false;
uint32_t lastSweep = 0;
String lastMacId;  // agentId of the Mac that last saw our monitors (persisted)
Preferences hubPrefs;

Agent* byClient(uint8_t num) {
  for (auto& a : agents)
    if (a.used && a.client == num) return &a;
  return nullptr;
}

void send(Agent& a, JsonDocument& doc) {
  String out;
  serializeJson(doc, out);
  ws.sendTXT(a.client, out);
}

bool seesConfiguredMonitor(const Agent& a) {
  for (int i = 0; i < MONITOR_COUNT; i++) {
    const DisplayStatus* d = a.display(MONITORS[i].serial);
    if (d && d->attached) return true;
  }
  return false;
}

// pc = newest Windows agent.
// mac = newest macOS agent that sees one of our monitors. A docked Mac stops seeing them while both are on the PC
// (or after it disabled one), so otherwise keep the Mac that saw them last, else the only Mac. Others standby.
void recomputeRoles() {
  Agent* pc = nullptr;
  Agent* mac = nullptr;
  Agent* sticky = nullptr;
  Agent* onlyMac = nullptr;
  int macs = 0;
  for (auto& a : agents) {
    if (!a.used) continue;
    if (a.os == "windows") {
      if (!pc || a.helloAt > pc->helloAt) pc = &a;
    } else if (a.os == "macos") {
      macs++;
      onlyMac = &a;
      if (a.agentId == lastMacId) sticky = &a;
      if (seesConfiguredMonitor(a) && (!mac || a.helloAt > mac->helloAt)) mac = &a;
    }
  }
  if (mac && mac->agentId != lastMacId) {
    lastMacId = mac->agentId;
    hubPrefs.putString("lastMac", lastMacId);
  }
  if (!mac) mac = sticky ? sticky : (macs == 1 ? onlyMac : nullptr);
  bool changed = false;
  for (auto& a : agents) {
    if (!a.used) continue;
    Role r = (&a == pc) ? Role::Pc : (&a == mac) ? Role::Mac : Role::None;
    if (r != a.role) {
      a.role = r;
      changed = true;
      JsonDocument doc;
      doc["t"] = "role";
      doc["role"] = r == Role::None ? "standby" : roleName(r);
      send(a, doc);
      Serial.printf("[hub] %s (%s) -> %s\n", a.host.c_str(), a.os.c_str(), doc["role"].as<const char*>());
    }
  }
  if (changed) hub::onAgentsChanged();
}

void sendWelcome(Agent& a) {
  JsonDocument doc;
  doc["t"] = "welcome";
  doc["proto"] = 1;
  doc["role"] = a.role == Role::None ? "standby" : roleName(a.role);
  JsonArray mons = doc["config"]["monitors"].to<JsonArray>();
  for (int i = 0; i < MONITOR_COUNT; i++) {
    JsonObject m = mons.add<JsonObject>();
    m["key"] = MONITORS[i].key;
    m["name"] = MONITORS[i].name;
    m["serial"] = MONITORS[i].serial;
    m["input"]["pc"] = MONITORS[i].inputPc;
    m["input"]["mac"] = MONITORS[i].inputMac;
  }
  send(a, doc);
}

void handleText(uint8_t num, const uint8_t* payload, size_t len) {
  JsonDocument doc;
  if (deserializeJson(doc, payload, len)) return;
  const char* t = doc["t"] | "";
  Agent* a = byClient(num);
  if (a) a->lastSeen = millis();

  if (!strcmp(t, "ping")) {
    ws.sendTXT(num, "{\"t\":\"pong\"}");
    return;
  }
  if (!strcmp(t, "hello")) {
    if ((doc["proto"] | 0) != 1) {
      ws.sendTXT(num, "{\"t\":\"error\",\"error\":\"proto_unsupported\"}");
      ws.disconnect(num);
      return;
    }
    if (!a) {
      for (auto& s : agents)
        if (!s.used) { a = &s; break; }
      if (!a) { ws.disconnect(num); return; }
    }
    String id = doc["agentId"] | "";
    // the same agent reconnecting on a new socket: drop the stale entry
    for (auto& s : agents)
      if (s.used && &s != a && s.agentId == id) { ws.disconnect(s.client); s = Agent(); }
    *a = Agent();
    a->used = true;
    a->client = num;
    a->agentId = id;
    a->host = doc["host"] | "?";
    a->os = doc["os"] | "?";
    a->helloAt = a->lastSeen = millis();
    Serial.printf("[hub] hello %s (%s) on #%u\n", a->host.c_str(), a->os.c_str(), num);
    recomputeRoles();
    sendWelcome(*a);
    hub::onAgentsChanged();
    return;
  }
  if (!a) return;  // must say hello first

  if (!strcmp(t, "status")) {
    a->haveStatus = true;
    a->nDisplays = 0;
    for (JsonObject d : doc["displays"].as<JsonArray>()) {
      if (a->nDisplays >= MAX_DISPLAYS) break;
      DisplayStatus& s = a->displays[a->nDisplays++];
      s.serial = d["serial"] | "";
      s.attached = d["attached"] | false;
      s.enabled = d["enabled"] | false;
      s.input = d["input"].isNull() ? -1 : d["input"].as<int>();
    }
    a->kvmHere = doc["usb"]["kvmHere"] | false;
    recomputeRoles();
    hub::onAgentsChanged();
  } else if (!strcmp(t, "result")) {
    hub::onResult(doc["id"] | 0u, doc["ok"] | false, doc["error"] | "", doc["detail"] | "");
  } else if (!strcmp(t, "event")) {
    hub::onEvent(doc["action"] | "", doc["preset"] | "");
  }
}

void onWs(uint8_t num, WStype_t type, uint8_t* payload, size_t len) {
  switch (type) {
    case WStype_TEXT:
      handleText(num, payload, len);
      break;
    case WStype_DISCONNECTED:
      if (Agent* a = byClient(num)) {
        Serial.printf("[hub] %s disconnected\n", a->host.c_str());
        *a = Agent();
        recomputeRoles();
        hub::onAgentsChanged();
      }
      break;
    default:
      break;
  }
}

}  // namespace

namespace hub {

void begin() {
  hubPrefs.begin("hub", false);
  lastMacId = hubPrefs.getString("lastMac", "");
  WiFi.mode(WIFI_STA);
  WiFi.setHostname(DS_HOSTNAME);
  WiFi.setAutoReconnect(true);
  WiFi.setSleep(false);  // keep latency low
  if (strlen(WIFI_SSID)) WiFi.begin(WIFI_SSID, WIFI_PASS);
  ws.begin();
  ws.onEvent(onWs);
}

void loop() {
  ws.loop();
  if (WiFi.status() == WL_CONNECTED && !mdnsStarted) {
    mdnsStarted = MDNS.begin(DS_HOSTNAME);
    if (mdnsStarted) MDNS.addService("http", "tcp", DS_WS_PORT);
    Serial.printf("[hub] Wi-Fi %s, ws://%s.local/ws\n", WiFi.localIP().toString().c_str(), DS_HOSTNAME);
    onAgentsChanged();
  }
  if (millis() - lastSweep > 1000) {
    lastSweep = millis();
    for (auto& a : agents) {
      if (a.used && millis() - a.lastSeen > AGENT_TIMEOUT_MS) {
        Serial.printf("[hub] %s timed out\n", a.host.c_str());
        ws.disconnect(a.client);  // DISCONNECTED event clears the entry
      }
    }
  }
}

Agent* agentFor(Role r) {
  for (auto& a : agents)
    if (a.used && a.role == r) return &a;
  return nullptr;
}

uint32_t sendCmd(Role r, const char* op, const char* serial, int value) {
  Agent* a = agentFor(r);
  if (!a) return 0;
  JsonDocument doc;
  uint32_t id = nextCmdId++;
  doc["t"] = "cmd";
  doc["id"] = id;
  doc["op"] = op;
  if (serial) doc["serial"] = serial;
  if (value >= 0) doc["value"] = value;
  send(*a, doc);
  Serial.printf("[hub] -> %s cmd %u %s %s %d\n", roleName(r), id, op, serial ? serial : "", value);
  return id;
}

void broadcastState(const View& v) {
  JsonDocument doc;
  doc["t"] = "state";
  doc["preset"] = presetId(v.active);
  doc["owner"]["main"] = roleName(v.owner[0]);
  doc["owner"]["side"] = roleName(v.owner[1]);
  doc["owner"]["usb"] = roleName(v.usb);
  doc["agents"]["pc"] = v.pcOnline;
  doc["agents"]["mac"] = v.macOnline;
  doc["busy"] = v.busy;
  String out;
  serializeJson(doc, out);
  ws.broadcastTXT(out);
}

}  // namespace hub
