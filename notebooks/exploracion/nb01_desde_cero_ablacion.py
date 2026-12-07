"""Ablación de notebooks/01_helmholtz_1d_pinn_siren_validation.ipynb (antes notebooks/exploracion/nb01_desde_cero.ipynb) (Helmholtz 1D, Cauchy débil).

1. Propósito
------------
Medir qué decisiones de diseño del notebook importan. Cada variante cambia un
solo factor respecto a la base y se repite con cinco semillas (42-46). La red,
la pérdida y el entrenamiento replican el notebook.

- Bloques A, B y C (bitácora E12): precisión, pérdida, entrada, sesgos,
  L-BFGS, colocación de 500 a 4000 puntos, omega_0, arquitectura y optimizador.
- Bloque de colocación escasa (bitácora E16): N = 0, 10, 20, 50 y 200 puntos,
  más una referencia de 2000 puntos medida con las mismas métricas. Pregunta:
  ¿cuántos puntos de colocación hacen falta para que la red cumpla la ecuación
  en todo el intervalo y no sólo donde se entrenó?

Uso, desde la raíz del proyecto y con el entorno pinn_speckle:
    python notebooks/exploracion/nb01_desde_cero_ablacion.py            # muestra el plan
    python notebooks/exploracion/nb01_desde_cero_ablacion.py --smoke    # prueba de código, no guarda
    python notebooks/exploracion/nb01_desde_cero_ablacion.py --run      # ENTRENA (requiere autorización)
    python notebooks/exploracion/nb01_desde_cero_ablacion.py --summary  # tablas desde lo ya guardado

La copia que cita la tesis está en results/nb01_ablacion/ (con contract.json,
2026-12-05); si se vuelve a correr, hay que actualizar esa copia y su contrato.

--run es reanudable: sólo entrena las corridas que faltan en el JSON. Antes de
la primera corrida de un JSON vacío repite el caso coseno/semilla 42 con la
configuración exacta del notebook y comprueba que reproduce su L2.
"""
import argparse
import json
import random
import time
from pathlib import Path

import numpy as np
import torch
import torch.nn as nn

# =============================================================================
# 2. Entorno de cómputo
# =============================================================================
ROOT = Path(__file__).resolve().parents[2]
OUT_PATH = ROOT / "results" / "_exploracion" / "nb01_desde_cero" / "ablacion_runs.json"
DEVICE = torch.device("cuda" if torch.cuda.is_available() else "cpu")
SEEDS = (42, 43, 44, 45, 46)


def set_seed(s):
    random.seed(s)
    np.random.seed(s)
    torch.manual_seed(s)


# =============================================================================
# 3. Problema físico y referencia analítica
# =============================================================================
# E'' + k^2 E = 0 en [0, 1], con datos de Cauchy E(0) y E'(0); k = 2*pi, es
# decir, el dominio mide una longitud de onda.
K = 2 * np.pi
CASES = {
    "cosine": {"E0": 1.0, "dE0": 0.0,
               "exact": lambda x: np.cos(K * x), "exact_dx": lambda x: -K * np.sin(K * x)},
    "sine": {"E0": 0.0, "dE0": K,
             "exact": lambda x: np.sin(K * x), "exact_dx": lambda x: K * np.cos(K * x)},
}

# =============================================================================
# 4. Configuración
# =============================================================================
L2_THRESHOLD_PCT = 5.0
NOTEBOOK_COSINE_L2_PCT = 0.00078  # salida impresa del notebook, semilla 42, 500 iteraciones

# Configuración del notebook (sección 4) más los interruptores de la ablación.
NOTEBOOK = {
    "width": 64, "depth": 5, "omega_0": 1.0, "w_pde": 1.0, "n_collocation": 2000,
    "adam_lr": 1e-3, "adam_epochs": 15000, "adam_stop_loss": 1e-4,
    "lbfgs_max_iter": 500, "lbfgs_history": 50,
    "lbfgs_tolerance_change": 0.0, "lbfgs_tolerance_grad": 1e-7,
    # Interruptores: en True/float64 reproducen el notebook.
    "dtype": "float64", "scaled_loss": True, "normalize_input": True, "default_bias": True,
}
# La base sube el presupuesto de L-BFGS: en el notebook se agota a las 500
# iteraciones con la pérdida aún bajando, lo que confundiría la comparación.
BASE = {**NOTEBOOK, "lbfgs_max_iter": 2000}

# nombre -> (casos, cambio respecto a BASE); un solo factor por variante.
COS = ("cosine",)
BOTH = ("cosine", "sine")
VARIANTS = {
    # Bloque 0
    "base": (BOTH, {}),
    # Bloque A: revertir un cambio respecto al NB01 canónico
    "A_float32": (COS, {"dtype": "float32"}),
    "A_perdida_sin_escalar": (COS, {"scaled_loss": False}),
    "A_entrada_sin_normalizar": (COS, {"normalize_input": False}),
    "A_sesgos_cero": (COS, {"default_bias": False}),
    "A_tol_change_1e-9": (COS, {"lbfgs_tolerance_change": 1e-9}),
    # Bloque B: hiperparámetros débiles
    "B_colocacion_500": (COS, {"n_collocation": 500}),
    "B_colocacion_1000": (COS, {"n_collocation": 1000}),
    "B_colocacion_4000": (COS, {"n_collocation": 4000}),
    "B_omega0_30": (COS, {"omega_0": 30.0}),
    "B_capas_4": (COS, {"depth": 4}),
    "B_ancho_32": (COS, {"width": 32}),
    "B_ancho_128": (COS, {"width": 128}),
    # Bloque C: optimizador (sólo Adam corre sin criterio de parada)
    "C_solo_adam": (COS, {"lbfgs_max_iter": 0, "adam_stop_loss": 0.0}),
    "C_solo_lbfgs": (COS, {"adam_epochs": 0}),
}
# Bloque de colocación escasa (E16). La referencia de 2000 puntos repite la
# configuración de la base para tener también las métricas nuevas (L2 de E' y
# residuo en los puntos de colocación), que las corridas de E12 no guardaron.
COLLOCATION_SWEEP = (0, 10, 20, 50, 200, 2000)
COLLOCATION_REFERENCE = 2000
for _n in COLLOCATION_SWEEP:
    VARIANTS[f"colocacion_{_n}"] = (BOTH, {"n_collocation": _n})

# Regla de E16, fijada antes de correr.
OVERFIT_FACTOR = 10.0  # residuo en validación / residuo en colocación


# =============================================================================
# 5. Red con activación sinusoidal (tipo SIREN, omega_0 = 1)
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


class Siren(nn.Module):
    def __init__(self, width, depth, omega_0, normalize_input):
        super().__init__()
        layers = [SineLayer(1, width, omega_0, is_first=True)]
        layers += [SineLayer(width, width, omega_0, is_first=False) for _ in range(depth - 1)]
        self.hidden = nn.Sequential(*layers)
        self.out = nn.Linear(width, 1)
        self.normalize_input = normalize_input

    def forward(self, x):
        return self.out(self.hidden(2 * x - 1 if self.normalize_input else x))


# =============================================================================
# 6. Función de pérdida (Cauchy débil)
# =============================================================================
def compute_derivatives(model, x):
    x = x.clone().requires_grad_(True)
    E = model(x)
    dE = torch.autograd.grad(E, x, torch.ones_like(E), create_graph=True)[0]
    d2E = torch.autograd.grad(dE, x, torch.ones_like(dE), create_graph=True)[0]
    return E, dE, d2E


def compute_loss(model, x_col, case, scaled):
    """(loss_cauchy, loss_pde). scaled=True es la pérdida del notebook; False, la del canónico."""
    pde_scale, slope_scale = (K**2, K) if scaled else (1.0, 1.0)
    if x_col.numel() == 0:
        # Sin puntos de colocación no hay término de física (la media de un
        # tensor vacío sería NaN): la pérdida queda sólo con los datos de Cauchy.
        loss_pde = torch.zeros((), device=DEVICE)
    else:
        E, _, d2E = compute_derivatives(model, x_col)
        loss_pde = torch.mean(((d2E + K**2 * E) / pde_scale) ** 2)
    E_0, dE_0, _ = compute_derivatives(model, torch.zeros(1, 1, device=DEVICE))
    loss_cauchy = (E_0 - case["E0"]) ** 2 + ((dE_0 - case["dE0"]) / slope_scale) ** 2
    return loss_cauchy.squeeze(), loss_pde


# =============================================================================
# 7. Entrenamiento (Adam + L-BFGS)
# =============================================================================
def train(case_name, seed, cfg):
    torch.set_default_dtype(getattr(torch, cfg["dtype"]))
    case = CASES[case_name]
    set_seed(seed)
    model = Siren(cfg["width"], cfg["depth"], cfg["omega_0"], cfg["normalize_input"]).to(DEVICE)
    if not cfg["default_bias"]:  # como el NB01 canónico
        with torch.no_grad():
            for module in model.modules():
                if isinstance(module, nn.Linear):
                    module.bias.zero_()
    x_col = torch.linspace(0.0, 1.0, cfg["n_collocation"], device=DEVICE).reshape(-1, 1)

    def total_loss():
        loss_cauchy, loss_pde = compute_loss(model, x_col, case, cfg["scaled_loss"])
        return loss_cauchy + cfg["w_pde"] * loss_pde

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
    return {**evaluate(model, case, x_col), "final_loss": final_loss, "adam_steps": n_adam,
            "lbfgs_iterations": lbfgs_iter, "lbfgs_evaluations": evaluations,
            "duration_seconds": duration,
            "n_parameters": sum(p.numel() for p in model.parameters())}


# =============================================================================
# 8. Evaluación
# =============================================================================
def rms(values):
    return float(np.sqrt(np.mean(values.astype(np.float64) ** 2)))


def evaluate(model, case, x_col):
    """Métricas en la malla de validación de 1000 puntos medios, como el notebook.

    Las de E12 son l2_pct, max_abs_error, residual_rms, E0_error y dE0_error.
    E16 agrega l2_dE_pct (error de la derivada) y residual_rms_collocation
    (residuo en los puntos donde se entrenó; None si no hay puntos).
    """
    x_val_np = (np.arange(1000) + 0.5) / 1000
    x_val = torch.tensor(x_val_np, dtype=torch.get_default_dtype(), device=DEVICE).reshape(-1, 1)
    E, dE, d2E = compute_derivatives(model, x_val)
    E_pred = E.detach().cpu().numpy().ravel().astype(np.float64)
    dE_pred = dE.detach().cpu().numpy().ravel().astype(np.float64)
    E_true, dE_true = case["exact"](x_val_np), case["exact_dx"](x_val_np)
    residual = (d2E / K**2 + E).detach().cpu().numpy().ravel()
    residual_col = None
    if x_col.numel() > 0:
        E_c, _, d2E_c = compute_derivatives(model, x_col)
        residual_col = rms((d2E_c / K**2 + E_c).detach().cpu().numpy().ravel())
    E_0, dE_0, _ = compute_derivatives(model, torch.zeros(1, 1, device=DEVICE))
    return {
        "l2_pct": float(100 * np.linalg.norm(E_pred - E_true) / np.linalg.norm(E_true)),
        "l2_dE_pct": float(100 * np.linalg.norm(dE_pred - dE_true) / np.linalg.norm(dE_true)),
        "max_abs_error": float(np.max(np.abs(E_pred - E_true))),
        "residual_rms": rms(residual),
        "residual_rms_collocation": residual_col,
        "E0_error": abs(E_0.item() - case["E0"]),
        "dE0_error": abs(dE_0.item() - case["dE0"]),
    }


# =============================================================================
# 9. Resultados
# =============================================================================
def plan():
    return [(name, case, seed)
            for name, (cases, _) in VARIANTS.items() for case in cases for seed in SEEDS]


def load_records():
    return json.loads(OUT_PATH.read_text(encoding="utf-8")) if OUT_PATH.exists() else []


def rows_of(records, name, case):
    return [r for r in records if r["variant"] == name and r["case"] == case]


def mean_std(values):
    values = np.asarray(values, dtype=float)
    return values.mean(), (values.std(ddof=1) if values.size > 1 else float("nan"))


def summarize(records):
    """Tabla 1: L2 de E en todas las variantes (la métrica con la que se decide)."""
    print("Tabla 1. L2 relativo de E (%), media y desviación estándar muestral")
    print(f"{'variante':<26}{'caso':<8}{'n':>3}{'media L2 %':>13}{'desv. est.':>13}"
          f"{'mín':>12}{'máx':>12}{'fallan':>8}{'min/corrida':>13}")
    for name, (cases, _) in VARIANTS.items():
        for case in cases:
            rows = rows_of(records, name, case)
            if not rows:
                continue
            l2 = np.array([r["l2_pct"] for r in rows])
            mean, std = mean_std(l2)
            minutes = np.mean([r["duration_seconds"] for r in rows]) / 60
            print(f"{name:<26}{case:<8}{l2.size:>3}{mean:>13.5g}{std:>13.5g}"
                  f"{l2.min():>12.5g}{l2.max():>12.5g}"
                  f"{int((l2 >= L2_THRESHOLD_PCT).sum()):>8}{minutes:>13.1f}")
    summarize_collocation(records)


def summarize_collocation(records):
    """Tabla 2 y veredicto de E16, con la regla fijada antes de correr.

    1. Una corrida falla si su L2 de E es >= 5 %.
    2. N es suficiente si ninguna semilla falla y |media_N - media_ref| <=
       desv_N + desv_ref, en coseno y en seno (ref = 2000 puntos).
    3. N mínimo: el menor N probado que es suficiente.
    4. Sobreajuste: residuo en validación > 10 veces el residuo en colocación.
    5. El notebook conserva 2000 puntos; la prueba caracteriza el límite.
    """
    ref_name = f"colocacion_{COLLOCATION_REFERENCE}"
    if not any(r["variant"].startswith("colocacion_") for r in records):
        return
    print("\nTabla 2. Colocación escasa (E16); medias de 5 semillas")
    print(f"{'N':>5}{'caso':>8}{'n':>3}{'L2 E %':>12}{'desv.':>11}{'fallan':>8}"
          f"{'L2 dE %':>12}{'res. col.':>11}{'res. val.':>11}{'val/col':>9}{'veredicto':>13}")
    sufficient = {}
    for n_col in COLLOCATION_SWEEP:
        name = f"colocacion_{n_col}"
        ok_all_cases = True
        for case in BOTH:
            rows, ref = rows_of(records, name, case), rows_of(records, ref_name, case)
            if not rows:
                ok_all_cases = False
                continue
            l2 = [r["l2_pct"] for r in rows]
            mean, std = mean_std(l2)
            fails = sum(v >= L2_THRESHOLD_PCT for v in l2)
            res_val = np.mean([r["residual_rms"] for r in rows])
            res_col = [r["residual_rms_collocation"] for r in rows]
            res_col = np.mean(res_col) if None not in res_col else float("nan")
            ratio = res_val / res_col if np.isfinite(res_col) and res_col > 0 else float("nan")
            if fails:
                verdict = "falla"
            elif len(ref) == len(SEEDS):
                ref_mean, ref_std = mean_std([r["l2_pct"] for r in ref])
                verdict = "suficiente" if abs(mean - ref_mean) <= std + ref_std else "peor"
            else:
                verdict = "sin ref."
            if np.isfinite(ratio) and ratio > OVERFIT_FACTOR:
                verdict += "+sobreaj."
            ok_all_cases &= verdict.startswith("suficiente") and len(rows) == len(SEEDS)
            print(f"{n_col:>5}{case:>8}{len(rows):>3}{mean:>12.4g}{std:>11.3g}{fails:>8}"
                  f"{np.mean([r['l2_dE_pct'] for r in rows]):>12.4g}{res_col:>11.3g}"
                  f"{res_val:>11.3g}{ratio:>9.3g}{verdict:>13}")
        sufficient[n_col] = ok_all_cases
    tested = [n for n in COLLOCATION_SWEEP if n != COLLOCATION_REFERENCE]
    minimum = next((n for n in tested if sufficient.get(n)), None)
    if minimum is None:
        print("N mínimo: ninguno de los N probados por debajo de la referencia es suficiente.")
    else:
        below = [n for n in tested if n < minimum]
        bound = f"entre {below[-1]} (no alcanza) y {minimum}" if below else f"{minimum} o menos"
        print(f"N mínimo suficiente en coseno y seno: {bound} puntos por longitud de onda.")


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
        done = {(r["variant"], r["case"], r["seed"]) for r in load_records()}
        pending = [run for run in plan() if run not in done]
        print(f"{len(plan())} corridas planeadas en {len(VARIANTS)} configuraciones; "
              f"{len(pending)} pendientes; salida: {OUT_PATH.relative_to(ROOT).as_posix()}")
        for name, (cases, changes) in VARIANTS.items():
            print(f"  {name:<26} casos={','.join(cases):<14} cambio={changes or 'ninguno'}")
        print("Nada se entrena sin --run.")
        return

    if args.smoke:
        for name, (cases, changes) in VARIANTS.items():
            cfg = {**BASE, **changes}
            cfg["adam_epochs"] = min(cfg["adam_epochs"], 20)
            cfg["lbfgs_max_iter"] = min(cfg["lbfgs_max_iter"], 5)
            result = train(cases[0], SEEDS[0], cfg)
            assert np.isfinite(result["l2_pct"]) and np.isfinite(result["l2_dE_pct"]), name
            print(f"smoke {name:<26} L2={result['l2_pct']:.4g}% adam={result['adam_steps']} "
                  f"lbfgs={result['lbfgs_iterations']} res_col={result['residual_rms_collocation']}")
        print("SMOKE: PASS (no se guardó nada)")
        return

    records = load_records()
    if not records:
        check = train("cosine", 42, NOTEBOOK)
        print(f"Comprobación con la configuración del notebook: L2={check['l2_pct']:.5f}% "
              f"(notebook: {NOTEBOOK_COSINE_L2_PCT:.5f}%)", flush=True)
        assert abs(check["l2_pct"] - NOTEBOOK_COSINE_L2_PCT) < 2e-5, (
            "El ejecutor no reproduce el notebook; se detiene antes de entrenar la ablación."
        )
    done = {(r["variant"], r["case"], r["seed"]) for r in records}
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    pending = [run for run in plan() if run not in done]
    for index, (name, case, seed) in enumerate(pending, 1):
        cfg = {**BASE, **VARIANTS[name][1]}
        result = train(case, seed, cfg)
        records.append({"variant": name, "case": case, "seed": seed, "config": cfg, **result})
        temporary = OUT_PATH.with_suffix(".json.tmp")
        temporary.write_text(json.dumps(records, indent=2) + "\n", encoding="utf-8")
        temporary.replace(OUT_PATH)
        print(f"[{index}/{len(pending)}] {name} {case} semilla={seed}: L2={result['l2_pct']:.5g}% "
              f"adam={result['adam_steps']} lbfgs={result['lbfgs_iterations']} "
              f"({result['duration_seconds']:.0f} s)", flush=True)
    summarize(records)


if __name__ == "__main__":
    main()
