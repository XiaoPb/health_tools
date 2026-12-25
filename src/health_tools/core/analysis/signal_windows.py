"""按连续采集段记录运动、姿态和脉搏证据。"""

from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from scipy.signal import find_peaks, periodogram

from health_tools.core.ppg_analysis import bandpass_signal
from health_tools.core.sessions import sessionize
from health_tools.models.rules import AnalysisRule


def _motion(values: np.ndarray, rate: float, rule: AnalysisRule, synced: bool) -> dict:
    config = rule.sampling
    unit = config.get("acc_unit")
    scale = {"g": 1, "mg": 1000, "m/s2": 9.80665}.get(unit)
    limit = config.get("acc_range_g")
    result = dict(
        state="unknown",
        orientation="unknown",
        unit=unit,
        range_g=limit,
        complete_ratio=(
            float(np.isfinite(values).all(axis=1).mean()) if values.shape[1] == 3 else 0.0
        ),
        motion_rms=None,
        synced=synced,
    )
    if values.shape[1] != 3:
        return dict(result, reason="missing_axes")
    if result["complete_ratio"] < 1:
        return dict(result, reason="missing_values")
    if not scale or not limit or float(limit) <= 0:
        return dict(result, reason="uncalibrated")
    if not synced or rate <= 0 or len(values) < max(4, rate):
        return dict(result, reason="timing")
    axes = values / scale
    if np.max(np.abs(axes)) >= float(limit):
        return dict(result, reason="saturated")
    if np.ptp(axes, axis=0).max() == 0:
        return dict(result, reason="zero" if not axes.any() else "frozen")
    changes = np.flatnonzero(np.any(np.diff(axes, axis=0) != 0, axis=1)) + 1
    frozen = int(np.max(np.diff(np.r_[0, changes, len(axes)])))
    result["longest_constant_samples"] = frozen
    if frozen >= rate * float(config.get("acc_freeze_seconds", 2)):
        return dict(result, reason="frozen")
    gravity = np.mean(axes, axis=0)
    norm = float(np.linalg.norm(gravity))
    result.update(gravity_g=gravity.tolist(), gravity_norm_g=norm)
    if not 0.7 <= norm <= 1.3:
        return dict(result, reason="scale_or_gravity")
    threshold = float(rule.thresholds.get("motion_rms", 0.1))
    blocks = np.array_split(axes, max(1, round(len(axes) / rate)))
    rms = [
        float(np.sqrt(np.mean(np.sum((block - block.mean(axis=0)) ** 2, axis=1))))
        for block in blocks
    ]
    result.update(motion_rms=max(rms), block_rms=rms)
    if max(rms) >= threshold:
        result["state"] = "dynamic" if min(rms) >= threshold else "transition"
    elif np.linalg.norm(np.ptp([b.mean(axis=0) for b in blocks], axis=0)) >= threshold:
        result["state"] = "transition"
    else:
        result["state"] = "static"
        normal = np.asarray(config.get("acc_normal_axis", []), dtype=float)
        if normal.shape == (3,) and np.isfinite(normal).all() and np.linalg.norm(normal):
            cosine = np.dot(gravity, normal) / (norm * np.linalg.norm(normal))
            angle = float(np.degrees(np.arccos(np.clip(cosine, -1, 1))))
            result.update(
                angle_deg=angle,
                orientation=(
                    "deviation"
                    if angle > float(rule.thresholds.get("orientation_deg", 30))
                    else "normal"
                ),
            )
    return result


def _peak_frequency(values: np.ndarray, rate: float) -> float | None:
    frequencies, power = periodogram(values, rate, window="hann")
    band = (frequencies >= 0.5) & (frequencies <= 4)
    if not band.any() or power[band].max() <= 0:
        return None
    return float(frequencies[band][np.argmax(power[band])])


def _wave(
    values: np.ndarray,
    start: int,
    rate: float,
    full_scale: float,
    offset: float,
    rule: AnalysisRule,
) -> dict:
    data: dict[str, Any] = dict(
        status="missing", ac=None, dc=None, pi=None, peak_rows=[], valid_seconds=0, cycles=0
    )
    if not len(values) or not np.isfinite(values).all():
        return data
    centered = values - offset
    dc = float(np.median(centered))
    data.update(
        dc=dc,
        minimum=float(values.min()),
        maximum=float(values.max()),
        full_scale=full_scale or None,
        adc_offset=offset,
    )
    clipped = np.abs(values) >= full_scale * 0.98 if full_scale else np.zeros(len(values), bool)
    if clipped.any():
        changes = np.flatnonzero(np.diff(np.r_[False, clipped, False]))
        data.update(
            status="clipped",
            clipped_ranges=[
                dict(
                    start_row=start + int(a),
                    end_row=start + int(b),
                    minimum=float(values[a:b].min()),
                    maximum=float(values[a:b].max()),
                )
                for a, b in changes.reshape(-1, 2)
            ],
        )
        return data
    span = float(np.ptp(values))
    if span == 0:
        return dict(data, status="flat")
    if span <= float(rule.thresholds.get("pulse_amplitude_low", 1)):
        return dict(data, status="weak")
    edge = int(np.ceil(rate))
    if rate <= 8 or len(values) < max(28, 4 * rate):
        return dict(data, status="short")
    filtered = bandpass_signal(centered, rate)[edge:-edge]
    ac = float(np.ptp(filtered))
    data.update(
        status="observation",
        ac=ac,
        pi=100 * float(np.std(filtered)) / abs(dc) if dc else None,
        edge_samples=edge,
        valid_seconds=len(filtered) / rate,
        frequency_hz=_peak_frequency(filtered, rate),
    )
    if ac <= float(rule.thresholds.get("pulse_amplitude_low", 1)):
        return dict(data, status="weak")
    peaks, _ = find_peaks(filtered, prominence=ac * 0.25, distance=rate / 4)
    valleys, _ = find_peaks(-filtered, prominence=ac * 0.25, distance=rate / 4)
    raw = centered[edge:-edge]
    raw_peaks, _ = find_peaks(raw, prominence=span * 0.15)
    # 仅保留原波有对应峰且两峰之间存在谷值的周期。
    peaks = np.array([p for p in peaks if np.any(abs(raw_peaks - p) <= rate * 0.12)], dtype=int)
    intervals = [
        float((b - a) / rate)
        for a, b in zip(peaks, peaks[1:])
        if np.any((valleys > a) & (valleys < b)) and 0.25 <= (b - a) / rate <= 2
    ]
    data.update(
        peak_rows=(peaks + start + edge).tolist(),
        valley_count=len(valleys),
        cycles=len(intervals),
        peak_intervals_s=intervals,
        interval_cv=float(np.std(intervals) / np.mean(intervals)) if len(intervals) > 1 else None,
    )
    if len(intervals) < 2:
        data["status"] = "insufficient_cycles"
    return data


def _coincidence(axes: np.ndarray, channels: dict, rate: float) -> dict:
    if len(axes) < 4 * rate or rate <= 8:
        return {"status": "insufficient"}
    axis = axes[:, np.argmax(np.std(axes, axis=0))]
    hz = _peak_frequency(axis, rate)
    if hz is None:
        return {"status": "insufficient"}
    matches = {}
    for name, wave in channels.items():
        peak = wave.get("frequency_hz")
        if peak is None or wave["status"] != "observation":
            continue
        harmonic = min((1, 2, 3), key=lambda h: abs(peak - h * hz))
        if abs(peak - harmonic * hz) <= rate / (len(axes) - 2 * round(rate)):
            matches[name] = harmonic
    return dict(
        acc_hz=hz,
        harmonic_matches=matches,
        status=(
            "suspected"
            if matches
            else (
                "no_match"
                if any(w["status"] == "observation" for w in channels.values())
                else "insufficient"
            )
        ),
        temporal_order="insufficient",
    )


def analyze_windows(
    frame: pd.DataFrame,
    rule: AnalysisRule,
    rate: float,
    axes: list[str],
    ppg: list[str],
    frame_name: str,
    timestamp: str | None,
    full_scale: float,
    offset: float,
    declared: str,
) -> dict:
    config = rule.sampling
    axis_data = frame[axes].apply(pd.to_numeric, errors="coerce").to_numpy(dtype=float)
    time_col = timestamp if timestamp in frame else None
    time = pd.to_numeric(frame[time_col], errors="coerce") if time_col else None
    unit = config.get("timestamp_unit", config.get("infer_timestamp_unit", "auto"))
    units = {"s": 1, "ms": 1000, "us": 1e6}
    factor = units.get(unit)
    if time is not None and unit == "auto" and rate:
        delta = time.diff().loc[lambda x: x > 0].median()
        if np.isfinite(delta):
            factor = min(units.values(), key=lambda f: abs(delta * rate / f - 1))
    gap = 1.5 * factor / rate if factor and rate else None
    segments = sessionize(
        frame,
        frame_column=frame_name if frame_name in frame else None,
        time_column=time_col,
        max_gap=gap if time_col else None,
        modulus=config.get("frame_modulus"),
        step=config.get("frame_step", 1),
    )
    if (
        not np.isfinite(float(config.get("window_seconds", 8)))
        or float(config.get("window_seconds", 8)) <= 0
    ):
        raise ValueError("分析窗时长须为正数")
    window_size = (
        max(1, round(float(config.get("window_seconds", 8)) * rate)) if rate else len(frame) or 1
    )
    windows = []
    counts: Counter[str] = Counter()
    for segment in segments:
        for start in range(segment["start_row"], segment["end_row"], window_size):
            end = min(start + window_size, segment["end_row"])
            section = frame.iloc[start:end]
            synced = bool(
                config.get("acc_synchronous", False)
                and rate
                and np.isclose(float(config.get("acc_sample_rate", rate)), rate)
            )
            if time is not None:
                delta = time.iloc[start:end].diff().iloc[1:].to_numpy()
                synced = bool(
                    synced
                    and factor
                    and len(delta)
                    and np.allclose(delta * rate / factor, 1, rtol=0.1)
                )
            delay_ms = None
            acc_time = config.get("acc_timestamp")
            if acc_time:
                synced = False
                if acc_time in section and time is not None and factor and rate:
                    acc_clock = pd.to_numeric(section[acc_time], errors="coerce").to_numpy(
                        dtype=float
                    )
                    delay = (acc_clock - time.iloc[start:end].to_numpy()) * 1000 / factor
                    if np.isfinite(delay).all():
                        delay_ms = float(np.median(delay))
                        expected = float(config.get("acc_delay_ms", 0))
                        synced = bool(
                            len(delay) > 1
                            and np.allclose(np.diff(acc_clock) * rate / factor, 1, rtol=0.1)
                            and np.max(abs(delay - expected))
                            <= float(config.get("acc_tolerance_ms", 500 / rate))
                        )
            motion = _motion(axis_data[start:end], rate, rule, synced)
            motion["acc_minus_ppg_ms"] = delay_ms
            state = motion["state"]
            counts[state] += end - start
            channels = {
                name: _wave(
                    pd.to_numeric(section[name], errors="coerce").to_numpy(dtype=float),
                    start,
                    rate,
                    0 if name.lower().startswith("ipd") else full_scale,
                    0 if name.lower().startswith("ipd") else offset,
                    rule,
                )
                for name in ppg
            }
            causes = [
                status
                for status in ("clipped", "flat", "weak")
                if any(w["status"] == status for w in channels.values())
            ]
            if motion["orientation"] == "deviation":
                causes.append("orientation_deviation")
            if state in ("dynamic", "transition"):
                causes.append("motion")
            coincidence = (
                _coincidence(axis_data[start:end], channels, rate)
                if state in ("dynamic", "transition")
                else {"status": "insufficient"}
            )
            if coincidence["status"] == "suspected":
                causes.append("frequency_overlap")
            window = dict(
                start_row=start,
                end_row=end,
                start_s=start / rate if rate else None,
                end_s=end / rate if rate else None,
                sampling_hz=rate,
                filter=dict(method="Butterworth", order=4, band_hz=[0.5, 4], zero_phase=True),
                channels=channels,
                causes=causes,
                primary_cause=causes[0] if causes else None,
                frequency_evidence=coincidence,
                **motion,
            )
            if state == "static":
                counts["orientation_" + motion["orientation"]] += end - start
            window["segment_id"] = segment["segment_id"]
            window["boundary_reasons"] = segment["reasons"] if start == segment["start_row"] else []
            if (
                time is not None
                and factor
                and np.isfinite(time.iloc[0])
                and np.isfinite(time.iloc[start])
            ):
                window["start_s"] = float((time.iloc[start] - time.iloc[0]) / factor)
                window["end_s"] = window["start_s"] + (end - start) / rate if rate else None
            if frame_name in section:
                window["start_frame"] = str(section[frame_name].iloc[0])
                window["end_frame"] = str(section[frame_name].iloc[-1])
            red, ir = (channels.get(rule.columns.get(role, "")) for role in ("red", "ir"))
            for role in ("red", "ir", "green"):
                column = rule.columns.get(role)
                if column:
                    window.setdefault("roles", {})[role] = column if column in channels else None
            valid_col = rule.columns.get("valid_flag")
            if valid_col:
                window["valid_ratio"] = (
                    float(section[valid_col].eq(1).mean()) if valid_col in section else None
                )
            if red and ir and red["peak_rows"] and ir["peak_rows"]:
                delays = [min((i - p for i in ir["peak_rows"]), key=abs) for p in red["peak_rows"]]
                window["ir_minus_red_ms"] = float(np.median(delays) * 1000 / rate)
            if len(channels) > 1:
                energies = {name: w["ac"] for name, w in channels.items() if w["ac"] is not None}
                if energies:
                    window["relative_ac"] = {
                        name: value / max(energies.values())
                        for name, value in energies.items()
                        if max(energies.values()) > 0
                    }
            windows.append(window)
    orientation_fractions = {
        k: counts.pop("orientation_" + k, 0) / len(frame) if len(frame) else 0
        for k in ("normal", "deviation", "unknown")
    }
    measured = next(iter(counts)) if len(counts) == 1 else "mixed" if counts else "unknown"
    conflict = declared in ("dynamic", "static") and bool(
        counts["static"] if declared == "dynamic" else counts["dynamic"] + counts["transition"]
    )
    for previous, current in zip(windows, windows[1:]):
        evidence = current["frequency_evidence"]
        if evidence["status"] != "suspected" or previous["segment_id"] != current["segment_id"]:
            continue
        if previous["state"] == "static":
            previous_freqs = {
                name: wave.get("frequency_hz") for name, wave in previous["channels"].items()
            }
            changed = [
                name
                for name in evidence["harmonic_matches"]
                if previous_freqs.get(name)
                and abs(previous_freqs[name] - current["channels"][name]["frequency_hz"])
                > rate / (current["end_row"] - current["start_row"])
            ]
            evidence["temporal_order"] = (
                "motion_and_ppg_change_same_window" if changed else "ppg_peak_preexisting"
            )
            evidence["previous_ppg_hz"] = previous_freqs
    return dict(
        orientation_fractions=orientation_fractions,
        signal_windows=windows,
        measured_scene=measured,
        declared_scene=declared,
        scene_conflict=conflict,
        motion_fractions={
            k: counts[k] / len(frame) if len(frame) else 0
            for k in ("static", "dynamic", "transition", "unknown")
        },
    )


def plot_window(frame: pd.DataFrame, window: dict, path: Path) -> None:
    """以相同纵轴刻度展示去直流原波与滤波波形。"""
    from matplotlib.figure import Figure

    rate = window["sampling_hz"]
    part = frame.iloc[window["start_row"] : window["end_row"]]
    figure = Figure(figsize=(9, 4), layout="constrained")
    axis = figure.subplots()
    time = np.arange(len(part)) / rate + window["start_s"]
    for name, evidence in window["channels"].items():
        values = pd.to_numeric(part[name], errors="coerce").to_numpy(dtype=float)
        axis.plot(time, values - evidence["adc_offset"] - evidence["dc"], label=name, alpha=0.5)
        if "edge_samples" in evidence:
            edge = evidence["edge_samples"]
            axis.plot(
                time[edge:-edge], bandpass_signal(values, rate)[edge:-edge], label=name + " AC"
            )
    axis.set_xlabel("s")
    if axis.lines:
        axis.legend()
    figure.savefig(path)
