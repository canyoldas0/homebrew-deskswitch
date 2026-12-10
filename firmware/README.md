# DeskSwitch panel firmware

Elecrow CrowPanel ESP32 Display 7.0" v3.0 (ESP32-S3 N4R8, 800×480 RGB, GT911 touch, CH340 USB-UART). PlatformIO + Arduino + LovyanGFX + LVGL 8.3.

## Ayarlar

- `include/config.h` — monitörler (seri no + giriş kodları), KVM pini, zaman aşımları.
- `include/secrets.h` (git'e girmez) — Wi-Fi adı/şifresi (2.4 GHz), PC'nin MAC adresi (Wake-on-LAN).

## Derleme / yükleme

```powershell
$pio = "$env:USERPROFILE\.platformio\penv\Scripts\python.exe"   # bu PC'de pio.exe engelli
& $pio -m platformio run                 # derle
& $pio -m platformio run -t upload       # CrowPanel'e yükle (COM5, CH340)
& $pio -m platformio device monitor      # seri log (115200)
```

## Yapı

- `src/board.cpp` — ekran (RGB, LovyanGFX), dokunmatik (GT911; v3.0'da reset PCA9557 üzerinden), LVGL sürücüsü.
- `src/hub.cpp` — Wi-Fi, mDNS (`deskswitch.local`), WebSocket sunucusu (port 80), agent kaydı ve rol atama.
- `src/orchestrator.cpp` — preset planı (ekran aç → DDC → ekran kapat → USB), KVM darbesi + doğrulama, Wake-on-LAN, son durumun saklanması (NVS).
- `src/ui.cpp` — dokunmatik arayüz: 4 preset, USB düğmesi, ekran sahipleri, durum satırı.
- `src/fonts/font_tr.c` — Türkçe karakterli Montserrat (18/24/32 px), `tools/gen_lvgl_font.py` ile üretildi.

## Doğrulanmamış (kart üzerinde ilk denemede bakılacak)

- Pin haritası ve RGB zamanlamaları Elecrow 7" örneklerinden; v3.0'da farklıysa görüntü kayar/renkler bozulur.
- v3.0 dokunmatik reset'i PCA9557 (0x18) üzerinden; log'da "GT911 reset via PCA9557" görünmeli.
- Arka ışık GPIO2.
- KVM pini (`KVM_PIN 38`) — kartın GPIO konnektöründe gerçekten boşta mı, optokuplör bağlanınca denenecek.
