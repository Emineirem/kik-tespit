"""Etiketleme arayüzünün sunucu tarafı testleri (sahte DICOM ile, gerçek hasta verisi yok)."""
import csv
import io
import sys
import tempfile
from pathlib import Path

KOK = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(KOK / "etiket_arayuzu"), str(KOK / "tests"), str(KOK / "src")]

import numpy as np
import pydicom
from fastapi.testclient import TestClient

import etiketle as et
from sahte_veri import dicom_bayt


def sahte_tetkikler(kok: Path):
    """T0001: tek seri, dosya sırası karışık. T0002: iki seri (5 mm ve 1 mm) + bir topogram (localizer) + bozuk dosya."""
    rng = np.random.default_rng(0)
    img = rng.normal(1054, 5, (64, 64))
    d1 = kok / "T0001"; d1.mkdir(parents=True)
    for k, i in enumerate([3, 0, 4, 1, 2]):
        (d1 / f"x{k}.dcm").write_bytes(dicom_bayt(f"SOP1_{i}", "ANON01", "ST1", "SE1", i * 5.0, img + i))
    d2 = kok / "T0002"; d2.mkdir()
    for i in range(6):
        (d2 / f"a{i}.dcm").write_bytes(dicom_bayt(f"SOP2a_{i}", "ANON02", "ST2", "SE_5mm", i * 5.0, img))
    for i in range(12):
        (d2 / f"b{i}").write_bytes(dicom_bayt(f"SOP2b_{i}", "ANON02", "ST2", "SE_1mm", i * 1.0, img))   # uzantısız
    ds = pydicom.dcmread(io.BytesIO(dicom_bayt("LOC", "ANON02", "ST2", "SE_LOC", 0, img)))
    ds.ImageType = ["ORIGINAL", "PRIMARY", "LOCALIZER"]; ds.save_as(d2 / "topogram.dcm", enforce_file_format=True)
    (d2 / "bozuk.dcm").write_bytes(b"DICOM degil")
    # 5 mm serisinin kalınlığını işaretle
    for f in d2.glob("a*.dcm"):
        ds = pydicom.dcmread(f); ds.SliceThickness = 5.0; ds.StudyDate = "20260514"; ds.save_as(f, enforce_file_format=True)
    for f in d2.glob("b[0-9]*"):
        ds = pydicom.dcmread(f); ds.SliceThickness = 1.0; ds.save_as(f, enforce_file_format=True)


def oku(y):
    with open(y, newline="", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def test_arayuz():
    d = Path(tempfile.mkdtemp()); sahte_tetkikler(d / "veri")
    c = TestClient(et.uygulama_kur(str(d / "veri"), str(d / "cikti"), "AH"))
    assert c.get("/").status_code == 200 and "Kafa İçi Kanama Etiketleme" in c.get("/").text
    assert c.get("/api/ayar").json()["etiketleyen"] == "AH"
    assert [t["kod"] for t in c.get("/api/tetkikler").json()] == ["T0001", "T0002"]

    # sıralama: dosya sırasından bağımsız, z artan; kesit sırası dosyası
    t = c.get("/api/tetkik/T0001").json()
    assert t["toplam"] == 5 and t["konumlar"] == [0.0, 5.0, 10.0, 15.0, 20.0] and t["hasta"] == "ANON01"
    ks = [r for r in oku(d / "cikti" / "kesitler.csv") if r["Tetkik kodu"] == "T0001"]
    assert [r["SOPInstanceUID"] for r in ks] == [f"SOP1_{i}" for i in range(5)]

    # seri seçimi: topogram ve bozuk dosya atlanır, varsayılan 5 mm serisi
    t2 = c.get("/api/tetkik/T0002").json()
    assert {s["uid"] for s in t2["seriler"]} == {"SE_5mm", "SE_1mm"} and t2["seri"] == "SE_5mm" and t2["toplam"] == 6
    assert c.get("/api/tetkik/T0002?seri=SE_1mm").json()["toplam"] == 12
    assert t2["tarih"] == "2026-05-14" and c.get("/api/tetkik/T0001").json()["tarih"] == ""   # DICOM StudyDate → çekim tarihi
    assert et._tarih("2026051") == "" and et._tarih("20260514") == "2026-05-14"

    # görüntü: PNG, model ön işlemesiyle aynı HU/pencere
    r = c.get("/api/kesit/T0001/1?seri=SE1&pencere=subdural")
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"
    from PIL import Image
    png = np.asarray(Image.open(io.BytesIO(r.content)))
    ds = pydicom.dcmread(next(p for p in (d / "veri" / "T0001").iterdir() if pydicom.dcmread(p).SOPInstanceUID == "SOP1_0"))
    beklenen = (et.pencerele(et.hu_dizisi(ds), *et.PENCERELER["subdural"]) * 255).round().astype(np.uint8)
    assert np.array_equal(png, beklenen)
    assert c.get("/api/kesit/T0001/9?seri=SE1").status_code == 404
    assert c.get("/api/tetkik/..%2F..%2Fetc").status_code == 404           # klasör dışına çıkılamaz

    # kontrol kuralları
    kaydet = lambda alan: c.post("/api/etiket/T0001", json={"seri": "SE1", "alanlar": alan}).json()
    temel = {"Etiketleyen": "AH", "Çekim tarihi": "2026-05-14"}
    ek = {"Kanama boyutu": "Belirgin"}
    assert kaydet({**temel})["kontrol"] == "Kanama alanı boş"
    assert kaydet({**temel, "Kanama": "Evet"})["kontrol"] == "Kanama var ama alt tip seçilmemiş"
    assert kaydet({**temel, "Kanama": "Evet", "Subdural": "Evet"})["kontrol"] == "Kesit aralığı eksik"
    assert kaydet({**temel, "Kanama": "Evet", "Subdural": "Evet", "Başlangıç kesiti": 4, "Bitiş kesiti": 2})["kontrol"] == "Başlangıç bitişten büyük"
    assert kaydet({**temel, "Kanama": "Evet", "Subdural": "Evet", "Başlangıç kesiti": 2, "Bitiş kesiti": 9})["kontrol"] == "Bitiş kesiti toplamı aşıyor"
    tam = {**temel, "Kanama": "Evet", "Subdural": "Evet", "Başlangıç kesiti": 2, "Bitiş kesiti": 4}
    assert kaydet(tam)["kontrol"] == "Kanama boyutu seçilmemiş"
    assert kaydet({**tam, **ek, "Çekim tarihi": ""})["kontrol"] == "Çekim tarihi boş"
    assert kaydet({**tam, **ek, "Çekim tarihi": "14.05.2026"})["kontrol"] == "Çekim tarihi YYYY-AA-GG olmalı"
    # kapsam dışı: kanama etiketi gerekmez, yalnız neden
    assert kaydet({"Kapsam": "Dışla: tümör"})["kontrol"] == "Dışlandı"
    assert kaydet({"Kapsam": "Dışla: diğer (nota yazın)"})["kontrol"] == "Dışlama nedeni nota yazılmamış"
    assert kaydet({"Kapsam": "Dışla: diğer (nota yazın)", "Not": "ince kesit yok"})["kontrol"] == "Dışlandı"
    assert {t["kod"]: t["durum"] for t in c.get("/api/tetkikler").json()}["T0001"] == "dislandi"
    r = kaydet({**tam, **ek, "Kapsam": "Dahil"})
    assert r["kontrol"] == "Tamam" and r["etiket"]["Başlangıç konumu (mm)"] == 5.0 and r["etiket"]["Bitiş konumu (mm)"] == 15.0
    # kanama "Hayır" yapılınca alt tip ve aralık temizlenir
    hayir = {**temel, **ek, "Kanama": "Hayır", "Epidural": "Evet", "Başlangıç kesiti": 3}
    r = c.post("/api/etiket/T0002", json={"seri": "SE_5mm", "alanlar": hayir}).json()
    assert r["kontrol"] == "Kanamasız bulgu seçilmemiş"
    r = c.post("/api/etiket/T0002", json={"seri": "SE_5mm", "alanlar": {**hayir, "Kanamasız bulgu": "Diğer (nota yazın)"}}).json()
    assert r["kontrol"] == "Bulgu nota yazılmamış"
    r = c.post("/api/etiket/T0002", json={"seri": "SE_5mm", "alanlar": {**hayir, "Kanamasız bulgu": "Hiperdens arter işareti"}}).json()
    assert r["kontrol"] == "Tamam" and r["etiket"]["Epidural"] == "Hayır" and r["etiket"]["Başlangıç kesiti"] == ""
    assert r["etiket"]["Kanama boyutu"] == "" and "Kanama nedeni" not in r["etiket"]

    rows = oku(d / "cikti" / "etiketler.csv")
    assert [x["Tetkik kodu"] for x in rows] == ["T0001", "T0002"]            # tetkik başına tek satır
    assert rows[0]["Subdural"] == "Evet" and rows[0]["Kontrol"] == "Tamam" and rows[0]["Toplam kesit sayısı"] == "5"
    durumlar = {t["kod"]: t["durum"] for t in c.get("/api/tetkikler").json()}
    assert durumlar == {"T0001": "tamam", "T0002": "tamam"}
    assert c.get("/api/tetkik/T0001").json()["etiket"]["Subdural"] == "Evet"   # yeniden açınca etiket gelir

    # kutular
    kutu = {"kesit": 3, "x1": 40, "y1": 10, "x2": 20, "y2": 30, "alt_tip": "Subdural", "etiketleyen": "AH"}
    assert c.post("/api/kutular/T0001", json={"seri": "SE1", "kutular": [kutu, {**kutu, "kesit": 4}]}).json()["sayi"] == 2
    kr = oku(d / "cikti" / "kutular.csv")
    assert len(kr) == 2 and kr[0]["x1"] == "20" and kr[0]["x2"] == "40" and kr[0]["SOPInstanceUID"] == "SOP1_2"
    assert c.post("/api/kutular/T0001", json={"seri": "SE1", "kutular": [kutu]}).json()["sayi"] == 1   # değiştirme, ekleme değil
    assert len(oku(d / "cikti" / "kutular.csv")) == 1
    assert c.post("/api/kutular/T0001", json={"seri": "SE1", "kutular": [{**kutu, "kesit": 99}]}).status_code == 400
    assert len(c.get("/api/tetkik/T0001").json()["kutular"]) == 1
    print("Etiketleme arayüzü sunucu testi geçti ✓")


if __name__ == "__main__":
    test_arayuz()


def test_klasor_yukleme():
    """Sürükle-bırak: dosyalar tetkiklere (StudyInstanceUID) göre ayrılır, tekrar yüklenen atlanır, DICOM olmayan atlanır."""
    d = Path(tempfile.mkdtemp()); sahte_tetkikler(d / "kaynak")
    c = TestClient(et.uygulama_kur(str(d / "depo"), str(d / "cikti"), "AH"))
    parti = "a" * 32
    for f in sorted((d / "kaynak").rglob("*")):
        if f.is_file():
            yol = "Hastalar/" + f.relative_to(d / "kaynak").as_posix()
            assert c.post(f"/api/yukle/dosya?parti={parti}&yol={yol}", content=f.read_bytes()).status_code == 200
    assert c.post(f"/api/yukle/dosya?parti={parti}&yol=../../kacak.dcm", content=b"x").status_code == 200
    assert not (d / "kacak.dcm").exists() and not (d / "depo" / "kacak.dcm").exists()   # klasör dışına yazamaz
    r = c.post(f"/api/yukle/bitir?parti={parti}").json()
    assert sorted(r["yeni"]) == ["T0001", "T0002"] and r["dicom_olmayan"] == 2          # bozuk.dcm + kacak.dcm
    assert [t["kod"] for t in c.get("/api/tetkikler").json()] == ["T0001", "T0002"]
    assert c.get("/api/tetkik/T0001").json()["toplam"] == 5
    parti2 = "b" * 32
    f = next((d / "kaynak" / "T0001").iterdir())
    c.post(f"/api/yukle/dosya?parti={parti2}&yol=T0001/{f.name}", content=f.read_bytes())
    r = c.post(f"/api/yukle/bitir?parti={parti2}").json()
    assert r["yeni"] == [] and r["zaten_vardi"] == ["T0001"]
    assert c.post("/api/yukle/bitir?parti=zz").status_code == 404


def test_cizim_maske_video():
    """Elle çizim: çokgen kaydı + içi doldurulmuş maske PNG'si (alt tip kodu), silince maske de silinir; video kaydı."""
    from PIL import Image
    d = Path(tempfile.mkdtemp()); sahte_tetkikler(d / "veri")
    c = TestClient(et.uygulama_kur(str(d / "veri"), str(d / "cikti"), "AH"))
    c.get("/api/tetkik/T0001")
    kare = [[10, 10], [30, 10], [30, 30], [10, 30]]
    r = c.post("/api/cizimler/T0001", json={"seri": "SE1", "cizimler": [
        {"kesit": 2, "noktalar": kare, "alt_tip": "Subdural"}, {"kesit": 2, "noktalar": [[40, 40], [50, 40], [45, 50]], "alt_tip": "Epidural"},
        {"kesit": 3, "noktalar": [[1, 1], [2, 2]], "alt_tip": "Subdural"}]}).json()          # 2 noktalı çizim atlanır
    assert r == {"sayi": 2, "maskeli_kesit": 1}
    pngs = list((d / "cikti" / "maskeler" / "T0001").rglob("*.png"))
    assert len(pngs) == 1 and pngs[0].name.startswith("kesit002_")
    m = np.asarray(Image.open(pngs[0]))
    assert m.shape == (64, 64) and m[20, 20] == 5 and m[43, 45] == 1 and m[0, 0] == 0 and (m == 5).sum() == 21 * 21
    t = c.get("/api/tetkik/T0001").json()
    assert len(t["cizimler"]) == 2 and t["cizimler"][0]["Maske kodu"] == "5"
    assert c.post("/api/cizimler/T0001", json={"seri": "SE1", "cizimler": []}).json()["sayi"] == 0
    assert not list((d / "cikti" / "maskeler" / "T0001").rglob("*.png"))
    assert c.post("/api/cizimler/T0001", json={"seri": "SE1", "cizimler": [{"kesit": 99, "noktalar": kare}]}).status_code == 400
    v = c.post("/api/video?ad=T0001", content=b"webm").json()["dosya"]
    assert Path(v).read_bytes() == b"webm" and Path(v).parent.name == "videolar"
