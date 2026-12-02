import matplotlib.pyplot as plt
import numpy as np
from laboneq.dsl.enums import AcquisitionType, AveragingMode
from laboneq.dsl.quantum.qpu import QPU
from laboneq.simple import Experiment, SectionAlignment, SweepParameter, dsl
from laboneq.workflow import option_field, task_options
from laboneq_applications.conversion import sweeps_per_quantum_element
from laboneq_applications.experiments.options import BaseExperimentOptions
from laboneq_applications.typing import QuantumElements, QubitSweepPoints
from sqil_core.experiment import AnalysisResult, ExperimentHandler, multi_qubit_handler
from sqil_core.utils import *

from sqil_experiments.analysis.fit import find_shared_peak, find_shared_peak_estimate


@task_options(base_class=BaseExperimentOptions)
class QuSpecOptions:
    spectroscopy_reset_delay: float = option_field(
        1e-6, description="How long to wait after an acquisition in seconds."
    )
    acquisition_type: AcquisitionType = option_field(
        AcquisitionType.SPECTROSCOPY,
        description="Acquisition type to use for the experiment.",
    )
    averaging_mode: str | AveragingMode = option_field(
        AveragingMode.CYCLIC,
        description="Averaging mode to use for the experiment.",
        converter=AveragingMode,
    )


@dsl.qubit_experiment
def create_experiment(
    qpu: QPU,
    qubits: QuantumElements,
    frequencies: QubitSweepPoints,
    transition: str = "ge",
    options: QuSpecOptions | None = None,
) -> Experiment:
    # Define the custom options for the experiment
    opts = QuSpecOptions() if options is None else options

    qop = qpu.quantum_operations
    max_measure_section_length = qop.measure_section_length(qubits)
    with dsl.acquire_loop_rt(
        count=opts.count,
        averaging_mode=opts.averaging_mode,
        acquisition_type=opts.acquisition_type,
        repetition_mode=opts.repetition_mode,
        repetition_time=opts.repetition_time,
        reset_oscillator_phase=opts.reset_oscillator_phase,
    ):
        for q, q_frequencies in sweeps_per_quantum_element(qubits, frequencies):
            with dsl.sweep(
                name=f"freqs_{q.uid}",
                parameter=SweepParameter(f"frequency_{q.uid}", q_frequencies),
                # chunk_count=opts.chunk_count,
                # auto_chunking=opts.auto_chunking,
            ) as frequency:
                with dsl.section(
                    name="excitation",
                    alignment=SectionAlignment.RIGHT,
                    on_system_grid=True,
                ):
                    qop.prepare_state.omit_section(q, state=transition[:-1])
                    qop.set_frequency(q, frequency, transition=transition)
                    qop.qubit_spectroscopy_drive(q, transition=transition)
                with dsl.section(
                    name="measurement",
                    alignment=SectionAlignment.LEFT,
                    on_system_grid=True,
                    length=max_measure_section_length,
                ):
                    sec = qop.measure(q, dsl.handles.result_handle(q.uid))

                qop.passive_reset(q, delay=opts.spectroscopy_reset_delay)


class QuSpec(ExperimentHandler):
    exp_name = "qubit_spectroscopy"
    db_schema = {
        "data": {"role": "data", "unit": "V", "scale": 1e3},
        "frequencies": {"role": "x-axis", "unit": "Hz", "scale": 1e-9},
    }

    def sequence(
        self,
        frequencies,
        transition="ge",
        qu_ids=["q0"],
        options: QuSpecOptions | None = None,
        *params,
        **kwargs,
    ):
        qu_ids = make_iterable(qu_ids)
        qubits = [self.qpu[qu_id] for qu_id in qu_ids]
        if not all(not isinstance(x, (list, tuple)) for x in frequencies):
            frequencies = [frequencies]
        return create_experiment(
            self.qpu, qubits, frequencies, options=options, transition=transition
        )

    def analyze(self, path, *args, **kwargs):
        return qu_spec_analysis(path=path, **kwargs)


@multi_qubit_handler
def qu_spec_analysis(
    datadict,
    qu_id="q0",
    transition="ge",
    qpu=None,
    at_sweep_idx=None,
    relevant_params=["spectroscopy_amplitude"],
    **kwargs,
) -> AnalysisResult:
    # Prepare analysis result object
    anal_res = AnalysisResult()

    # Extract data and metadata
    qu_data, qu_info, datadict = get_data_and_info(datadict=datadict)
    x_data, y_data, sweeps = qu_data
    x_info, y_info, sweep_info = qu_info

    fit_res = None
    qubit_params = enrich_qubit_params(qpu[qu_id]) if qpu else {}
    # Id of parameter to update
    if transition in ["aux", "helper"]:
        param_id = f"{transition}_drive_frequency"
    else:
        param_id = f"resonance_frequency_{transition}"

    # Set plot style
    set_plot_style(plt)

    has_sweeps = y_data.ndim > 1
    if not has_sweeps:
        # Plot without fit
        fig, axs = plot_mag_phase(datadict=datadict)
        anal_res.add_figure(fig, "fig", qu_id)

        # Fit data to extract parameters
        try:
            is_wide_range = x_data[-1] - x_data[0] > 200e6
            mag, phase = np.abs(y_data), np.unwrap(np.angle(y_data))
            fit_res, trace = find_shared_peak(x_data, mag, phase, full_output=True)
            fit_res = None
        except Exception as e:
            print(f"Error while fitting", e)
        if fit_res is not None:
            # Save fit result and extract parameters
            anal_res.add_fit(fit_res, "Combined mag-phase fit", qu_id)
            anal_res.add_params({param_id: fit_res.params_by_name["x0"]}, qu_id)
            # Plot
            x_fit = np.linspace(x_data[0], x_data[-1], np.max([2000, len(x_data)]))
            if trace in ["mag", "phase"]:
                ax_idx = 1
                y_fit_scaled = fit_res.predict(x_fit)
                if trace == "mag":
                    ax_idx = 0
                    y_fit_scaled *= y_info.scale
                axs[ax_idx].plot(x_fit * x_info.scale, y_fit_scaled, color="tab:red")
            elif trace == "both":
                y_fit = fit_res.predict(x_fit, x_fit, *fit_res.params)
                y_fit_mag = y_fit[: len(x_fit)] * y_info.scale
                y_fit_phase = y_fit[len(x_fit) :]
                axs[0].plot(x_fit * x_info.scale, y_fit_mag, color="tab:red")
                axs[1].plot(x_fit * x_info.scale, y_fit_phase, color="tab:red")
        else:  # Fit res is None
            fr = find_shared_peak_estimate(x_data, y_data)
            if fr is not None:
                anal_res.add_params({param_id: fr}, qu_id)
                for i in [0, 1]:
                    axs[i].axvline(fr * x_info.scale, color="tab:red", linestyle="--")

    else:
        invert_sweep_axis = False
        if sweep_info[0].id == "current":
            invert_sweep_axis = True
        fig, axs = plot_mag_phase(datadict=datadict, transpose=invert_sweep_axis)
        anal_res.add_figure(fig, "fig", qu_id)
        fit_res = None

    finalize_plot(
        fig,
        f"Qubit spectroscopy ({transition})",
        qu_id,
        fit_res,
        qubit_params=qubit_params,
        updated_params=anal_res.updated_params.get(qu_id, {}),
        sweep_info=sweep_info,
        relevant_params=relevant_params,
    )
    fig.tight_layout()

    return anal_res
