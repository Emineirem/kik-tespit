"""Testler için sahte DICOM üretir (gerçek hasta verisi değildir)."""
import io

import numpy as np
import pydicom
from pydicom.dataset import Dataset, FileMetaDataset
from pydicom.uid import ExplicitVRLittleEndian, generate_uid


def dicom_bayt(sop, hasta, study, seri, z, piksel, intercept=-1024.0, bits=16, prep=1):
    meta = FileMetaDataset()
    meta.MediaStorageSOPClassUID = "1.2.840.10008.5.1.4.1.1.2"
    meta.MediaStorageSOPInstanceUID = generate_uid()
    meta.TransferSyntaxUID = ExplicitVRLittleEndian
    ds = Dataset(); ds.file_meta = meta
    ds.SOPInstanceUID = sop; ds.PatientID = hasta
    ds.StudyInstanceUID = study; ds.SeriesInstanceUID = seri
    ds.ImagePositionPatient = [0.0, 0.0, float(z)]
    ds.ImageOrientationPatient = [1.0, 0.0, 0.0, 0.0, 1.0, 0.0]
    ds.SliceThickness = 5.0; ds.PixelSpacing = [0.5, 0.5]
    ds.RescaleSlope = 1.0; ds.RescaleIntercept = intercept
    ds.Rows, ds.Columns = piksel.shape
    ds.BitsAllocated = 16; ds.BitsStored = bits; ds.HighBit = bits - 1
    ds.PixelRepresentation = prep; ds.SamplesPerPixel = 1
    ds.PhotometricInterpretation = "MONOCHROME2"
    ds.PixelData = piksel.astype(np.int16 if prep else np.uint16).tobytes()
    b = io.BytesIO(); pydicom.dcmwrite(b, ds, enforce_file_format=True); return b.getvalue()
