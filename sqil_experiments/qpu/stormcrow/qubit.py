from __future__ import annotations

from typing import TYPE_CHECKING, Literal

import attrs
import numpy as np
from laboneq.core.utilities.dsl_dataclass_decorator import classformatter
from laboneq.dsl.calibration import Calibration, Oscillator, SignalCalibration
from laboneq.dsl.enums import ModulationType
from laboneq.dsl.quantum import QuantumElement, QuantumParameters
from laboneq.simple import dsl

from sqil_experiments.measurements.helpers.laboneq import shfqa_power_calculator
from sqil_experiments.measurements.helpers.utils import (
    current_to_flux as _current_to_flux,
)
from sqil_experiments.measurements.helpers.utils import (
    flux_to_current as _flux_to_current,
)
from sqil_experiments.qpu.stormcrow.model import StormcrowModel, stormcrow_parallel

# Make sure to load custom pulses
from .pulses import *

if TYPE_CHECKING:
    from laboneq.dsl.experiment.pulse import Pulse


@classformatter
@attrs.define()
class StormcrowParameters(QuantumParameters):
    # Helper parameter used to repeat experiments
    index: int = 0

    # Local oscillators
    drive_lo_frequency: float | None = None
    aux_lo_frequency: float | None = None
    readout_lo_frequency: float | None = None
    readout_external_lo_frequency: float | None = None
    readout_external_lo_power: float | None = None

    # Transmon mode (00 -> 10)
    resonance_frequency_t01: float | None = None
    resonance_frequency_t12: float | None = None
    drive_range: float = 10
    # g-e drive pulse parameters
    t01_drive_amplitude_pi: float = 0.8
    t01_drive_amplitude_pi2: float = 0.4
    t01_drive_length: float = 50e-9
    t01_drive_pulse: dict = attrs.field(
        factory=lambda: {"function": "gaussian_square_sqil", "can_compress": True},
    )
    # e-f drive pulse parameters
    t12_drive_amplitude_pi: float = 0.8
    t12_drive_amplitude_pi2: float = 0.4
    t12_drive_length: float = 50e-9
    t12_drive_pulse: dict = attrs.field(
        factory=lambda: {"function": "gaussian_square_sqil", "can_compress": True},
    )
    # Coherence
    t01_T1: float = 0
    t01_T2: float = 0
    t01_T2_star: float = 0
    t12_T1: float = 0
    t12_T2: float = 0
    t12_T2_star: float = 0

    # Fluxonium
    resonance_frequency_f01: float = 100e6
    hdawg_range: float = 5
    f01_drive_amplitude_pi: float = 0.8
    f01_drive_amplitude_pi2: float = 0.4
    f01_drive_length: float = 50e-9
    f01_drive_pulse: dict = attrs.field(
        factory=lambda: {"function": "gaussian_square_sqil", "can_compress": True},
    )
    # Coherence
    f01_T1: float = 0
    f01_T2: float = 0
    f01_T2_star: float = 0

    # Readout resonator
    readout_resonator_frequency: float | None = None
    readout_configuration: Literal["reflection", "hanger", "transmission"] | None = None
    readout_kappa_tot: float | None = None
    readout_range_out: float = 10
    readout_range_in: float = -10
    # Readout and integration parameters
    readout_amplitude: float = 1.0
    readout_length: float = 2e-6
    readout_integration_length: float = 2e-6
    readout_pulse: dict = attrs.field(
        factory=lambda: {
            "function": "const",
        },
    )
    readout_integration_delay: float = 20e-9
    readout_integration_kernels_type: Literal["default", "optimal"] = "default"
    readout_integration_kernels: list[dict] | None = None
    readout_integration_discrimination_thresholds: list[float] | None = None

    # Helper drive parameters (bound to drive_lo_frequency)
    helper_drive_frequency: float | None = None
    helper_drive_amplitude_pi: float = 0.8
    helper_drive_amplitude_pi2: float = 0.4
    helper_drive_length: float = 50e-9
    helper_drive_pulse: dict = attrs.field(
        factory=lambda: {"function": "gaussian_square_sqil", "can_compress": True},
    )

    # Aux pulse parameters
    aux_drive_frequency: float | None = None
    aux_range: float = 10
    aux_drive_amplitude_pi: float = 0.8
    aux_drive_amplitude_pi2: float = 0.4
    aux_drive_length: float = 200e-9
    aux_drive_pulse: dict = attrs.field(
        factory=lambda: {"function": "const", "can_compress": True},
    )
    aux_reset_delay_length: float = 100e-9

    # External source
    ext_frequency: float | None = None
    ext_power: float | None = None

    # qubit-resonator coupling parameters
    qubit_resonator_coupling_strength_g: float = 0
    t01_chi_shift: float = 0
    f01_chi_shift: float = 0

    # Reset parameters
    reset_delay_length: float | None = 200e-6

    # Spectroscopy parameters
    spectroscopy_length: float | None = 5e-6
    spectroscopy_amplitude: float | None = 1
    spectroscopy_pulse: dict = attrs.field(
        factory=lambda: {
            "function": "const",
            "can_compress": True,
        },
    )

    # Current parameters
    current: float | None = None
    half_flux_current: float = None
    flux_period_current: float = None

    # Model parameters
    model_params: dict = None

    @property
    def drive_frequency_t01(self) -> float | None:
        """Qubit drive frequency for the g-e transition."""
        if self.drive_lo_frequency is None or self.resonance_frequency_t01 is None:
            return None
        return self.resonance_frequency_t01 - self.drive_lo_frequency

    @property
    def drive_frequency_t12(self) -> float | None:
        """Qubit drive frequency for the e-f transition."""
        if self.drive_lo_frequency is None or self.resonance_frequency_t12 is None:
            return None
        return self.resonance_frequency_t12 - self.drive_lo_frequency

    @property
    def drive_frequency_helper(self) -> float | None:
        """Qubit drive frequency for the helper transition."""
        if self.drive_lo_frequency is None or self.helper_drive_frequency is None:
            return None
        return self.helper_drive_frequency - self.drive_lo_frequency

    @property
    def drive_frequency_aux(self) -> float | None:
        if self.aux_lo_frequency is None or self.aux_drive_frequency is None:
            return None
        return self.aux_drive_frequency - self.aux_lo_frequency

    @property
    def readout_frequency(self) -> float | None:
        """Readout baseband frequency."""
        if (
            self.readout_lo_frequency is None
            or self.readout_resonator_frequency is None
        ):
            return None
        ext_lo = self.readout_external_lo_frequency or 0
        return self.readout_resonator_frequency - self.readout_lo_frequency - ext_lo

    @property
    def readout_power(self) -> float | None:
        ext_power = self.readout_external_lo_power or 0
        return 20 * np.log10(self.readout_amplitude) + self.readout_range_in + ext_power

    @property
    def ge_drive_power_pi(self):
        return 20 * np.log10(self.ge_drive_amplitude_pi) + self.drive_range


@classformatter
@attrs.define()
class Stormcrow(QuantumElement):
    """Class for a Stormcrow qubit."""

    PARAMETERS_TYPE = StormcrowParameters
    REQUIRED_SIGNALS = (
        "acquire",
        "drive",
        "measure",
    )
    OPTIONAL_SIGNALS = ("drive_ef", "drive_helper", "aux", "flux", "hdawg")

    TRANSITIONS = ("t01", "t12", "helper", "aux", "f01")

    def transition_parameters(self, transition: str | None = None) -> tuple[str, dict]:
        """Return the transition drive signal line and parameters.

        Arguments:
            transition:
                The transition to return parameters for. May be `None`,
                Transmon: `"t01"`, `"t12"`, `"helper"`
                Fluxonium: `"f01"`
                Auxiliary channel: `"aux"`
                `None` defaults to `"t01"`.

        Returns:
            line:
                The drive line for the transition.
            params:
                The drive parameters for the transition.
        """
        if transition is None:
            transition = "t01"

        if transition not in self.TRANSITIONS:
            raise ValueError(
                f"Transition {transition!r} is not one of None, 't01', 't12', 'f01', 'aux' or 'helper'.",
            )
        elif transition == "f01":
            line = "hdawg"
            param_keys = ["amplitude_pi", "amplitude_pi2", "length", "pulse"]
        else:
            if transition == "t01":
                line = "drive"
            elif transition == "t12":
                line = "drive_ef"
            elif transition in ["aux", "reset"]:
                line = "aux"
            elif transition == "helper":
                line = "drive_helper"
            param_keys = ["amplitude_pi", "amplitude_pi2", "length", "pulse"]

        params = {
            k: getattr(self.parameters, f"{transition}_drive_{k}") for k in param_keys
        }

        return line, params

    def readout_parameters(self) -> tuple[str, dict]:
        """Return the measure line and the readout parameters.

        Returns:
           line:
               The measure line of the qubit.
           params:
               The readout parameters.
        """
        param_keys = ["amplitude", "length", "pulse"]
        params = {k: getattr(self.parameters, f"readout_{k}") for k in param_keys}
        return "measure", params

    def readout_integration_parameters(self) -> tuple[str, dict]:
        """Return the acquire line and the readout integration parameters.

        Returns:
           line:
               The acquire line of the qubit.
           params:
               The readout integration parameters.
        """
        param_keys = ["length", "kernels", "kernels_type", "discrimination_thresholds"]
        params = {
            k: getattr(self.parameters, f"readout_integration_{k}") for k in param_keys
        }
        return "acquire", params

    def spectroscopy_parameters(self, transition) -> tuple[str, dict]:
        """Return the qubit-spectroscopy line and the spectroscopy-pulse parameters.

        Returns:
           line:
               The qubit-spectroscopy drive line of the qubit.
           params:
               The spectroscopy-pulse parameters.
        """
        line = "drive"
        if transition == "t01":
            pass
        elif transition == "t12":
            line += "_ef"
        elif transition == "helper":
            line += "_helper"
        elif transition == "aux":
            line = "aux"
        else:
            raise (
                f"Spectroscopy not defined for transition {transition}."
                "Update the quantum operations of your qubit with the desired channel."
            )

        param_keys = ["amplitude", "length", "pulse"]
        params = {k: getattr(self.parameters, f"spectroscopy_{k}") for k in param_keys}

        return line, params

    def default_integration_kernels(self) -> list[Pulse]:
        """Return a default list of integration kernels.

        Returns:
            A list consisting of a single constant pulse with length equal to
            `readout_integration_length`.
        """
        return [
            dsl.create_pulse(
                {
                    "function": "const",
                    "length": self.parameters.readout_integration_length,
                    "amplitude": 1.0,
                },
                name=f"integration_kernel_{self.uid}",
            ),
        ]

    def get_integration_kernels(
        self,
        kernel_pulses: list[dict] | str | None = None,
    ) -> list[Pulse]:
        """Create readout integration kernels for the transmon.

        Arguments:
            kernel_pulses:
                Custom definitions for the kernel pulses, passed as a list of
                pulse dictionaries, or the values "default" or "optimal".

        If `kernel_pulses` are passed as a list of pulse dictionaries, they are
        returned as pulse functionals.

        The special value `"optimal"` for `kernel_pulses` or for
        `readout_integration_kernels_type` if kernel_pulses is None, returns
        `TunableTransmonParameters.readout_integration_kernels`.

        The special value `"default"` for either `kernel_pulses` or
        `readout_integration_kernels_type` parameter returns
        the default kernels from `.default_integration_kernels()`.


        Returns:
            A list of integration kernel pulses.
        """
        if kernel_pulses is None:
            kernel_pulses = self.parameters.readout_integration_kernels_type

        if kernel_pulses == "default":
            integration_kernels = self.default_integration_kernels()
        elif kernel_pulses == "optimal":
            kernel_params = self.parameters.readout_integration_kernels
            if isinstance(kernel_params, (list, tuple)) and len(kernel_params) > 0:
                integration_kernels = [
                    dsl.create_pulse(
                        kernel_pulse, name=f"integration_kernel_{self.uid}"
                    )
                    for kernel_pulse in kernel_params
                ]
            else:
                raise TypeError(
                    f"{self.__class__.__name__}.parameters.readout_integration_kernels'"
                    f" should be a list of pulse dictionaries."
                )
        elif isinstance(kernel_pulses, (list, tuple)) and kernel_pulses:
            integration_kernels = [
                dsl.create_pulse(kernel_pulse, name=f"integration_kernel_{self.uid}")
                for kernel_pulse in kernel_pulses
            ]
        else:
            raise TypeError(
                f"The readout integration kernels should be a list of pulse "
                f"dictionaries or the values 'default' or 'optimal'. If no readout "
                f"integration kernels have been specified, then the parameter "
                f"{self.__class__.__name__}.parameters.readout_integration_kernels_type'"
                f" should be either 'default' or 'optimal'."
            )

        return integration_kernels

    def calibration(self) -> Calibration:  # noqa: C901, PLR0912
        """Generate calibration from the parameters and attached signal lines.

        Set the readout_integration_discrimination_thresholds and disable the modulation
        of the acquire oscillator if optimal weights are used
        (readout_integration_kernels_type == "optimal")

        Returns:
            calibration:
                Prefilled calibration object from Qubit parameters.
        """
        drive_lo = None
        readout_lo = None
        aux_lo = None

        if self.parameters.drive_lo_frequency is not None:
            drive_lo = Oscillator(
                uid=f"{self.uid}_drive_local_osc",
                frequency=self.parameters.drive_lo_frequency,
            )
        if self.parameters.aux_lo_frequency is not None:
            aux_lo = Oscillator(
                uid=f"{self.uid}_aux_local_osc",
                frequency=self.parameters.aux_lo_frequency,
            )
        if self.parameters.readout_lo_frequency is not None:
            readout_lo = Oscillator(
                uid=f"{self.uid}_readout_local_osc",
                frequency=self.parameters.readout_lo_frequency,
            )
        if self.parameters.readout_frequency is not None:
            readout_oscillator = Oscillator(
                uid=f"{self.uid}_readout_acquire_osc",
                frequency=self.parameters.readout_frequency,
                modulation_type=ModulationType.AUTO,
            )

        calibration_items = {}
        if "drive" in self.signals:
            sig_cal = SignalCalibration()
            if self.parameters.drive_frequency_t01 is not None:
                sig_cal.oscillator = Oscillator(
                    uid=f"{self.uid}_drive_t01_osc",
                    frequency=self.parameters.drive_frequency_t01,
                    modulation_type=ModulationType.AUTO,
                )
            sig_cal.local_oscillator = drive_lo
            sig_cal.range = self.parameters.drive_range
            calibration_items[self.signals["drive"]] = sig_cal
        if "drive_ef" in self.signals:
            sig_cal = SignalCalibration()
            if self.parameters.drive_frequency_t12 is not None:
                sig_cal.oscillator = Oscillator(
                    uid=f"{self.uid}_drive_ef_osc",
                    frequency=self.parameters.drive_frequency_t12,
                    modulation_type=ModulationType.AUTO,
                )
            sig_cal.local_oscillator = drive_lo
            sig_cal.range = self.parameters.drive_range
            calibration_items[self.signals["drive_ef"]] = sig_cal
        if "drive_helper" in self.signals:
            sig_cal = SignalCalibration()
            if self.parameters.drive_frequency_helper is not None:
                sig_cal.oscillator = Oscillator(
                    uid=f"{self.uid}_drive_helper_osc",
                    frequency=self.parameters.drive_frequency_helper,
                    modulation_type=ModulationType.AUTO,
                )
            sig_cal.local_oscillator = drive_lo
            sig_cal.range = self.parameters.drive_range
            calibration_items[self.signals["drive_helper"]] = sig_cal
        if "aux" in self.signals:
            sig_cal = SignalCalibration()
            if self.parameters.drive_frequency_aux is not None:
                sig_cal.oscillator = Oscillator(
                    uid=f"{self.uid}_aux_osc",
                    frequency=self.parameters.drive_frequency_aux,
                    modulation_type=ModulationType.AUTO,
                )
            sig_cal.local_oscillator = aux_lo
            sig_cal.range = self.parameters.aux_range
            calibration_items[self.signals["aux"]] = sig_cal
        if "measure" in self.signals:
            sig_cal = SignalCalibration()
            if self.parameters.readout_frequency is not None:
                sig_cal.oscillator = readout_oscillator
            sig_cal.local_oscillator = readout_lo
            sig_cal.range = self.parameters.readout_range_out
            calibration_items[self.signals["measure"]] = sig_cal
        if "acquire" in self.signals:
            sig_cal = SignalCalibration()
            if self.parameters.readout_frequency is not None:
                sig_cal.oscillator = readout_oscillator
            sig_cal.local_oscillator = readout_lo
            sig_cal.range = self.parameters.readout_range_in
            sig_cal.port_delay = self.parameters.readout_integration_delay
            sig_cal.threshold = (
                self.parameters.readout_integration_discrimination_thresholds
            )
            if self.parameters.readout_integration_kernels_type == "optimal":
                sig_cal.oscillator = Oscillator(
                    frequency=0, modulation_type=ModulationType.SOFTWARE
                )
            calibration_items[self.signals["acquire"]] = sig_cal
        if "hdawg" in self.signals:
            sig_cal = SignalCalibration()
            if self.parameters.resonance_frequency_f01 is not None:
                sig_cal.oscillator = Oscillator(
                    uid=f"{self.uid}_drive_hdawg_ge_osc",
                    frequency=self.parameters.resonance_frequency_f01,
                    modulation_type=ModulationType.AUTO,
                )
            # sig_cal.local_oscillator = drive_lo
            sig_cal.range = self.parameters.hdawg_range
            calibration_items[self.signals["hdawg"]] = sig_cal
        return Calibration(calibration_items)

    def predict(self, phi_ext, N_o=51, N_r=50, N_trunc=5, params=None):
        if params is None:
            mp = self.parameters.model_params
            params = (
                2
                * np.pi
                * np.array([mp["EC_s"], mp["EJ_t"], mp["EC_f"], mp["EJ_f"], mp["EL"]])
            )

        if isinstance(phi_ext, (list, np.ndarray)):
            return stormcrow_parallel(
                phi_ext,
                N_o=N_o,
                N_r=N_r,
                params=params,
                N_trunc=N_trunc,
                ng=0.25,
                label_states=False,
                N_label_o=10,
                N_label_r=10,
                n_jobs=8,
            )
        else:
            storm = StormcrowModel(
                N_o=N_o, N_r=N_r, params=params, ng=0.25, N_trunc=N_trunc
            )
            return storm.at_flux(phi_ext)

    def current_to_flux(self, curr, half_flux_curr=None, flux_period_curr=None):
        if half_flux_curr is None:
            half_flux_curr = self.parameters.half_flux_current
        if flux_period_curr is None:
            flux_period_curr = self.parameters.flux_period_current
        return _current_to_flux(curr, half_flux_curr, flux_period_curr)

    def flux_to_current(self, flux, half_flux_curr=None, flux_period_curr=None):
        if half_flux_curr is None:
            half_flux_curr = self.parameters.half_flux_current
        if flux_period_curr is None:
            flux_period_curr = self.parameters.flux_period_current
        return _flux_to_current(flux, half_flux_curr, flux_period_curr)

    def this_flux(self, half_flux_curr=None, flux_period_curr=None):
        if half_flux_curr is None:
            half_flux_curr = self.parameters.half_flux_current
        if flux_period_curr is None:
            flux_period_curr = self.parameters.flux_period_current
        curr = self.parameters.current
        return _current_to_flux(curr, half_flux_curr, flux_period_curr)
