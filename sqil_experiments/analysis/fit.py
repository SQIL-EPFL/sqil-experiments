from typing import Literal

import numpy as np
import sqil_core as sqil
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


def find_shared_peak_estimate(x_data, y_data) -> float:
    """Use `sqil.fit.estimate_peak` on both mag and phase to find the frequency
    of a spectroscopy peak.

    If both peaks are within 1% of each other -> return the average of the two.

    If the peaks found are not within 1% tolerance but one of
    them is much taller than the other (1.5x), the taller peak is returned.

    Otherwise returns None.
    """
    fr_mag, _, height_mag, *_ = sqil.fit.estimate_peak(x_data, np.abs(y_data))
    fr_phase, _, height_phase, *_ = sqil.fit.estimate_peak(x_data, np.angle(y_data))

    x_tol = 0.01
    y_tol = 1.5

    # Mag and phase peaks don't match
    if fr_mag * (1 - x_tol) > fr_phase or fr_mag * (1 + x_tol) < fr_phase:
        # Mag peak is much higher than phase peak
        if height_mag > y_tol * height_phase:
            return fr_mag
        # Phase peak is much higher than mag peak
        if height_phase > y_tol * height_mag:
            return fr_phase
        # Otherwise it's too uncertian
        return None

    return (fr_mag + fr_phase) / 2
