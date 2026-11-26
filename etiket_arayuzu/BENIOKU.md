# Kafa İçi Kanama Etiketleme Arayüzü

Hastane bilgisayarında **internetsiz** çalışan, tarayıcıda açılan etiketleme aracı. Veri bilgisayardan çıkmaz;
sunucu yalnızca `127.0.0.1` (bu bilgisayar) üzerinden erişilebilir.

## Kurulum (bir kez)
```
pip install -r requirements.txt
```
Deponun tamamı kopyalanmalıdır (arayüz, `src/ich_veri.py` içindeki ön işlemeyi kullanır; böylece
etiketlenen kesit sırası ve pencereler modelinkiyle aynıdır).

## Önce sahte veriyle deneyin
```
python ornek_veri_olustur.py ornek_veri
python etiketle.py --klasor ornek_veri --etiketleyen AH
```

## Gerçek kullanım
```
python etiketle.py --klasor D:\anonim_tetkikler --cikti D:\etiketler --etiketleyen AH
```
- `--klasor`: her tetkik ayrı alt klasörde (T0001, T0002 …), içinde **anonimleştirilmiş** DICOM dosyaları.
- `--cikti`: etiketlerin yazılacağı klasör (şifreli diskte olmalı).
- Tarayıcı kendiliğinden açılmazsa: http://127.0.0.1:8765


## En kolay kullanım (sürükle-bırak)
1. Masaüstündeki **KIK_Etiketleme.bat** dosyasına çift tıklayın. Siyah pencere açılır (kapatmayın), tarayıcıda arayüz açılır.
2. Hasta klasörünü (veya içinde birçok hasta klasörü olan bir klasörü) tarayıcı penceresine **sürükleyip bırakın**.
   Dosyalar yalnızca bu bilgisayarda `Masaüstü\KIK_Etiketleme\tetkikler` altına kopyalanır; her tetkik (StudyInstanceUID)
   ayrı bir satır olarak listede görünür. Aynı tetkik ikinci kez bırakılırsa tekrar eklenmez. DICOM olmayan dosyalar atlanır.
3. Etiketler `Masaüstü\KIK_Etiketleme\etiketler` klasörüne kaydedilir (`yuklemeler.csv`: hangi klasörden hangi tetkik geldi).


## Hız
- Tetkik açılınca önce gösterilen kesit okunur, geri kalanı arka planda yüklenir; listede sıradaki etiketlenmemiş
  tetkik de arka planda hazırlanır.
- Tamamı okunan seri `etiketler\.onbellek\` klasörüne kaydedilir (tetkik başına ~35 MB); sonraki açılış anında olur.
  Klasöre dosya eklenirse önbellek kendiliğinden yenilenir. Silinebilir, yeniden oluşturulur. Hasta verisidir.

## Kopya tetkikler
Aynı çekim (aynı StudyInstanceUID) iki klasörde varsa listede **KOPYA** yazar. **Kopyaları temizle** düğmesi,
tüm kesitleri diğer klasörde de bulunan etiketsiz kopyaları (onay sorduktan sonra) siler; etiketli klasör silinmez.
Hasta kodu DICOM'da boşsa klasör adından alınır (`_2` eki atılır), böylece kopyalar aynı hasta sayılır.

## Radyolog kontrolü
Üstteki **Hoca kontrolü →** bağlantısı (http://127.0.0.1:8765/kontrol): etiketlenen her tetkik için çizilen kesitler
(çizim yoksa aralığın başı/ortası/sonu) beyin penceresinde, kanama sınırı alt tipine göre renkli çizgiyle gösterilir.
Görüntüye tıklayınca çizim gizlenir. Radyolog **Onaylıyorum** / **Düzeltilmeli** (not zorunlu) der; karar
`hoca_kontrol.csv`'ye yazılır. Onaydan sonra etiket değişirse onay geçersiz olur. Görüntüler bu bilgisayarda gösterilir
veya yazdırılır; internet üzerinden gönderilmez.

## Eğitim için hazırlama
**EGITIME_HAZIRLA.bat** (veya `python ..\src\etiket_donustur.py --klasor ... --etiketler ... --cikti ...`):
yalnız radyoloğun onayladığı tetkikler RSNA/CQ500 ile aynı ön işlemeyle npz'ye çevrilir (`goruntu`, `sop`, `etiket`,
`kesin`, `maske`) ve `hastane_indeks.csv` yazılır. Ayrıntı ve alınmayanların nedeni: `donusum_raporu.txt`.

## Kanama sınırını çizme (segmentasyon)
- Üstteki listeden alt tipi seçin, **Sınır çiz (C)**'ye basın, fareyi basılı tutup kanamanın kenarını çizin; bırakınca
  şekil kapanır ve içi doldurulur. Mod açık kalır; kesit değiştirip sonraki kesitte çizmeye devam edin.
  **Ctrl+Z** son çizimi geri alır, **Esc** modu kapatır, sağ paneldeki listeden Git / Sil.
- Çizim yapılınca "Kanama: Var", alt tip ve kesit aralığı kendiliğinden işaretlenir.
- Kayıt: `cizimler.csv` (her çizim: kesit, SOPInstanceUID, alt tip, köşe noktaları, alan) ve
  `maskeler/<tetkik>/kesitNNN_<SOPInstanceUID>.png`: görüntüyle aynı boyutta maske; piksel değeri 0 = kanama yok,
  1 Epidural, 2 İntraparankimal, 3 İntraventriküler, 4 Subaraknoid, 5 Subdural (`maskeler/maske_kodlari.txt`).

## Ekran kaydı
- **● Kayıt** düğmesine basın, açılan pencerede bu sekmeyi seçin. Bitirince **■ Durdur**. Video
  `etiketler\videolar\` klasörüne .webm olarak kaydedilir (yalnızca bu bilgisayarda; görüntülerde hasta verisi vardır).

## Kısayollar
| Tuş | İş |
|---|---|
| Fare tekerleği, ↑ ↓ | Kesit değiştir |
| 1 / 2 / 3 | Beyin / subdural / yumuşak doku penceresi |
| V / Y | Kanama var / yok |
| Q W A S D | Epidural / intraparankimal / intraventriküler / subaraknoid / subdural |
| B / E | Bu kesit başlangıç / bitiş |
| C | Sınır çizme modu (kanamanın kenarını çizin) |
| K | Kutu çizme modu (görüntü üzerinde sürükleyin) |
| Ctrl+Z / Esc | Son çizimi geri al / modu kapat |
| N / P | Sonraki / önceki tetkik |

Değişiklikler **Kaydet** düğmesi veya **Ctrl+S** ile kaydedilir (otomatik kayıt yok); kaydedilmemiş değişiklik varken başka tetkike geçerken uyarır. "Kayıt klasörünü aç" düğmesi etiket klasörünü açar. Listede yeşil nokta: tamam; içi boş halka: dışlandı; turuncu: uyarı var (üzerine gelince nedeni görünür).

## Alanlar (Kasım 2026 veri toplama protokolü)
- **Kapsam:** Önce tetkikin protokole girip girmediğini seçin. "Dışla: …" seçilirse başka alan doldurulmaz; tetkik
  silinmez, dışlama nedeni kaydedilir (şant / kraniotomi / kraniektomi, tümör, yerleşik enfarkt, kontrastlı veya tanı
  konamayan görüntü, 18 yaş altı, aynı hastanın tekrar çekimi, diğer).
- **Çekim tarihi:** DICOM'da varsa kendiliğinden gelir, yoksa YYYY-AA-GG olarak yazın. Zorunlu: test kümesi tarihe göre ayrılır.
- **İnme kodu ile mi geldi?** Evet / Hayır / Bilinmiyor.
- **Kanama var ise:** alt tip(ler) kanamanın **yerine** göre; ayrıca kanama nedeni ve kanama boyutu (belirgin / küçük-silik).
- **Kanama yok ise:** kanamasız bulgu (temiz normal, erken iskemi, hiperdens arter işareti, eski enfarkt, atrofi/küçük damar
  hastalığı, belirgin kalsifikasyon, hafif artefakt, diğer).
- Eski sürümdeki "Özel durum" alanı kaldırıldı (yerini "Kapsam" aldı); sütun eski kayıtlarla uyum için CSV'de durur.

## Çıktılar
- `etiketler.csv`: tetkik başına bir satır (Excel şablonuyla aynı sütunlar + seri ve kontrol). Excel’de açılabilir.
- `kutular.csv`: çizilen kutular (kesit, SOPInstanceUID, piksel koordinatları, alt tip).
- `kesitler.csv`: her tetkikin kesit sırası (kesit no ↔ SOPInstanceUID ↔ konum). Kesit 1 en alttaki (kafa tabanı yönü) kesittir.

Birden fazla eksenel seri varsa (ör. 5 mm ve 1 mm), varsayılan olarak 5 mm’ye en yakın seri açılır; üstteki listeden değiştirilebilir.
Topogram (localizer) ve okunamayan dosyalar atlanır.

**Bu CSV dosyaları hasta verisidir: hastane bilgisayarında / şifreli diskte kalır, GitHub’a, Drive’a veya mesajlaşma uygulamalarına konmaz.**
