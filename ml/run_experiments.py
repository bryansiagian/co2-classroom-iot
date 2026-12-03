
"""Jalankan eksperimen GRU demo vs real lewat training/train_gru.py."""

import argparse
import subprocess
import sys
from pathlib import Path

ML = Path(__file__).resolve().parent
P = ML / "data/processed"

# nama: (mode, file input, profil, pakai reference?)
EXPERIMENTS = {
    "demo":        ("demo", P / "demo/all_minutes.csv",       "multivariate", False),
    "A":           ("real", P / "real/all_minutes_A.csv",      "co2_pir",      False),
    "A_co2_only":  ("real", P / "real/all_minutes_A.csv",      "co2_only",     False),
    "B_multi":     ("real", P / "real/all_minutes_B.csv",      "multivariate", True),
    "B_co2_pir":   ("real", P / "real/all_minutes_B.csv",      "co2_pir",      True),
    "B_co2_only":  ("real", P / "real/all_minutes_B.csv",      "co2_only",     True),
}

ap = argparse.ArgumentParser()

ap.add_argument(
    "names",
    nargs="+",
    choices=list(EXPERIMENTS) + ["B_all"]
)

ap.add_argument("--prepare-only", action="store_true")
ap.add_argument("--device", default="cpu", choices=("cpu", "cuda"))
ap.add_argument("--epochs", default="100")
ap.add_argument("--seed", default="42")

ap.add_argument(
    "--target",
    default="absolute",
    choices=("absolute", "residual")
)

a = ap.parse_args()

names = []

for n in a.names:
    names += (
        ["B_multi", "B_co2_pir", "B_co2_only"]
        if n == "B_all"
        else [n]
    )

for n in names:
    mode, inp, profile, ref = EXPERIMENTS[n]

    # Pisahkan folder absolute dan residual.
    tag = "" if a.target == "absolute" else "_res"

    out = ML / "models" / mode / f"{n}{tag}_seed{a.seed}"

    cmd = [
        sys.executable,
        str(ML / "training/train_gru.py"),
        "--input", str(inp),
        "--output", str(out),
        "--profile", profile,
        "--device", a.device,
        "--epochs", a.epochs,
        "--seed", a.seed,
        "--target", a.target,
    ]

    if ref:
        cmd += ["--reference-input", str(inp)]

    if a.prepare_only:
        cmd.append("--prepare-only")

    print(
        f"\n>>> {n} | profile={profile} "
        f"| target={a.target} | seed={a.seed}"
    )

    subprocess.run(cmd, check=True)

print("\nSemua eksperimen selesai.")
