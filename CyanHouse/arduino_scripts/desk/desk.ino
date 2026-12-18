#include <IRremote.hpp>
#include <Wire.h>
#include <SensirionI2cScd4x.h>   // library "Sensirion I2C SCD4x"
#include "../libraries/CyanDevice/CyanDevice.h"

const int IP_LAST_OCTET = 253;
const int IR_PIN = 17;
const int SDA_PIN = 19;
const int SCL_PIN = 18;

WebServer server(80);
CyanDevice device(WIFI_SSID, WIFI_PASSWORD, IP_LAST_OCTET);

struct IRCommand { const char* name; uint8_t code; };
static const IRCommand IR_COMMANDS[] = {
  { "on",                 0x40 },
  { "off",                0x41 },
  { "intensity+",         0x04 },
  { "intensity-",         0x05 },
  { "col_loop",           0x0B },
  { "col_loop_intensity", 0x0D },
  { "cyan",               0x11 },
  { "violet",             0x1A },
  { "lilac",              0x1B },
  { "orange",             0x1B },
  { "aqua",               0x1D },
  { "blue",               0x1E },
  { "white",              0x1F },
};

SensirionI2cScd4x scd4x;
struct { uint16_t co2; float temperature, humidity; bool ok; } air = {};
unsigned long lastAirCheck = 0;

void readAir() {   // the SCD40 has a new reading every 5 s
  if (millis() - lastAirCheck < 1000) return;
  lastAirCheck = millis();
  bool ready = false;
  if (scd4x.getDataReadyStatus(ready) || !ready) return;
  uint16_t co2; float t, h;
  if (scd4x.readMeasurement(co2, t, h) || co2 == 0) return;
  air = { co2, t, h, true };
}

void sendStrip(const String& c) {
  for (const auto& cmd : IR_COMMANDS) {
    if (c.equals(cmd.name)) { IrSender.sendNEC(0x0, cmd.code, 2); return; }
  }
  Serial.println(F("bad command"));
}

// ---- required interface ----

void deviceSetup() {
  IrSender.begin(IR_PIN);
  IrSender.enableIROut(38);
  Wire.begin(SDA_PIN, SCL_PIN);
  scd4x.begin(Wire, 0x62);
  scd4x.wakeUp();
  scd4x.stopPeriodicMeasurement();
  scd4x.reinit();
  scd4x.startPeriodicMeasurement();
}

void deviceLoop() {
  readAir();
  if (Serial.available()) {
    String command = Serial.readStringUntil('\n');
    command.trim();
    if (command.startsWith("strip")) sendStrip(command.substring(5));
  }
}

void registerRoutes() {
  server.on("/strip", []() {
    if (!server.hasArg("cmd")) {
      server.send(400, F("text/plain"), F("missing cmd param"));
      return;
    }
    const String cmd = server.arg("cmd");
    sendStrip(cmd);
    server.send(200, F("text/plain"), "OK: " + cmd);
  });
  server.on("/air", []() {
    if (!air.ok) { server.send(503, F("text/plain"), F("no reading yet")); return; }
    char body[80];
    snprintf(body, sizeof body, "{\"co2\":%u,\"temperature\":%.1f,\"humidity\":%.0f}",
             air.co2, air.temperature, air.humidity);
    server.send(200, F("application/json"), body);
  });
}

// ----------------------------

void setup() { device.begin(); }
void loop()  { device.loop();  }