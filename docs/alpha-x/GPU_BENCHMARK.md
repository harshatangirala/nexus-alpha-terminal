# Compute inventory and benchmarks (G0)

Measured, not assumed. Tool: `python -m nexus_research.hardware` (same code on the laptop and on Colab).

## Laptop (measured 2026-12-03, `research/reports/G0/hardware/laptop.json`)

| Item | Value |
|---|---|
| CPU | AMD Ryzen 5 5500U with Radeon Graphics, 12 logical CPUs |
| RAM | 16.5 GB |
| Disk | 19.6 GB free of 510.8 GB (C:) |
| NVIDIA GPU | none (`nvidia-smi` absent) |
| OS / Python | Windows 11, Python 3.12.10 |
| NumPy GEMM 2048² | 165 GFLOPS fp64, 355 GFLOPS fp32 |
| LightGBM, 400k × 40, 200 trees | 5.8 s |
| G0-R1 reproduction (64,550 rows, 36 model×task fits) | 8.9 s |

Conclusion: tabular research (LightGBM, linear models, bootstrap, walk-forward), the evaluators and the reproduction
run locally. Deep CV/NLP, sequence models and RL training go to Colab.

## Colab Pro+ (pending: not yet measured)

The owner's plan has given access to A100, L4 and RTX PRO 6000 (Blackwell) runtimes in November (v3 run logs), but
availability varies by session. `notebooks/colab/GENESIS_G0_Colab.ipynb` (also in Downloads and on Drive) records
the actual GPU, VRAM, CUDA/cuDNN, CPU, RAM and disk, and measures fp32/tf32/fp16/bf16 GEMM throughput, a ResNet-50
mixed-precision training step, host-to-device bandwidth and LightGBM CPU vs GPU. It also re-runs G0-R1 on Linux to
check cross-platform reproducibility. Results land in `MyDrive/antigravity_workspace/nexus_alpha_x/runs/`.

## Budget

No GPU budget has been approved. The GENESIS spec's 100 GPU-hour pilot split (10 parity/data, 25 CV/NLP,
15 numerical/fusion, 25 RL, 15 continual/evolution, 10 replication) is a planning example only. The first actual
budget request will be sized from the Colab benchmark above and the measured cost of one minimum-viable experiment
per lane.
