"""Ablación de notebooks/02_helmholtz_2d_complex_pinn_siren_validation.ipynb (antes notebooks/exploracion/nb02_desde_cero.ipynb) (Helmholtz 2D complejo, Dirichlet).

1. Propósito
------------
Medir qué decisiones de diseño del notebook importan. Cada variante cambia un
solo factor respecto a la base y se repite con cinco semillas (42-46). La red,
la pérdida, los puntos y el entrenamiento replican el notebook. Mismo diseño que
la ablación del 1D (bitácora de NB01, E12 y E16).

- Bloque A: revertir un cambio respecto al NB02 canónico (precisión, pérdida,
  entrada, sesgos, tolerance_change de L-BFGS).
- Bloque B: hiperparámetros (peso w_pde, omega_0, profundidad, ancho y
  presupuesto de L-BFGS).
- Bloque C: optimizador (sólo L-BFGS, sólo Adam).
- Bloque D: dirección de la onda plana (robustez direccional del canónico).
- Bloque de colocación: N = 0, 50, 200, 500, 1000 y 6000; la base usa 3000.
  Pregunta (como E16): ¿cuántos puntos hacen falta para que la red cumpla la
  ecuación en todo el cuadrado y no sólo donde se entrenó?

Uso, desde la raíz del proyecto y con el entorno pinn_speckle:
    python notebooks/exploracion/nb02_desde_cero_ablacion.py            # muestra el plan
    python notebooks/exploracion/nb02_desde_cero_ablacion.py --smoke    # prueba de código, no guarda
    python notebooks/exploracion/nb02_desde_cero_ablacion.py --run      # ENTRENA (requiere autorización)
    python notebooks/exploracion/nb02_desde_cero_ablacion.py --summary  # tablas desde lo ya guardado

--run es reanudable: sólo entrena las corridas que faltan en el JSON. Antes de
la primera corrida de un JSON vacío repite la semilla 42 con la configuración
exacta del notebook y comprueba que reproduce su L2. Las variantes más caras
(ancho 256 y sólo Adam) van al final del plan.

La copia que cita la tesis está en results/nb02_ablacion/ (con contract.json,
2026-12-06); si se vuelve a correr, hay que actualizar esa copia y su contrato.
"""
import argparse
import json
import random
import time
from pathlib import Path

import numpy as np
import torch
import torch.nn as nn
from scipy.stats import qmc

# =============================================================================
# 2. Entorno de cómputo
# =============================================================================
ROOT = Path(__file__).resolve().parents[2]
OUT_PATH = ROOT / "results" / "_exploracion" / "nb02_desde_cero" / "ablacion_runs.json"
DEVICE = torch.device("cuda" if torch.cuda.is_available() else "cpu")
SEEDS = (42, 43, 44, 45, 46)


def set_seed(s):
    random.seed(s)
    np.random.seed(s)
    torch.manual_seed(s)


# =============================================================================
# 3. Problema físico y referencia analítica
# =============================================================================
# ∇²E + k²E = 0 en [0, 1]², Dirichlet en los cuatro bordes, k = 2*pi.
# Onda plana exp[i(sx*kx*x + sy*ky*y)] con kx = ky = k/sqrt(2).
K = 2 * np.pi
K_AXIS = K / np.sqrt(2)
DIRECTIONS = {"pp": (1, 1), "pm": (1, -1), "mp": (-1, 1), "mm": (-1, -1)}  # 45°, -45°, 135°, -135°


def exact_field(x, y, direction):
    sx, sy = DIRECTIONS[direction]
    phase = sx * K_AXIS * x + sy * K_AXIS * y
    return np.cos(phase), np.sin(phase)


# =============================================================================
# 4. Configuración
# =============================================================================
L2_THRESHOLD_PCT = 5.0
NOTEBOOK_L2_PCT = 0.0122796  # salida del notebook, semilla 42 (metrics.json, 2026-12-04)

# Configuración del notebook (sección 4) más los interruptores de la ablación.
NOTEBOOK = {
    "width": 128, "depth": 5, "omega_0": 1.0, "w_pde": 1.0,
    "n_collocation": 3000, "n_boundary_per_edge": 300,
    "adam_lr": 1e-3, "adam_epochs": 15000, "adam_stop_loss": 1e-4,
    "lbfgs_max_iter": 1000, "lbfgs_history": 50,
    "lbfgs_tolerance_change": 0.0, "lbfgs_tolerance_grad": 1e-7,
    "direction": "pp",
    # Interruptores: en True/float64 reproducen el notebook.
    "dtype": "float64", "scaled_loss": True, "normalize_input": True, "default_bias": True,
}
# La base es el notebook. A diferencia del 1D, no se sube el presupuesto de
# L-BFGS en la base (cada corrida costaría el doble); su efecto se mide aparte
# con la variante B_lbfgs_2000.
BASE = dict(NOTEBOOK)

# nombre -> cambio respecto a BASE; un solo factor por variante.
VARIANTS = {
    "base": {},
    # Bloque A: revertir un cambio respecto al NB02 canónico
    "A_float32": {"dtype": "float32"},
    # Pérdida del canónico: residuo sin dividir entre k² y peso 0.1 (src/losses.py)
    "A_perdida_sin_escalar": {"scaled_loss": False, "w_pde": 0.1},
    "A_entrada_sin_normalizar": {"normalize_input": False},
    "A_sesgos_cero": {"default_bias": False},
    "A_tol_change_1e-9": {"lbfgs_tolerance_change": 1e-9},
    # Bloque B: hiperparámetros
    "B_w_pde_0.1": {"w_pde": 0.1},
    "B_w_pde_10": {"w_pde": 10.0},
    "B_omega0_30": {"omega_0": 30.0},
    "B_capas_4": {"depth": 4},
    "B_ancho_64": {"width": 64},
    "B_lbfgs_2000": {"lbfgs_max_iter": 2000},
    # Bloque C: optimizador
    "C_solo_lbfgs": {"adam_epochs": 0},
    # Bloque D: dirección de la onda (la base es 45°)
    "D_direccion_-45": {"direction": "pm"},
    "D_direccion_135": {"direction": "mp"},
    "D_direccion_-135": {"direction": "mm"},
}
# Colocación (como E16). La referencia es la base (3000 puntos).
COLLOCATION_SWEEP = (0, 50, 200, 500, 1000, 6000)
COLLOCATION_REFERENCE = 3000
for _n in COLLOCATION_SWEEP:
    VARIANTS[f"colocacion_{_n}"] = {"n_collocation": _n}
# Las dos más caras, al final: ancho 256 (~3 veces más) y sólo Adam, que corre
# las 15 000 épocas sin criterio de parada.
VARIANTS["B_ancho_256"] = {"width": 256}
VARIANTS["C_solo_adam"] = {"lbfgs_max_iter": 0, "adam_stop_loss": 0.0}

OVERFIT_FACTOR = 10.0  # residuo en validación / residuo en colocación (regla de E16)


# =============================================================================
# 5. Red con activación seno (tipo SIREN, omega_0 = 1)
# =============================================================================
class SineLayer(nn.Module):
    def __init__(self, n_in, n_out, omega_0, is_first):
        super().__init__()
        self.omega_0 = omega_0
        self.linear = nn.Linear(n_in, n_out)
        with torch.no_grad():
            bound = 1 / n_in if is_first else np.sqrt(6 / n_in) / omega_0
            self.linear.weight.uniform_(-bound, bound)

    def forward(self, x):
        return torch.sin(self.omega_0 * self.linear(x))


class SineNet2D(nn.Module):
    def __init__(self, width, depth, omega_0, normalize_input):
        super().__init__()
        layers = [SineLayer(2, width, omega_0, is_first=True)]
        layers += [SineLayer(width, width, omega_0, is_first=False) for _ in range(depth - 1)]
        self.hidden = nn.Sequential(*layers)
        self.out = nn.Linear(width, 2)
        self.normalize_input = normalize_input

    def forward(self, xy):
        return self.out(self.hidden(2 * xy - 1 if self.normalize_input else xy))


# =============================================================================
# 6. Función de pérdida (Dirichlet débil)
# =============================================================================
def compute_laplacian(model, xy):
    xy = xy.clone().requires_grad_(True)
    E = model(xy)
    laplacian = []
    for c in range(2):
        grad = torch.autograd.grad(E[:, c], xy, torch.ones_like(E[:, c]), create_graph=True)[0]
        d2x = torch.autograd.grad(grad[:, 0], xy, torch.ones_like(grad[:, 0]), create_graph=True)[0][:, 0]
        d2y = torch.autograd.grad(grad[:, 1], xy, torch.ones_like(grad[:, 1]), create_graph=True)[0][:, 1]
        laplacian.append(d2x + d2y)
    return E, torch.stack(laplacian, dim=1)


def compute_loss(model, xy_col, xy_bc, field_bc, scaled):
    """(loss_boundary, loss_pde). scaled=True: residuo / k² (notebook); False: residuo crudo (canónico)."""
    if xy_col.shape[0] == 0:
        loss_pde = torch.zeros((), device=DEVICE)  # sin colocación no hay término de física
    else:
        E, lap = compute_laplacian(model, xy_col)
        residual = lap / K**2 + E if scaled else lap + K**2 * E
        loss_pde = torch.mean(torch.sum(residual**2, dim=1))
    loss_boundary = torch.mean(torch.sum((model(xy_bc) - field_bc) ** 2, dim=1))
    return loss_boundary, loss_pde


# =============================================================================
# 7. Entrenamiento (Adam + L-BFGS)
# =============================================================================
def build_points(seed, cfg):
    dtype = torch.get_default_dtype()
    if cfg["n_collocation"] > 0:
        lhs = qmc.LatinHypercube(d=2, seed=seed).random(cfg["n_collocation"])
    else:
        lhs = np.zeros((0, 2))
    t = np.linspace(0.0, 1.0, cfg["n_boundary_per_edge"])
    zeros, ones = np.zeros_like(t), np.ones_like(t)
    xy_bc = np.vstack([np.column_stack(p) for p in ((t, zeros), (t, ones), (zeros, t), (ones, t))])
    field_bc = np.column_stack(exact_field(xy_bc[:, 0], xy_bc[:, 1], cfg["direction"]))
    to = lambda a: torch.tensor(a, dtype=dtype, device=DEVICE)
    return to(lhs), to(xy_bc), to(field_bc)


def train(seed, cfg):
    torch.set_default_dtype(getattr(torch, cfg["dtype"]))
    set_seed(seed)
    xy_col, xy_bc, field_bc = build_points(seed, cfg)
    set_seed(seed)  # como el notebook: la red se crea justo después de fijar la semilla
    model = SineNet2D(cfg["width"], cfg["depth"], cfg["omega_0"], cfg["normalize_input"]).to(DEVICE)
    if not cfg["default_bias"]:  # como el NB02 canónico
        with torch.no_grad():
            for module in model.modules():
                if isinstance(module, nn.Linear):
                    module.bias.zero_()

    def total_loss():
        loss_boundary, loss_pde = compute_loss(model, xy_col, xy_bc, field_bc, cfg["scaled_loss"])
        return loss_boundary + cfg["w_pde"] * loss_pde

    start = time.perf_counter()
    adam = torch.optim.Adam(model.parameters(), lr=cfg["adam_lr"])
    n_adam, final_loss = 0, float("nan")
    for _ in range(cfg["adam_epochs"]):
        adam.zero_grad()
        loss = total_loss()
        loss.backward()
        adam.step()
        n_adam += 1
        final_loss = loss.item()
        if final_loss < cfg["adam_stop_loss"]:
            break

    lbfgs_iter, evaluations = 0, 0
    if cfg["lbfgs_max_iter"] > 0:
        lbfgs = torch.optim.LBFGS(
            model.parameters(), lr=1.0, max_iter=cfg["lbfgs_max_iter"],
            history_size=cfg["lbfgs_history"],
            tolerance_change=cfg["lbfgs_tolerance_change"],
            tolerance_grad=cfg["lbfgs_tolerance_grad"],
            line_search_fn="strong_wolfe",
        )
        losses = []

        def closure():
            lbfgs.zero_grad()
            loss = total_loss()
            loss.backward()
            losses.append(loss.item())
            return loss

        lbfgs.step(closure)
        lbfgs_iter = lbfgs.state[lbfgs._params[0]]["n_iter"]
        evaluations, final_loss = len(losses), losses[-1]
    duration = time.perf_counter() - start
    return {**evaluate(model, cfg, xy_col, xy_bc, field_bc), "final_loss": final_loss,
            "adam_steps": n_adam, "lbfgs_iterations": lbfgs_iter,
            "lbfgs_evaluations": evaluations, "duration_seconds": duration,
            "n_parameters": sum(p.numel() for p in model.parameters())}


# =============================================================================
# 8. Evaluación
# =============================================================================
def rms(values):
    return float(np.sqrt(np.mean(np.asarray(values, dtype=np.float64) ** 2)))


def batched(model, xy, batch=2500):
    """E (N×2) y residuo normalizado lap/k² + E (N×2), en lotes."""
    E_parts, res_parts = [], []
    for s in range(0, xy.shape[0], batch):
        E_b, lap_b = compute_laplacian(model, xy[s:s + batch])
        E_parts.append(E_b.detach().cpu().numpy().astype(np.float64))
        res_parts.append((lap_b / K**2 + E_b).detach().cpu().numpy().astype(np.float64))
    return np.concatenate(E_parts), np.concatenate(res_parts)


def evaluate(model, cfg, xy_col, xy_bc, field_bc):
    """Métricas en la malla de validación 100 × 100 de centros de celda, como el notebook."""
    axis = (np.arange(100) + 0.5) / 100
    xx, yy = np.meshgrid(axis, axis, indexing="xy")
    xy_np = np.column_stack([xx.ravel(), yy.ravel()])
    E_pred, residual = batched(model, torch.tensor(xy_np, dtype=torch.get_default_dtype(), device=DEVICE))
    real, imag = exact_field(xy_np[:, 0], xy_np[:, 1], cfg["direction"])
    pred_c, true_c = E_pred[:, 0] + 1j * E_pred[:, 1], real + 1j * imag
    l2 = lambda p, t: float(100 * np.linalg.norm(p - t) / np.linalg.norm(t))
    res_norm = np.sqrt(np.sum(residual**2, axis=1))
    res_col = None
    if xy_col.shape[0] > 0:
        _, res_c = batched(model, xy_col)
        res_col = rms(np.sqrt(np.sum(res_c**2, axis=1)))
    bc_err = model(xy_bc).detach().cpu().numpy().astype(np.float64) - field_bc.cpu().numpy()
    return {
        "l2_pct": l2(pred_c, true_c),
        "l2_real_pct": l2(E_pred[:, 0], real),
        "l2_imag_pct": l2(E_pred[:, 1], imag),
        "max_abs_error": float(np.max(np.abs(pred_c - true_c))),
        "residual_rms": rms(res_norm),
        "residual_max": float(np.max(res_norm)),
        "residual_rms_collocation": res_col,
        "boundary_rms_error": rms(np.sqrt(np.sum(bc_err**2, axis=1))),
        "phase_rmse_rad": rms(np.angle(pred_c * np.conj(true_c))),
    }


# =============================================================================
# 9. Resultados
# =============================================================================
def plan():
    return [(name, seed) for name in VARIANTS for seed in SEEDS]


def load_records():
    return json.loads(OUT_PATH.read_text(encoding="utf-8")) if OUT_PATH.exists() else []


def rows_of(records, name):
    return [r for r in records if r["variant"] == name]


def mean_std(values):
    values = np.asarray(values, dtype=float)
    return values.mean(), (values.std(ddof=1) if values.size > 1 else float("nan"))


def summarize(records):
    """Tabla 1: L2 complejo en todas las variantes (la métrica con la que se decide)."""
    print("Tabla 1. L2 relativo del campo complejo (%), media y desviación estándar muestral")
    print(f"{'variante':<26}{'n':>3}{'media L2 %':>13}{'desv. est.':>13}"
          f"{'mín':>12}{'máx':>12}{'fallan':>8}{'min/corrida':>13}")
    for name in VARIANTS:
        rows = rows_of(records, name)
        if not rows:
            continue
        l2 = np.array([r["l2_pct"] for r in rows])
        mean, std = mean_std(l2)
        minutes = np.mean([r["duration_seconds"] for r in rows]) / 60
        print(f"{name:<26}{l2.size:>3}{mean:>13.5g}{std:>13.5g}{l2.min():>12.5g}{l2.max():>12.5g}"
              f"{int((l2 >= L2_THRESHOLD_PCT).sum()):>8}{minutes:>13.1f}")
    summarize_collocation(records)


def summarize_collocation(records):
    """Tabla 2 y veredicto de colocación, con la regla de E16 fijada antes de correr.

    1. Una corrida falla si su L2 es >= 5 %.
    2. N es suficiente si ninguna semilla falla y |media_N - media_ref| <=
       desv_N + desv_ref (ref = base, 3000 puntos).
    3. N mínimo: el menor N probado que es suficiente.
    4. Sobreajuste: residuo en validación > 10 veces el residuo en colocación.
    5. El notebook conserva 3000 puntos; la prueba caracteriza el límite.
    """
    if not any(r["variant"].startswith("colocacion_") for r in records):
        return
    ref = rows_of(records, "base")
    print("\nTabla 2. Colocación; medias de 5 semillas (referencia: base, 3000 puntos)")
    print(f"{'N':>5}{'n':>3}{'L2 %':>12}{'desv.':>11}{'fallan':>8}"
          f"{'res. col.':>11}{'res. val.':>11}{'val/col':>9}{'veredicto':>13}")
    sufficient = {}
    for n_col in (*COLLOCATION_SWEEP, COLLOCATION_REFERENCE):
        rows = ref if n_col == COLLOCATION_REFERENCE else rows_of(records, f"colocacion_{n_col}")
        if not rows:
            continue
        l2 = [r["l2_pct"] for r in rows]
        mean, std = mean_std(l2)
        fails = sum(v >= L2_THRESHOLD_PCT for v in l2)
        res_val = np.mean([r["residual_rms"] for r in rows])
        res_col = [r["residual_rms_collocation"] for r in rows]
        res_col = np.mean(res_col) if None not in res_col else float("nan")
        ratio = res_val / res_col if np.isfinite(res_col) and res_col > 0 else float("nan")
        if n_col == COLLOCATION_REFERENCE:
            verdict = "referencia"
        elif fails:
            verdict = "falla"
        elif len(ref) == len(SEEDS):
            ref_mean, ref_std = mean_std([r["l2_pct"] for r in ref])
            verdict = "suficiente" if abs(mean - ref_mean) <= std + ref_std else "peor"
        else:
            verdict = "sin ref."
        if np.isfinite(ratio) and ratio > OVERFIT_FACTOR:
            verdict += "+sobreaj."
        sufficient[n_col] = verdict.startswith("suficiente") and len(rows) == len(SEEDS)
        print(f"{n_col:>5}{len(rows):>3}{mean:>12.4g}{std:>11.3g}{fails:>8}"
              f"{res_col:>11.3g}{res_val:>11.3g}{ratio:>9.3g}{verdict:>13}")
    tested = [n for n in COLLOCATION_SWEEP if n < COLLOCATION_REFERENCE]
    minimum = next((n for n in tested if sufficient.get(n)), None)
    if minimum is None:
        print("N mínimo: ninguno de los N probados por debajo de la referencia es suficiente.")
    else:
        below = [n for n in tested if n < minimum]
        bound = f"entre {below[-1]} (no alcanza) y {minimum}" if below else f"{minimum} o menos"
        print(f"N mínimo suficiente: {bound} puntos en el cuadrado (1 λ × 1 λ).")


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--run", action="store_true", help="entrena y guarda (reanudable)")
    group.add_argument("--smoke", action="store_true", help="prueba mínima, no guarda")
    group.add_argument("--summary", action="store_true", help="tablas de lo guardado")
    args = parser.parse_args()

    if args.summary:
        return summarize(load_records())
    if not (args.run or args.smoke):
        done = {(r["variant"], r["seed"]) for r in load_records()}
        pending = [run for run in plan() if run not in done]
        print(f"{len(plan())} corridas planeadas en {len(VARIANTS)} configuraciones; "
              f"{len(pending)} pendientes; salida: {OUT_PATH.relative_to(ROOT).as_posix()}")
        for name, changes in VARIANTS.items():
            print(f"  {name:<26} cambio={changes or 'ninguno'}")
        print("Nada se entrena sin --run.")
        return

    if args.smoke:
        for name, changes in VARIANTS.items():
            cfg = {**BASE, **changes}
            cfg["adam_epochs"] = min(cfg["adam_epochs"], 20)
            cfg["lbfgs_max_iter"] = min(cfg["lbfgs_max_iter"], 5)
            result = train(SEEDS[0], cfg)
            assert np.isfinite(result["l2_pct"]), name
            print(f"smoke {name:<26} L2={result['l2_pct']:.4g}% adam={result['adam_steps']} "
                  f"lbfgs={result['lbfgs_iterations']} ({result['duration_seconds']:.1f} s)", flush=True)
        print("SMOKE: PASS (no se guardó nada)")
        return

    records = load_records()
    if not records:
        check = train(42, NOTEBOOK)
        print(f"Comprobación con la configuración del notebook: L2={check['l2_pct']:.6f}% "
              f"(notebook: {NOTEBOOK_L2_PCT:.6f}%)", flush=True)
        # Sin determinismo forzado en GPU la cifra puede moverse algo; se exige el mismo orden.
        assert abs(check["l2_pct"] - NOTEBOOK_L2_PCT) < 0.2 * NOTEBOOK_L2_PCT, (
            "El ejecutor no reproduce el notebook; se detiene antes de entrenar la ablación."
        )
    done = {(r["variant"], r["seed"]) for r in records}
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    pending = [run for run in plan() if run not in done]
    for index, (name, seed) in enumerate(pending, 1):
        cfg = {**BASE, **VARIANTS[name]}
        result = train(seed, cfg)
        records.append({"variant": name, "seed": seed, "config": cfg, **result})
        temporary = OUT_PATH.with_suffix(".json.tmp")
        temporary.write_text(json.dumps(records, indent=2) + "\n", encoding="utf-8")
        temporary.replace(OUT_PATH)
        print(f"[{index}/{len(pending)}] {name} semilla={seed}: L2={result['l2_pct']:.5g}% "
              f"adam={result['adam_steps']} lbfgs={result['lbfgs_iterations']} "
              f"({result['duration_seconds']:.0f} s)", flush=True)
    summarize(records)


if __name__ == "__main__":
    main()
