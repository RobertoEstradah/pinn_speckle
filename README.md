# PINN sinusoidales tipo SIREN para la ecuación de Helmholtz

Validaciones computacionales cerradas de la tesis de maestría de Roberto
Hernández Estrada (Universidad Juárez Autónoma de Tabasco): la ecuación de
Helmholtz en 1D y en 2D con campo complejo, cada una con cinco semillas y su
ablación.

La red es una PINN sinusoidal tipo SIREN con ω₀ = 1. Cada resultado se compara
con la solución analítica mediante el error L₂ relativo ε, sobre una malla
disjunta de los puntos de entrenamiento. El criterio de aceptación es ε < 5 %
en cada semilla.

## Experimentos

| Notebook | Problema | ε (%), media ± desviación estándar | Semillas con ε < 5 % |
|---|---|---|---|
| [01](notebooks/01_helmholtz_1d_pinn_siren_validation.ipynb) | E'' + k²E = 0 en [0, 1], k = 2π, condiciones de Cauchy E(0) y E'(0) | cos(2πx): 0.00092 ± 0.00022<br>sin(2πx): 0.00142 ± 0.00026 | 5/5<br>5/5 |
| [02](notebooks/02_helmholtz_2d_complex_pinn_siren_validation.ipynb) | ∇²E + k²E = 0 en [0, 1]², k = 2π, onda plana compleja a 45°, Dirichlet en los cuatro bordes | 0.0203 ± 0.0058 | 5/5 |

Semillas 42-46. Las métricas por semilla (residuo, error máximo, error en las
condiciones de frontera y fase, entre otras) están en
`results/nb01/metrics.json` y `results/nb02/metrics.json`.

## Ablaciones

Cada variante cambia un solo factor respecto a la base y se repite con las
semillas 42-46.

- **01**, 140 corridas en `results/nb01_ablacion/`: precisión float32, pérdida
  sin escalar, entrada sin normalizar, sesgos en cero, `tolerance_change = 1e-9`
  en L-BFGS, ω₀ = 30, 4 capas, ancho 32 y 128, sólo Adam, sólo L-BFGS y de 0 a
  4000 puntos de colocación.
- **02**, 120 corridas en `results/nb02_ablacion/`: precisión float32, pérdida
  sin escalar, entrada sin normalizar, sesgos en cero, `tolerance_change = 1e-9`
  en L-BFGS, peso del residuo 0.1 y 10, ω₀ = 30, 4 capas, ancho 64 y 256, 2000
  iteraciones de L-BFGS, sólo Adam, sólo L-BFGS, otras tres direcciones de la
  onda (-45°, 135° y -135°) y de 0 a 6000 puntos de colocación.

Cada carpeta contiene `ablacion_runs.json` (una entrada por corrida),
`ablacion_script_snapshot.py` (el script tal como corrió) y `contract.json`
(huellas SHA-256). La base de cada ablación no es idéntica a la del notebook;
la diferencia está en la nota de `contract.json`. El script productor está en
`notebooks/exploracion/`.

## Ejecución

Las corridas registradas usaron Python 3.14, PyTorch 2.11 con CUDA 12.8 y una
GPU NVIDIA GeForce RTX 5050 Laptop. Los notebooks sólo necesitan PyTorch,
NumPy, SciPy, Matplotlib y Jupyter.

El modo se elige con `NB01_MODE` o `NB02_MODE`:

- `LOAD_ONLY` (por defecto): carga checkpoints e historiales, recalcula la
  evaluación, la compara con `metrics.json` y comprueba las huellas SHA-256 de
  `contract.json`. No entrena ni escribe archivos.
- `FULL_REBUILD`: entrena las redes de las cinco semillas y reescribe los
  artefactos.
- `RENDER_ONLY` (sólo 01): vuelve a dibujar las figuras sin entrenar.

```powershell
$env:NB01_MODE = "LOAD_ONLY"
jupyter notebook notebooks/01_helmholtz_1d_pinn_siren_validation.ipynb
```

## Alcance

- Medio homogéneo y soluciones analíticas conocidas; no hay datos
  experimentales.
- No se afirma ventaja de velocidad frente a FEM, diferencias finitas u otros
  métodos.
- El puente modal y la propagación de speckle se publicarán cuando cierren.

Las versiones anteriores de NB01, NB02 y NB02B (octubre de 2026) siguen en el
historial de Git (commit `f75adb6`).
