# KİK Etiketleme — beyin BT'de kafa içi kanama etiketleme arayüzü

Kontrastsız beyin BT tetkiklerinde kafa içi kanamayı (KİK) etiketlemek için, **internetsiz ve yalnızca bu bilgisayarda**
çalışan, tarayıcıdan kullanılan bir araç. Atatürk Üniversitesi Bilgisayar Mühendisliği bitirme projesi kapsamında
geliştirildi (Emine İrem Karaca, Gülsüm Sultan Akbaba; danışman Doç. Dr. Mete Yağanoğlu).

## Neler yapar
- **Sürükle-bırak yükleme:** hasta klasörlerini tarayıcıya bırakın; DICOM'lar tetkiklere (StudyInstanceUID) ayrılır.
- **Etiketleme:** kanama var/yok, 5 alt tip (epidural, intraparankimal, intraventriküler, subaraknoid, subdural),
  kanamanın görüldüğü kesit aralığı, boyut, kanamasız bulgu, dışlama nedeni; 3 pencere (beyin 40/80, subdural 80/200,
  yumuşak doku 40/380), klavye kısayolları.
- **Sınır çizme ve kutu:** kanama sınırı elle çizilir; her kesit için maske PNG'si ve renkli önizleme üretilir.
- **Radyolog kontrol ekranı** (`/kontrol`): etiketlenen kesitler büyük ve renkli sınırla gösterilir; radyolog
  *Onaylıyorum* / *Düzeltilmeli* (notlu) der. Onaydan sonra etiket değişirse onay geçersiz olur.
- **Eğitime hazırlama:** yalnız onaylı tetkikler, modelle aynı ön işlemeyle `npz`'ye çevrilir (`src/etiket_donustur.py`).
- **Hız:** önce görüntülenen kesit okunur, gerisi arka planda; okunan seriler diske önbelleklenir, sıradaki tetkik önceden
  hazırlanır.
- **Kopya tespiti:** aynı çekim iki klasörde varsa işaretlenir; etiketsiz kopyalar tek düğmeyle temizlenir.

## Kurulum ve çalıştırma
```
pip install -r etiket_arayuzu/requirements.txt
python etiket_arayuzu/ornek_veri_olustur.py ornek_veri          # sahte veriyle denemek için
python etiket_arayuzu/etiketle.py --klasor ornek_veri --cikti ornek_veri_etiketler
```
Tarayıcıda http://127.0.0.1:8765 açılır. Windows'ta `etiket_arayuzu/ETIKETLEME_BASLAT.bat` çift tıklanarak da
başlatılabilir. Ayrıntılı kullanım: [`etiket_arayuzu/BENIOKU.md`](etiket_arayuzu/BENIOKU.md).

Testler (sahte DICOM ile): `python -m pytest tests`

## Veri güvenliği
- Sunucu yalnızca `127.0.0.1`'den erişilebilir; hiçbir veri internete gönderilmez.
- Bu depoda **hiçbir görüntü veya hasta verisi yoktur**; `.gitignore` DICOM, etiket CSV'leri, maskeler, önizlemeler,
  önbellek ve videoları dışarıda tutar.
- Etiketleme çıktıları hasta verisidir: bulut depolamaya, GitHub'a veya mesajlaşma uygulamalarına yüklemeyin.
- Arayüz anonimleştirilmiş DICOM ile kullanılmak üzere tasarlanmıştır; anonimleştirme ve etik kurul onayı kullanıcının
  sorumluluğundadır.
