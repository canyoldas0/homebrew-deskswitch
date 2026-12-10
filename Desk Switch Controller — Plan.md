# Desk Switch Controller — Plan

Amaç: Elecrow CrowPanel 7" ESP32 ekranından ve klavye kısayolundan, iki monitörü ve USB çevre birimlerini Windows PC ile MacBook arasında preset'lerle geçirmek. Bu belge Claude Code'a proje yazdırırken referans olarak kullanılacak.

## Mevcut donanım ve kablolama

- **Panel:** Elecrow CrowPanel ESP32 Display 7.0" **v3.0** (ESP32-S3, 800×480 RGB, kapasitif dokunmatik).

- **Windows PC** (masanın solu): ASUS ROG Strix X870E-E, Ryzen 9 9850X3D, RTX 4070 Ti.
- **MacBook'lar** (masanın sağında, masa altı askıda): Razer Thunderbolt 4 dock üzerinden bağlanıyor.
- **Ana monitör:** ASUS ROG PG32UCDP (32", 4K). PC → DisplayPort; Mac → dock'tan USB-C (Silkland USB4 kablo, 4K 120 Hz doğrulandı).
- **Yan monitör:** Gigabyte M27Q X (27" 1440p 240 Hz). PC → DisplayPort; Mac → dock'tan USB-C→HDMI.
- **USB KVM:** Steetek (yalnızca USB). Giriş 1 = PC (uzun USB kablo), giriş 2 = Razer dock. Fiziksel düğme ile geçiş yapılıyor.
- **KVM çıkışları:** Wooting klavye, Focusrite Scarlett Solo, UGREEN USB switch (hub olarak, giriş 1'e sabit). UGREEN üzerinde: mouse dongle, Logitech headset dongle, Logitech webcam (USB-A port üzerinden; USB-C port webcam'i tanımıyor).
- **Bilinen sorun:** Dock güçteyken ve Mac takılı değilken dock, KVM girişine 5 V veriyor; KVM açılışta kilitleniyor. Çözüm: dock→KVM hattına PortaPow USB power blocker (sipariş edildi).

## Hedef davranış

### Preset'ler

| Preset | Ana ekran (ASUS) | Yan ekran (Gigabyte) | USB (KVM) |
| --- | --- | --- | --- |
| Hepsi PC | PC | PC | PC |
| Hepsi Mac | Mac | Mac | Mac |
| Bölünmüş A | Mac | PC | Son seçilen |
| Bölünmüş B | PC | Mac | Son seçilen |

- USB geçişi preset'lerden bağımsız ayrı bir düğme/kısayol ile de yapılabilmeli.
- **Hepsi PC / Hepsi Mac:** İki monitörün de yalnızca DDC ile girişi değiştirilir; hiçbir ekran yazılımsal olarak kapatılmaz. (Bir bilgisayarın son ekranı asla kapatılmaz — Mac kapak kapalıyken ekransız kalıp uykuya geçmesin.)
- **Bölünmüş A / B (1 PC – 1 monitör):** Monitörü bırakan bilgisayar o monitörü **yazılımsal olarak devre dışı bırakır**; tek monitör bağlıymış gibi davranır, imleç kapalı ekrana gitmez.
- Monitörü geri alan bilgisayar, daha önce devre dışı bıraktıysa ekranı yeniden etkinleştirir ve önceki yerleşimi (çözünürlük, yenileme hızı, konum) geri yükler.

### Tetikleyiciler

1. ESP32 ekranındaki dokunmatik preset butonları.
2. Klavye kısayolu: klavye hangi bilgisayara bağlıysa o bilgisayardaki agent kısayolu yakalar ve ESP32'ye komut yollar (ör. "USB'yi diğer tarafa geçir"). Wooting'de kullanılmayan bir tuş bu işe atanabilir.
3. İleride: her iki bilgisayarda menü çubuğu / tepsi düğmesi.

## Mimari

- **ESP32 (CrowPanel):** Merkezi durum ve kontrol. Wi‑Fi'a bağlı; agent'larla HTTP ya da WebSocket üzerinden konuşur. Ekranda preset butonları ve mevcut durumu gösterir.
- **KVM kontrolü:** ESP32, KVM'in fiziksel düğmesine paralel bağlanan bir optokuplör ya da transistör ile "düğmeye basma" sinyali üretir. KVM'in o anki girişini doğrulamak için gerekirse LED'leri okunur.
- **Windows agent:** Arka planda çalışan küçük servis/tepsi uygulaması.
  - Monitör girişi değiştirme: DDC/CI (ControlMyMonitor veya doğrudan Windows API).
  - Ekranı devre dışı bırakma/geri açma: MultiMonitorTool veya Windows display configuration API.
  - Global kısayolu dinler, ESP32'ye komut gönderir.
- **macOS agent:** Menü çubuğu uygulaması veya launchd servisi.
  - Ekranı devre dışı bırakma/geri açma ve DDC giriş değiştirme: BetterDisplay CLI ya da doğrudan DDC kütüphanesi.
  - Global kısayolu dinler, ESP32'ye komut gönderir.
- **Akış örneği (Bölünmüş A):** ESP32 → PC agent: "ASUS'u bırak" (ASUS'u devre dışı bırak). ESP32 → Mac agent: "ASUS'u al" (ASUS'u etkinleştir, DDC ile girişi USB-C'ye çevir). Yan ekran PC'de kalır.

## Kararlar (2026-12-02)

- **Protokol:** WebSocket + JSON. ESP32 sunucu (`deskswitch.local`, mDNS); agent'lar istemci olarak kalıcı bağlantı açar, heartbeat + otomatik yeniden bağlanma. Bağlantı çift yönlü; ESP32 komutları anında iter.
- **Orkestrasyon:** Durum ESP32'de. Agent'lar komut uygular, kısayol olaylarını iletir, USB cihaz varlığını (Wooting/Scarlett) raporlar → KVM'in mevcut girişi buradan çıkarılır.
- **Agent'lar arka planda çalışır** (menü çubuğu/tepsi simgesi yalnızca isteğe bağlı UI):
  - Windows: oturum açılışında Görev Zamanlayıcı ile başlayan, penceresiz kullanıcı süreci; çökünce yeniden başlar. Windows Service değil (Session 0'da ekran/DDC API'leri çalışmaz).
  - macOS: LaunchAgent (`RunAtLoad`, `KeepAlive`), Dock'ta görünmez, App Nap kapalı. LaunchDaemon değil (aynı sebep).
- **DDC sırası:** Monitörü bırakan taraf DDC ile girişi değiştirir (monitörler genelde yalnızca aktif girişten DDC kabul eder); bırakan taraf yoksa alan taraf dener. Monitörlerde otomatik giriş algılama kapalı olmalı.
- **Wake-on-LAN:** PC kapalıyken ESP32 magic packet yollar.
- **Birden fazla MacBook:** Agent her MacBook'a kurulur, ama dock'a/monitörlere aynı anda yalnızca bir Mac bağlıdır. Diğer Mac'ler Wi‑Fi'dan ESP32'ye bağlı kalabilir; komutlar yalnızca monitörleri (EDID seri numarasıyla) gördüğünü raporlayan agent'a gider, diğerleri yok sayılır. Agent yoksa sistem kısıtlı modda çalışır: DDC'yi PC gönderir, Mac tarafında ekran kapatma ve kısayol olmaz.
- **Agent dili: Python** (tek kod tabanı, `agent/`): ortak çekirdek (`core.py`: WebSocket, komut kuyruğu, durum) + platform katmanı (`platform/windows`, `platform/macos.py`). Windows: ctypes ile dxva2 (DDC), CCD `SetDisplayConfig` (ekran aç/kapat + yerleşim anlık görüntüsü), SetupAPI (USB VID), `RegisterHotKey`. Protokol: `protocol/PROTOCOL.md`. Test: `agent/tests` + `tools/fake_panel.py`.
- **macOS dağıtımı:** Başta elle kurulum (Swift Package, `.app` + LaunchAgent). İleride Homebrew (tap + cask) → yapı en baştan tek komutla build/kurulabilir tutulur.

## DDC testi (Windows, 2026-12-02)

| | Ana ekran | Yan ekran |
| --- | --- | --- |
| Model (EDID) | ASUS **PG32UCDP** | Gigabyte **M27Q X** |
| Seri | S7LMQS054402 | 22210B010697 |
| Mevcut giriş (VCP 0x60) | 0x0F (DP) | 0x0F (DP) |
| Desteklenen değerler | 0F 11 12 1A (1A muhtemelen USB-C) | 01 03 0F 11 (01/03 belirsiz) |

Araç: `tools/ddc-probe.ps1`.

- **Gigabyte → HDMI-1 (0x11) ve geri:** PC'den 0x11 yazıldı; monitör 0x11'e geçtiğini raporladı. 10 sn sonra PC (artık pasif girişten) 0x60'ı okuyabildi ve 0x0F'a geri aldı. Yani M27Q X, pasif girişten de DDC kabul ediyor. (Görsel doğrulama: kullanıcıdan bekleniyor.)
- **ASUS → USB-C (0x1A) ve geri:** 0x1A kabul edildi, monitör 0x1A raporladı. Pasif girişten okuma ve 0x0F'a geri alma komutu da kabul edildi; ancak 3 sn sonra hâlâ 0x1A okundu, birkaç saniye sonra 0x0F. PG32UCDP de pasif girişten DDC kabul ediyor ama giriş geçişi yavaş (>3 sn) → agent DDC sonrası durumu birkaç saniye boyunca yoklayarak doğrulamalı.
- Sonuç: iki monitör de pasif girişten DDC kabul ediyor → DDC'yi alan taraf da gönderebilir (yedek yol olarak güvenilir).

## Açık sorular

- Agent'lar ile ESP32 arasında protokol: basit HTTP mi, WebSocket mi, MQTT mi?
- DDC komutunu hangi bilgisayar gönderecek: monitörü alan mı, bırakan mı? (Bırakan taraf ekranı kapattıktan sonra DDC'ye erişemeyebilir.)
- PC kapalıyken "Hepsi PC" seçilirse Wake-on-LAN ile açılsın mı?
- KVM'in mevcut girişini güvenilir okumanın yolu.
- ESP32 ekran arayüzü: 4 preset butonu + USB butonu + durum göstergesi.
