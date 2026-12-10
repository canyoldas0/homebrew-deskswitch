# DeskSwitch protokolü (v1)

ESP32 (CrowPanel) ile agent'lar (Windows, macOS) arasındaki tek sözleşme. Üç proje de buna uyar.

## Taşıma

- WebSocket, metin çerçeveleri, her mesaj tek bir JSON nesnesi (UTF-8).
- ESP32 sunucudur: `ws://deskswitch.local/ws` (mDNS). Agent ayarlarında IP ile de geçersiz kılınabilir.
- Agent istemcidir; bağlantı koparsa 1 s → 2 s → 4 s … en fazla 10 s aralıkla yeniden bağlanır.
- Canlılık: agent her 5 s `ping` yollar, ESP32 `pong` döner. ESP32 15 s mesaj almadığı agent'ı çevrimdışı sayar.
- Tüm mesajlarda `t` (tip) alanı zorunludur. Bilinmeyen tipler ve bilinmeyen alanlar yok sayılır (ileri uyumluluk).

## Kavramlar

- **Agent kimliği (`agentId`)**: Agent ilk çalışmada üretip saklar (UUID). Makine değişmedikçe sabit.
- **Rol**: `os == "windows"` → `pc`. `os == "macos"` → `mac` adayı; monitörlerden en az birini gören Mac agent'ı **aktif Mac**'tir. Aynı anda yalnızca bir Mac dock'a bağlıdır; monitör görmeyen Mac agent'ları `standby` kalır ve komut almaz.
- **Monitör**: EDID seri numarasıyla tanınır. Hangi monitörün hangi rol (ana/yan) olduğu ve giriş kodları ESP32 yapılandırmasındadır:

```json
{ "monitors": [
  { "key": "main", "name": "ASUS PG32UCDP",  "serial": "S7LMQS054402", "input": { "pc": 15, "mac": 26 } },
  { "key": "side", "name": "Gigabyte M27Q X", "serial": "22210B010697", "input": { "pc": 15, "mac": 17 } }
] }
```

Giriş kodları ondalık VCP 0x60 değerleridir (15 = DP, 17 = HDMI-1, 26 = ASUS USB-C).

## Agent → ESP32

### `hello` (bağlanınca ilk mesaj)
```json
{ "t": "hello", "proto": 1,
  "agentId": "6b1e…", "host": "my-pc", "os": "windows", "version": "0.1.0",
  "caps": { "ddc": true, "displayToggle": true, "hotkey": true } }
```
Ardından hemen bir `status` yollar.

### `status` (değişiklik olduğunda ve her `get_status` komutunda)
```json
{ "t": "status",
  "displays": [
    { "serial": "S7LMQS054402", "name": "PG32UCDP", "attached": true, "enabled": true,  "input": 15 },
    { "serial": "22210B010697", "name": "M27Q X",   "attached": true, "enabled": false, "input": null }
  ],
  "usb": { "kvmHere": true, "devices": ["Wooting 80HE", "Scarlett Solo USB"] } }
```
- `attached`: kablo/çıkış bu bilgisayarda görünüyor (EDID okunuyor).
- `enabled`: işletim sisteminde etkin (masaüstünün parçası).
- `input`: DDC ile okunan mevcut giriş; okunamazsa `null`.
- `usb.kvmHere`: KVM'e bağlı işaret cihazlarından (Wooting / Scarlett) biri bu bilgisayarda görünüyor mu. ESP32 KVM'in mevcut girişini buradan çıkarır.

### `event` (kullanıcı tetikledi)
```json
{ "t": "event", "name": "hotkey", "action": "usb_toggle" }
{ "t": "event", "name": "hotkey", "action": "preset", "preset": "all_pc" }
{ "t": "event", "name": "menu",   "action": "preset", "preset": "split_a" }
```

### `result` (her `cmd`'ye bir cevap)
```json
{ "t": "result", "id": 42, "ok": true }
{ "t": "result", "id": 43, "ok": false, "error": "ddc_failed", "detail": "SetVCPFeature returned false" }
```
Hata kodları: `unknown_op`, `bad_request`, `display_not_found`, `display_inactive` (Windows yalnızca etkin ekrana DDC yollayabilir), `ddc_failed`, `ddc_timeout`, `topology_failed`, `last_display` (son etkin ekranı kapatma reddi), `busy`, `internal`.

### `ping`
```json
{ "t": "ping" }
```

## ESP32 → Agent

### `welcome` (`hello`'ya cevap)
```json
{ "t": "welcome", "proto": 1, "role": "pc", "config": { "monitors": [ … ] } }
```
`role`: `pc`, `mac` veya `standby`. Rol, Mac'in gördüğü monitörler değiştikçe `role` mesajıyla güncellenir:
```json
{ "t": "role", "role": "standby" }
```

### `cmd` (düşük seviye işlem; agent orkestrasyon bilmez)
```json
{ "t": "cmd", "id": 42, "op": "set_input",       "serial": "S7LMQS054402", "value": 26 }
{ "t": "cmd", "id": 43, "op": "display_disable", "serial": "22210B010697" }
{ "t": "cmd", "id": 44, "op": "display_enable",  "serial": "22210B010697" }
{ "t": "cmd", "id": 45, "op": "get_status" }
```
- `set_input`: DDC ile girişi yazar, ardından en fazla 8 s boyunca 500 ms aralıkla okuyup değeri doğrular (ASUS yavaş geçiyor). Okuma desteklenmiyorsa yazma başarılıysa `ok: true`. Monitör bu bilgisayarda etkin değilse ama `attached` ise yine dener (monitörler pasif girişten DDC kabul ediyor).
- `display_disable`: Ekranı işletim sisteminde devre dışı bırakır; öncesinde mod/konum/ana ekran bilgisini saklar. Son etkin ekransa `last_display` hatası döner.
- `display_enable`: Ekranı etkinleştirir ve saklanan yerleşimi geri yükler.
- Agent `cmd`'leri sırayla işler; aynı anda yalnızca biri çalışır.

### `state` (panelin durumu; tepsi/menü çubuğu UI'ı için, her değişiklikte herkese)
```json
{ "t": "state", "preset": "split_a",
  "owner": { "main": "mac", "side": "pc", "usb": "pc" },
  "agents": { "pc": true, "mac": true }, "busy": false }
```

### `pong`
```json
{ "t": "pong" }
```

## Preset'ler ve orkestrasyon (ESP32'de)

| preset | main | side | usb |
| --- | --- | --- | --- |
| `all_pc` | pc | pc | pc |
| `all_mac` | mac | mac | mac |
| `split_a` | mac | pc | değişmez |
| `split_b` | pc | mac | değişmez |

`usb_toggle` preset'ten bağımsızdır: KVM düğmesine bir darbe, ardından agent `status`'larındaki `usb.kvmHere` ile doğrulama (gerekirse bir darbe daha).

Bir monitörün sahibi X'ten Y'ye geçerken:

1. **Split → hedef**: Y'de monitör daha önce devre dışı bırakıldıysa → Y'ye `display_enable`.
2. DDC: X çevrimiçiyse X'e, değilse Y'ye `set_input` (Y'nin giriş kodu). İkisi de yoksa ve X = pc → Wake-on-LAN, sonra tekrar dene.
3. **Hedef preset split ise** X'e `display_disable` (X'in son ekranı değilse). `all_pc` / `all_mac`'te hiçbir ekran kapatılmaz.

Bir preset'teki tüm adımlar bitene kadar `state.busy = true`; bu sırada gelen preset istekleri sıraya alınmaz, son istek kazanır.

## Sürümleme

`proto` alanı ana sürümdür. ESP32 desteklemediği bir `proto` görürse `{ "t": "error", "error": "proto_unsupported" }` yollar ve bağlantıyı kapatır.
