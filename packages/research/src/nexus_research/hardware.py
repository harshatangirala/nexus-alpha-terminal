"""Hardware inventory and smoke benchmarks (GENESIS spec section 10). Same code on the laptop and on Colab.

    python -m nexus_research.hardware --out runs/hardware/<host>.json [--gpu] [--quick]

Measures, never assumes: CPU/RAM/disk/OS, nvidia-smi, torch/CUDA versions, then timed benchmarks (NumPy GEMM,
LightGBM fit, and with --gpu: CUDA GEMM at fp32/tf32/fp16/bf16, a ResNet-50 training step, host<->device copy).
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np


def _ram_gb() -> float | None:
    try:
        if sys.platform == "win32":
            import ctypes

            class MS(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong), ("ullTotalPhys", ctypes.c_ulonglong),
                            ("ullAvailPhys", ctypes.c_ulonglong), ("ullTotalPageFile", ctypes.c_ulonglong),
                            ("ullAvailPageFile", ctypes.c_ulonglong), ("ullTotalVirtual", ctypes.c_ulonglong),
                            ("ullAvailVirtual", ctypes.c_ulonglong), ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
            m = MS()
            m.dwLength = ctypes.sizeof(MS)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
            return round(m.ullTotalPhys / 1e9, 2)
        with open("/proc/meminfo") as fh:
            for line in fh:
                if line.startswith("MemTotal"):
                    return round(int(line.split()[1]) * 1024 / 1e9, 2)
    except Exception:
        return None
    return None


def _cpu_name() -> str:
    try:
        if sys.platform == "win32":
            out = subprocess.run(["powershell", "-NoProfile", "-Command", "(Get-CimInstance Win32_Processor).Name"],
                                 capture_output=True, text=True, timeout=20).stdout.strip()
            return out or platform.processor()
        with open("/proc/cpuinfo") as fh:
            for line in fh:
                if line.startswith("model name"):
                    return line.split(":", 1)[1].strip()
    except Exception:
        pass
    return platform.processor()


def nvidia_smi() -> list[dict] | None:
    exe = shutil.which("nvidia-smi")
    if not exe:
        return None
    q = "name,memory.total,driver_version,compute_cap,power.limit,clocks.max.sm"
    out = subprocess.run([exe, f"--query-gpu={q}", "--format=csv,noheader"], capture_output=True, text=True, timeout=30).stdout
    return [dict(zip(q.split(","), [x.strip() for x in line.split(",")])) for line in out.strip().splitlines() if line.strip()]


def inventory(path_for_disk: str = ".") -> dict:
    du = shutil.disk_usage(path_for_disk)
    inv = {"utc": datetime.now(timezone.utc).isoformat(timespec="seconds"), "host": platform.node(), "os": platform.platform(),
           "python": platform.python_version(), "cpu": _cpu_name(), "logical_cpus": os.cpu_count(), "ram_gb": _ram_gb(),
           "disk_free_gb": round(du.free / 1e9, 1), "disk_total_gb": round(du.total / 1e9, 1), "gpus": nvidia_smi(),
           "colab": "COLAB_RELEASE_TAG" in os.environ or "COLAB_GPU" in os.environ}
    try:
        import torch
        inv["torch"] = torch.__version__
        inv["cuda_available"] = bool(torch.cuda.is_available())
        if torch.cuda.is_available():
            inv["cuda"] = torch.version.cuda
            inv["cudnn"] = torch.backends.cudnn.version()
            inv["bf16_supported"] = bool(torch.cuda.is_bf16_supported())
            p = torch.cuda.get_device_properties(0)
            inv["gpu0"] = {"name": p.name, "vram_gb": round(p.total_memory / 1e9, 2), "sm_count": p.multi_processor_count,
                           "capability": f"{p.major}.{p.minor}"}
    except ImportError:
        inv["torch"] = None
    return inv


def _timeit(fn, repeat: int = 3) -> float:
    fn()
    best = float("inf")
    for _ in range(repeat):
        t = time.perf_counter()
        fn()
        best = min(best, time.perf_counter() - t)
    return best


def cpu_benchmarks(quick: bool = False) -> dict:
    n = 1024 if quick else 2048
    a = np.random.default_rng(0).standard_normal((n, n))
    out = {}
    for dt in ("float64", "float32"):
        x = a.astype(dt)
        s = _timeit(lambda: x @ x)
        out[f"numpy_gemm_{dt}_gflops"] = round(2 * n ** 3 / s / 1e9, 1)
    import lightgbm as lgb
    rows = 100_000 if quick else 400_000
    rng = np.random.default_rng(1)
    X = rng.standard_normal((rows, 40)).astype(np.float32)
    y = X[:, 0] * 0.5 + np.sin(X[:, 1]) + rng.standard_normal(rows) * 0.5
    t = time.perf_counter()
    lgb.LGBMRegressor(n_estimators=200, num_leaves=63, learning_rate=0.05, verbose=-1).fit(X, y)
    out[f"lightgbm_cpu_{rows//1000}k_x40_200trees_s"] = round(time.perf_counter() - t, 2)
    return out


def gpu_benchmarks(quick: bool = False) -> dict:
    import torch
    if not torch.cuda.is_available():
        return {"error": "CUDA not available"}
    dev = torch.device("cuda")
    out = {}
    n = 4096 if quick else 8192

    def gemm(dtype, tf32=False):
        torch.backends.cuda.matmul.allow_tf32 = tf32
        x = torch.randn(n, n, device=dev, dtype=dtype)
        torch.cuda.synchronize()
        for _ in range(3):
            x @ x
        torch.cuda.synchronize()
        t = time.perf_counter()
        reps = 10
        for _ in range(reps):
            x @ x
        torch.cuda.synchronize()
        return round(2 * n ** 3 * reps / (time.perf_counter() - t) / 1e12, 1)

    out["gemm_fp32_tflops"] = gemm(torch.float32)
    out["gemm_tf32_tflops"] = gemm(torch.float32, tf32=True)
    out["gemm_fp16_tflops"] = gemm(torch.float16)
    if torch.cuda.is_bf16_supported():
        out["gemm_bf16_tflops"] = gemm(torch.bfloat16)
    h = torch.randn(256 * 1024 * 1024 // 4, dtype=torch.float32).pin_memory()
    torch.cuda.synchronize()
    t = time.perf_counter()
    d = h.to(dev, non_blocking=True)
    torch.cuda.synchronize()
    out["h2d_GBps"] = round(h.numel() * 4 / (time.perf_counter() - t) / 1e9, 1)
    del d
    try:
        import torchvision
        model = torchvision.models.resnet50(weights=None).to(dev).train()
        opt = torch.optim.SGD(model.parameters(), lr=0.01)
        bs = 64
        xb = torch.randn(bs, 3, 224, 224, device=dev)
        yb = torch.randint(0, 1000, (bs,), device=dev)
        amp_dtype = torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float16
        scaler = torch.amp.GradScaler(enabled=amp_dtype == torch.float16)

        def step():
            opt.zero_grad(set_to_none=True)
            with torch.autocast("cuda", dtype=amp_dtype):
                loss = torch.nn.functional.cross_entropy(model(xb), yb)
            scaler.scale(loss).backward()
            scaler.step(opt)
            scaler.update()
        for _ in range(5):
            step()
        torch.cuda.synchronize()
        reps = 10 if quick else 30
        t = time.perf_counter()
        for _ in range(reps):
            step()
        torch.cuda.synchronize()
        out["resnet50_train_imgs_per_s_amp"] = round(bs * reps / (time.perf_counter() - t), 1)
        out["resnet50_amp_dtype"] = str(amp_dtype)
        out["peak_vram_gb"] = round(torch.cuda.max_memory_allocated() / 1e9, 2)
    except Exception as e:  # torchvision missing or OOM: record, do not invent
        out["resnet50_error"] = f"{type(e).__name__}: {e}"[:200]
    try:
        import lightgbm as lgb
        rng = np.random.default_rng(1)
        X = rng.standard_normal((400_000, 40)).astype(np.float32)
        y = X[:, 0] * 0.5 + rng.standard_normal(400_000) * 0.5
        t = time.perf_counter()
        lgb.LGBMRegressor(n_estimators=200, num_leaves=63, learning_rate=0.05, device_type="gpu", verbose=-1).fit(X, y)
        out["lightgbm_gpu_400k_x40_200trees_s"] = round(time.perf_counter() - t, 2)
    except Exception as e:
        out["lightgbm_gpu_error"] = f"{type(e).__name__}: {str(e)[:150]}"
    return out


def main() -> None:
    ap = argparse.ArgumentParser(prog="nexus_research.hardware")
    ap.add_argument("--out", required=True)
    ap.add_argument("--gpu", action="store_true")
    ap.add_argument("--quick", action="store_true")
    a = ap.parse_args()
    res = {"inventory": inventory(str(Path(a.out).resolve().anchor or ".")), "cpu": cpu_benchmarks(a.quick)}
    if a.gpu:
        res["gpu"] = gpu_benchmarks(a.quick)
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps(res, indent=1), encoding="utf-8")
    print(json.dumps(res, indent=1))


if __name__ == "__main__":
    main()
