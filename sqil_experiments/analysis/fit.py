from typing import Literal

import numpy as np
import sqil_core as sqil
from scipy.signal import find_peaks, savgol_filter
from sqil_core.fit import FitQuality, FitResult


def fit_lorentzian_or_gaussian(x_data, y_data) -> FitResult:
    fit_lor = sqil.fit.fit_lorentzian(x_data, y_data)
    fit_gauss = sqil.fit.fit_gaussian(x_data, y_data)
    return sqil.fit.get_best_fit(fit_lor, fit_gauss, recipe="nrmse_aic")


def find_shared_peak(freq, mag, phase, full_output=False) -> FitResult:
    fit_res = None
    selected_fit_trace: Literal["both", "mag", "phase"] | None = "both"

    fit_mag = fit_lorentzian_or_gaussian(freq, mag)
    fit_phase = fit_lorentzian_or_gaussian(freq, phase)

    nrmse_mag = fit_mag.metrics["nrmse"]
    nrmse_phase = fit_phase.metrics["nrmse"]

    # If both single fits have acceptable error
    if fit_mag.is_acceptable("nrmse") and fit_phase.is_acceptable("nrmse"):
        is_mag_lorentzian = fit_mag.model_name == "lorentzian"
        is_phase_lorentzian = fit_phase.model_name == "lorentzian"
        # If both fit best as loretzians, fit a lorentzian with a shared x0
        if is_mag_lorentzian and is_phase_lorentzian:
            fit_res = sqil.fit.fit_two_lorentzians_shared_x0(freq, mag, freq, phase)
        # If both fit best as gaussians, fit a gaussian with a shared x0
        elif (not is_mag_lorentzian) and (not is_phase_lorentzian):
            fit_res = sqil.fit.fit_two_gaussians_shared_x0(freq, mag, freq, phase)
        # Otherwise, fit both using the model that fits best one of them
        else:
            # Check if the lorentzian or gaussian model dominate on one side
            if nrmse_mag - nrmse_phase < 0:
                lorentzian_dominates = is_mag_lorentzian
            else:
                lorentzian_dominates = is_phase_lorentzian
            print(
                "Lorentzian domninates"
                if lorentzian_dominates
                else "Gaussian dominates"
            )
            print(f" -> nrmse: {nrmse_mag:.4f} vs {nrmse_phase:.4f}")
            # Choose the right model
            if lorentzian_dominates:
                fit_res = fit_res = sqil.fit.fit_two_lorentzians_shared_x0(
                    freq, mag, freq, phase
                )
            else:
                fit_res = sqil.fit.fit_two_gaussians_shared_x0(freq, mag, freq, phase)

        # Check the nrmse of the shared fit. If bad return the best single fit
        if not fit_res.is_acceptable("nrmse"):
            fit_res = fit_mag if nrmse_mag < nrmse_phase else fit_phase

    # In case only one fit has acceptable error, return that
    elif fit_mag.is_acceptable("nrmse"):
        fit_res = fit_mag
        selected_fit_trace = "mag"
    elif fit_phase.is_acceptable("nrmse"):
        fit_res = fit_phase
        selected_fit_trace = "phase"
    else:
        fit_res = None
        selected_fit_trace = None

    return fit_res if not full_output else (fit_res, selected_fit_trace)


def find_peak_candidates(
    x_data: np.ndarray,
    y_data: np.ndarray,
    prominence_sigma: float = 4.0,
    smooth_window: int = 7,
) -> list[dict]:
    """
    Find statistically significant peaks and dips.

    Returns candidates sorted by prominence.
    """

    x = np.asarray(x_data)
    y = np.asarray(y_data)

    if len(x) < 5 or len(y) != len(x):
        return []

    if not np.all(np.isfinite(x)) or not np.all(np.isfinite(y)):
        return []

    # Smooth slightly to suppress isolated noise.
    window = min(smooth_window, len(y) if len(y) % 2 else len(y) - 1)

    if window >= 5:
        y_smooth = savgol_filter(y, window, polyorder=2)
    else:
        y_smooth = y.copy()

    # Estimate noise using residuals from the smoothed signal.
    residual = y - y_smooth
    noise = 1.4826 * np.median(np.abs(residual - np.median(residual)))

    # Avoid a zero noise estimate.
    noise = max(noise, np.finfo(float).eps)

    candidates = []

    for signal, is_peak in [
        (y_smooth, True),
        (-y_smooth, False),
    ]:

        indices, properties = find_peaks(
            signal,
            prominence=prominence_sigma * noise,
        )

        for i, prominence in zip(indices, properties["prominences"]):
            candidates.append(
                {
                    "frequency": x[i],
                    "prominence": prominence,
                    "height": signal[i],
                    "is_peak": is_peak,
                    "index": i,
                }
            )

    return sorted(
        candidates,
        key=lambda c: c["prominence"],
        reverse=True,
    )


def find_shared_peak_estimate(
    x_data: np.ndarray,
    y_data: np.ndarray,
    x_tol: float = 0.01,
    prominence_sigma: float = 5.0,
    min_relative_prominence: float = 0.5,
) -> float | None:

    mag = np.abs(y_data)
    phase = np.unwrap(np.angle(y_data))

    mag_candidates = find_peak_candidates(
        x_data, mag, prominence_sigma=prominence_sigma
    )

    phase_candidates = find_peak_candidates(
        x_data, phase, prominence_sigma=prominence_sigma
    )

    if not mag_candidates or not phase_candidates:
        return None

    best_mag = mag_candidates[0]["prominence"]
    best_phase = phase_candidates[0]["prominence"]

    matches = []

    for m in mag_candidates:
        for p in phase_candidates:

            # Reject candidates that are weak compared to
            # the strongest candidate in their own signal.
            if m["prominence"] < min_relative_prominence * best_mag:
                continue

            if p["prominence"] < min_relative_prominence * best_phase:
                continue

            frequency_scale = abs((m["frequency"] + p["frequency"]) / 2)

            if frequency_scale == 0:
                continue

            relative_difference = abs(m["frequency"] - p["frequency"]) / frequency_scale

            if relative_difference <= x_tol:
                matches.append((m, p))

    if not matches:
        return None

    # Prefer candidates that are strong in both signals.
    best_match = max(
        matches,
        key=lambda pair: min(
            pair[0]["prominence"] / best_mag,
            pair[1]["prominence"] / best_phase,
        ),
    )

    return (best_match[0]["frequency"] + best_match[1]["frequency"]) / 2
