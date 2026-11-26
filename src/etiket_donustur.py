"""
Etiketleme arayüzünün çıktılarını (etiketler.csv, kesitler.csv, cizimler.csv, maskeler/, hoca_kontrol.csv) modelin
okuduğu npz biçimine çevirir. RSNA ve CQ500 npz'leriyle AYNI biçim ve AYNI ön işleme (ich_veri.kesit_on_isle):

    <cikti>/<tetkik kodu>.npz
        goruntu : (N, 3, boyut, boyut) uint8  — beyin / subdural / yumuşak doku pencereleri
        sop     : (N,)  SOPInstanceUID (kesit sırası: 1. kesit en alt)
        etiket  : (N, 6) int8  — any, epidural, intraparenchymal, intraventricular, subarachnoid, subdural
        kesin   : (N,)  bool   — kesitin alt tip etiketi kesin mi (aşağıya bakın)
        maske   : (N, boyut, boyut) uint8 — çizim maskesi: 0 yok, 1–5 alt tip, 255 alt tipi seçilmemiş çizim
    <cikti>/hastane_indeks.csv  — eğitim defterlerinin okuduğu indeks (StudyInstanceUID, PatientID, kume, yol, 6 etiket)
    <cikti>/donusum_raporu.txt  — alınan / alınmayan tetkikler ve nedenleri

Kesit etiketi kuralları (arayüzde girilenlerden):
    * "any": Başlangıç–Bitiş kesiti arasındaki her kesit 1, dışındakiler 0. Aralık dışında çizim varsa o kesit de 1.
    * Alt tip: çizim yapılmış kesitte çizilen alt tip(ler) (kesin).
      Çizimsiz ama aralık içindeki kesitte: tetkikte tek alt tip varsa o alt tip (kesin); birden çok alt tip varsa
      hepsi yazılır ve kesin = False (hangi kesitte hangisinin olduğu girilmemiş: yaklaşık).
    * Tetkik etiketi (kesitlerin en büyüğü) her zaman arayüzde seçilen alt tiplerle birebir aynıdır; kod bunu denetler.

Varsayılan olarak YALNIZCA radyoloğun "Onaylandı" dediği ve arayüz kontrolü "Tamam" olan tetkikler alınır.

GÜVENLİK: Hastane verisi bu bilgisayarda kalır; bu betik hiçbir şeyi internete göndermez. Çıktı npz'ler de hasta
verisidir: Drive / Colab / GitHub / WhatsApp'a yüklemeyin.

Kullanım:
    python src/etiket_donustur.py --klasor D:/anonim_tetkikler --etiketler D:/anonim_tetkikler_etiketler --cikti D:/hastane_npz
    (onaysızları da almak için --onaysiz-da)
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
from pathlib import Path

import numpy as np
import pydicom

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ich_veri import ETIKETLER, kesit_on_isle  # noqa: E402

ARAYUZ_ALT = ["Epidural", "İntraparankimal", "İntraventriküler", "Subaraknoid", "Subdural"]   # arayüzdeki sıra = ETIKETLER[1:]
MASKE_KODU = {a: i + 1 for i, a in enumerate(ARAYUZ_ALT)}


def _oku(yol: Path) -> list[dict]:
    if not yol.exists():
        return []
    with open(yol, newline="", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def _guvenli_ad(ad: str) -> str:          # etiketle.py ile aynı (maske klasör adları için)
    ad = re.sub(r"[^0-9A-Za-zÇĞİÖŞÜçğıöşü_.-]+", "_", ad).strip("._")
    return ad[:60] or "tetkik"


def _maske_oku(yol: Path, boyut: int) -> np.ndarray:
    from PIL import Image
    m = Image.open(yol)
    if m.size != (boyut, boyut):
        m = m.resize((boyut, boyut), Image.NEAREST)        # alt tip kodları karışmasın
    return np.asarray(m, np.uint8)


def _yeniden_tara(VERI: Path, kod: str, uid: str) -> list[dict]:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "etiket_arayuzu"))
    from etiketle import seri_tara
    s = seri_tara(VERI / kod).get(uid)
    if not s:
        return []
    return [{"Kesit": str(i), "SOPInstanceUID": sop, "Dosya": os.path.relpath(y, VERI)}
            for i, (_, y, sop) in enumerate(s["dosyalar"], 1)]


def kesit_etiketleri(e: dict, toplam: int, cizim_tipleri: dict[int, set]) -> tuple[np.ndarray, np.ndarray, list[str]]:
    """e: etiketler.csv satırı; cizim_tipleri: {kesit no (1'den): {alt tip adları}} → (N,6) etiket, (N,) kesin, uyarılar"""
    et = np.zeros((toplam, 6), np.int8); kesin = np.ones(toplam, bool); uyari = []
    if e.get("Kanama") != "Evet":
        if cizim_tipleri:
            uyari.append("kanama 'Hayır' ama çizim var: çizimler yok sayıldı")
        return et, kesin, uyari
    tetkik_alt = [a for a in ARAYUZ_ALT if e.get(a) == "Evet"]
    bas, bit = int(e["Başlangıç kesiti"]), int(e["Bitiş kesiti"])
    for k in range(1, toplam + 1):
        cizili = cizim_tipleri.get(k, set())
        if not (bas <= k <= bit) and not cizili:
            continue
        if not (bas <= k <= bit):
            uyari.append(f"{k}. kesitte aralık ({bas}–{bit}) dışında çizim var: kanama sayıldı")
        et[k - 1, 0] = 1
        bilinen = cizili & set(ARAYUZ_ALT)
        if bilinen:
            tipler = bilinen
        elif len(tetkik_alt) == 1:
            tipler = set(tetkik_alt)
        else:
            tipler = set(tetkik_alt); kesin[k - 1] = False
        for a in tipler:
            et[k - 1, 1 + ARAYUZ_ALT.index(a)] = 1
    # tetkik etiketi = kesitlerin en büyüğü, arayüzde seçilenle aynı olmalı
    for a in tetkik_alt:
        j = 1 + ARAYUZ_ALT.index(a)
        if not et[:, j].any():                      # bu alt tip hiçbir kesite düşmedi (tüm kesitler başka tiple çizilmiş)
            aralik = slice(bas - 1, bit)
            sec = (et[aralik, 0] == 1) & (np.array([not cizim_tipleri.get(k) for k in range(bas, bit + 1)]))
            hedef = np.arange(bas - 1, bit)[sec] if sec.any() else np.arange(bas - 1, bit)
            et[hedef, j] = 1; kesin[hedef] = False
            uyari.append(f"{a}: hiçbir çizimde yok; aralıktaki kesitlere yaklaşık olarak yazıldı")
    fazla = [ARAYUZ_ALT[j - 1] for j in range(1, 6) if et[:, j].any() and ARAYUZ_ALT[j - 1] not in tetkik_alt]
    if fazla:
        uyari.append(f"çizimde var ama tetkikte seçilmemiş alt tip: {', '.join(fazla)} (tetkik etiketine eklendi; "
                     "arayüzde düzeltin)")
    return et, kesin, uyari


def donustur(veri: str, etiket_klasoru: str, cikti: str, boyut: int = 256, onaysiz_da: bool = False) -> dict:
    VERI, ET, OUT = Path(veri), Path(etiket_klasoru), Path(cikti)
    OUT.mkdir(parents=True, exist_ok=True)
    etiketler = _oku(ET / "etiketler.csv")
    if not etiketler:
        raise SystemExit(f"{ET / 'etiketler.csv'} yok ya da boş. --etiketler klasörünü kontrol edin.")
    kesitler, cizimler = _oku(ET / "kesitler.csv"), _oku(ET / "cizimler.csv")
    hoca = {r["Tetkik kodu"]: r for r in _oku(ET / "hoca_kontrol.csv")}
    alinan, alinmayan, indeks = [], [], []
    for e in etiketler:
        kod, uid = e["Tetkik kodu"], e["Seri UID"]
        if e.get("Kontrol") == "Dışlandı":
            alinmayan.append((kod, f"dışlandı ({e.get('Kapsam', '')})")); continue
        if e.get("Kontrol") != "Tamam":
            alinmayan.append((kod, f"arayüz kontrolü: {e.get('Kontrol', '')}")); continue
        h = hoca.get(kod)
        onayli = (h is not None and h.get("Karar") == "Onaylandı" and h.get("Seri UID") == uid
                  and h.get("Etiket tarihi") == e.get("Tarih"))
        if not onayli and not onaysiz_da:
            neden = ("radyolog onayı yok" if h is None else
                     f"radyolog: düzeltilmeli ({h.get('Not', '')})" if h.get("Karar") != "Onaylandı" else
                     "onaydan sonra etiket değişmiş: yeniden onay gerekli")
            alinmayan.append((kod, neden)); continue
        sira = sorted((r for r in kesitler if r["Tetkik kodu"] == kod and r["Seri UID"] == uid), key=lambda r: int(r["Kesit"]))
        toplam = int(e["Toplam kesit sayısı"])
        if len(sira) != toplam:                     # kesitler.csv'de yoksa seriyi arayüzle aynı kuralla yeniden tara
            sira = _yeniden_tara(VERI, kod, uid)
        if len(sira) != toplam:
            alinmayan.append((kod, f"kesit listesi eksik ({len(sira)}/{toplam}); arayüzde tetkiki bir kez açın")); continue
        cz = [r for r in cizimler if r["Tetkik kodu"] == kod and r["Seri UID"] == uid]
        cizim_tipleri: dict[int, set] = {}
        for r in cz:
            cizim_tipleri.setdefault(int(r["Kesit"]), set()).add(r["Alt tip"])
        et, kesin, uyari = kesit_etiketleri(e, toplam, cizim_tipleri)
        gor, sops, hata = [], [], None
        for r in sira:
            y = VERI / r["Dosya"]
            try:
                ds = pydicom.dcmread(str(y), force=True)
                if str(getattr(ds, "SOPInstanceUID", "")) not in ("", r["SOPInstanceUID"]):
                    raise ValueError(f"{r['Kesit']}. kesitin dosyası değişmiş (SOPInstanceUID farklı)")
                gor.append(kesit_on_isle(ds, boyut)); sops.append(r["SOPInstanceUID"])
            except Exception as ex:
                hata = f"{r['Kesit']}. kesit okunamadı: {type(ex).__name__}: {str(ex)[:120]}"; break
        if hata:
            alinmayan.append((kod, hata)); continue
        maske = np.zeros((toplam, boyut, boyut), np.uint8)
        md = ET / "maskeler" / kod / _guvenli_ad(uid)[-24:]
        for k in cizim_tipleri:
            bulunan = sorted(md.glob(f"kesit{k:03d}_*.png")) if md.is_dir() else []
            if bulunan:
                maske[k - 1] = _maske_oku(bulunan[0], boyut)
            else:
                uyari.append(f"{k}. kesitin maske PNG'si bulunamadı")
        y = OUT / f"{_guvenli_ad(kod)}.npz"; tmp = OUT / f".{y.stem}.tmp.npz"
        np.savez_compressed(tmp, goruntu=np.stack(gor), sop=np.array(sops), etiket=et, kesin=kesin, maske=maske)
        os.replace(tmp, y)
        tet = et.max(0)
        indeks.append({"StudyInstanceUID": kod, "PatientID": e.get("Hasta kodu") or re.sub(r"_\d+$", "", kod), "kume": "hastane",
                       "yol": str(y), **{k_: int(v) for k_, v in zip(ETIKETLER, tet)},
                       "radyolog_onayi": "evet" if onayli else "hayır", "yaklasik_kesit": int((~kesin).sum())})
        alinan.append((kod, uyari))
    sutun = ["StudyInstanceUID", "PatientID", "kume", "yol", *ETIKETLER, "radyolog_onayi", "yaklasik_kesit"]
    with open(OUT / "hastane_indeks.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=sutun); w.writeheader(); w.writerows(indeks)
    satirlar = [f"Alınan tetkik: {len(alinan)}   Alınmayan: {len(alinmayan)}", ""]
    for kod, u in alinan:
        satirlar.append(f"ALINDI  {kod}" + ("" if not u else "  ⚠ " + " | ".join(u)))
    for kod, n in alinmayan:
        satirlar.append(f"ALINMADI {kod}: {n}")
    (OUT / "donusum_raporu.txt").write_text("\n".join(satirlar) + "\n", encoding="utf-8")
    return {"alinan": alinan, "alinmayan": alinmayan, "indeks": str(OUT / "hastane_indeks.csv")}


def main():
    import logging, warnings
    warnings.filterwarnings("ignore"); logging.getLogger("pydicom").setLevel(logging.ERROR)
    ap = argparse.ArgumentParser(description="Etiketleme arayüzü çıktıları → model npz")
    ap.add_argument("--klasor", required=True, help="Arayüzün tetkik klasörü (DICOM'lar)")
    ap.add_argument("--etiketler", default=None, help="Arayüzün etiket klasörü (varsayılan: <klasor>_etiketler)")
    ap.add_argument("--cikti", required=True, help="npz'lerin yazılacağı klasör (bu bilgisayarda kalmalı)")
    ap.add_argument("--boyut", type=int, default=256)
    ap.add_argument("--onaysiz-da", action="store_true", help="radyolog onayı olmayan (ama kontrolü Tamam) tetkikleri de al")
    a = ap.parse_args()
    s = donustur(a.klasor, a.etiketler or str(Path(a.klasor).resolve()) + "_etiketler", a.cikti, a.boyut, a.onaysiz_da)
    print(f"Alınan: {len(s['alinan'])}  Alınmayan: {len(s['alinmayan'])}")
    for kod, n in s["alinmayan"]:
        print(f"  alınmadı {kod}: {n}")
    for kod, u in s["alinan"]:
        for x in u:
            print(f"  ⚠ {kod}: {x}")
    print("İndeks:", s["indeks"])


if __name__ == "__main__":
    main()
