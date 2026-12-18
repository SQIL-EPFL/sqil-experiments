import matplotlib.pyplot as plt
import numpy as np
import scipy  # does this conflict with elementary import above?
from scipy.optimize import curve_fit, fmin

# from laboneq.simple import *


def logsweep(start, stop, npts, base=np.e):
    """
    return a numpy array in log scale
    [start, ....., stop]
    """
    start = np.log(start)
    stop = np.log(stop)
    return np.logspace(start=start, stop=stop, num=npts, endpoint=True, base=base)


def shfqa_power_calculator(ro_power):
    """
    calculate oscillator power range and pulse amplitude
    to get the correct output power for SHFQA out port
    "amp" should must be lower than 0.95 not to overload power range!!

    ro_power = 20 * np.log10(pulse_amp) + power_range
    """
    prange_list = np.linspace(-30, 10, 9)
    # if ro_power > 20*np.log10(0.95) + 10:
    # raise ValueError(f'The maximum power of SHFQC is {20*np.log10(0.95) + 10} dBm!')
    for prange in prange_list:
        # if ro_power <= 20*np.log10(0.95) + prange:
        if ro_power <= prange:
            power_range = prange
            signal_amp = 10 ** ((ro_power - power_range) / 20)
            break
    return power_range, signal_amp


def V_to_dBm(vol):
    power = vol**2 / 50 * 1e3
    dBm = 10 * np.log10(power)
    return dBm


def hdawg_power_calculator(qu_power):
    """
    calculate oscillator power range and pulse amplitude
    to get the correct output power for HDAWG out port
    "amp" should be lower than 0.95 not to overload power range!!

    HDAWG power range is in the unit of [V]
    availabe at 0.2, 0.4, 0.6, 0.8, 1, 2, 3, 4, 5
    correspond to -0.97dBm to 26.9897...(dBm)
    ro_power = 10 * log(pulse_amp**2 * power_range)
    """
    prange_list = [0.2, 0.4, 0.6, 0.8, 1, 2, 3, 4, 5]
    if qu_power > 20 * np.log10(0.95) + V_to_dBm(5):
        raise ValueError(
            f"The maximum power of HDAWG is {20*np.log10(0.95) + V_to_dBm(5)}dBm"
        )
    for prange in prange_list:
        if qu_power <= 20 * np.log10(0.95) + V_to_dBm(prange):
            power_range = prange
            signal_amp = 10 ** ((qu_power - V_to_dBm(power_range)) / 20)
            break
    return power_range, signal_amp


def sparameter_to_dB_phase(array):
    """
    convert array complex s parameters to array of complex(dBm)
    """
    mag = 20 * np.log10(np.abs(array))
    # phase = np.unwrap(np.angle(array),peri)
    phase = np.angle(array)
    return mag, phase


def current_to_flux(curr, half_flux_curr, flux_period_curr):
    return (curr - half_flux_curr) / flux_period_curr + 0.5


def flux_to_current(flux, half_flux_curr, flux_period_curr):
    return half_flux_curr + (flux - 0.5) * flux_period_curr
