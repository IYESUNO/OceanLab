"""Check the acquisition settings available in an imported BG spectrum."""
from __future__ import annotations

import json
import math

from .models import SpectrumContext
from .results import ImportedSpectrum


SETTING_NAMES = {
    "serial": "仪器序列号", "integration_us": "积分时间", "averages": "扫描平均次数",
    "boxcar": "滑动平均宽度", "trigger_mode": "触发模式", "electric_dark": "暗噪声校正",
    "nonlinearity": "非线性校正", "light_source": "内置光源",
}


def reference_settings(spectrum: ImportedSpectrum) -> dict[str, object]:
    """Read only the fields provided by the file. Never infer them from a sample."""
    data = {key.casefold(): value.strip() for key, value in spectrum.metadata if value.strip()}
    if not data:  # Plain wavelength / intensity pairs have no instrument information.
        return {}
    if data.get("frame_context_json"):
        try:
            recorded = json.loads(data["frame_context_json"])
        except ValueError as exc:
            raise ValueError("BG 文件的采集参数无法解析。") from exc
        if not isinstance(recorded, dict):
            raise ValueError("BG 文件的采集参数格式错误。")
        # The native CSV contains exact settings as well as rounded display strings.
        data.update({key: str(value) for key, value in recorded.items()})

    def read(*keys):
        return next((data[key] for key in keys if key in data), None)

    settings = {}
    serial = read("serial", "spectrometer")
    if serial:
        settings["serial"] = serial
    try:
        seconds = read("积分时间 (秒)", "integration time (sec)")
        if "integration_us" in data:
            exposure = float(data["integration_us"])
        elif seconds is not None:
            exposure = float(seconds) * 1e6
        elif "integration_ms" in data:
            exposure = float(data["integration_ms"]) * 1000
        else:
            exposure = None
        if exposure is not None:
            settings["integration_us"] = exposure
        trigger = read("trigger_mode", "触发模式", "trigger mode")
        for key, value in (
            ("averages", read("averages", "scans to average")),
            ("boxcar", read("boxcar", "boxcar_half_width", "滑动平均宽度", "boxcar width")),
            ("trigger_mode", {"按需 / 正常": 0, "软件触发": 1}.get(trigger, trigger)),
        ):
            if value is not None:
                settings[key] = int(value)
    except ValueError as exc:
        raise ValueError("BG 文件中的采集参数无效。") from exc
    for key, value in (
        ("electric_dark", read("electric_dark", "electric_dark_correction", "启用暗噪声校正", "electric dark correction enabled")),
        ("nonlinearity", read("nonlinearity", "nonlinearity_correction", "启用非线性校正", "nonlinearity correction enabled")),
        ("light_source", read("light_source")),
    ):
        if value is not None:
            if value.casefold() not in ("true", "1", "false", "0"):
                raise ValueError(f"BG 文件的{SETTING_NAMES[key]}参数无效。")
            settings[key] = value.casefold() in ("true", "1")
    return settings


def differing_settings(first: dict, second: dict) -> list[str]:
    """Compare only the common acquisition fields, with the same tolerance as import."""
    mismatches = []
    for key in SETTING_NAMES:
        if key not in first or key not in second:
            continue
        value, expected = first[key], second[key]
        if key == "serial":
            matches = value.casefold() == expected.casefold()
        elif key == "integration_us":
            matches = math.isclose(value, expected, abs_tol=1e-6)
        else:
            matches = value == expected
        if not matches:
            mismatches.append(SETTING_NAMES[key])
    return mismatches


def validate_reference_settings(spectrum: ImportedSpectrum, context: SpectrumContext) -> None:
    mismatches = differing_settings(reference_settings(spectrum), context.as_dict())
    if mismatches:
        raise ValueError("BG 文件与当前采集的" + "、".join(mismatches) + "不一致。")
