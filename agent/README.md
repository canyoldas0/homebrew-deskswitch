# DeskSwitch agent

Windows ve macOS için tek Python kod tabanı. Panelden (ESP32) gelen komutlarla monitör girişini (DDC) değiştirir, ekranı masaüstünden çıkarır/geri ekler, USB (KVM) durumunu ve kısayolları bildirir. Protokol: [`../protocol/PROTOCOL.md`](../protocol/PROTOCOL.md).

## Geliştirme (Windows)

```powershell
python -m venv ..\.venv
..\.venv\Scripts\python.exe -m pip install -e ".[dev]"
..\.venv\Scripts\python.exe -m pytest
```

## Çalıştırılabilir dosyalar

```powershell
powershell -ExecutionPolicy Bypass -File packaging\build_windows.ps1   # Windows -> dist\DeskSwitchAgent.exe
```
```bash
./packaging/build_macos.sh                                            # macOS -> dist/DeskSwitchAgent.app
```

Uygulama tepside / menü çubuğunda çalışır (bağlıyken yeşil). Menüden "Oturum açılınca başlat" açılır. Test paneliyle: `DeskSwitchAgent --server ws://localhost:8765/ws`.

## Komutlar

```powershell
deskswitch-agent status                          # raporlanacak durum (monitörler, girişler, USB)
deskswitch-agent set-input 22210B010697 17       # Gigabyte -> HDMI-1
deskswitch-agent disable 22210B010697            # Gigabyte'ı masaüstünden çıkar (yerleşim kaydedilir)
deskswitch-agent enable 22210B010697             # geri ekle, yerleşimi geri yükle
deskswitch-agent hotkeys                         # kısayol testi
deskswitch-agent run                             # arka plan modu: panele bağlan (ws://deskswitch.local/ws)
deskswitch-agent run --server ws://localhost:8765/ws   # tools/fake_panel.py ile test
```

Ayarlar ve log: `%APPDATA%\DeskSwitch\` (`config.json`, `agent.log`, `topology.json`), macOS'ta `~/Library/Application Support/DeskSwitch/`.

## Yapı

- `deskswitch_agent/core.py` — WebSocket istemcisi, yeniden bağlanma, komut kuyruğu, durum raporu (platformdan bağımsız)
- `deskswitch_agent/platform/windows/` — `ddc.py` (dxva2), `ccd.py` (SetDisplayConfig), `edid.py`, `usb.py` (SetupAPI), `hotkey.py`
- `deskswitch_agent/platform/macos.py` — henüz yazılmadı (Mac test sonuçları bekleniyor)
