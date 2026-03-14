# PS5 KBM

Raspberry Pi 5 ile PS5'te klavye/mouse kullanma. Remote Play protokolü üzerinden controller input gönderir, video stream almaz.

## Gereksinimler

- Raspberry Pi 5 (ethernet bağlı)
- PS5 (aynı ağda, ethernet bağlı)
- USB Klavye + Mouse
- Python 3.11+ & pyremoteplay
- GCC (C extension için)

## Kurulum

```bash
# Pi'de
python3 -m venv venv
source venv/bin/activate
pip install pyremoteplay evdev async_timeout "pyee<12"

# C extension derle
gcc -shared -O3 -o fast_stick.so -fPIC fast_stick.c -lm

# PSN kayıt (ilk seferlik)
python3 -c "from pyremoteplay.oauth import get_login_url; print(get_login_url())"
# URL'yi tarayıcıda aç, giriş yap, redirect URL'ini kopyala
python3 -c "from pyremoteplay.oauth import get_user_account; print(get_user_account('REDIRECT_URL'))"

# PS5 eşleştirme
# PS5: Ayarlar > Sistem > Remote Play > Cihaz Bağla → 8 haneli PIN al
python3 -c "
from pyremoteplay import RPDevice
from pyremoteplay.profile import Profiles
import asyncio
async def reg():
    d = RPDevice('PS5_IP')
    d.get_status()
    r = await d.async_register('PSN_USER', 'PIN_CODE')
    print(r)
asyncio.run(reg())
"
```

## Çalıştırma

```bash
# Mouse polling 1000Hz
echo 1 | sudo tee /sys/module/usbhid/parameters/mousepoll

# Başlat
sudo nice -n -20 venv/bin/python3 -u ps5_kbm.py
```

## Tuş Ayarları

`keymap.json` dosyasını düzenle. Varsayılan FPS mapping:

| Tuş | PS5 | Açıklama |
|-----|-----|----------|
| WASD | Sol Analog | Hareket |
| Mouse | Sağ Analog | Bakış/Nişan |
| Sol tık | R2 | Ateş |
| Sağ tık | L2 | Nişan |
| F | X | Etkileşim |
| ESC | O | Geri |
| Tab | △ | Üçgen |
| R | □ | Reload |
| Q | L1 | - |
| E | R1 | - |
| Shift | L3 | Sprint |
| C | R3 | Melee |
| Backspace | Options | Pause |
| ` | PS | PS menü |
| M | Touchpad | - |
| 1234 | D-pad | Yön |

## Oyun İçi Ayarlar

- Camera Speed: **Max**
- Camera Acceleration: **None**
- Camera Wobble: **Off**
- Adaptive Triggers: **Off** (bazı oyunlarda gerekli)

## Mimari

```
[KB/M] → evdev → [Python + C ext] → pyremoteplay → UDP → [PS5]
                  fast_stick.so        Remote Play
                  (GIMX algoritması)   protokolü
```

- **fast_stick.c**: C extension — mouse-to-stick dönüşümü (GIMX/mouseplay algoritması, EMA smoothing, circular deadzone, subpixel remainder tracking)
- **ps5_kbm.py**: Ana script — input okuma, button mapping, Remote Play bağlantısı
- **keymap.json**: Tuş konfigürasyonu

## Performans

| Katman | Gecikme |
|--------|---------|
| Mouse → Pi | ~1ms |
| C extension | <0.01ms |
| Pi → PS5 (ethernet) | ~1ms |
| Remote Play protokolü | ~15-25ms |
| **Toplam** | **~35-50ms** |

## pyremoteplay Patch

R2/L2 analog trigger desteği için `stream_packets.py`'de `FeedbackEvent` sınıfına `analog_value` parametresi eklenmeli:

```python
# __init__'e ekle:
self._analog_value = kwargs.get("analog_value")

# state property'yi değiştir:
@property
def state(self):
    if self._analog_value is not None:
        return self._analog_value
    return 0xFF if self.is_active else 0x00
```
