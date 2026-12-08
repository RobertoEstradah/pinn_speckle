"""Ablación del puente modal de notebooks/03_helmholtz_2d_modal_bridge_validation.ipynb (antes notebooks/exploracion/nb02b_desde_cero.ipynb, 41 modos).

Propósito
---------
Medir qué decisiones de diseño del puente importan. Cada variante cambia un solo
factor respecto a la base (la configuración exacta del notebook) y se repite con
cinco semillas (42-46). Mismo diseño que E12/E16 del 1D y E4 del 2D. Diseño
aprobado por Roberto el 2026-12-06 (bitácora de NB02B, E7). Sólo se ablaciona el
puente; la comparación A/B/C ya tiene su control (E6).

- A, revertir al canónico: float32; tolerance_change = 1e-9; protocolo de
  optimización del canónico completo (Adam 2500 lr 2e-4 + Adam 6000 lr 5e-5, ambos
  con decaimiento coseno, + L-BFGS 80 x 20). Este último es un control de
  protocolo, no de un solo factor; conserva la colocación fija de la base.
- B, red y presupuesto: omega_0 = 30; 5 capas; ancho 64 y 256; L-BFGS 2000.
- C, optimizador: sólo L-BFGS; sólo Adam (15000 épocas, sin paro).
- M, propias del modal:
  * escala uniforme: s_m = k^2 max|A| igual en todos los modos (corrección y
    residuo), en lugar de s_m proporcional a la amplitud de cada modo;
  * última capa aleatoria: inicialización por defecto de PyTorch en vez de cero;
  * Cauchy débil: a = amp N(z) con Cauchy como penalización, igual que E6 (cambia
    a la vez la imposición y la forma de la salida, como en E6).
- D, otro campo: semillas de problema 2068 y 2069 (la base usa 2067).
- Colocación: N = 20, 50, 200, 500, 1000 y 4000 en z en [0, 1]; la base usa 2000.

Reglas, fijadas antes de correr
-------------------------------
- Métrica de decisión: L2 relativo del campo complejo (%).
- E12: una variante es mejor (peor) que la base si su media es menor (mayor) que la
  de la base por más que la suma de las dos desviaciones estándar; si no, "ruido".
  Se reportan además las semillas pareadas (menos error que la base en la misma
  semilla).
- Colocación (E16 + sobreajuste): N es suficiente si ninguna semilla pasa el 5 %,
  |media_N - media_ref| <= desv_N + desv_ref y el residuo en validación no supera
  10 veces el de colocación.

Reproducibilidad
----------------
El script ejecuta las celdas del notebook en LOAD_ONLY hasta la carga del puente,
así que problema, red, residuo, semillas y determinismo (CUBLAS_WORKSPACE_CONFIG,
algoritmos deterministas) son los del notebook. Sin argumentos, además, evalúa los
cinco checkpoints del puente con el evaluador del script y exige que coincidan con
metrics.json. Con --run, la primera corrida es (base, 42) y debe reproducir el L2
del notebook (tolerancia relativa 1e-9); si no, se detiene sin guardar.

Uso, desde la raíz del proyecto y con el entorno pinn_speckle:
    python notebooks/exploracion/nb02b_desde_cero_ablacion.py            # plan y comprobación, no entrena
    python notebooks/exploracion/nb02b_desde_cero_ablacion.py --smoke    # prueba de código mínima, no guarda
    python notebooks/exploracion/nb02b_desde_cero_ablacion.py --run      # ENTRENA (requiere autorización), reanudable
    python notebooks/exploracion/nb02b_desde_cero_ablacion.py --summary  # tablas desde lo guardado

La copia que cita la tesis está en results/nb02b_ablacion/ (con contract.json,
2026-12-07); si se vuelve a correr, hay que actualizar esa copia y su contrato.
"""
import argparse
import json
import os
import time
from pathlib import Path

os.environ.setdefault("CUBLAS_WORKSPACE_CONFIG", ":4096:8")   # antes de iniciar CUDA

ROOT = Path(__file__).resolve().parents[2]
NB_PATH = ROOT / "notebooks" / "03_helmholtz_2d_modal_bridge_validation.ipynb"
METRICS_PATH = ROOT / "results" / "nb02b" / "metrics.json"
OUT_PATH = ROOT / "results" / "_exploracion" / "nb02b_desde_cero" / "ablacion" / "ablacion_runs.json"
SEEDS = (42, 43, 44, 45, 46)
L2_THRESHOLD_PCT = 5.0
OVERFIT_FACTOR = 10.0
COLLOCATION_SWEEP = (20, 50, 200, 500, 1000, 4000)
COLLOCATION_REFERENCE = 2000
PROBLEM_SEED = 2067

# Configuración: lo que no aparece aquí se lee del CONFIG del notebook.
BASE = {"dtype": "float64", "scale": "per_mode", "zero_last": True, "cauchy": "hard",
        "problem_seed": PROBLEM_SEED, "protocol": "notebook"}
CANONICAL = {"protocol": "canonical", "canon_adam": [[2500, 2e-4], [6000, 5e-5]],
             "canon_lbfgs_outer": 80, "canon_lbfgs_inner": 20}

# nombre -> cambio respecto a BASE; un solo factor por variante. Las caras, al final.
VARIANTS = {
    "base": {},
    "A_float32": {"dtype": "float32"},
    "A_tol_change_1e-9": {"lbfgs_tolerance_change": 1e-9},
    "B_omega0_30": {"omega_0": 30.0},
    "B_capas_5": {"depth": 5},
    "B_ancho_64": {"width": 64},
    "C_solo_lbfgs": {"adam_epochs": 0},
    "M_escala_uniforme": {"scale": "uniform"},
    "M_ultima_capa_aleatoria": {"zero_last": False},
    "M_cauchy_debil": {"cauchy": "weak"},
    "D_fases_2068": {"problem_seed": 2068},
    "D_fases_2069": {"problem_seed": 2069},
    **{f"colocacion_{n}": {"n_z_collocation": n} for n in COLLOCATION_SWEEP},
    "B_lbfgs_2000": {"lbfgs_max_iter": 2000},
    "B_ancho_256": {"width": 256},
    "A_protocolo_canonico": CANONICAL,
    "C_solo_adam": {"lbfgs_max_iter": 0, "adam_stop_loss": 0.0},
}


# =============================================================================
# Resultados (no requieren torch)
# =============================================================================
def load_records():
    return json.loads(OUT_PATH.read_text(encoding="utf-8")) if OUT_PATH.exists() else []


def rows_of(records, name):
    return sorted((r for r in records if r["variant"] == name), key=lambda r: r["seed"])


def mean_std(values):
    import numpy as np
    values = np.asarray(values, dtype=float)
    return values.mean(), (values.std(ddof=1) if values.size > 1 else float("nan"))


def verdict(rows, base):
    if len(rows) < len(SEEDS) or len(base) < len(SEEDS):
        return "incompleta"
    m, s = mean_std([r["l2_field_pct"] for r in rows])
    bm, bs = mean_std([r["l2_field_pct"] for r in base])
    if bm - m > s + bs:
        return "mejor"
    if m - bm > s + bs:
        return "peor"
    return "ruido"


def summarize(records):
    import numpy as np
    base = rows_of(records, "base")
    base_by_seed = {r["seed"]: r["l2_field_pct"] for r in base}
    print("Tabla 1. L2 del campo complejo (%), media ± desv. est. muestral de las semillas")
    print(f"{'variante':<25}{'n':>3}{'L2 %':>11}{'desv.':>10}{'peor modo %':>13}{'z=1 %':>10}"
          f"{'val/col':>9}{'fallan':>8}{'pareadas':>10}{'Adam':>7}{'L-BFGS':>8}{'min':>6}  veredicto")
    for name in VARIANTS:
        rows = rows_of(records, name)
        if not rows:
            continue
        m, s = mean_std([r["l2_field_pct"] for r in rows])
        worst = np.mean([r["l2_worst_mode_pct"] for r in rows])
        end = np.mean([r["l2_final_plane_pct"] for r in rows])
        ratio = np.mean([r["residual_rms"] / r["residual_rms_collocation"] for r in rows])
        fails = sum(r["l2_field_pct"] >= L2_THRESHOLD_PCT for r in rows)
        paired = sum(r["l2_field_pct"] < base_by_seed[r["seed"]] for r in rows if r["seed"] in base_by_seed)
        adam = np.mean([r["adam_steps"] for r in rows])
        lbfgs = np.mean([r["lbfgs_iterations"] for r in rows])
        minutes = np.mean([r["duration_seconds"] for r in rows]) / 60
        v = "referencia" if name == "base" else verdict(rows, base)
        print(f"{name:<25}{len(rows):>3}{m:>11.4g}{s:>10.2g}{worst:>13.4g}{end:>10.4g}{ratio:>9.3g}"
              f"{fails:>8}{paired:>7}/{len(rows)}{adam:>7.0f}{lbfgs:>8.0f}{minutes:>6.1f}  {v}")
    summarize_collocation(records, base)


def summarize_collocation(records, base):
    if not any(r["variant"].startswith("colocacion_") for r in records):
        return
    print(f"\nTabla 2. Colocación (referencia: base, {COLLOCATION_REFERENCE} puntos en z en [0, 1])")
    print(f"{'N':>6}{'n':>3}{'L2 %':>11}{'desv.':>10}{'fallan':>8}{'val/col':>9}  veredicto")
    sufficient = {}
    for n in (*COLLOCATION_SWEEP, COLLOCATION_REFERENCE):
        rows = base if n == COLLOCATION_REFERENCE else rows_of(records, f"colocacion_{n}")
        if not rows:
            continue
        m, s = mean_std([r["l2_field_pct"] for r in rows])
        fails = sum(r["l2_field_pct"] >= L2_THRESHOLD_PCT for r in rows)
        ratio = max(r["residual_rms"] / r["residual_rms_collocation"] for r in rows)
        if n == COLLOCATION_REFERENCE:
            v = "referencia"
        elif len(rows) < len(SEEDS) or len(base) < len(SEEDS):
            v = "incompleta"
        elif fails:
            v = "falla"
        else:
            bm, bs = mean_std([r["l2_field_pct"] for r in base])
            v = "suficiente" if abs(m - bm) <= s + bs else "peor"
            if ratio > OVERFIT_FACTOR:
                v = "sobreajuste"
        sufficient[n] = v == "suficiente"
        print(f"{n:>6}{len(rows):>3}{m:>11.4g}{s:>10.2g}{fails:>8}{ratio:>9.3g}  {v}")
    minimum = next((n for n in COLLOCATION_SWEEP if n < COLLOCATION_REFERENCE and sufficient.get(n)), None)
    print("N mínimo suficiente:", minimum if minimum else "ninguno por debajo de la referencia")
    print("(val/col es el máximo entre semillas; sobreajuste si supera", OVERFIT_FACTOR, ")")


def plan():
    return [(name, seed) for name in VARIANTS for seed in SEEDS]


parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
group = parser.add_mutually_exclusive_group()
group.add_argument("--run", action="store_true", help="entrena y guarda (reanudable)")
group.add_argument("--smoke", action="store_true", help="prueba mínima, no guarda")
group.add_argument("--summary", action="store_true", help="tablas de lo guardado")
args = parser.parse_args()

if args.summary:
    summarize(load_records())
    raise SystemExit

# =============================================================================
# Código del notebook en LOAD_ONLY hasta la carga del puente
# =============================================================================
os.environ["NB02B_MODE"] = "LOAD_ONLY"
import matplotlib
matplotlib.use("Agg")
code = []
for c in json.loads(NB_PATH.read_text(encoding="utf-8"))["cells"]:
    if c["cell_type"] != "code":
        continue
    src = "".join(c["source"])
    code.append("\n".join(l for l in src.splitlines() if not l.lstrip().startswith(("%", "!"))))
    if "bridge_models[seed] = run_or_load" in src:
        break
g = {"__name__": "nb02b"}
exec(compile("\n\n".join(code), str(NB_PATH), "exec"), g)

import numpy as np
import torch
import torch.nn as nn

NOTEBOOK_CONFIG = dict(g["CONFIG"])
DEVICE, K, KX, KZ, DIST, M_IDX = (g[n] for n in ("DEVICE", "K", "KX", "KZ", "DIST", "M_IDX"))
SineNet, ModalNet, modal_scale = g["SineNet"], g["ModalNet"], g["modal_scale"]
modal_residual, to_complex, jvp, set_seed = g["modal_residual"], g["to_complex"], g["jvp"], g["set_seed"]
assert torch.are_deterministic_algorithms_enabled()


def problem(seed):
    # Igual que la celda del problema del notebook, con la semilla como parámetro.
    rng = np.random.RandomState(seed)
    sigma = max(np.abs(M_IDX).max() / 2.5, 1.0)
    A = np.exp(-0.5 * (M_IDX / sigma) ** 2) * np.exp(1j * rng.uniform(-np.pi, np.pi, len(M_IDX)))
    A /= np.sqrt(np.sum(np.abs(A) ** 2))
    return A, 1j * KZ * A


assert np.array_equal(problem(PROBLEM_SEED)[0], g["A"]) and np.array_equal(problem(PROBLEM_SEED)[1], g["D"])

# Evaluación: copia de la celda de evaluación del puente, con el problema y la colocación como parámetros.
z_val_np = (np.arange(NOTEBOOK_CONFIG["n_z_validation"]) + 0.5) / NOTEBOOK_CONFIG["n_z_validation"] * DIST
z_val = torch.tensor(z_val_np, device=DEVICE)[:, None]
X_EVAL = g["WIDTH"] * np.arange(NOTEBOOK_CONFIG["n_x_eval"]) / NOTEBOOK_CONFIG["n_x_eval"]
PHASE = np.exp(1j * np.outer(KX, X_EVAL))
ZERO = torch.zeros((1, 1), device=DEVICE)


def l2_rel_pct(pred, true):
    return 100 * np.linalg.norm(pred - true) / np.linalg.norm(true)


def evaluate(model, A, D, z_col):
    coef_true = A[None, :] * np.exp(1j * np.outer(z_val_np, KZ))
    field_true = coef_true @ PHASE
    coef = to_complex(model(z_val))
    field = coef @ PHASE
    coef_end = to_complex(model(torch.tensor([[DIST]], device=DEVICE)))[0]
    l2_z = 100 * np.linalg.norm(field - field_true, axis=1) / np.linalg.norm(field_true, axis=1)
    l2_mode = 100 * np.linalg.norm(coef - coef_true, axis=0) / np.linalg.norm(coef_true, axis=0)
    res_val = modal_residual(model, z_val, KZ).detach().cpu().numpy()
    res_col = modal_residual(model, z_col, KZ).detach().cpu().numpy()
    a0, da0 = jvp(model, (ZERO,), (torch.ones_like(ZERO),))
    mask = np.abs(field_true) > 1e-3 * np.abs(field_true).max()
    dphi = np.angle(field[mask] * np.conj(field_true[mask]))
    out = {
        "l2_field_pct": l2_rel_pct(field, field_true),
        "l2_final_plane_pct": l2_rel_pct(coef_end @ PHASE, (A * np.exp(1j * KZ * DIST)) @ PHASE),
        "l2_max_over_z_pct": l2_z.max(),
        "l2_worst_mode_pct": l2_mode.max(),
        "l2_intensity_pct": l2_rel_pct(np.abs(field) ** 2, np.abs(field_true) ** 2),
        "phase_rmse_rad": np.sqrt(np.mean(dphi ** 2)),
        "residual_rms": np.sqrt(np.mean(res_val ** 2)),
        "residual_rms_collocation": np.sqrt(np.mean(res_col ** 2)),
        "residual_max": np.abs(res_val).max(),
        "cauchy_value_error": np.abs(to_complex(a0)[0] - A).max(),
        "cauchy_derivative_error": np.abs(to_complex(da0)[0] - D).max(),
    }
    return {k: float(v) for k, v in out.items()}


class ModalNetWeak(nn.Module):
    # Como E6: a(z) = amp · N(z) por modo, sin las condiciones en la arquitectura.
    def __init__(self, amp, scale, dist):
        super().__init__()
        self.net = SineNet(1, 2 * len(amp), 0.0, dist)
        self.register_buffer("amp", torch.tensor(amp, device=DEVICE)[None, :, None])
        self.register_buffer("scale", torch.tensor(scale, device=DEVICE)[None, :, None])

    def forward(self, z):
        return self.amp * self.net(z).reshape(len(z), -1, 2)


def as_ch(c):
    return torch.tensor(np.stack([c.real, c.imag], axis=1), device=DEVICE)[None]


def build(cfg, A, D):
    scale = modal_scale(A, D, K)
    if cfg["scale"] == "uniform":
        scale = np.full_like(scale, scale.max())
    if cfg["cauchy"] == "weak":
        return ModalNetWeak(scale / K ** 2, scale, DIST)
    model = ModalNet(A, D, scale, DIST)
    if not cfg["zero_last"]:
        model.net.out.reset_parameters()          # inicialización por defecto de nn.Linear
    return model


def terms_fn(cfg, A, D, z_col):
    if cfg["cauchy"] == "weak":
        a0_n, d0_n = None, None

        def fn(model):
            nonlocal a0_n, d0_n
            if a0_n is None:
                a0_n = as_ch(A).to(model.amp.dtype) / model.amp
                d0_n = as_ch(D).to(model.amp.dtype) / (K * model.amp)
            a0, da0 = jvp(model, (ZERO.to(z_col.dtype),), (torch.ones_like(ZERO, dtype=z_col.dtype),))
            cauchy = torch.mean((a0 / model.amp - a0_n) ** 2) + torch.mean((da0 / (K * model.amp) - d0_n) ** 2)
            return {"cauchy": cauchy, "pde": torch.mean(modal_residual(model, z_col, KZ) ** 2)}
        return fn
    return lambda model: {"pde": torch.mean(modal_residual(model, z_col, KZ) ** 2)}


def train(model, fn, cfg):
    # Mismo ciclo que train() del notebook; admite fases vacías y el protocolo canónico.
    last = {}

    def loss_of():
        loss = sum(fn(model).values())
        last["loss"] = loss.item()
        return loss

    n_adam, n_lbfgs = 0, 0
    if cfg["protocol"] == "canonical":
        for epochs, lr in cfg["canon_adam"]:
            adam = torch.optim.Adam(model.parameters(), lr=lr)
            sched = torch.optim.lr_scheduler.CosineAnnealingLR(adam, T_max=max(epochs, 1), eta_min=0.02 * lr)
            for _ in range(epochs):
                adam.zero_grad()
                loss = loss_of()
                loss.backward()
                adam.step()
                sched.step()
                n_adam += 1
        lbfgs = torch.optim.LBFGS(model.parameters(), lr=1.0, max_iter=cfg["canon_lbfgs_inner"],
                                  max_eval=cfg["canon_lbfgs_inner"] + 5, history_size=100,
                                  tolerance_grad=1e-10, tolerance_change=1e-12, line_search_fn="strong_wolfe")
        outer = cfg["canon_lbfgs_outer"]
    else:
        if cfg["adam_epochs"] > 0:
            adam = torch.optim.Adam(model.parameters(), lr=cfg["adam_lr"])
            for epoch in range(cfg["adam_epochs"]):
                adam.zero_grad()
                loss = loss_of()
                loss.backward()
                adam.step()
                n_adam = epoch + 1
                if loss.item() < cfg["adam_stop_loss"]:
                    break
        lbfgs = None
        if cfg["lbfgs_max_iter"] > 0:
            lbfgs = torch.optim.LBFGS(model.parameters(), lr=cfg["lbfgs_lr"], max_iter=cfg["lbfgs_max_iter"],
                                      history_size=cfg["lbfgs_history"],
                                      tolerance_change=cfg["lbfgs_tolerance_change"],
                                      tolerance_grad=cfg["lbfgs_tolerance_grad"], line_search_fn="strong_wolfe")
        outer = 1
    if lbfgs is not None:
        def closure():
            lbfgs.zero_grad()
            loss = loss_of()
            loss.backward()
            return loss
        for _ in range(outer):
            lbfgs.step(closure)
        n_lbfgs = lbfgs.state[lbfgs._params[0]].get("n_iter", 0)
    return n_adam, n_lbfgs, last.get("loss", float("nan"))


def run(seed, cfg):
    g["CONFIG"] = cfg                              # SineNet lee ancho, profundidad y omega_0 de aquí
    dtype = getattr(torch, cfg["dtype"])
    torch.set_default_dtype(dtype)
    try:
        A, D = problem(cfg["problem_seed"])
        z_np = np.linspace(0, DIST, cfg["n_z_collocation"])
        min_dist = float(np.min(np.abs(z_val_np[:, None] - z_np[None, :])))
        assert min_dist > 0, "validación y colocación coinciden"
        z_col = torch.tensor(z_np, device=DEVICE, dtype=dtype)[:, None]
        set_seed(seed)
        model = build(cfg, A, D).to(DEVICE).to(dtype)
        t0 = time.perf_counter()
        n_adam, n_lbfgs, final_loss = train(model, terms_fn(cfg, A, D, z_col), cfg)
        duration = time.perf_counter() - t0
    finally:
        torch.set_default_dtype(torch.float64)
        g["CONFIG"] = NOTEBOOK_CONFIG
    model = model.double()                         # la evaluación es siempre en float64
    result = evaluate(model, A, D, z_col.double())
    return {**result, "adam_steps": int(n_adam), "lbfgs_iterations": int(n_lbfgs),
            "final_loss": float(final_loss), "duration_seconds": duration,
            "min_dist_validation_collocation": min_dist}


def config_of(name):
    return {**NOTEBOOK_CONFIG, **BASE, **VARIANTS[name]}


# =============================================================================
# Comprobación del evaluador contra metrics.json (sin entrenar)
# =============================================================================
saved = json.loads(METRICS_PATH.read_text(encoding="utf-8"))["results_bridge"]
z_col_nb = g["z_col"]
for seed in SEEDS:
    mine = evaluate(g["bridge_models"][seed], g["A"], g["D"], z_col_nb)
    for key, v in mine.items():
        assert np.isclose(v, saved[str(seed)][key], rtol=1e-9, atol=1e-15), (seed, key, v, saved[str(seed)][key])
NOTEBOOK_L2_42 = saved["42"]["l2_field_pct"]
print("Comprobación: el evaluador del script reproduce metrics.json en las 5 semillas del puente")

if not (args.run or args.smoke):
    done = {(r["variant"], r["seed"]) for r in load_records()}
    pending = [p for p in plan() if p not in done]
    print(f"{len(plan())} corridas planeadas en {len(VARIANTS)} configuraciones; {len(pending)} pendientes; "
          f"salida: {OUT_PATH.relative_to(ROOT).as_posix()}")
    for name, changes in VARIANTS.items():
        print(f"  {name:<25} cambio={changes or 'ninguno'}")
    print("Nada se entrena sin --run.")
    raise SystemExit

if args.smoke:
    for name in VARIANTS:
        cfg = config_of(name)
        cfg["adam_epochs"] = min(cfg["adam_epochs"], 20)
        cfg["lbfgs_max_iter"] = min(cfg["lbfgs_max_iter"], 5)
        if cfg["protocol"] == "canonical":
            cfg.update(canon_adam=[[10, 2e-4], [10, 5e-5]], canon_lbfgs_outer=2, canon_lbfgs_inner=3)
        r = run(SEEDS[0], cfg)
        assert np.isfinite(r["l2_field_pct"]), name
        print(f"smoke {name:<25} L2={r['l2_field_pct']:.4g}% Adam={r['adam_steps']} "
              f"L-BFGS={r['lbfgs_iterations']} Cauchy={r['cauchy_value_error']:.1e} ({r['duration_seconds']:.1f} s)",
              flush=True)
    print("SMOKE: PASS (no se guardó nada; las cifras no tienen valor científico)")
    raise SystemExit

records = load_records()
OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
done = {(r["variant"], r["seed"]) for r in records}
pending = [p for p in plan() if p not in done]
for index, (name, seed) in enumerate(pending, 1):
    cfg = config_of(name)
    result = run(seed, cfg)
    if (name, seed) == ("base", 42):
        print(f"Comprobación con la configuración del notebook: L2={result['l2_field_pct']:.9f}% "
              f"(notebook: {NOTEBOOK_L2_42:.9f}%)", flush=True)
        assert np.isclose(result["l2_field_pct"], NOTEBOOK_L2_42, rtol=1e-9, atol=0), (
            "El ejecutor no reproduce el notebook; se detiene sin guardar.")
    records.append({"variant": name, "seed": seed, "config": cfg, **result})
    tmp = OUT_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(records, indent=2) + "\n", encoding="utf-8")
    tmp.replace(OUT_PATH)
    print(f"[{index}/{len(pending)}] {name} semilla={seed}: L2={result['l2_field_pct']:.5g}% "
          f"Adam={result['adam_steps']} L-BFGS={result['lbfgs_iterations']} "
          f"({result['duration_seconds']:.0f} s)", flush=True)
summarize(records)
