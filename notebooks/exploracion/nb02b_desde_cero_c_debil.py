"""Control de la comparación A/B/C de notebooks/03_helmholtz_2d_modal_bridge_validation.ipynb (antes notebooks/exploracion/nb02b_desde_cero.ipynb): caso C débil.

Propósito
---------
En el notebook, A y B usan una red directa con condiciones débiles y C una red
modal con Cauchy duro: A y C difieren a la vez en la formulación (directa o
modal) y en la imposición (débil o dura). Este control usa la misma red modal
que C, pero con las condiciones de Cauchy como penalización, igual que B:

    a_m(z) = amp_m · N_m(z)            (sin a0 + z a0' en la arquitectura)
    L = residuo modal (igual que C) + |N(0) - a0/amp|² + |N'(0)/k - a0'/(k amp)|²

Así C débil frente a C aísla la imposición (débil o dura) con la arquitectura
fija, y C débil frente a B aísla la formulación (directa o modal) con la
imposición fija.

El script reutiliza el código del notebook: ejecuta sus celdas en LOAD_ONLY
hasta la evaluación de la comparación, de modo que problema, red base,
optimizador, colocación y métricas son exactamente los del notebook. Antes de
entrenar comprueba que las métricas de A, B y C recalculadas desde los
checkpoints coinciden con metrics.json.

Uso, desde la raíz del proyecto y con el entorno pinn_speckle:
    python notebooks/exploracion/nb02b_desde_cero_c_debil.py --smoke    # prueba de código, no guarda
    python notebooks/exploracion/nb02b_desde_cero_c_debil.py --run      # ENTRENA 5 semillas (requiere autorización)
    python notebooks/exploracion/nb02b_desde_cero_c_debil.py --summary  # tabla desde lo ya guardado

La copia que cita la tesis está en results/nb02b_ablacion/ (con contract.json,
2026-12-07); si se vuelve a correr, hay que actualizar esa copia y su contrato.
"""
import argparse
import json
import os
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
NB_PATH = ROOT / "notebooks" / "03_helmholtz_2d_modal_bridge_validation.ipynb"
OUT_DIR = ROOT / "results" / "_exploracion" / "nb02b_desde_cero" / "c_debil"
OUT_PATH = OUT_DIR / "c_debil_runs.json"

parser = argparse.ArgumentParser()
mode = parser.add_mutually_exclusive_group(required=True)
mode.add_argument("--smoke", action="store_true")
mode.add_argument("--run", action="store_true")
mode.add_argument("--summary", action="store_true")
args = parser.parse_args()


def table(runs):
    import numpy as np
    ref = json.loads((ROOT / "results" / "nb02b" / "metrics.json").read_text(encoding="utf-8"))["summary_cmp"]
    print("| Caso | L2 del campo (%) | L2 en z = 1 (%) | residuo RMS |")
    print("|---|---|---|---|")
    for k, label in (("A", "A: Dirichlet directa"), ("B", "B: Cauchy directa débil"), ("C", "C: Cauchy modal dura")):
        r = ref[k]
        print(f"| {label} | {r['l2_field_pct']['mean']:.4g} ± {r['l2_field_pct']['std']:.2g} | "
              f"{r['l2_last_row_pct']['mean']:.4g} ± {r['l2_last_row_pct']['std']:.2g} | "
              f"{r['residual_rms']['mean']:.3g} |")
    vals = {key: [runs[s][key] for s in runs] for key in ("l2_field_pct", "l2_last_row_pct", "residual_rms")}
    m = {k: (np.mean(v), np.std(v, ddof=1) if len(v) > 1 else float("nan")) for k, v in vals.items()}
    print(f"| C débil: Cauchy modal débil ({len(runs)} semillas) | {m['l2_field_pct'][0]:.4g} ± {m['l2_field_pct'][1]:.2g} | "
          f"{m['l2_last_row_pct'][0]:.4g} ± {m['l2_last_row_pct'][1]:.2g} | {m['residual_rms'][0]:.3g} |")
    print("C débil por semilla:", {s: round(runs[s]["l2_field_pct"], 5) for s in runs})


if args.summary:
    table(json.loads(OUT_PATH.read_text(encoding="utf-8"))["runs"])
    raise SystemExit

# --- Código del notebook en LOAD_ONLY hasta la evaluación de la comparación ---
os.environ["NB02B_MODE"] = "LOAD_ONLY"
import matplotlib
matplotlib.use("Agg")
cells = json.loads(NB_PATH.read_text(encoding="utf-8"))["cells"]
code = []
for c in cells:
    if c["cell_type"] != "code":
        continue
    src = "".join(c["source"])
    code.append("\n".join(l for l in src.splitlines() if not l.lstrip().startswith(("%", "!"))))
    if "summary_cmp = {k: summarize" in src:
        break
g = {"__name__": "nb02b"}
exec(compile("\n\n".join(code), str(NB_PATH), "exec"), g)

import numpy as np
import torch
import torch.nn as nn

# Las métricas recalculadas desde los checkpoints deben coincidir con metrics.json
saved = json.loads((g["OUT_DIR"] / "metrics.json").read_text(encoding="utf-8"))["results_cmp"]
for k in "ABC":
    for s in g["CONFIG"]["seeds"]:
        for key, v in g["results_cmp"][k][s].items():
            assert np.isclose(v, saved[k][str(s)][key], rtol=1e-9, atol=1e-15), (k, s, key)
print("Comprobación: A, B y C recalculados coinciden con metrics.json")

CONFIG, DEVICE, KB, KZB, CB, DB = (g[n] for n in ("CONFIG", "DEVICE", "KB", "KZB", "CB", "DB"))
SineNet, modal_residual, modal_scale, jvp = g["SineNet"], g["modal_residual"], g["modal_scale"], g["jvp"]
z_col, DIST = g["z_col"], g["DIST"]
SCALE_B = modal_scale(CB, DB, KB)
AMP_B = SCALE_B / KB**2                          # amplitud por modo (s_m = k̃² · amplitud)


class ModalNetWeak(nn.Module):
    # a(z) = amp · N(z) por modo, sin las condiciones en la arquitectura. Salida (N, modos, 2).
    def __init__(self, amp, scale, dist):
        super().__init__()
        self.net = SineNet(1, 2 * len(amp), 0.0, dist)
        self.register_buffer("amp", torch.tensor(amp, device=DEVICE)[None, :, None])
        self.register_buffer("scale", torch.tensor(scale, device=DEVICE)[None, :, None])

    def forward(self, z):
        return self.amp * self.net(z).reshape(len(z), -1, 2)


as_ch = lambda c: torch.tensor(np.stack([c.real, c.imag], axis=1), device=DEVICE)[None]
A0_N = as_ch(CB) / torch.tensor(AMP_B, device=DEVICE)[None, :, None]            # a0 / amp
D0_N = as_ch(DB) / torch.tensor(AMP_B * KB, device=DEVICE)[None, :, None]       # a0' / (k̃ amp)
ZERO = torch.zeros((1, 1), device=DEVICE)


def terms_weak(model):
    a0, da0 = jvp(model, (ZERO,), (torch.ones_like(ZERO),))
    cauchy = torch.mean((a0 / model.amp - A0_N) ** 2) + torch.mean((da0 / (KB * model.amp) - D0_N) ** 2)
    return {"cauchy": cauchy, "pde": torch.mean(modal_residual(model, z_col / DIST, KZB) ** 2)}


def evaluate(model):
    E, res = g["cmp_field_and_residual"]("C", model)
    E_true = g["E_true_v"]
    l2_z = 100 * np.linalg.norm(E - E_true, axis=1) / np.linalg.norm(E_true, axis=1)
    a0, da0 = jvp(model, (ZERO,), (torch.ones_like(ZERO),))
    to_c = g["to_complex"]
    return {"l2_field_pct": g["l2_rel_pct"](E, E_true), "l2_last_row_pct": l2_z[-1],
            "l2_max_over_z_pct": l2_z.max(), "residual_rms": np.sqrt(np.mean(np.abs(res) ** 2)),
            "cauchy_value_error": np.abs(to_c(a0)[0] - CB).max(),
            "cauchy_derivative_error": np.abs(to_c(da0)[0] - DB).max()}, l2_z


if args.smoke:
    CONFIG.update(adam_epochs=30, lbfgs_max_iter=10)
    seeds = CONFIG["seeds"][:2]
else:
    seeds = CONFIG["seeds"]
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "checkpoints").mkdir(exist_ok=True)

runs, profiles, training = {}, {}, {}
for seed in seeds:
    g["set_seed"](seed)
    model = ModalNetWeak(AMP_B, SCALE_B, 1.0).to(DEVICE)
    t0 = time.perf_counter()
    hist = g["train"](model, terms_weak)
    dt = time.perf_counter() - t0
    runs[seed], l2_z = evaluate(model)
    runs[seed] = {k: float(v) for k, v in runs[seed].items()}
    profiles[seed] = [float(v) for v in l2_z]
    training[seed] = {"adam_steps": hist["n_adam"], "lbfgs_iterations": hist["lbfgs_iter"],
                      "final_loss": hist["loss"][-1], "final_cauchy": hist["loss_cauchy"][-1],
                      "final_pde": hist["loss_pde"][-1], "time_s": dt}
    print(f"C débil semilla {seed} | Adam {hist['n_adam']} | L-BFGS {hist['lbfgs_iter']} | "
          f"pérdida {hist['loss'][-1]:.3e} (Cauchy {hist['loss_cauchy'][-1]:.2e}, residuo {hist['loss_pde'][-1]:.2e}) | "
          f"L2 {runs[seed]['l2_field_pct']:.5f} % | z=1 {runs[seed]['l2_last_row_pct']:.5f} % | {dt / 60:.1f} min")
    if args.run:
        torch.save(model.state_dict(), OUT_DIR / "checkpoints" / f"cmp_C_debil_seed{seed}.pt")

if args.run:
    OUT_PATH.write_text(json.dumps({"config": CONFIG, "runs": runs, "training": training,
                                    "l2_z_profiles": profiles, "z_axis": g["axis_v"].tolist()}, indent=2),
                        encoding="utf-8")
    print("Guardado en", OUT_PATH)
table({str(s): r for s, r in runs.items()})
