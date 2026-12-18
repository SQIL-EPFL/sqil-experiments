import numpy as np
import sqil_core as sqil
from joblib import Parallel, delayed
from qutip import Qobj, destroy, qeye, tensor
from scipy.sparse import csc_matrix, hstack
from sqil_core.utils import *
from tqdm.notebook import tqdm


def truncate_operator(op, basis):
    """
    Truncate a Qobj operator to the subspace spanned by `basis`.
    """
    # Make sure each basis vector is a 2D sparse column matrix
    cols = []
    for b in basis:
        if b.isket:
            cols.append(csc_matrix(b.full()))  # shape (N,1)
        else:
            raise ValueError("Basis elements must be kets.")

    # Stack them as columns
    B = hstack(cols).tocsc()  # shape (dim_op, dim_subspace)

    # Compute truncated operator: op_trunc = B^dagger * op * B
    op_sparse = op.data_as("csr_matrix")
    op_trunc_sparse = B.conj().T @ op_sparse @ B

    return Qobj(op_trunc_sparse, dims=[[len(basis)], [len(basis)]])


def label_coupled_states_fast(
    evecs_coupled,
    evecs_o,
    evecs_r,
    N_o=None,
    N_r=None,
):
    """
    Label coupled eigenstates by their largest overlap
    with uncoupled product eigenstates.

    All eigenvector matrices have eigenvectors as columns.
    """

    if N_o is not None:
        evecs_o = evecs_o[:, :N_o]

    if N_r is not None:
        evecs_r = evecs_r[:, :N_r]

    No = evecs_o.shape[0]
    Nr = evecs_r.shape[0]

    n_states = evecs_coupled.shape[1]

    # Reshape coupled eigenvectors into product-space structure
    C = evecs_coupled.reshape(No, Nr, n_states)

    # Transform into uncoupled eigenbasis
    amplitudes = np.einsum(
        "ai,abk,bj->ijk",
        evecs_o.conj(),
        C,
        evecs_r.conj(),
        optimize=True,
    )

    overlaps = np.abs(amplitudes) ** 2

    coupled_idx = {}
    coupled_idx_inv = {}
    max_overlaps = []

    for k in range(n_states):

        max_index = np.argmax(overlaps[:, :, k])

        i, j = np.unravel_index(
            max_index,
            overlaps[:, :, k].shape,
        )

        label = f"{i},{j}"

        coupled_idx[k] = label
        coupled_idx_inv.setdefault(label, []).append(k)

        max_overlaps.append(overlaps[i, j, k])

    return (
        coupled_idx,
        coupled_idx_inv,
        np.array(max_overlaps),
    )


class StormcrowModel:

    def __init__(
        self,
        N_o,
        N_r,
        params,
        ng=0.25,
        N_trunc=10,
        N_label_o=20,
        N_label_r=20,
        label_states=False,
    ):

        EC_s, EJ_t, EC_f, EJ_f, EL = params

        PI = np.pi

        self.N_o = N_o
        self.N_r = N_r
        self.label_states = label_states

        self.PC = {
            "EC_s": EC_s,
            "EJ_t": EJ_t,
            "EC_f": EC_f,
            "EJ_f": EJ_f,
            "EL": EL,
            "ng": ng,
            "PI": PI,
            "N_trunc": N_trunc,
        }

        # ==================================================
        # Identity operators
        # ==================================================

        I_o = qeye(N_o)
        I_r = qeye(N_r)

        # ==================================================
        # Observer
        # ==================================================

        N_range = np.linspace(
            -(N_o // 2),
            N_o // 2,
            N_o,
        ).astype(int)

        n_vals = N_range - ng

        n_o = Qobj(np.diag(n_vals))

        cos_phi_o = 0.5 * Qobj(
            np.diag(np.ones(N_o - 1), 1) + np.diag(np.ones(N_o - 1), -1)
        )

        sin_phi_o = 0.5j * Qobj(
            np.diag(np.ones(N_o - 1), 1) - np.diag(np.ones(N_o - 1), -1)
        )

        H_o = 4 * EC_s * n_o**2 - EJ_t * cos_phi_o

        # ==================================================
        # Relative motion
        # ==================================================

        omega_r = np.sqrt(8 * (EC_s + EC_f) * EL)

        phi_r_zpf = (2 * (EC_s + EC_f) / EL) ** 0.25

        a = destroy(N_r)
        adag = a.dag()

        phi_r = phi_r_zpf * (a + adag)

        n_r = 1j * (adag - a) / (2 * phi_r_zpf)

        H_r = Qobj(np.diag((np.arange(N_r) + 0.5) * omega_r))

        # ==================================================
        # Flux-independent coupled Hamiltonian
        # ==================================================

        H_indep = tensor(H_o, I_r) + tensor(I_o, H_r) - 8 * EC_s * tensor(n_o, n_r)

        # ==================================================
        # Precomputed operators
        # ==================================================

        U_r = (1j * phi_r).expm()

        self.PC.update(
            {
                "H_indep": H_indep,
                "H_o": H_o,
                "H_r": H_r,
                "I_o": I_o,
                "I_r": I_r,
                "phi_r_operator": phi_r,
                "n_r_bare": n_r,
                "U_r": U_r,
                "cos_phi_o": cos_phi_o,
                "sin_phi_o": sin_phi_o,
                "n_o": tensor(n_o, I_r).to("csr"),
                "n_r": tensor(I_o, n_r).to("csr"),
                "phi_o": tensor(sin_phi_o, I_r).to("csr"),
                "phi_r": tensor(I_o, phi_r).to("csr"),
            }
        )

        # ==================================================
        # Optional labeling eigenstates
        # ==================================================

        self.evecs_o = None
        self.evecs_r = None

        self.N_label_o = min(N_label_o, N_o)
        self.N_label_r = min(N_label_r, N_r)

        if self.label_states:

            _, evecs_o = H_o.eigenstates(
                sparse=True,
                eigvals=min(20, N_o),
            )

            _, evecs_r = H_r.eigenstates(
                sparse=True,
                eigvals=min(20, N_r),
            )

            self.evecs_o = np.column_stack([state.full().ravel() for state in evecs_o])

            self.evecs_r = np.column_stack([state.full().ravel() for state in evecs_r])

            self.N_label_o = min(
                self.N_label_o,
                self.evecs_o.shape[1],
            )

            self.N_label_r = min(
                self.N_label_r,
                self.evecs_r.shape[1],
            )

    # ======================================================
    # Evaluate one flux point
    # ======================================================

    def at_flux(
        self,
        phi_ext,
    ):

        PC = self.PC

        PI = PC["PI"]
        EJ_f = PC["EJ_f"]
        N_trunc = PC["N_trunc"]

        # ==================================================
        # Flux-dependent Hamiltonian
        # ==================================================

        phase = np.exp(-2j * PI * phi_ext)

        U_plus = phase * PC["U_r"]
        U_minus = U_plus.dag()

        cos_phi_r = 0.5 * (U_plus + U_minus)

        sin_phi_r = (U_plus - U_minus) / (2j)

        H_dep = -EJ_f * (
            tensor(PC["cos_phi_o"], cos_phi_r) - tensor(PC["sin_phi_o"], sin_phi_r)
        )

        H = (PC["H_indep"] + H_dep).to("csr")

        # ==================================================
        # Diagonalize
        # ==================================================

        evals, evecs = H.eigenstates(
            sparse=True,
            eigvals=N_trunc,
        )

        # ==================================================
        # Optional state labeling
        # ==================================================

        labels = None
        labels_inv = None
        max_overlaps = None
        evecs_coupled = None

        if self.label_states:

            evecs_coupled = np.column_stack([state.full().ravel() for state in evecs])

            labels, labels_inv, max_overlaps = label_coupled_states_fast(
                evecs_coupled,
                self.evecs_o,
                self.evecs_r,
                N_o=self.N_label_o,
                N_r=self.N_label_r,
            )

        # ==================================================
        # Truncate operators
        # ==================================================

        H_t = truncate_operator(H, evecs)

        n_o_t = truncate_operator(PC["n_o"], evecs)
        n_r_t = truncate_operator(PC["n_r"], evecs)

        phi_o_t = truncate_operator(PC["phi_o"], evecs)
        phi_r_t = truncate_operator(PC["phi_r"], evecs)

        _, evecs_t = H_t.eigenstates()

        # ==================================================
        # Return results
        # ==================================================

        output = {
            "phi_ext": phi_ext,
            "evals": np.array(evals),
            "evecs": np.array(evecs_t),
            "H": H_t.full(),
            "n_o": n_o_t.full(),
            "n_r": n_r_t.full(),
            "phi_o": phi_o_t.full(),
            "phi_r": phi_r_t.full(),
        }

        if self.label_states:

            output.update(
                {
                    "evecs_full": evecs_coupled,
                    "labels": labels,
                    "labels_inv": labels_inv,
                    "max_overlaps": max_overlaps,
                }
            )

        return output

    # For parallelization
    def __call__(self, phi_ext):
        return self.at_flux(phi_ext)


def stormcrow_parallel(
    flux_vals,
    N_o,
    N_r,
    params,
    N_trunc,
    ng=0.25,
    N_label_o=20,
    N_label_r=20,
    label_states=False,
    n_jobs=-1,
    silent=False,
):

    worker = StormcrowModel(
        N_o=N_o,
        N_r=N_r,
        params=params,
        ng=ng,
        N_trunc=N_trunc,
        N_label_o=N_label_o,
        N_label_r=N_label_r,
        label_states=label_states,
    )

    iterator = flux_vals if silent else tqdm(flux_vals, desc="Flux sweep")

    results = Parallel(
        n_jobs=n_jobs,
        backend="loky",
        verbose=0,
    )(delayed(worker)(phi) for phi in iterator)

    return results
