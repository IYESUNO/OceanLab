from __future__ import annotations

import math
import tempfile
import unittest
from unittest import mock
from dataclasses import replace
from pathlib import Path

from oceanlab.adapters.filesystem import DelimitedSpectrumExporter, JsonPreferencesRepository
from oceanlab.adapters.spectrum_files import DelimitedSpectrumImporter
from oceanlab.application.spectrum_service import SpectrumService
from oceanlab.domain.models import BaselineSet, SpectrumContext, SpectrumFrame
from oceanlab.domain.processing import ProcessingMode
from oceanlab.domain.results import ImportedSpectrum
from oceanlab.ports.exporter import ExportRequest


def context(integration_us: int = 10_000) -> SpectrumContext:
    return SpectrumContext("test", "S1", integration_us, 1, 0, 0, False, False, False, 3, 350.0, 352.0)


class ProcessingAndStorageTest(unittest.TestCase):
    def test_live_reference_rejects_changed_calibration_with_same_endpoints(self):
        service = SpectrumService()
        frame = SpectrumFrame((5., 6., 7.), 1., context())
        service.accept(frame, (350., 351., 352.))
        service.capture_reference()
        self.assertFalse(service.accept(frame, (350., 351., 352.)))
        self.assertIn("波长网格", service.accept(frame, (350., 351.01, 352.))[0])
        self.assertIsNone(service.baselines.reference)

    def test_reference_matches_saved_txt_rounding_above_1000_nm(self):
        axis = (999.0, 1000.123456784, 1001.0)
        bg = ImportedSpectrum("bg", Path("bg.txt"), tuple(float(f"{x:.12g}") for x in axis), (100.0,) * 3)
        service = SpectrumService()
        service.set_reference_file(bg, axis)
        frame = SpectrumFrame((50.0,) * 3, 1.0, replace(context(), wavelength_min=axis[0], wavelength_max=axis[-1]))
        self.assertFalse(service.accept(frame, axis))
        self.assertEqual(service.processed(ProcessingMode.TRANSMITTANCE)[0], [50.0] * 3)

    def test_file_reference_before_first_scan_uses_raw_and_checks_each_wavelength(self):
        wavelengths = (350.0, 351.0, 352.0)
        bg = ImportedSpectrum("bg", Path("bg.csv"), wavelengths, (100.0, 0.0, -1.0),
                              dark=(1.0,) * 3, reference=(999.0,) * 3)
        service = SpectrumService()
        service.set_reference_file(bg, wavelengths)
        self.assertIsNone(service.baselines.reference)
        frame = SpectrumFrame((50.0,) * 3, 1.0, context())
        self.assertFalse(service.accept(frame, wavelengths))
        values, _ = service.processed(ProcessingMode.TRANSMITTANCE)
        self.assertEqual(values[0], 50.0)
        self.assertTrue(all(math.isnan(value) for value in values[1:]))
        self.assertTrue(service.accept(frame, (350.0, 351.01, 352.0)))
        self.assertIsNone(service.reference_file)
        self.assertIsNone(service.baselines.reference)

    def test_file_reference_checks_available_settings_on_selection_or_first_frame(self):
        wavelengths = (350.0, 351.0, 352.0)
        frame = SpectrumFrame((50.0,) * 3, 1.0, context())
        for key, value, label in (("Spectrometer", "other", "序列号"),
                                  ("积分时间 (秒)", "2.0E-2", "积分时间"),
                                  ("Scans to average", "2", "扫描平均"),
                                  ("启用暗噪声校正", "true", "暗噪声"),
                                  ("frame_context_json", '{"boxcar": 3}', "滑动平均")):
            with self.subTest(key=key):
                service = SpectrumService()
                bg = ImportedSpectrum("bg", Path("bg.txt"), wavelengths, (100.0,) * 3,
                                      metadata=((key, value),))
                service.set_reference_file(bg, wavelengths)
                self.assertIn(label, service.accept(frame, wavelengths)[0])
                self.assertIsNone(service.reference_file)
                service.capture_reference()
                with self.assertRaisesRegex(ValueError, label):
                    service.set_reference_file(bg, wavelengths)
                self.assertIs(service.baselines.reference, frame)

    def test_dark_transmittance_and_absorbance(self) -> None:
        service = SpectrumService()
        service.accept(SpectrumFrame((1.0, 1.0, 1.0), 1.0, context()))
        service.capture_dark()
        service.accept(SpectrumFrame((11.0, 21.0, 41.0), 2.0, context()))
        service.capture_reference()
        service.accept(SpectrumFrame((6.0, 11.0, 21.0), 3.0, context()))
        transmission, _ = service.processed(ProcessingMode.TRANSMITTANCE)
        absorbance, _ = service.processed(ProcessingMode.ABSORBANCE)
        self.assertEqual(transmission, [50.0, 50.0, 50.0])
        self.assertAlmostEqual(absorbance[0], 0.3010299957)

    def test_context_change_invalidates_baselines(self) -> None:
        service = SpectrumService()
        service.accept(SpectrumFrame((1.0, 1.0, 1.0), 1.0, context()))
        service.capture_dark()
        cleared = service.accept(SpectrumFrame((2.0, 2.0, 2.0), 2.0, context(20_000)))
        self.assertEqual(cleared, ("暗谱",))
        self.assertIsNone(service.baselines.dark)

    def test_nonpositive_reference_and_negative_signal_are_invalid_after_dark(self) -> None:
        service = SpectrumService()
        service.accept(SpectrumFrame((10.0, 10.0, 10.0), 1.0, context()))
        service.capture_dark()
        service.accept(SpectrumFrame((2.0, 10.0, 12.0), 2.0, context()))
        service.capture_reference()
        service.accept(SpectrumFrame((8.0, 12.0, 10.0), 3.0, context()))
        transmission, _ = service.processed(ProcessingMode.TRANSMITTANCE)
        absorbance, _ = service.processed(ProcessingMode.ABSORBANCE)
        self.assertTrue(all(math.isnan(value) for value in transmission[:2]))
        self.assertEqual(transmission[2], 0.0)
        self.assertTrue(all(math.isnan(value) for value in absorbance))

    def test_preferences_round_trip_is_atomic_and_utf8(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "settings.json"
            repository = JsonPreferencesRepository(path)
            expected = {"base_name": "样品", "averages": "3"}
            repository.save(expected)
            self.assertEqual(repository.load(), expected)
            self.assertFalse(any(path.parent.glob("*.tmp")))

    def test_acquisition_verification_detects_changed_values_before_and_after_replace(self):
        with tempfile.TemporaryDirectory() as directory:
            frame = SpectrumFrame((10.0, 20.0, 30.0), 1.0, context())
            exporter = DelimitedSpectrumExporter()
            verify = exporter._verify_content
            for ext in ("csv", "txt"):
                path = Path(directory) / ("sample." + ext)
                request = ExportRequest(path, frame, (350.0, 351.0, 352.0), frame.values,
                                        "强度 (counts)", BaselineSet(), {})
                for after_replace in (False, True):
                    path.write_bytes(b"existing")

                    def corrupt(target, expected):
                        if (target == path) == after_replace:
                            before = b"351.0,20.0" if ext == "csv" else b"351\t20"
                            self.assertIn(before, expected)
                            target.write_bytes(expected.replace(before, before[:-1] + b"9"))
                        verify(target, expected)

                    with mock.patch.object(exporter, "_verify_content", side_effect=corrupt):
                        with self.assertRaisesRegex(ValueError, "快照"):
                            exporter.export(request)
                    if not after_replace:
                        self.assertEqual(path.read_bytes(), b"existing")
                    self.assertFalse(list(path.parent.glob("*.tmp")))

    def test_acquisition_rejects_truncated_columns_before_overwrite(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "existing.csv"
            path.write_bytes(b"existing")
            frame = SpectrumFrame((10.0, 20.0, 30.0), 1.0, context())
            request = ExportRequest(path, frame, (350.0, 351.0, 352.0), frame.values[:-1],
                                    "强度 (counts)", BaselineSet(), {})
            with self.assertRaises(ValueError):
                DelimitedSpectrumExporter().export(request)
            self.assertEqual(path.read_bytes(), b"existing")

    def test_export_preserves_header_and_data_shape(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "spectrum.csv"
            frame = SpectrumFrame((10.0, 20.0, 30.0), 1.0, context())
            exporter = DelimitedSpectrumExporter()
            result = exporter.export(ExportRequest(
                path=path,
                frame=frame,
                wavelengths=(350.0, 351.0, 352.0),
                processed=frame.values,
                processed_label="强度 (counts)",
                baselines=BaselineSet(),
                metadata={"model": "FAKE", "serial": "S1"},
            ))
            self.assertGreater(result.size, 0)
            text = path.read_text(encoding="utf-8-sig")
            self.assertTrue(text.startswith("# OceanLab spectrum export"))
            self.assertIn("wavelength_nm,raw_counts,dark_counts,reference_counts,强度 (counts)", text)

    def test_txt_export_matches_oceanview_header_and_two_column_data(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "样品基本名_TESTSERIAL1_00-00-01-000.txt"
            frame = SpectrumFrame((10.5, 20.5, 30.5), 1.0, context(1_000_000))
            exporter = DelimitedSpectrumExporter()
            result = exporter.export(ExportRequest(
                path=path,
                frame=frame,
                wavelengths=(350.0, 351.0, 352.0),
                processed=(0.0, 0.0, 0.0),
                processed_label="不应写入",
                baselines=BaselineSet(),
                metadata={"base_name": "样品基本名", "serial": "TESTSERIAL", "user": "不应导出"},
            ))
            self.assertGreater(result.size, 0)
            text = path.read_text(encoding="gb18030")
            self.assertTrue(text.startswith(f"节点{path.name}的数据"))
            self.assertIn("User: 360", text)
            self.assertNotIn("不应导出", text)
            self.assertIn("积分时间 (秒): 1.000000E0", text)
            self.assertIn(">>>>>Begin Spectral Data<<<<<\n350\t10.5\n351\t20.5", text.replace("\r\n", "\n"))
            self.assertNotIn("raw_counts", text)
            imported = DelimitedSpectrumImporter().load(path)
            self.assertEqual(imported.name, "样品基本名")
            self.assertEqual(imported.raw, frame.values)


if __name__ == "__main__":
    unittest.main()
