"""Arayüzü denemek için 3 SAHTE tetkik üretir (gerçek hasta verisi değildir): python ornek_veri_olustur.py ornek_veri"""
import sys, warnings, logging
warnings.filterwarnings("ignore"); logging.getLogger("pydicom").setLevel(logging.ERROR)
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
import numpy as np
from sahte_veri import dicom_bayt
R = np.random.default_rng(1)
def kesit(n, k, N, kanama):
    y, x = np.mgrid[-1:1:n*1j, -1:1:n*1j]
    s = 0.6 + 0.4*np.sin(np.pi*k/(N-1))           # baş boyunca boyut değişimi
    r = np.sqrt((x/(0.78*s))**2 + (y/(0.92*s))**2)
    hu = np.full((n, n), -1000.0); hu[r < 1] = 1200; hu[r < 0.92] = 32 + R.normal(0, 4, hu[r < 0.92].shape)
    for cx in (-0.13, 0.13):
        hu[((x-cx)/(0.08*s))**2 + ((y+0.05)/(0.28*s))**2 < 1] = 8
    if kanama: hu[(r < 0.92) & (r > 0.80) & (x > 0.2*s) & (np.abs(y) < 0.45*s)] = 68
    return hu + 1024
for t in range(1, 4):
    d = Path(sys.argv[1] if len(sys.argv) > 1 else "ornek_veri") / f"T000{t}"; d.mkdir(parents=True)
    N = 30
    for k in range(N):
        kan = t == 1 and 12 <= k <= 18
        (d / f"{k:03d}.dcm").write_bytes(dicom_bayt(f"S{t}_{k}", f"ANON0{t}", f"ST{t}", f"SE{t}", k*5.0, kesit(512, k, N, kan)))
print("Örnek veri hazır:", Path(sys.argv[1] if len(sys.argv) > 1 else "ornek_veri").resolve())
