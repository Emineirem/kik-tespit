"""
Etiketleme arayüzünün kullandığı ön işleme: HU dönüşümü ve pencereleme (modelin eğitimde kullandığıyla aynı, sabit
parametreler; veriden öğrenilmez). Ana projedeki ich_veri.py'nin yalnızca arayüz için gereken kısmıdır.
"""
from __future__ import annotations

import numpy as np
import pydicom


ALT_TIPLER = ["epidural", "intraparenchymal", "intraventricular", "subarachnoid", "subdural"]


ETIKETLER = ["any"] + ALT_TIPLER


PENCERELER = {"beyin": (40, 80), "subdural": (80, 200), "yumusak_doku": (40, 380)}


def _ilk(v, varsayilan=None):
    """DICOM çok değerli alanlardan ilkini sayı olarak döndürür."""
    if v is None:
        return varsayilan
    try:
        if isinstance(v, (pydicom.multival.MultiValue, list, tuple)):
            v = v[0]
        return float(v)
    except Exception:
        return varsayilan


def hu_dizisi(ds: pydicom.Dataset) -> np.ndarray:
    x = ds.pixel_array.astype(np.float32)
    slope = _ilk(getattr(ds, "RescaleSlope", 1), 1.0)
    intercept = _ilk(getattr(ds, "RescaleIntercept", 0), 0.0)
    # RSNA'da az sayıda kesitte bilinen başlık tutarsızlığı (12 bit, işaretsiz, intercept > -100):
    # piksel değerleri 1000 kaydırılmış ve 4096'da sarılmış gelir. Düzeltilmezse HU yanlış olur.
    if (int(getattr(ds, "BitsStored", 0) or 0) == 12 and
            int(getattr(ds, "PixelRepresentation", 0) or 0) == 0 and intercept > -100):
        x = x + 1000
        x[x >= 4096] -= 4096
        intercept = -1000
    return x * slope + intercept


def pencerele(hu: np.ndarray, merkez: float, genislik: float) -> np.ndarray:
    alt, ust = merkez - genislik / 2, merkez + genislik / 2
    return np.clip((hu - alt) / (ust - alt), 0, 1)


def _boyutlandir(img: np.ndarray, boyut: int) -> np.ndarray:
    if img.shape == (boyut, boyut):
        return img
    try:
        import cv2
        return cv2.resize(img, (boyut, boyut), interpolation=cv2.INTER_AREA)
    except ImportError:
        from PIL import Image
        return np.asarray(Image.fromarray(img).resize((boyut, boyut), Image.BILINEAR))


def kesit_on_isle(ds: pydicom.Dataset, boyut: int = 256) -> np.ndarray:
    """Tek kesit -> (3, boyut, boyut) uint8. Parametreler sabit; veriden öğrenilmez."""
    hu = hu_dizisi(ds)
    kanallar = [_boyutlandir(pencerele(hu, *PENCERELER[p]).astype(np.float32), boyut)
                for p in ("beyin", "subdural", "yumusak_doku")]
    return (np.stack(kanallar) * 255).round().astype(np.uint8)
