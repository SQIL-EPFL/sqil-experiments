from functools import lru_cache
from typing import Literal

import numpy as np
import sqil_core as sqil
from scipy.ndimage import gaussian_filter1d, median_filter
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


def _robust_sigma(r: np.ndarray) -> float:
    """MAD-based standard deviation, floored to avoid division by zero."""
    sigma = 1.4826 * np.median(np.abs(r - np.median(r)))
    return max(sigma, np.finfo(float).tiny)


def _normalised_quadratures(z: np.ndarray, clip_sigma: float) -> np.ndarray:
    """
    Rotate the mean signal onto the real axis, so the two columns are amplitude
    and phase noise, then scale each to unit white noise.

    Isolated outliers are limited to ``clip_sigma`` from the local median.
    """
    z = z * np.exp(-1j * np.angle(np.median(z.real) + 1j * np.median(z.imag)))
    columns = []
    for q in (z.real, z.imag):
        q = q / (_robust_sigma(np.diff(q)) / np.sqrt(2))
        local = median_filter(q, size=5, mode="nearest")
        q = local + np.clip(q - local, -clip_sigma, clip_sigma)
        columns.append(q - np.median(q))
    return np.column_stack(columns)


@lru_cache(maxsize=128)
def _line_templates(n: int, width: float) -> tuple[np.ndarray, np.ndarray]:
    """
    Unit-norm Gaussian templates centred on every point (one per row).

    A local offset and slope are projected out of each one, so a smooth
    background gives no response, including at the ends of the sweep.
    """
    half = int(np.ceil(4 * width))
    templates = np.zeros((n, n))
    norms = np.zeros(n)
    for i in range(n):
        a, b = max(0, i - half), min(n, i + half + 1)
        t = (np.arange(a, b) - i) / width
        g = np.exp(-0.5 * t**2)
        slope = t - t.mean()
        g = g - g.mean()
        g = g - slope * (g @ slope) / (slope @ slope)
        norms[i] = np.sqrt(g @ g)
        templates[i, a:b] = g / norms[i]
    return templates, norms


def find_shared_peak_estimate(
    x_data: np.ndarray,
    y_data: np.ndarray,
    snr_threshold: float = 5.0,
    ambiguity: float = 0.85,
    max_width_frac: float = 0.06,
    clip_sigma: float = 3.0,
    return_info: bool = False,
):
    """
    Locate a single qubit line in complex two-tone spectroscopy data.

    Assumes a roughly uniform frequency grid.

    1. Rotate to amplitude/phase, scale each to unit noise, limit outliers.
    2. Fit a Gaussian line on a local offset and slope at every position, for
       a range of widths, and combine both quadratures into one SNR. Peaks,
       dips and dispersive shapes are all handled.
    3. Measure the noise separately for each width, after subtracting the best
       line, so slow drift is not mistaken for a broad line.
    4. Return ``None`` if the SNR is too low or a second line is comparable.
    5. Move to the tip of the line, using lighter smoothing than the fit, so
       a one-sided tail pulls the result less.

    Parameters
    ----------
    snr_threshold : minimum SNR. In simulated white noise, 5 gives a false
        line in about 1% of sweeps or fewer; raise it for drifting data.
    ambiguity : reject if a second line exceeds this fraction of the best SNR.
    max_width_frac : widest Gaussian sigma searched, as a fraction of the sweep.
    clip_sigma : limit on isolated outliers, in units of the noise.
    return_info : also return a dict with the SNRs, best position and width,
        filled in even when the line is rejected.
    """
    x = np.asarray(x_data, dtype=float)
    z = np.asarray(y_data, dtype=complex)
    n = len(x)
    info = {
        "snr": 0.0,
        "second_snr": 0.0,
        "width_points": None,
        "index": None,
        "frequency": None,
    }

    def _out(value):
        return (value, info) if return_info else value

    if (
        n < 21
        or z.shape != (n,)
        or not (np.all(np.isfinite(x)) and np.all(np.isfinite(z)))
    ):
        return _out(None)

    q = _normalised_quadratures(z, clip_sigma)
    max_width = max(2.0, max_width_frac * n)
    widths = np.geomspace(1.0, max_width, int(np.ceil(2 * np.log2(max_width))) + 1)
    banks = [_line_templates(n, float(w)) for w in widths]
    points = np.arange(n)

    def _response(signal):
        return np.array([templates @ signal for templates, _ in banks])

    def _noise(response):
        # Never below the white-noise level; larger where drift dominates.
        return np.maximum(
            1.0, 1.4826 * np.median(np.abs(response), axis=1, keepdims=True)
        )

    def _snr(response, noise):
        return np.sqrt(np.sum((response / noise) ** 2, axis=2))

    response = _response(q)
    noise = _noise(response)
    for _ in range(3):  # the best line and the noise level depend on each other
        j, i = np.unravel_index(np.argmax(_snr(response, noise)), response.shape[:2])
        amplitude = response[j, i] / banks[j][1][i]
        line = np.exp(-0.5 * ((points - i) / widths[j]) ** 2)[:, None] * amplitude
        residual = _response(q - line)
        noise = _noise(residual)

    snr = float(_snr(response, noise)[j, i])
    away = np.abs(points - i) > 4 * widths[j] + 2
    second = float(_snr(residual, noise)[:, away].max()) if away.any() else 0.0

    # Project onto the direction the line moves in, then find its local tip.
    direction = response[j, i] / np.linalg.norm(response[j, i])
    trace = gaussian_filter1d(q @ direction, 0.5 * widths[j], mode="nearest")
    reach = max(1, int(round(1.5 * widths[j])))
    start = max(0, i - reach)
    i = start + int(np.argmax(trace[start : i + reach + 1]))

    info.update(
        snr=snr,
        second_snr=second,
        width_points=float(widths[j]),
        index=int(i),
        frequency=float(x[i]),
    )

    if snr < snr_threshold or second > ambiguity * snr:
        return _out(None)
    return _out(float(x[i]))
