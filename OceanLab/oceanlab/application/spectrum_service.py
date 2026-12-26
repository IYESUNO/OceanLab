from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

from ..domain.models import BaselineSet, SpectrumFrame
from ..domain.processing import ProcessingMode, process_spectrum
from ..domain.result_processing import wavelength_axes_match
from ..domain.reference import validate_reference_settings
from ..domain.results import ImportedSpectrum


def _matches_reference_axis(wavelengths: Sequence[float], spectrum: ImportedSpectrum) -> bool:
    if wavelength_axes_match(wavelengths, spectrum.wavelengths):
        return True
    # Above 1000 nm the 12 significant digits of a saved TXT can round by > 1e-9 nm.
    return len(wavelengths) == len(spectrum.wavelengths) and all(
        float(format(live, ".12g")) == saved
        for live, saved in zip(wavelengths, spectrum.wavelengths)
    )


@dataclass
class SpectrumService:
    current: SpectrumFrame | None = None
    baselines: BaselineSet = BaselineSet()
    reference_file: ImportedSpectrum | None = None
    current_wavelengths: tuple[float, ...] = ()

    def set_reference_file(self, spectrum: ImportedSpectrum, wavelengths: Sequence[float]) -> None:
        if not _matches_reference_axis(wavelengths, spectrum):
            raise ValueError("BG 文件与当前仪器的波长网格不一致，请选择波长和点数一致的原始光谱。")
        reference = self._file_frame(spectrum, self.current) if self.current else None
        self.baselines = BaselineSet(self.baselines.dark, reference)
        self.reference_file = spectrum

    @staticmethod
    def _file_frame(spectrum: ImportedSpectrum, sample: SpectrumFrame) -> SpectrumFrame:
        validate_reference_settings(spectrum, sample.context)
        # Bind to this acquisition for invalidation. A file has no live capture time.
        return SpectrumFrame(spectrum.raw, 0.0, sample.context)

    def accept(self, frame: SpectrumFrame, wavelengths: Sequence[float] = ()) -> tuple[str, ...]:
        cleared: list[str] = []
        axis = tuple(wavelengths)
        dark = self.baselines.dark
        reference = self.baselines.reference
        # Reconnecting can change the calibration grid even with identical endpoints.
        grid_changed = self.current_wavelengths != axis
        if dark is not None and (grid_changed or not dark.context.compatible_with(frame.context)):
            dark = None
            cleared.append("暗谱")
        if self.reference_file is not None and not _matches_reference_axis(wavelengths, self.reference_file):
            self.reference_file = None
            reference = None
            cleared.append("参考谱（波长网格不一致）")
        elif self.reference_file is not None and reference is None:
            # A connected instrument can supply a wavelength axis before its first scan.
            try:
                reference = self._file_frame(self.reference_file, frame)
            except ValueError as exc:
                self.reference_file = None
                cleared.append(f"参考谱（{exc}）")
        elif reference is not None and self.reference_file is None and grid_changed:
            reference = None
            cleared.append("参考谱（波长网格不一致）")
        elif reference is not None and not reference.context.compatible_with(frame.context):
            reference = None
            self.reference_file = None
            cleared.append("参考谱")
        self.current = frame
        self.current_wavelengths = axis
        self.baselines = BaselineSet(dark, reference)
        return tuple(cleared)

    def capture_dark(self) -> None:
        if self.current is None:
            raise RuntimeError("请先采集一帧光谱。")
        self.baselines = BaselineSet(self.current, self.baselines.reference)

    def capture_reference(self) -> None:
        if self.current is None:
            raise RuntimeError("请先采集一帧光谱。")
        self.baselines = BaselineSet(self.baselines.dark, self.current)
        self.reference_file = None

    def clear_baselines(self) -> None:
        self.baselines = BaselineSet()
        self.reference_file = None

    def clear_dark(self) -> None:
        self.baselines = BaselineSet(None, self.baselines.reference)

    def processed(self, mode: ProcessingMode) -> tuple[list[float], str]:
        if self.current is None:
            return [], "强度 (counts)"
        return process_spectrum(self.current, self.baselines, mode)
