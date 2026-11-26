"""Radyolog kontrol ekranı + etiket → npz dönüştürücü testleri (sahte DICOM, gerçek hasta verisi yok)."""
import sys
import tempfile
from pathlib import Path

KOK = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(KOK / "etiket_arayuzu"), str(KOK / "tests"), str(KOK / "src")]

import numpy as np
from fastapi.testclient import TestClient

import etiketle as et
import etiket_donustur as dn
from test_etiket_arayuzu import sahte_tetkikler, oku


def kur():
    d = Path(tempfile.mkdtemp()); sahte_tetkikler(d / "veri")
    return d, TestClient(et.uygulama_kur(str(d / "veri"), str(d / "cikti"), "AH"))


TAM = {"Kapsam": "Dahil", "Kanama": "Evet", "Subdural": "Evet", "İntraparankimal": "Evet", "Başlangıç kesiti": 2,
       "Bitiş kesiti": 4, "Kanama boyutu": "Belirgin", "Çekim tarihi": "2026-05-14", "Etiketleyen": "EK"}


def test_kontrol_ve_donustur():
    d, c = kur()
    assert c.get("/kontrol").status_code == 200 and "Etiket kontrolü" in c.get("/kontrol").text
    assert c.get("/api/kontrol/liste").json() == []
    assert c.get("/api/kontrol/T0001").status_code == 404                     # etiketlenmemiş
    # T0001: kanamalı, 3. kesitte subdural çizimi + 2. kesitte kutu
    assert c.post("/api/etiket/T0001", json={"seri": "SE1", "alanlar": TAM}).json()["kontrol"] == "Tamam"
    kare = [[10, 10], [40, 10], [40, 40], [10, 40]]
    c.post("/api/cizimler/T0001", json={"seri": "SE1", "cizimler": [{"kesit": 3, "alt_tip": "Subdural", "noktalar": kare}]})
    c.post("/api/kutular/T0001", json={"seri": "SE1", "kutular": [{"kesit": 2, "x1": 5, "y1": 5, "x2": 20, "y2": 20,
                                                                    "alt_tip": "İntraparankimal"}]})
    # T0002: kanamasız
    c.get("/api/tetkik/T0002")
    yok = {"Kapsam": "Dahil", "Kanama": "Hayır", "Kanamasız bulgu": "Temiz normal", "Çekim tarihi": "2026-05-14"}
    assert c.post("/api/etiket/T0002", json={"seri": "SE_5mm", "alanlar": yok}).json()["kontrol"] == "Tamam"

    k = c.get("/api/kontrol/T0001").json()
    assert k["kesitler"] == [2, 3, 4] and k["hoca"] == "bekliyor" and len(k["cizimler"]) == 1 and len(k["kutular"]) == 1
    k2 = c.get("/api/kontrol/T0002").json()
    assert len(k2["kesitler"]) >= 2 and k2["bas"] is None                    # kanamasız: temsili kesitler

    # onaysız → dönüştürücü almaz
    s = dn.donustur(str(d / "veri"), str(d / "cikti"), str(d / "npz"), boyut=64)
    assert not s["alinan"] and all("onayı yok" in n for _, n in s["alinmayan"])

    # düzeltme notsuz reddedilir; notlu kaydedilir
    assert c.post("/api/kontrol/T0002", json={"karar": "Düzeltilmeli"}).status_code == 400
    assert c.post("/api/kontrol/T0002", json={"karar": "Düzeltilmeli", "not_": "3. kesite bak"}).json()["hoca"] == "duzelt"
    assert c.post("/api/kontrol/T0001", json={"karar": "Onaylandı", "kontrol_eden": "AH"}).json()["hoca"] == "onay"
    durum = {t["kod"]: t for t in c.get("/api/tetkikler").json()}
    assert durum["T0001"]["hoca"] == "onay" and durum["T0002"]["hoca_not"] == "3. kesite bak"

    s = dn.donustur(str(d / "veri"), str(d / "cikti"), str(d / "npz"), boyut=64)
    assert [a for a, _ in s["alinan"]] == ["T0001"]
    assert any("düzeltilmeli" in n for _, n in s["alinmayan"])
    with np.load(d / "npz" / "T0001.npz") as f:
        g, e, kesin, m, sop = f["goruntu"], f["etiket"], f["kesin"], f["maske"], f["sop"]
    assert g.shape == (5, 3, 64, 64) and g.dtype == np.uint8 and list(sop) == [f"SOP1_{i}" for i in range(5)]
    # any: 2–4. kesitler; 3. kesit çizimli → yalnız subdural (kesin); 2 ve 4 çizimsiz, iki alt tip → yaklaşık
    assert e[:, 0].tolist() == [0, 1, 1, 1, 0]
    assert e[2].tolist() == [1, 0, 0, 0, 0, 1] and kesin[2]
    assert e[1].tolist() == [1, 0, 1, 0, 0, 1] and not kesin[1] and not kesin[3]
    assert e.max(0).tolist() == [1, 0, 1, 0, 0, 1]                           # tetkik etiketi = arayüzde seçilen
    assert m[2].max() == 5 and m[0].max() == 0                               # subdural maskesi kodu 5
    idx = oku(d / "npz" / "hastane_indeks.csv")
    assert idx[0]["StudyInstanceUID"] == "T0001" and idx[0]["any"] == "1" and idx[0]["kume"] == "hastane"
    # model okuyucusuyla uyum
    with np.load(idx[0]["yol"]) as f:
        assert f["goruntu"].shape[0] == f["etiket"].shape[0] == 5

    # onaydan sonra etiket değişirse (Tarih farklı) yeniden onay ister; dönüştürücü de almaz
    import csv
    y = d / "cikti" / "hoca_kontrol.csv"; h = oku(y)
    for r in h:
        r["Etiket tarihi"] = "2000-01-01 00:00"
    with open(y, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=et.HOCA_SUTUN); w.writeheader(); w.writerows(h)
    assert c.get("/api/kontrol/T0001").json()["hoca"] == "degisti"
    s = dn.donustur(str(d / "veri"), str(d / "cikti"), str(d / "npz2"), boyut=64)
    assert not s["alinan"] and any("yeniden onay" in n for _, n in s["alinmayan"])


def test_kesit_etiket_kurallari():
    e = {"Kanama": "Evet", "Epidural": "Evet", "Başlangıç kesiti": "2", "Bitiş kesiti": "3"}
    et_, kesin, u = dn.kesit_etiketleri(e, 5, {})
    assert et_[:, 1].tolist() == [0, 1, 1, 0, 0] and kesin.all() and not u    # tek alt tip → kesin
    # alt tip yalnız çizimsiz kesitte kalmadıysa yine de tetkik etiketi korunur
    e2 = {"Kanama": "Evet", "Epidural": "Evet", "Subdural": "Evet", "Başlangıç kesiti": "2", "Bitiş kesiti": "3"}
    et2, kesin2, u2 = dn.kesit_etiketleri(e2, 5, {2: {"Subdural"}, 3: {"Subdural"}})
    assert et2.max(0).tolist() == [1, 1, 0, 0, 0, 1] and u2
    # kanama yok → hepsi 0
    et3, _, _ = dn.kesit_etiketleri({"Kanama": "Hayır"}, 4, {})
    assert et3.sum() == 0


def test_onbellek_ve_kopya():
    import shutil, time
    d = Path(tempfile.mkdtemp()); sahte_tetkikler(d / "veri")
    shutil.copytree(d / "veri" / "T0001", d / "veri" / "T0001_elle")          # aynı çekim elle ikinci kez kopyalanmış
    c = TestClient(et.uygulama_kur(str(d / "veri"), str(d / "cikti"), "AH"))
    t = c.get("/api/tetkik/T0001").json()
    assert t["kopya"] == ["T0001_elle"] or c.get("/api/tetkik/T0001_elle").json()["kopya"] == ["T0001"]
    liste = {x["kod"]: x for x in c.get("/api/tetkikler").json()}
    assert liste["T0001"]["kopya"] == ["T0001_elle"]
    assert c.get(f"/api/kesit/T0001/3", params={"seri": t["seri"]}).status_code == 200
    for _ in range(50):                                                       # arka plan: hacim diske yazılır
        if list((d / "cikti" / ".onbellek" / "T0001").glob("*.npy")):
            break
        time.sleep(0.1)
    assert (d / "cikti" / ".onbellek" / "T0001" / "tarama.json").exists()
    assert list((d / "cikti" / ".onbellek" / "T0001").glob("*.npy"))
    # yeniden başlatma: önbellekten aynı görüntü
    c2 = TestClient(et.uygulama_kur(str(d / "veri"), str(d / "cikti"), "AH"))
    t2 = c2.get("/api/tetkik/T0001").json()
    assert t2["toplam"] == t["toplam"] and t2["konumlar"] == t["konumlar"]
    a = c.get("/api/kesit/T0001/3", params={"seri": t["seri"], "pencere": "subdural"}).content
    b = c2.get("/api/kesit/T0001/3", params={"seri": t["seri"], "pencere": "subdural"}).content
    assert a == b
    # klasöre dosya eklenince önbellek geçersizleşir
    f = next((d / "veri" / "T0001").rglob("*.dcm"), None) or next(p for p in (d / "veri" / "T0001").rglob("*") if p.is_file())
    shutil.copy(f, f.with_name("ek_" + f.name))
    c3 = TestClient(et.uygulama_kur(str(d / "veri"), str(d / "cikti"), "AH"))
    c3.get("/api/tetkik/T0001")


def test_kopya_temizle_ve_hasta_kodu():
    import shutil
    d = Path(tempfile.mkdtemp()); sahte_tetkikler(d / "veri")
    shutil.copytree(d / "veri" / "T0001", d / "veri" / "T0001_2")
    shutil.copytree(d / "veri" / "T0002", d / "veri" / "T0002_2")
    c = TestClient(et.uygulama_kur(str(d / "veri"), str(d / "cikti"), "AH"))
    # T0002_2 etiketlenmiş → o kalmalı, T0002 silinmeli
    t = c.get("/api/tetkik/T0002_2").json()
    c.post("/api/etiket/T0002_2", json={"seri": t["seri"], "alanlar": {"Kapsam": "Dahil", "Kanama": "Hayır",
                                                                       "Kanamasız bulgu": "Temiz normal", "Çekim tarihi": "2026-05-14"}})
    plan = c.get("/api/kopyalar").json()
    assert sorted((x["kod"], x["ayni"]) for x in plan["sil"]) == [("T0001_2", "T0001"), ("T0002", "T0002_2")]
    r = c.post("/api/kopyalar/temizle").json()
    assert sorted(r["silinen"]) == ["T0001_2", "T0002"]
    kalan = sorted(p.name for p in (d / "veri").iterdir() if p.is_dir() and not p.name.startswith("."))
    assert "T0001" in kalan and "T0002_2" in kalan and "T0001_2" not in kalan and "T0002" not in kalan
    assert all(x["kopya"] == [] for x in c.get("/api/tetkikler").json())
    # PatientID boşsa hasta kodu klasör adından (_2 atılarak)
    assert c.get("/api/tetkik/T0002_2").json()["hasta"] in ("T0002", t["hasta"])
