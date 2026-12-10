# Mac Faz 0 testleri

`tools/mac` klasörünü Mac'e kopyala. Tüm çıktılar `mac-probe.log` dosyasına eklenir; testler bitince bu dosyayı geri getir.

## Hazırlık

```bash
xcode-select --install        # swift için (zaten kuruluysa hata verir, sorun değil)
brew install m1ddc            # DDC aracı (Apple Silicon)
cd tools/mac && chmod +x mac-probe.sh
```

Testler sırasında Mac'in iki monitörü de aktif olmalı: KVM Mac'te, monitörler Mac girişinde (ASUS USB-C, Gigabyte HDMI-1).

## 1. Bilgi topla (yalnızca okur)

```bash
./mac-probe.sh info
./mac-probe.sh ddc-get
```

`info` çıktısında `CoreGraphics displays` satırlarındaki `id=` değerleri ve `m1ddc display list` içindeki `[n]` numaraları sonraki adımlarda lazım.

## 2. DDC: girişi değiştir, pasif girişten geri al

Gigabyte (HDMI-1 = 17 → DP = 15 → geri 17). `<n>` = Gigabyte'ın m1ddc numarası:

```bash
./mac-probe.sh ddc-roundtrip <n> 15 17
```

ASUS (USB-C = 26 → DP = 15 → geri 26):

```bash
./mac-probe.sh ddc-roundtrip <n> 15 26
```

Ekran ~10 sn PC görüntüsüne geçip Mac'e dönmeli. Dönmezse monitör menüsünden girişi elle değiştir.
Not: Dock'un USB-C→HDMI yolunda DDC çalışmayabilir — Gigabyte'ta `get input` hata veriyorsa bu bilgi de değerli.

## 3. Ekranı yazılımla kapat / geri aç

Gigabyte'ın CoreGraphics `id`'si ile (yalnızca iki ekran aktifken çalışır, son ekranı kapatmayı reddeder):

```bash
./mac-probe.sh disable <id> 10
```

Kontrol et: 10 sn boyunca imleç o ekrana gitmemeli, pencereler diğer ekrana taşınmalı; sonra ekran aynı çözünürlük/konumla geri gelmeli.
Takılırsa: `swift displays.swift enable <id>` — o da olmazsa oturumu kapat/aç (ayar yalnızca oturumluk).

## 4. USB (KVM durumunu okumak için)

```bash
./mac-probe.sh usb            # KVM Mac'teyken: Wooting/Scarlett görünmeli
```

KVM'i PC'ye geçirip tekrar çalıştır: bu sefer görünmemeli.

## 5. Kapak kapalı uyku testi (elle)

1. Mac'i kapak kapalı çalıştır, iki monitör de Mac'te.
2. PC'den iki monitörü de DP'ye al (`tools\ddc-probe.ps1` ile ya da monitör menüsünden). KVM'i PC'ye geçir.
3. 15-20 dk bekle, sonra monitörleri ve KVM'i Mac'e geri al.
4. Mac'te: `pmset -g log | grep -iE 'Sleep|Wake' | tail -20` çıktısını log'a ekle:
   ```bash
   pmset -g log | grep -iE ' Sleep |Wake ' | tail -20 >> mac-probe.log
   ```
   Bu, Mac'in "Hepsi PC" modunda uykuya geçip geçmediğini gösterir.
