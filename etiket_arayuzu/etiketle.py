"""
Kafa içi kanama etiketleme arayüzü (yerel, internetsiz).

Çalıştırma:
    python etiketle.py --klasor D:/anonim_tetkikler --cikti D:/etiketler --etiketleyen AH

Sonra tarayıcıda http://127.0.0.1:8765 adresini açın (program kendisi de açmayı dener).

Klasör yapısı: her tetkik ayrı bir alt klasörde (ör. T0001/, T0002/ …), içinde o tetkikin DICOM dosyaları.
Çıktılar (--cikti klasöründe):
    etiketler.csv  : tetkik başına bir satır (Excel şablonuyla aynı sütunlar + seri ve kontrol)
    kutular.csv    : çizilen kanama kutuları (kesit ve piksel koordinatları)
    kesitler.csv   : her tetkikin kesit sırası (kesit no ↔ SOPInstanceUID ↔ konum)

GÜVENLİK: Sunucu yalnızca bu bilgisayardan erişilebilir (127.0.0.1). Hiçbir veri internete gönderilmez.
"""
from __future__ import annotations

import argparse
import csv
import io
import os
import sys
import threading
import webbrowser
from collections import OrderedDict
from datetime import datetime
from pathlib import Path

import numpy as np
import pydicom
import re
import shutil
import uuid

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel

KOK = Path(__file__).resolve().parent


def _surum() -> str:
    """Kod dosyalarının değişiklik zamanından kısa sürüm etiketi (güncelleme sonrası eski sunucuyu tanımak için)."""
    import hashlib
    h = hashlib.md5()
    for f in (KOK / "etiketle.py", KOK / "static" / "index.html", KOK / "static" / "kontrol.html"):
        try:
            h.update(f.read_bytes())
        except OSError:
            pass
    return h.hexdigest()[:10]


SURUM = _surum()
sys.path.insert(0, str(KOK.parent / "src"))
from ich_veri import hu_dizisi, pencerele, PENCERELER  # noqa: E402  (ön işleme modelle aynı)

ALT_TIPLER = ["Epidural", "İntraparankimal", "İntraventriküler", "Subaraknoid", "Subdural"]
OZEL_DURUMLAR = ["Yok", "Postoperatif", "Kraniektomi / kemik defekti", "Şant veya metal artefaktı",
                 "Hareket artefaktı", "Diğer (nota yazın)"]
EMIN = ["Emin", "Kısmen emin", "Emin değil"]
# Veri toplama protokolü (Kasım 2026): kapsam dışı tetkikler kanama etiketi girilmeden yalnız nedeniyle kaydedilir.
KAPSAM = ["Dahil", "Dışla: şant / kraniotomi / kraniektomi", "Dışla: tümör", "Dışla: yerleşik enfarkt",
          "Dışla: kontrastlı / tanı konamayan görüntü", "Dışla: 18 yaş altı", "Dışla: aynı hastanın tekrar çekimi",
          "Dışla: diğer (nota yazın)"]
KANAMASIZ_BULGU = ["", "Temiz normal", "Erken iskemi bulgusu", "Hiperdens arter işareti", "Eski enfarkt",
                   "Atrofi / küçük damar hastalığı", "Belirgin kalsifikasyon", "Hafif artefakt (okunabilir)",
                   "Diğer (nota yazın)"]
KANAMA_NEDENI = ["", "Travma", "Spontan / hemorajik inme", "Anevrizma", "Damar malformasyonu (AVM vb.)", "Bilinmiyor"]
KANAMA_BOYUTU = ["", "Belirgin", "Küçük / silik"]
INME_KODU = ["Bilinmiyor", "Evet", "Hayır"]
KESIT_SIRASI = "1 = en alt kesit (kafa tabanı yönü)"

ETIKET_SUTUN = (["Tetkik kodu", "Hasta kodu", "Seri UID", "Çekim tarihi", "İnme kodu", "Kapsam", "Toplam kesit sayısı",
                 "Kesit sırası", "Kanama"] + ALT_TIPLER +
                ["Kanama boyutu", "Kanamasız bulgu", "Başlangıç kesiti", "Bitiş kesiti",
                 "Başlangıç konumu (mm)", "Bitiş konumu (mm)", "Özel durum", "Not", "Etiketleyen", "Tarih",
                 "Kontrol"])          # "Özel durum": eski sürümle uyum için tutulur, arayüzde artık "Kapsam" kullanılır
KUTU_SUTUN = ["Tetkik kodu", "Seri UID", "Kesit", "Konum (mm)", "SOPInstanceUID", "x1", "y1", "x2", "y2",
              "Alt tip", "Etiketleyen", "Tarih"]
KESIT_SUTUN = ["Tetkik kodu", "Seri UID", "Kesit", "SOPInstanceUID", "Konum (mm)", "Dosya"]
CIZIM_SUTUN = ["Tetkik kodu", "Seri UID", "Kesit", "Konum (mm)", "SOPInstanceUID", "Alt tip", "Maske kodu", "Alan (piksel)",
               "Noktalar", "Etiketleyen", "Tarih"]
# maske PNG'lerinde piksel değeri: 0 = kanama yok, 1..5 = alt tip (ALT_TIPLER sırası)
MASKE_KODU = {a: i + 1 for i, a in enumerate(ALT_TIPLER)}
# önizleme renkleri (arayüzdeki çizim renkleriyle aynı)
RENK = {1: (255, 107, 107), 2: (255, 169, 77), 3: (255, 212, 59), 4: (105, 219, 124), 5: (77, 171, 247), 255: (229, 83, 75)}
YUKLEME_SUTUN = ["Tetkik kodu", "Kaynak klasör", "StudyInstanceUID", "Dosya sayısı", "Tarih"]


def _guvenli_ad(ad: str) -> str:
    """Klasör adından güvenli tetkik kodu (harf, rakam, - _ .)."""
    ad = re.sub(r"[^0-9A-Za-zÇĞİÖŞÜçğıöşü_.-]+", "_", ad).strip("._")
    return ad[:60] or "tetkik"


def _goreli_yol(yol: str) -> Path:
    """Tarayıcının gönderdiği göreli yol; klasör dışına çıkamaz."""
    parcalar = [p for p in re.split(r"[\\/]+", yol) if p not in ("", ".", "..")]
    if not parcalar:
        raise HTTPException(400, "Geçersiz dosya yolu")
    return Path(*parcalar)


# ----------------------------------------------------------------------------- DICOM okuma
def _z(ds) -> float:
    ipp = getattr(ds, "ImagePositionPatient", None)
    iop = getattr(ds, "ImageOrientationPatient", None)
    if ipp is not None and iop is not None and len(iop) == 6:
        r, c = np.array(iop[:3], float), np.array(iop[3:], float)
        return float(np.dot(np.array(ipp, float), np.cross(r, c)))
    if ipp is not None:
        return float(ipp[2])
    return float(getattr(ds, "InstanceNumber", 0) or 0)


def _eksenel_mi(ds) -> bool:
    it = [str(x).upper() for x in (getattr(ds, "ImageType", []) or [])]
    if "LOCALIZER" in it:
        return False
    iop = getattr(ds, "ImageOrientationPatient", None)
    if iop is None or len(iop) != 6:
        return True
    n = np.cross(np.array(iop[:3], float), np.array(iop[3:], float))
    return abs(n[2]) > 0.8          # kesit normali baş-ayak yönüne yakın


def _tarih(d) -> str:
    """DICOM tarihi (YYYYMMDD) → YYYY-AA-GG; anonimleştirmede silinmişse boş."""
    d = str(d or "").strip()
    return f"{d[:4]}-{d[4:6]}-{d[6:8]}" if len(d) >= 8 and d[:8].isdigit() else ""


BASLIK_ALANLARI = ["StudyInstanceUID", "SeriesInstanceUID", "SOPInstanceUID", "ImagePositionPatient",
                   "ImageOrientationPatient", "ImageType", "SliceThickness", "SeriesDescription", "PatientID",
                   "StudyDate", "SeriesDate", "Rows", "Columns", "InstanceNumber"]


def _baslik(f: Path):
    try:
        ds = pydicom.dcmread(str(f), stop_before_pixels=True, force=True, specific_tags=BASLIK_ALANLARI)
        if not hasattr(ds, "Rows"):
            return None
        return ds
    except Exception:
        return None


def klasor_imzasi(klasor: Path) -> list:
    """Dosya sayısı, toplam boyut, en son değişiklik: klasöre dosya eklenir/silinirse değişir (yalnız stat, hızlı)."""
    n = boyut = son = 0
    yigin = [str(klasor)]
    while yigin:
        try:
            with os.scandir(yigin.pop()) as it:
                for e in it:
                    if e.is_dir(follow_symlinks=False):
                        yigin.append(e.path)
                    elif e.is_file(follow_symlinks=False):
                        st = e.stat(); n += 1; boyut += st.st_size; son = max(son, int(st.st_mtime))
        except OSError:
            pass
    return [n, boyut, son]


def hasta_kodu_klasorden(kod: str) -> str:
    """DICOM'da PatientID boşsa (anonimleştirilmiş) klasör adı kullanılır; yüklemenin eklediği _2, _3 son eki atılır."""
    return re.sub(r"_\d+$", "", kod)


def seri_tara(klasor: Path) -> dict:
    """Bir tetkik klasöründeki eksenel serileri bulur: {seri_uid: {"dosyalar": [(z, yol, sop)], "kalinlik": mm, ...}}
    Başlıklar paralel okunur (Windows'ta dosya açmak yavaş; asıl süre burada)."""
    from concurrent.futures import ThreadPoolExecutor
    dosyalar = sorted(p for p in klasor.rglob("*") if p.is_file())
    with ThreadPoolExecutor(max_workers=8) as ex:
        basliklar = list(ex.map(_baslik, dosyalar))
    seriler: dict = {}
    for f, ds in zip(dosyalar, basliklar):
        if ds is None or not _eksenel_mi(ds):
            continue
        uid = str(getattr(ds, "SeriesInstanceUID", "") or "seri")
        s = seriler.setdefault(uid, {"dosyalar": [], "kalinlik": None, "aciklama": "",
                                     "hasta": str(getattr(ds, "PatientID", "") or ""),
                                     "st": str(getattr(ds, "StudyInstanceUID", "") or ""),
                                     "tarih": _tarih(getattr(ds, "StudyDate", "") or getattr(ds, "SeriesDate", ""))})
        s["dosyalar"].append((_z(ds), str(f), str(getattr(ds, "SOPInstanceUID", "") or f.name)))
        if s["kalinlik"] is None:
            try:
                s["kalinlik"] = float(getattr(ds, "SliceThickness", None))
            except Exception:
                pass
        s["aciklama"] = str(getattr(ds, "SeriesDescription", "") or "")
    for s in seriler.values():
        s["dosyalar"].sort(key=lambda t: t[0])          # z artan: 1. kesit en alt
    return seriler


def varsayilan_seri(seriler: dict) -> str:
    """Önce en az 5 kesitli seriler (2–4 görüntülük ek/özet seriler açılmasın); bunlar içinde kesit kalınlığı
    5 mm'ye en yakın seri (RSNA 3–5 mm); eşitlikte kesit sayısı fazla olan."""
    def puan(item):
        uid, s = item
        k = s["kalinlik"] if s["kalinlik"] else 5.0
        a = (s.get("aciklama") or "").upper()
        kemik = bool(re.search(r"BONE|LUNG|KEMIK", a))                            # kemik penceresi serisi
        kontrast = (bool(re.search(r"CONTRAST|\bPOST\b|\+\s*C\b|\bC\s*\+|ORAL|\bIV\b|ANGIO|\bCTA\b", a))
                    and not re.search(r"PRE[\s_-]*CONTRAST|NON[\s_-]*CONTRAST|W/?O[\s_-]*CONTRAST|PLAIN", a))
        return (len(s["dosyalar"]) < 5, kemik or kontrast, abs(k - 5.0), -len(s["dosyalar"]))
    return min(seriler.items(), key=puan)[0]


# ----------------------------------------------------------------------------- kontrol (Excel ile aynı kurallar)
def kontrol(e: dict, toplam: int | None) -> str:
    kapsam = e.get("Kapsam") or "Dahil"
    if kapsam.startswith("Dışla"):
        if kapsam.endswith("(nota yazın)") and not str(e.get("Not", "")).strip():
            return "Dışlama nedeni nota yazılmamış"
        return "Dışlandı"
    kanama = e.get("Kanama", "")
    alt = [e.get(a, "") == "Evet" for a in ALT_TIPLER]
    bas, bit = e.get("Başlangıç kesiti"), e.get("Bitiş kesiti")
    if not kanama:
        return "Kanama alanı boş"
    if kanama == "Evet" and not any(alt):
        return "Kanama var ama alt tip seçilmemiş"
    if kanama == "Hayır" and any(alt):
        return "Kanama yok ama alt tip seçilmiş"
    if kanama == "Evet" and (bas in (None, "") or bit in (None, "")):
        return "Kesit aralığı eksik"
    if bas not in (None, "") and bit not in (None, "") and int(bas) > int(bit):
        return "Başlangıç bitişten büyük"
    if toplam and bit not in (None, "") and int(bit) > toplam:
        return "Bitiş kesiti toplamı aşıyor"
    if kanama == "Evet" and not e.get("Kanama boyutu"):
        return "Kanama boyutu seçilmemiş"
    if kanama == "Hayır" and not e.get("Kanamasız bulgu"):
        return "Kanamasız bulgu seçilmemiş"
    bulgu_diger = e.get("Kanamasız bulgu", "").startswith("Diğer")
    if bulgu_diger and not str(e.get("Not", "")).strip():
        return "Bulgu nota yazılmamış"
    t = str(e.get("Çekim tarihi", "")).strip()
    if not t:
        return "Çekim tarihi boş"
    try:
        datetime.strptime(t, "%Y-%m-%d")
    except ValueError:
        return "Çekim tarihi YYYY-AA-GG olmalı"
    return "Tamam"


# ----------------------------------------------------------------------------- CSV yardımcıları
_kilit = threading.Lock()


def csv_oku(yol: Path) -> list[dict]:
    if not yol.exists():
        return []
    with open(yol, newline="", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def csv_yaz(yol: Path, sutunlar: list[str], satirlar: list[dict]):
    yol.parent.mkdir(parents=True, exist_ok=True)
    tmp = yol.with_name(yol.name + ".tmp")
    with open(tmp, "w", newline="", encoding="utf-8-sig") as f:      # utf-8-sig: Excel Türkçe karakterleri doğru açar
        w = csv.DictWriter(f, fieldnames=sutunlar, extrasaction="ignore")
        w.writeheader()
        w.writerows(satirlar)
    os.replace(tmp, yol)                                              # yarım dosya kalmaz


# ----------------------------------------------------------------------------- uygulama
class EtiketGirdisi(BaseModel):
    seri: str
    alanlar: dict


class CizimGirdisi(BaseModel):
    seri: str
    cizimler: list[dict]


class HocaGirdisi(BaseModel):
    karar: str
    not_: str = ""
    kontrol_eden: str = ""


class KutuGirdisi(BaseModel):
    seri: str
    kutular: list[dict]


def uygulama_kur(veri_klasoru: str, cikti_klasoru: str, etiketleyen: str = "") -> FastAPI:
    VERI = Path(veri_klasoru).resolve(); VERI.mkdir(parents=True, exist_ok=True)
    CIKTI = Path(cikti_klasoru).resolve(); CIKTI.mkdir(parents=True, exist_ok=True)
    ETIKET_CSV, KUTU_CSV, KESIT_CSV = CIKTI / "etiketler.csv", CIKTI / "kutular.csv", CIKTI / "kesitler.csv"
    CIZIM_CSV, MASKE, ONIZLEME = CIKTI / "cizimler.csv", CIKTI / "maskeler", CIKTI / "maske_onizleme"
    app = FastAPI(title="KİK etiketleme", docs_url=None, redoc_url=None)
    seri_onbellek: dict = {}
    hu_onbellek: "OrderedDict[tuple, np.ndarray]" = OrderedDict()

    def tetkik_yolu(kod: str) -> Path:
        y = (VERI / kod).resolve()
        if y.parent != VERI or not y.is_dir():
            raise HTTPException(404, "Tetkik bulunamadı")
        return y

    hacim_kilit = threading.Lock()
    ONBELLEK = CIKTI / ".onbellek"          # bu bilgisayarda kalır; silinirse yeniden oluşturulur

    def _tarama_dosyasi(kod: str) -> Path:
        return ONBELLEK / kod / "tarama.json"

    tarama_kilitleri: dict = {}

    def seriler(kod: str) -> dict:
        yol = tetkik_yolu(kod)
        if kod in seri_onbellek:
            return seri_onbellek[kod]
        with hacim_kilit:
            kl = tarama_kilitleri.setdefault(kod, threading.Lock())
        with kl:                                   # aynı tetkik iki kez aynı anda taranmasın (arka plan + istek)
            if kod in seri_onbellek:
                return seri_onbellek[kod]
            return _seriler(kod, yol)

    def _seriler(kod: str, yol: Path) -> dict:
        import json
        imza = klasor_imzasi(yol); td = _tarama_dosyasi(kod)
        try:
            k = json.loads(td.read_text(encoding="utf-8"))
            if k.get("imza") == imza and k.get("surum") == 2:
                s = {u: {**v, "dosyalar": [(z, str(VERI / r), sop) for z, r, sop in v["dosyalar"]]}
                     for u, v in k["seriler"].items()}
                seri_onbellek[kod] = s
                return s
        except Exception:
            pass
        s = seri_tara(yol)
        if not s:
            raise HTTPException(422, "Bu klasörde okunabilir eksenel DICOM serisi yok")
        try:
            td.parent.mkdir(parents=True, exist_ok=True)
            kayit = {u: {**v, "dosyalar": [(z, os.path.relpath(y, VERI), sop) for z, y, sop in v["dosyalar"]]}
                     for u, v in s.items()}
            tmp = td.with_suffix(".tmp"); tmp.write_text(json.dumps({"surum": 2, "imza": imza, "seriler": kayit}), encoding="utf-8")
            os.replace(tmp, td)
        except Exception as hata:
            print(f"Uyarı: tarama önbelleği yazılamadı: {hata}")
        seri_onbellek[kod] = s
        return s

    def seri_al(kod: str, uid: str) -> dict:
        s = seriler(kod)
        if uid not in s:
            raise HTTPException(404, "Seri bulunamadı")
        return s[uid]

    def tetkik_uidleri(kod: str) -> set:
        return {v.get("st", "") for v in seriler(kod).values()} - {""}

    class Hacim:
        """Bir serinin HU kesitleri. Kesitler istendikçe okunur (ilk görüntü hemen gelir), geri kalanı arka planda
        okunur; tamamı okununca int16 olarak diske yazılır, sonraki açılışta diskten anında yüklenir."""

        def __init__(self, kod: str, uid: str):
            self.kod, self.uid = kod, uid
            self.dosyalar = seri_al(kod, uid)["dosyalar"]
            self.n = len(self.dosyalar)
            self.npy = ONBELLEK / kod / (re.sub(r"[^0-9A-Za-z]", "", uid)[-40:] + ".npy")
            self.kesit: list = [None] * self.n
            self.kilitler = [threading.Lock() for _ in range(self.n)]
            self.boyut = None
            self.tam = None
            try:
                if self.npy.exists() and self.npy.stat().st_mtime >= max(os.path.getmtime(y) for _, y, _ in self.dosyalar):
                    v = np.load(self.npy, mmap_mode="r")
                    if v.shape[0] == self.n:
                        self.tam = v; self.boyut = v.shape[1:]
            except Exception:
                self.tam = None
            self.arkaplan = None

        def __len__(self):
            return self.n

        @property
        def shape(self):
            if self.boyut is None:
                self[self.n // 2]
            return (self.n, *self.boyut)

        def _oku(self, i: int) -> np.ndarray | None:
            try:
                return np.clip(hu_dizisi(pydicom.dcmread(self.dosyalar[i][1], force=True)), -32768, 32767).astype(np.int16)
            except Exception as hata:            # okunamayan kesit: boş (siyah) gösterilir, sunucu çökmez
                print(f"Uyarı: kesit okunamadı ({Path(self.dosyalar[i][1]).name}): {type(hata).__name__}: {hata}")
                return None

        def __getitem__(self, i: int) -> np.ndarray:
            if self.tam is not None:
                return np.asarray(self.tam[i], np.float32)
            with self.kilitler[i]:
                if self.kesit[i] is None:
                    k = self._oku(i)
                    if k is None:
                        if self.boyut is None:      # ilk kesit okunamadıysa boyutu başka kesitten bul
                            for j in range(self.n):
                                if j != i and (k2 := self._oku(j)) is not None:
                                    self.boyut = k2.shape; break
                            else:
                                raise HTTPException(422, "Bu serinin hiçbir kesiti okunamadı (sıkıştırılmış DICOM olabilir: "
                                                         "pip install pylibjpeg pylibjpeg-libjpeg pylibjpeg-openjpeg)")
                        k = np.full(self.boyut, -1024, np.int16)
                    if self.boyut is None:
                        self.boyut = k.shape
                    if k.shape != self.boyut:
                        from PIL import Image
                        k = np.asarray(Image.fromarray(k.astype(np.float32)).resize((self.boyut[1], self.boyut[0])), np.float32).astype(np.int16)
                    self.kesit[i] = k
                k = self.kesit[i]
            return k.astype(np.float32)

        def onyukle(self, baslangic: int | None = None):
            """Arka planda tüm kesitleri oku (başlangıç kesitinden dışarı doğru), bitince diske yaz."""
            if self.tam is not None or (self.arkaplan and self.arkaplan.is_alive()):
                return
            b = self.n // 2 if baslangic is None else min(max(baslangic, 0), self.n - 1)
            sira = sorted(range(self.n), key=lambda j: abs(j - b))

            def is_():
                from concurrent.futures import ThreadPoolExecutor
                try:
                    with ThreadPoolExecutor(max_workers=max(2, min(4, (os.cpu_count() or 2) - 1))) as ex:
                        list(ex.map(lambda j: self[j], sira))
                    v = np.stack(self.kesit)
                    self.npy.parent.mkdir(parents=True, exist_ok=True)
                    tmp = self.npy.with_name(self.npy.stem + ".tmp.npy"); np.save(tmp, v); os.replace(tmp, self.npy)
                    self.tam = v
                except Exception as hata:
                    print(f"Uyarı: arka plan ön yüklemesi yarım kaldı ({self.kod}): {type(hata).__name__}: {hata}")

            self.arkaplan = threading.Thread(target=is_, daemon=True); self.arkaplan.start()

    def hu(kod: str, uid: str, baslangic: int | None = None) -> "Hacim":
        anahtar = (kod, uid)
        with hacim_kilit:
            if anahtar not in hu_onbellek:
                hu_onbellek[anahtar] = Hacim(kod, uid)
                while len(hu_onbellek) > 4:          # bellekte en fazla 4 seri
                    hu_onbellek.popitem(last=False)
            hu_onbellek.move_to_end(anahtar)
            h = hu_onbellek[anahtar]
        h.onyukle(baslangic)
        return h

    def sonrakini_hazirla(kod: str):
        """Listede bir sonraki etiketlenmemiş tetkiki arka planda hazırla (tarama + varsayılan seri)."""
        def is_():
            try:
                etiketli = {r["Tetkik kodu"] for r in csv_oku(ETIKET_CSV)}
                kodlar = sorted(p.name for p in VERI.iterdir() if p.is_dir() and not p.name.startswith("."))
                sonraki = next((k for k in kodlar if k > kod and k not in etiketli), None)
                if sonraki:
                    s = seriler(sonraki); hu(sonraki, varsayilan_seri(s))
            except Exception:
                pass
        threading.Thread(target=is_, daemon=True).start()

    def hepsini_tara():
        """Açılışta: tüm tetkiklerin başlıklarını arka planda tara (önbelleğe yazılır; liste ve kopya tespiti için)."""
        def is_():
            for p in sorted(VERI.iterdir()) if VERI.exists() else []:
                if p.is_dir() and not p.name.startswith("."):
                    try:
                        seriler(p.name)
                    except Exception:
                        pass
        threading.Thread(target=is_, daemon=True).start()

    def kesit_sirasini_kaydet(kod: str, uid: str):
        with _kilit:
            satirlar = [r for r in csv_oku(KESIT_CSV) if not (r["Tetkik kodu"] == kod and r["Seri UID"] == uid)]
            for i, (z, y, sop) in enumerate(seri_al(kod, uid)["dosyalar"], 1):
                satirlar.append({"Tetkik kodu": kod, "Seri UID": uid, "Kesit": i, "SOPInstanceUID": sop,
                                 "Konum (mm)": round(z, 2), "Dosya": os.path.relpath(y, VERI)})
            csv_yaz(KESIT_CSV, KESIT_SUTUN, satirlar)

    @app.get("/")
    def ana():
        return FileResponse(KOK / "static" / "index.html", headers={"Cache-Control": "no-store"})   # güncelleme hemen görünsün

    @app.get("/api/ayar")
    def ayar():
        return {"alt_tipler": ALT_TIPLER, "ozel": OZEL_DURUMLAR, "emin": EMIN, "etiketleyen": etiketleyen,
                "kapsam": KAPSAM, "bulgu": KANAMASIZ_BULGU, "neden": KANAMA_NEDENI, "boyut": KANAMA_BOYUTU,
                "inme": INME_KODU,
                "pencereler": list(PENCERELER), "kesit_sirasi": KESIT_SIRASI, "cikti": str(CIKTI), "surum": SURUM}

    @app.post("/api/kapat")
    def kapat(request: Request):
        """Yeni sürüm başlatılırken eski sunucuyu kapatır (yalnız bu bilgisayardan)."""
        if request.client and request.client.host not in ("127.0.0.1", "::1", "localhost", "testclient"):
            raise HTTPException(403, "Yasak")
        threading.Timer(0.3, lambda: os._exit(0)).start()
        return {"ok": True}

    # ---- sürükle-bırak ile klasör yükleme (dosyalar yalnızca bu bilgisayarda, VERI klasörüne kopyalanır)
    GELEN = VERI / ".gelen"
    shutil.rmtree(GELEN, ignore_errors=True)               # önceki oturumdan yarım kalan yüklemeler
    YUKLEME_CSV = CIKTI / "yuklemeler.csv"

    @app.post("/api/yukle/dosya")
    async def yukle_dosya(request: Request, parti: str, yol: str):
        if not re.fullmatch(r"[0-9a-f]{32}", parti):
            raise HTTPException(400, "Geçersiz parti")
        hedef = GELEN / parti / _goreli_yol(yol)
        hedef.parent.mkdir(parents=True, exist_ok=True)
        hedef.write_bytes(await request.body())
        return {"ok": True}

    @app.post("/api/yukle/bitir")
    def yukle_bitir(parti: str):
        """Yüklenen dosyaları DICOM tetkiklerine (StudyInstanceUID) göre ayırıp VERI/<kod>/ altına taşır."""
        kok = GELEN / parti
        if not re.fullmatch(r"[0-9a-f]{32}", parti) or not kok.is_dir():
            raise HTTPException(404, "Yükleme bulunamadı")
        gruplar: dict = {}
        dicom_degil = 0
        for f in sorted(p for p in kok.rglob("*") if p.is_file()):
            try:
                ds = pydicom.dcmread(str(f), stop_before_pixels=True, force=True)
                if "PixelData" not in ds and not hasattr(ds, "Rows"):
                    raise ValueError
                st = str(getattr(ds, "StudyInstanceUID", "") or "tek")
                se = str(getattr(ds, "SeriesInstanceUID", "") or "seri")
            except Exception:
                dicom_degil += 1
                continue
            gruplar.setdefault(st, []).append((f, se))
        # tetkik adı: o tetkikin dosyalarını diğerlerinden ayıran en üstteki klasör adı
        # (bir hasta klasörü → o klasörün adı; içinde birçok hasta olan bir klasör → her hastanın kendi klasör adı)
        onekler = {}
        for st, dosyalar in gruplar.items():
            yollar = [f.relative_to(kok).parts[:-1] for f, _ in dosyalar]
            ortak = []
            for parca in zip(*yollar):
                if len(set(parca)) != 1:
                    break
                ortak.append(parca[0])
            onekler[st] = tuple(ortak)
        def ad_bul(st):
            o = onekler[st]
            for i in range(1, len(o) + 1):
                if not any(onekler[b][:i] == o[:i] for b in onekler if b != st):
                    return o[i - 1]
            return o[-1] if o else "tetkik"
        mevcut = {r["StudyInstanceUID"]: r["Tetkik kodu"] for r in csv_oku(YUKLEME_CSV)}
        for d in sorted(p for p in VERI.iterdir() if p.is_dir() and not p.name.startswith(".")):
            try:
                for st in tetkik_uidleri(d.name):
                    mevcut.setdefault(st, d.name)
            except Exception:
                pass
        yeni, atlanan, tamamlanan, kayit = [], [], [], []
        for st, dosyalar in gruplar.items():
            if st in mevcut and (VERI / mevcut[st]).is_dir():
                kod = mevcut[st]; hedef_kok = VERI / kod
                var = set()
                for f in hedef_kok.rglob("*"):
                    if f.is_file():
                        try:
                            var.add(str(pydicom.dcmread(str(f), stop_before_pixels=True, force=True).SOPInstanceUID))
                        except Exception:
                            pass
                eklenen = 0
                for f, se in dosyalar:
                    try:
                        sop = str(pydicom.dcmread(str(f), stop_before_pixels=True, force=True).SOPInstanceUID)
                    except Exception:
                        sop = None
                    if sop and sop in var:
                        continue
                    hedef = hedef_kok / _guvenli_ad(se)[-24:] / f"e{uuid.uuid4().hex[:8]}_{_guvenli_ad(f.name)}"
                    hedef.parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(f), hedef); eklenen += 1
                    if sop:
                        var.add(sop)
                if eklenen:
                    seri_onbellek.pop(kod, None)
                    for anahtar in [a for a in hu_onbellek if a[0] == kod]:
                        hu_onbellek.pop(anahtar, None)
                    tamamlanan.append(f"{kod} (+{eklenen} dosya)")
                else:
                    atlanan.append(kod)
                continue
            kaynak = ad_bul(st)
            kod = kod0 = _guvenli_ad(kaynak); k = 2
            while (VERI / kod).exists():
                kod = f"{kod0}_{k}"; k += 1
            for i, (f, se) in enumerate(dosyalar):
                hedef = VERI / kod / _guvenli_ad(se)[-24:] / f"{i:05d}_{_guvenli_ad(f.name)}"
                hedef.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(f), hedef)
            yeni.append(kod)
            kayit.append({"Tetkik kodu": kod, "Kaynak klasör": "/".join(onekler[st]) or kaynak, "StudyInstanceUID": st,
                          "Dosya sayısı": len(dosyalar), "Tarih": datetime.now().strftime("%Y-%m-%d %H:%M")})
        shutil.rmtree(kok, ignore_errors=True)
        if kayit:
            with _kilit:
                csv_yaz(YUKLEME_CSV, YUKLEME_SUTUN, csv_oku(YUKLEME_CSV) + kayit)
        return {"yeni": yeni, "zaten_vardi": atlanan, "tamamlanan": tamamlanan, "dicom_olmayan": dicom_degil}

    def kopyalar() -> dict:
        """{kod: [aynı tetkiğin (StudyInstanceUID) bulunduğu diğer klasörler]}: yalnız taranmış olanlar için"""
        st_kod: dict = {}
        for kod, s in list(seri_onbellek.items()):
            for st in {v.get("st", "") for v in s.values()} - {""}:
                st_kod.setdefault(st, set()).add(kod)
        out: dict = {}
        for kodlar in st_kod.values():
            if len(kodlar) > 1:
                for k in kodlar:
                    out.setdefault(k, set()).update(kodlar - {k})
        return {k: sorted(v) for k, v in out.items()}

    def kopya_plani() -> dict:
        """Aynı çekimin (StudyInstanceUID) birden çok klasörde olduğu durumlar için hangisi kalır, hangisi silinir.
        Yalnız silinecek klasörün tüm kesitleri kalan klasörde de varsa (SOPInstanceUID) silinir."""
        kodlar = sorted(p.name for p in VERI.iterdir() if p.is_dir() and not p.name.startswith("."))
        st_kod: dict = {}
        for k in kodlar:
            try:
                for st in tetkik_uidleri(k):
                    st_kod.setdefault(st, []).append(k)
            except HTTPException:
                pass
        etiketli = {r["Tetkik kodu"] for r in csv_oku(ETIKET_CSV)} | {r["Tetkik kodu"] for r in csv_oku(CIZIM_CSV)} \
            | {r["Tetkik kodu"] for r in csv_oku(KUTU_CSV)}
        sil, kalan, sorun = [], [], []
        for st, grup in st_kod.items():
            if len(grup) < 2:
                continue
            sop = {k: {x[2] for v in seriler(k).values() for x in v["dosyalar"]} for k in grup}
            et_ = [k for k in grup if k in etiketli]
            if len(et_) > 1:
                sorun.append({"kodlar": grup, "neden": "birden fazlası etiketlenmiş; hangisinin kalacağına siz karar verin"})
                continue
            # kalacak: etiketli olan; yoksa en çok kesiti olan; eşitse adı kısa olan (_2 olmayan)
            tut = et_[0] if et_ else sorted(grup, key=lambda k: (-len(sop[k]), len(k), k))[0]
            for k in grup:
                if k == tut:
                    continue
                if sop[k] <= sop[tut]:
                    sil.append({"kod": k, "ayni": tut})
                else:
                    sorun.append({"kodlar": [tut, k], "neden": f"{k} klasöründe {tut}'de olmayan kesitler var; silinmedi"})
            kalan.append(tut)
        return {"sil": sil, "kalan": kalan, "sorun": sorun}

    @app.get("/api/kopyalar")
    def kopyalar_listesi():
        return kopya_plani()

    @app.post("/api/kopyalar/temizle")
    def kopyalari_temizle():
        plan = kopya_plani(); silinen = []
        for x in plan["sil"]:
            kod = x["kod"]; y = tetkik_yolu(kod)
            shutil.rmtree(y)
            shutil.rmtree(ONBELLEK / kod, ignore_errors=True)
            seri_onbellek.pop(kod, None)
            for a in [a for a in list(hu_onbellek) if a[0] == kod]:
                hu_onbellek.pop(a, None)
            silinen.append(kod)
        if silinen:
            with _kilit:
                csv_yaz(KESIT_CSV, KESIT_SUTUN, [r for r in csv_oku(KESIT_CSV) if r["Tetkik kodu"] not in silinen])
                y_csv = csv_oku(YUKLEME_CSV)
                if y_csv:
                    csv_yaz(YUKLEME_CSV, YUKLEME_SUTUN, [r for r in y_csv if r["Tetkik kodu"] not in silinen])
        return {"silinen": silinen, "sorun": plan["sorun"]}

    @app.get("/api/tetkikler")
    def tetkikler():
        kp = kopyalar()
        etiket = {r["Tetkik kodu"]: r for r in csv_oku(ETIKET_CSV)}
        hk = {r["Tetkik kodu"]: r for r in csv_oku(CIKTI / "hoca_kontrol.csv")}
        out = []
        for d in sorted(p for p in VERI.iterdir() if p.is_dir() and not p.name.startswith(".")):
            r = etiket.get(d.name)
            out.append({"kod": d.name, "durum": "bos" if r is None else ("tamam" if r["Kontrol"] == "Tamam" else
                                                                     "dislandi" if r["Kontrol"] == "Dışlandı" else "uyari"),
                        "kontrol": "" if r is None else r["Kontrol"], "kanama": "" if r is None else r["Kanama"],
                        "hoca": "" if r is None else hoca_durumu(r, hk.get(d.name)),
                        "hoca_not": (hk.get(d.name) or {}).get("Not", ""), "kopya": kp.get(d.name, [])})
        return out

    @app.get("/api/tetkik/{kod}")
    def tetkik(kod: str, seri: str | None = None):
        s = seriler(kod)
        mevcut = next((r for r in csv_oku(ETIKET_CSV) if r["Tetkik kodu"] == kod), None)
        uid = seri or (mevcut["Seri UID"] if mevcut and mevcut["Seri UID"] in s else varsayilan_seri(s))
        sr = seri_al(kod, uid)
        kesit_sirasini_kaydet(kod, uid)
        bas = mevcut.get("Başlangıç kesiti") if mevcut and mevcut["Seri UID"] == uid else ""
        hu(kod, uid, int(bas) - 1 if str(bas).isdigit() else None)
        sonrakini_hazirla(kod)
        kutular = [r for r in csv_oku(KUTU_CSV) if r["Tetkik kodu"] == kod and r["Seri UID"] == uid]
        cizimler = [r for r in csv_oku(CIZIM_CSV) if r["Tetkik kodu"] == kod and r["Seri UID"] == uid]
        return {"kod": kod, "seri": uid, "hasta": sr["hasta"] or hasta_kodu_klasorden(kod), "tarih": sr.get("tarih", ""), "toplam": len(sr["dosyalar"]),
                "konumlar": [round(z, 2) for z, _, _ in sr["dosyalar"]],
                "seriler": [{"uid": k, "kesit": len(v["dosyalar"]), "kalinlik": v["kalinlik"], "aciklama": v["aciklama"]}
                            for k, v in s.items()],
                "etiket": mevcut if mevcut and mevcut["Seri UID"] == uid else None, "kutular": kutular,
                "cizimler": cizimler, "kopya": kopyalar().get(kod, [])}

    @app.get("/api/kesit/{kod}/{i}")
    def kesit(kod: str, i: int, seri: str, pencere: str = "beyin"):
        if pencere not in PENCERELER:
            raise HTTPException(400, "Bilinmeyen pencere")
        h = hu(kod, seri)
        if not 1 <= i <= len(h):
            raise HTTPException(404, "Kesit yok")
        img = (pencerele(h[i - 1], *PENCERELER[pencere]) * 255).round().astype(np.uint8)
        from PIL import Image
        b = io.BytesIO(); Image.fromarray(img).save(b, format="PNG", compress_level=1)
        return Response(b.getvalue(), media_type="image/png", headers={"Cache-Control": "max-age=3600"})

    @app.post("/api/etiket/{kod}")
    def etiket_kaydet(kod: str, g: EtiketGirdisi):
        sr = seri_al(kod, g.seri)
        a = {k: ("" if v is None else v) for k, v in g.alanlar.items() if k in ETIKET_SUTUN}
        for k in ("Başlangıç kesiti", "Bitiş kesiti"):
            if a.get(k) not in ("", None):
                a[k] = int(a[k])
        if a.get("Kanama") == "Hayır":                      # kanama yoksa aralık, alt tipler, neden ve boyut temizlenir
            for k in ALT_TIPLER:
                a[k] = "Hayır"
            a["Başlangıç kesiti"] = a["Bitiş kesiti"] = a["Kanama boyutu"] = ""
        if a.get("Kanama") == "Evet":
            a["Kanamasız bulgu"] = ""
        toplam = len(sr["dosyalar"])
        konum = lambda k: round(sr["dosyalar"][int(a[k]) - 1][0], 2) if a.get(k) not in ("", None) and 1 <= int(a[k]) <= toplam else ""
        a.update({"Tetkik kodu": kod, "Seri UID": g.seri, "Toplam kesit sayısı": toplam, "Kesit sırası": KESIT_SIRASI,
                  "Başlangıç konumu (mm)": konum("Başlangıç kesiti"), "Bitiş konumu (mm)": konum("Bitiş kesiti"),
                  "Tarih": datetime.now().strftime("%Y-%m-%d %H:%M")})
        a["Kontrol"] = kontrol(a, toplam)
        with _kilit:
            satirlar = [r for r in csv_oku(ETIKET_CSV) if r["Tetkik kodu"] != kod] + [a]
            csv_yaz(ETIKET_CSV, ETIKET_SUTUN, sorted(satirlar, key=lambda r: r["Tetkik kodu"]))
        return {"kontrol": a["Kontrol"], "etiket": a}

    @app.post("/api/cizimler/{kod}")
    def cizim_kaydet(kod: str, g: CizimGirdisi):
        """Elle çizilen kanama sınırları: kapalı çokgen olarak cizimler.csv'ye, içi doldurulmuş hâli maske PNG'si olarak
        maskeler/<tetkik>/ altına yazılır (her kesit için bir PNG, görüntüyle aynı boyut)."""
        import json
        from PIL import Image, ImageDraw
        sr = seri_al(kod, g.seri); toplam = len(sr["dosyalar"])
        h = hu(kod, g.seri); satir, sutun = h.shape[1], h.shape[2]
        yeni, maskeler = [], {}
        for c in g.cizimler:
            i = int(c["kesit"])
            if not 1 <= i <= toplam:
                raise HTTPException(400, "Çizimin kesiti geçersiz")
            nk = [(min(max(float(x), 0), sutun - 1), min(max(float(y), 0), satir - 1)) for x, y in c["noktalar"]]
            if len(nk) < 3:
                continue
            tip = c.get("alt_tip", "")
            kod_deger = MASKE_KODU.get(tip, 255)
            m = Image.new("L", (sutun, satir), 0); ImageDraw.Draw(m).polygon(nk, fill=1, outline=1)
            alan = int(np.asarray(m).sum())
            maskeler.setdefault(i, Image.new("L", (sutun, satir), 0))
            ImageDraw.Draw(maskeler[i]).polygon(nk, fill=kod_deger, outline=kod_deger)
            yeni.append({"Tetkik kodu": kod, "Seri UID": g.seri, "Kesit": i, "Konum (mm)": round(sr["dosyalar"][i - 1][0], 2),
                         "SOPInstanceUID": sr["dosyalar"][i - 1][2], "Alt tip": tip, "Maske kodu": kod_deger, "Alan (piksel)": alan,
                         "Noktalar": json.dumps([[round(x, 1), round(y, 1)] for x, y in nk]),
                         "Etiketleyen": c.get("etiketleyen", ""), "Tarih": c.get("tarih") or datetime.now().strftime("%Y-%m-%d %H:%M")})
        with _kilit:
            satirlar = [r for r in csv_oku(CIZIM_CSV) if not (r["Tetkik kodu"] == kod and r["Seri UID"] == g.seri)] + yeni
            csv_yaz(CIZIM_CSV, CIZIM_SUTUN, satirlar)
            d = MASKE / kod / _guvenli_ad(g.seri)[-24:]
            o = ONIZLEME / kod / _guvenli_ad(g.seri)[-24:]
            shutil.rmtree(d, ignore_errors=True); shutil.rmtree(o, ignore_errors=True)
            if maskeler:
                d.mkdir(parents=True, exist_ok=True); o.mkdir(parents=True, exist_ok=True)
                for i, m in maskeler.items():
                    ad = f"kesit{i:03d}_{_guvenli_ad(sr['dosyalar'][i - 1][2])}.png"
                    m.save(d / ad)                                            # model için: 0 = yok, 1–5 = alt tip (siyah görünür)
                    # insan için önizleme: beyin penceresinde BT + renkli kanama
                    gri = (pencerele(h[i - 1], *PENCERELER["beyin"]) * 255).astype(np.uint8)
                    rgb = np.stack([gri] * 3, -1).astype(np.float32); mm = np.asarray(m)
                    from PIL import ImageFilter
                    for kd, renk in RENK.items():
                        sec = mm == kd
                        if sec.any():
                            rgb[sec] = rgb[sec] * 0.7 + np.array(renk, np.float32) * 0.3      # hafif dolgu: altı görünsün
                            ic = np.asarray(Image.fromarray(sec.astype(np.uint8) * 255).filter(ImageFilter.MinFilter(5))) > 0
                            rgb[sec & ~ic] = renk                                             # kalın renkli sınır
                    Image.fromarray(rgb.clip(0, 255).astype(np.uint8)).save(o / ad)
            kodlar = MASKE / "maske_kodlari.txt"
            if not kodlar.exists():
                MASKE.mkdir(parents=True, exist_ok=True)
                kodlar.write_text("Maske PNG piksel degerleri:\n0 = kanama yok\n" +
                                  "".join(f"{v} = {k}\n" for k, v in MASKE_KODU.items()) + "255 = alt tip secilmemis\n",
                                  encoding="utf-8")
        return {"sayi": len(yeni), "maskeli_kesit": len(maskeler)}

    # ---- etiketleme oturumunun ekran kaydı (yalnızca bu bilgisayara, etiket klasörüne)
    @app.post("/api/klasor-ac")
    def klasor_ac():
        """Etiket klasörünü bu bilgisayarın dosya gezgininde açar."""
        try:
            if hasattr(os, "startfile"):
                os.startfile(str(CIKTI))                 # Windows
            else:
                import subprocess
                subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(CIKTI)])
        except Exception as hata:
            raise HTTPException(500, f"Klasör açılamadı ({hata}). Klasör: {CIKTI}")
        return {"klasor": str(CIKTI)}

    @app.post("/api/video")
    async def video_kaydet(request: Request, ad: str = "kayit"):
        d = CIKTI / "videolar"; d.mkdir(parents=True, exist_ok=True)
        y = d / f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{_guvenli_ad(ad)}.webm"
        y.write_bytes(await request.body())
        return {"dosya": str(y)}

    @app.post("/api/kutular/{kod}")
    def kutu_kaydet(kod: str, g: KutuGirdisi):
        sr = seri_al(kod, g.seri); toplam = len(sr["dosyalar"])
        yeni = []
        for k in g.kutular:
            i = int(k["kesit"])
            if not 1 <= i <= toplam:
                raise HTTPException(400, "Kutunun kesiti geçersiz")
            x1, x2 = sorted([int(k["x1"]), int(k["x2"])]); y1, y2 = sorted([int(k["y1"]), int(k["y2"])])
            yeni.append({"Tetkik kodu": kod, "Seri UID": g.seri, "Kesit": i, "Konum (mm)": round(sr["dosyalar"][i - 1][0], 2),
                         "SOPInstanceUID": sr["dosyalar"][i - 1][2], "x1": x1, "y1": y1, "x2": x2, "y2": y2,
                         "Alt tip": k.get("alt_tip", ""), "Etiketleyen": k.get("etiketleyen", ""),
                         "Tarih": k.get("tarih") or datetime.now().strftime("%Y-%m-%d %H:%M")})
        with _kilit:
            satirlar = [r for r in csv_oku(KUTU_CSV) if not (r["Tetkik kodu"] == kod and r["Seri UID"] == g.seri)] + yeni
            csv_yaz(KUTU_CSV, KUTU_SUTUN, satirlar)
        return {"sayi": len(yeni)}

    # ---- radyolog kontrolü: etiketlenen kesitler büyük ve renkli sınırla gösterilir, karar hoca_kontrol.csv'ye yazılır
    HOCA_CSV = CIKTI / "hoca_kontrol.csv"

    def hoca_kayitlari() -> dict:
        return {r["Tetkik kodu"]: r for r in csv_oku(HOCA_CSV)}

    def hoca_durumu(etiket: dict, h: dict | None) -> str:
        if h is None:
            return "bekliyor"
        if h.get("Seri UID") != etiket.get("Seri UID") or h.get("Etiket tarihi") != etiket.get("Tarih"):
            return "degisti"                       # hoca baktıktan sonra etiket değiştirilmiş: yeniden bakılmalı
        return "onay" if h.get("Karar") == "Onaylandı" else "duzelt"

    @app.get("/kontrol")
    def kontrol_sayfasi():
        return FileResponse(KOK / "static" / "kontrol.html", headers={"Cache-Control": "no-store"})

    @app.get("/api/kontrol/liste")
    def kontrol_liste():
        hk = hoca_kayitlari()
        out = []
        for e in csv_oku(ETIKET_CSV):
            h = hk.get(e["Tetkik kodu"])
            out.append({"kod": e["Tetkik kodu"], "kanama": e.get("Kanama", ""), "kapsam": e.get("Kapsam", ""),
                        "alt": [a for a in ALT_TIPLER if e.get(a) == "Evet"], "kontrol": e.get("Kontrol", ""),
                        "hoca": hoca_durumu(e, h), "not": (h or {}).get("Not", "")})
        return out

    @app.get("/api/kontrol/{kod}")
    def kontrol_tetkik(kod: str):
        e = next((r for r in csv_oku(ETIKET_CSV) if r["Tetkik kodu"] == kod), None)
        if e is None:
            raise HTTPException(404, "Bu tetkik henüz etiketlenmemiş")
        uid = e["Seri UID"]; sr = seri_al(kod, uid); toplam = len(sr["dosyalar"])
        cizim = [r for r in csv_oku(CIZIM_CSV) if r["Tetkik kodu"] == kod and r["Seri UID"] == uid]
        kutu = [r for r in csv_oku(KUTU_CSV) if r["Tetkik kodu"] == kod and r["Seri UID"] == uid]
        kesitler = {int(r["Kesit"]) for r in cizim + kutu}
        bas, bit = e.get("Başlangıç kesiti"), e.get("Bitiş kesiti")
        if bas not in ("", None) and bit not in ("", None):
            bas, bit = int(bas), int(bit)
            kesitler |= {bas, (bas + bit) // 2, bit}        # çizim olmasa da aralığın başı, ortası, sonu gösterilir
        else:
            bas = bit = None
        if not kesitler:                                     # kanamasız tetkik: hocanın bakması için 3 temsili kesit
            kesitler = {max(1, round(toplam * f)) for f in (0.35, 0.55, 0.75)}
        h = hoca_kayitlari().get(kod)
        return {"kod": kod, "seri": uid, "toplam": toplam, "etiket": e, "bas": bas, "bit": bit,
                "kesitler": sorted(k for k in kesitler if 1 <= k <= toplam),
                "cizimler": [{"kesit": int(r["Kesit"]), "alt_tip": r["Alt tip"], "noktalar": __import__("json").loads(r["Noktalar"])}
                             for r in cizim],
                "kutular": [{"kesit": int(r["Kesit"]), "alt_tip": r["Alt tip"],
                             "x1": int(r["x1"]), "y1": int(r["y1"]), "x2": int(r["x2"]), "y2": int(r["y2"])} for r in kutu],
                "hoca": hoca_durumu(e, h), "karar": h}

    @app.post("/api/kontrol/{kod}")
    def kontrol_kaydet(kod: str, g: HocaGirdisi):
        if g.karar not in ("Onaylandı", "Düzeltilmeli"):
            raise HTTPException(400, "Karar 'Onaylandı' ya da 'Düzeltilmeli' olmalı")
        if g.karar == "Düzeltilmeli" and not g.not_.strip():
            raise HTTPException(400, "Düzeltme için ne yapılacağını nota yazın")
        e = next((r for r in csv_oku(ETIKET_CSV) if r["Tetkik kodu"] == kod), None)
        if e is None:
            raise HTTPException(404, "Bu tetkik henüz etiketlenmemiş")
        satir = {"Tetkik kodu": kod, "Seri UID": e["Seri UID"], "Karar": g.karar, "Not": g.not_.strip(),
                 "Kontrol eden": g.kontrol_eden.strip(), "Tarih": datetime.now().strftime("%Y-%m-%d %H:%M"),
                 "Etiket tarihi": e.get("Tarih", "")}
        with _kilit:
            csv_yaz(HOCA_CSV, HOCA_SUTUN, sorted([r for r in csv_oku(HOCA_CSV) if r["Tetkik kodu"] != kod] + [satir],
                                                 key=lambda r: r["Tetkik kodu"]))
        return {"hoca": hoca_durumu(e, satir)}

    hepsini_tara()
    return app


HOCA_SUTUN = ["Tetkik kodu", "Seri UID", "Karar", "Not", "Kontrol eden", "Tarih", "Etiket tarihi"]


def main():
    import logging, warnings
    warnings.filterwarnings("ignore"); logging.getLogger("pydicom").setLevel(logging.ERROR)
    ap = argparse.ArgumentParser(description="Kafa içi kanama etiketleme arayüzü (yerel)")
    ap.add_argument("--klasor", required=True, help="Tetkik klasörlerinin tutulduğu klasör (yoksa oluşturulur; "
                    "arayüze sürüklenen klasörler buraya kopyalanır)")
    ap.add_argument("--cikti", default=None, help="Etiket CSV'lerinin yazılacağı klasör (varsayılan: <klasor>_etiketler)")
    ap.add_argument("--etiketleyen", default="", help="Etiketleyenin kısaltması (ör. AH)")
    ap.add_argument("--port", type=int, default=8765)
    a = ap.parse_args()
    url = f"http://127.0.0.1:{a.port}"
    if os.name == "nt":                    # pencereye tıklayınca "seçim modu" programı dondurmasın
        try:
            import ctypes
            k = ctypes.windll.kernel32; h = k.GetStdHandle(-10); m = ctypes.c_uint32()
            if k.GetConsoleMode(h, ctypes.byref(m)):
                k.SetConsoleMode(h, (m.value & ~0x0040) | 0x0080)   # QuickEdit kapalı
        except Exception:
            pass
    import json, time, urllib.request
    try:                                   # arayüz zaten açık mı?
        calisan = json.loads(urllib.request.urlopen(url + "/api/ayar", timeout=2).read().decode("utf-8"))
    except Exception:
        calisan = None
    if calisan is not None:
        if calisan.get("surum") == SURUM:
            print("Arayüz zaten çalışıyor:", url); webbrowser.open(url); return
        print("Eski sürüm çalışıyor; kapatılıp yeni sürüm başlatılıyor...")
        try:
            urllib.request.urlopen(urllib.request.Request(url + "/api/kapat", data=b"", method="POST"), timeout=2)
        except Exception:
            pass
        for _ in range(20):
            time.sleep(0.25)
            try:
                urllib.request.urlopen(url + "/api/ayar", timeout=0.5)
            except Exception:
                break
        else:
            print("\nESKİ SÜRÜM KAPATILAMADI. Görev çubuğundaki eski 'KIK Etiketleme' siyah penceresini kapatıp"
                  " bu programı yeniden başlatın.")
            input("Kapatmak için Enter'a basın..."); return
    cikti = a.cikti or str(Path(a.klasor).resolve()) + "_etiketler"
    app = uygulama_kur(a.klasor, cikti, a.etiketleyen)
    url = f"http://127.0.0.1:{a.port}"
    print(f"Etiketleme arayüzü: {url}  (sürüm {SURUM})\nEtiketler şuraya yazılıyor: {cikti}\n"
          "BU PENCEREYİ KAPATMAYIN: kapatırsanız arayüz 'Failed to fetch' hatası verir.")
    threading.Timer(1.5, lambda: webbrowser.open(url)).start()
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=a.port, log_level="warning")   # yalnız bu bilgisayar


if __name__ == "__main__":
    main()
