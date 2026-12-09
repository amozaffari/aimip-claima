"""Summarise the MN5 inference scaling jobs and draw the scaling figures.

Usage: python analyze.py RESULTS_DIR OUT_DIR
RESULTS_DIR holds one <label>-<jobid>/ directory per job (job.txt, task-XX.txt, task-XX.gpu.csv, task-XX.uNN.err/out),
as written by scal-run.sh and worker.sh. OUT_DIR gets summary.csv, summary.json, runs.csv and the PNG figures.

Definitions
- Strong scaling: a fixed workload of 32 runs spread over N GPUs. Speed-up S(N) = T(N0) * N0 / T(N) with N0 the
  smallest GPU count measured; efficiency = S(N) / N. T is the srun step's wall time (first run start to last run end).
- Weak scaling: 2 runs per GPU. Efficiency = T(1) / T(N).
- Throughput: simulated years per wall-clock day (SYPD) over all GPUs of the job.
- GPU figures come from nvidia-smi samples (1 per second, per GPU) taken while a run is executing; energy is the
  GPU board energy only (Slurm on MN5 records no node energy for these jobs).
"""
from __future__ import annotations

import csv
import datetime as dt
import json
import math
import os
import re
import sys

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.ticker import FixedLocator, NullLocator  # noqa: E402

# Simulated time per run (unit): ACE2-ERA5 1460 six-hour steps (1 year); ArchesWeatherGen 30 daily steps.
SIM_YEARS_PER_UNIT = {"scal-ace": 1460 * 6 / 24 / 365.25, "scal-awg": 30 / 365.25}
MODEL_NAME = {"scal-ace": "ACE2-ERA5", "scal-awg": "ArchesWeatherGen"}
RUN_DESC = {"scal-ace": "1 simulated year per run", "scal-awg": "30 simulated days per run"}
FME_DUR = re.compile(r"INFO - (inference(?:/[a-z_]+)?) duration: ([0-9.]+)s")
EMU_DONE = re.compile(r"\[aimip\.emu_job\] DONE \S+ (\{.*\})")

# Reference categorical palette (slots 1 and 2), text inks and a recessive grid.
COLOR = {"ACE2-ERA5": "#257de0", "ArchesWeatherGen": "#f47230"}
TINT = {"ACE2-ERA5": ("#1a5aa3", "#7fb1ec", "#c9def7"), "ArchesWeatherGen": ("#b4501c", "#f8a77c", "#fcd9c5")}
INK, INK2, GRID, IDEAL = "#191919", "#666666", "#e6e6e6", "#8c8c8c"


def kv(path: str) -> dict[str, str]:
    out: dict[str, str] = {}
    with open(path) as fh:
        for line in fh:
            if "=" in line:
                k, v = line.strip().split("=", 1)
                out[k] = v
    return out


def unit_timings(err_path: str, out_path: str) -> dict[str, float]:
    """Model-reported times of one run: fme duration lines (ACE) or the emulator's DONE line (ArchesWeatherGen)."""
    t: dict[str, float] = {}
    for p in (err_path, out_path):
        if not os.path.exists(p):
            continue
        with open(p, errors="replace") as fh:
            for line in fh:
                m = FME_DUR.search(line)
                if m:
                    t[m.group(1)] = float(m.group(2))
                m = EMU_DONE.search(line)
                if m:
                    try:
                        d = json.loads(m.group(1))
                    except json.JSONDecodeError:
                        d = {}
                    for k in ("load_seconds", "rollout_seconds"):
                        if k in d:
                            t[k] = float(d[k])
    return t


def phases(prefix: str, wall: float, t: dict[str, float]) -> dict[str, float] | None:
    """Split one run's wall time into model compute, model load/setup, and everything else."""
    if prefix == "scal-ace" and "inference/forward_prediction" in t and "inference" in t:
        compute, setup = t["inference/forward_prediction"], t.get("inference/initialization", 0.0)
    elif prefix == "scal-awg" and "rollout_seconds" in t:
        compute, setup = t["rollout_seconds"], t.get("load_seconds", 0.0)
    else:
        return None
    return {"compute": compute, "setup": setup, "other": max(0.0, wall - compute - setup)}


def gpu_samples(path: str) -> list[tuple[float, float, float, float]]:
    """(epoch seconds, GPU util %, memory used MiB, power W) per sample."""
    rows = []
    if not os.path.exists(path):
        return rows
    with open(path) as fh:
        for r in csv.reader(fh):
            if len(r) < 5:
                continue
            try:
                ts = dt.datetime.strptime(r[0].strip(), "%Y/%m/%d %H:%M:%S.%f").timestamp()
                rows.append((ts, float(r[1]), float(r[3]), float(r[4])))
            except ValueError:
                continue
    return rows


def mean(xs):
    xs = [x for x in xs if x is not None and not (isinstance(x, float) and math.isnan(x))]
    return sum(xs) / len(xs) if xs else float("nan")


def summarise_job(jdir: str) -> tuple[dict, list[dict]]:
    job = kv(os.path.join(jdir, "job.txt"))
    prefix, n = job["prefix"], int(job["ntasks"])
    units: list[dict] = []
    util, power, mem, energy_j = [], [], [], 0.0
    for fn in sorted(os.listdir(jdir)):
        m = re.fullmatch(r"task-(\d+)\.txt", fn)
        if not m:
            continue
        tid = m.group(1)
        spans = []
        order = 0
        with open(os.path.join(jdir, fn)) as fh:
            for line in fh:
                if not line.startswith("unit="):
                    continue
                d = dict(x.split("=", 1) for x in line.split())
                u, t0, t1, rc = int(d["unit"]), float(d["t0"]), float(d["t1"]), int(d["rc"])
                base = os.path.join(jdir, f"task-{tid}.u{u:02d}")
                t = unit_timings(base + ".err", base + ".out")
                units.append({"label": job["label"], "jobid": job["jobid"], "model": MODEL_NAME[prefix],
                              "unit": u, "task": int(tid), "order_on_gpu": order, "wall": t1 - t0, "rc": rc,
                              **(phases(prefix, t1 - t0, t) or {})})
                spans.append((t0, t1))
                order += 1
        samples = gpu_samples(os.path.join(jdir, f"task-{tid}.gpu.csv"))
        for i, (ts, ut, mm, pw) in enumerate(samples):
            if i + 1 < len(samples):
                energy_j += pw * max(0.0, min(samples[i + 1][0] - ts, 5.0))
            if any(a <= ts <= b for a, b in spans):  # only while a run is executing
                util.append(ut)
                power.append(pw)
                mem.append(mm)
    wall = float(job["end"]) - float(job["start"])
    ok = sum(1 for u in units if u["rc"] == 0)
    sim_years = ok * SIM_YEARS_PER_UNIT[prefix]
    row = {
        "label": job["label"], "jobid": job["jobid"], "model": MODEL_NAME[prefix], "prefix": prefix,
        "mode": "strong" if "strong" in job["label"] else "weak",
        "gpus": n, "nodes": int(job["nodes"]), "units": int(job["units"]), "units_ok": ok,
        "wall_s": wall, "sim_years": sim_years,
        "sypd": sim_years / wall * 86400 if wall > 0 else float("nan"),
        "sypd_per_gpu": sim_years / wall * 86400 / n if wall > 0 else float("nan"),
        "run_wall_mean_s": mean([u["wall"] for u in units]),
        "run_wall_max_s": max((u["wall"] for u in units), default=float("nan")),
        "run_compute_mean_s": mean([u.get("compute") for u in units]),
        "gpu_util_mean_pct": mean(util),
        # Samples with the GPU computing (util > 5 %): utilisation then, and the share of run time spent so.
        "gpu_util_active_pct": mean([x for x in util if x > 5]),
        "gpu_active_fraction": (sum(1 for x in util if x > 5) / len(util)) if util else float("nan"),
        "gpu_power_mean_w": mean(power),
        "gpu_mem_max_gib": max(mem, default=float("nan")) / 1024,
        "gpu_energy_kwh": energy_j / 3.6e6,
        "gpu_kwh_per_sim_year": energy_j / 3.6e6 / sim_years if sim_years else float("nan"),
        "gpu_hours": n * wall / 3600,
    }
    return row, units


def style(ax, title: str | None = None) -> None:
    ax.set_facecolor("white")
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    for s in ("left", "bottom"):
        ax.spines[s].set_color("#bdbdbd")
    ax.tick_params(colors=INK2, labelsize=9)
    ax.grid(True, color=GRID, lw=0.8, zorder=0)
    ax.set_axisbelow(True)
    ax.xaxis.label.set_color(INK2)
    ax.yaxis.label.set_color(INK2)
    if title:
        ax.set_title(title, loc="left", fontsize=11, color=INK, fontweight="bold", pad=10)


def log2_axis(ax, ticks, axis="x") -> None:
    a = ax.xaxis if axis == "x" else ax.yaxis
    (ax.set_xscale if axis == "x" else ax.set_yscale)("log", base=2)
    a.set_major_locator(FixedLocator(ticks))
    a.set_minor_locator(NullLocator())
    a.set_major_formatter(plt.FuncFormatter(lambda v, _: f"{v:g}"))


def line(ax, xs, ys, model, label_last: str | None = None) -> None:
    ax.plot(xs, ys, "-", color=COLOR[model], lw=2, zorder=3, label=model)
    ax.plot(xs, ys, "o", ms=7, color=COLOR[model], mec="white", mew=2, zorder=4)
    if label_last:
        ax.annotate(label_last, (xs[-1], ys[-1]), xytext=(6, 0), textcoords="offset points",
                    va="center", fontsize=9, color=INK)


def gpu_label(n: int) -> str:
    return f"{n}" if n < 4 else f"{n}\n({n // 4} node{'s' if n > 4 else ''})"


def figures(rows: list[dict], runs: list[dict], out: str) -> list[str]:
    models = [m for m in ("ACE2-ERA5", "ArchesWeatherGen") if any(r["model"] == m for r in rows)]
    sel = lambda m, mode: sorted([r for r in rows if r["model"] == m and r["mode"] == mode], key=lambda r: r["gpus"])  # noqa: E731
    written = []
    plt.rcParams.update({"font.family": "DejaVu Sans", "figure.facecolor": "white"})

    # 1. Strong scaling: speed-up and efficiency.
    strong = {m: sel(m, "strong") for m in models}
    if any(strong.values()):
        g = sorted({r["gpus"] for v in strong.values() for r in v})
        fig, ax = plt.subplots(1, 2, figsize=(11, 4.4))
        ax[0].plot(g, g, "--", color=IDEAL, lw=1.2, zorder=2, label="ideal")
        for m in models:
            s = strong[m]
            if s:
                line(ax[0], [r["gpus"] for r in s], [r["speedup"] for r in s], m, f"{s[-1]['speedup']:.1f}×")
                line(ax[1], [r["gpus"] for r in s], [100 * r["efficiency"] for r in s], m,
                     f"{100 * s[-1]['efficiency']:.0f} %")
        ax[1].axhline(100, ls="--", color=IDEAL, lw=1.2, zorder=2)
        for a in ax:
            log2_axis(a, g)
            a.set_xticks(g, [gpu_label(x) for x in g])
            a.set_xlabel("GPUs (NVIDIA H100, 4 per MN5 ACC node)")
        log2_axis(ax[0], g, axis="y")
        ax[0].set_ylabel("speed-up")
        ax[1].set_ylabel("parallel efficiency (%)")
        ax[1].set_ylim(0, 110)
        base = min(g)
        style(ax[0], "Strong scaling: speed-up")
        style(ax[1], "Strong scaling: parallel efficiency")
        ax[0].legend(frameon=False, fontsize=9, loc="upper left", labelcolor=INK)
        fig.suptitle(f"Fixed workload of 32 runs ({'; '.join(RUN_DESC[p] for p in ('scal-ace', 'scal-awg'))}), "
                     f"speed-up relative to {base} GPU{'s' if base > 1 else ''}", x=0.01, ha="left",
                     fontsize=9.5, color=INK2, y=0.995)
        fig.tight_layout(rect=(0, 0, 1, 0.96))
        p = os.path.join(out, "fig1_strong_scaling.png")
        fig.savefig(p, dpi=200)
        plt.close(fig)
        written.append(p)

    # 2. Weak scaling: efficiency and aggregate throughput.
    weak = {m: sel(m, "weak") for m in models}
    if any(weak.values()):
        g = sorted({r["gpus"] for v in weak.values() for r in v})
        fig, ax = plt.subplots(1, 2, figsize=(11, 4.4))
        for m in models:
            s = weak[m]
            if not s:
                continue
            xs = [r["gpus"] for r in s]
            line(ax[0], xs, [100 * r["efficiency"] for r in s], m, f"{100 * s[-1]['efficiency']:.0f} %")
            b = s[0]
            ax[1].plot(xs, [b["sypd"] * x / b["gpus"] for x in xs], "--", color=COLOR[m], lw=1, alpha=0.6, zorder=2)
            line(ax[1], xs, [r["sypd"] for r in s], m, f"{s[-1]['sypd']:,.0f}")
        ax[0].axhline(100, ls="--", color=IDEAL, lw=1.2, zorder=2)
        top = max([110.0] + [100 * r["efficiency"] + 8 for v in weak.values() for r in v])
        ax[0].set_ylim(0, top)
        ax[0].set_ylabel("weak-scaling efficiency (%)")
        ax[1].set_yscale("log")
        ax[1].set_ylabel("simulated years per wall-clock day")
        for a in ax:
            log2_axis(a, g)
            a.set_xticks(g, [gpu_label(x) for x in g])
            a.set_xlabel("GPUs (NVIDIA H100, 4 per MN5 ACC node)")
        style(ax[0], "Weak scaling: efficiency")
        style(ax[1], "Weak scaling: total throughput (dashed: ideal)")
        ax[0].legend(frameon=False, fontsize=9, loc="lower left", labelcolor=INK)
        fig.suptitle("Fixed work per GPU: 2 runs per GPU, all GPUs running at once", x=0.01, ha="left",
                     fontsize=9.5, color=INK2, y=0.995)
        fig.tight_layout(rect=(0, 0, 1, 0.96))
        p = os.path.join(out, "fig2_weak_scaling.png")
        fig.savefig(p, dpi=200)
        plt.close(fig)
        written.append(p)

    # 3. Where a run's time goes: first run on a GPU (cold file cache on a fresh node) vs later runs.
    have = [m for m in models if any("compute" in u and u["model"] == m and u["rc"] == 0 for u in runs)]
    if have:
        fig, ax = plt.subplots(len(have), 1, figsize=(9, 3.1 * len(have)), squeeze=False)
        for i, m in enumerate(have):
            a = ax[i][0]
            cats = [("first run on a GPU", [u for u in runs if u["model"] == m and u["rc"] == 0 and "compute" in u and u["order_on_gpu"] == 0]),
                    ("later runs on the GPU", [u for u in runs if u["model"] == m and u["rc"] == 0 and "compute" in u and u["order_on_gpu"] > 0])]
            cats = [(name, us) for name, us in cats if us]
            parts = [("compute", "model computation (GPU)"), ("setup", "model load and set-up"),
                     ("other", "start-up checks, I/O, output")]
            for j, (name, us) in enumerate(cats):
                left = 0.0
                for k, (key, pname) in enumerate(parts):
                    v = mean([u[key] for u in us])
                    a.barh(j, v, left=left, height=0.55, color=TINT[m][k], edgecolor="white", linewidth=2,
                           label=pname if j == 0 else None, zorder=3)
                    if v > 22:
                        a.text(left + v / 2, j, f"{v:.0f} s", ha="center", va="center", fontsize=9,
                               color="white" if k == 0 else INK, zorder=4)
                    left += v
                a.text(left + 3, j, f"{left:.0f} s  (n={len(us)})", va="center", fontsize=9, color=INK2)
            a.set_yticks(range(len(cats)), [c[0] for c in cats])
            a.invert_yaxis()
            a.set_xlabel("seconds per run")
            a.set_xlim(0, max(1.0, a.get_xlim()[1]) * 1.18)
            style(a, f"{m}: mean time per run ({RUN_DESC[[k for k, v in MODEL_NAME.items() if v == m][0]]})")
            a.grid(axis="y", visible=False)
            a.legend(frameon=False, fontsize=8.5, loc="upper left", bbox_to_anchor=(0.0, -0.32), ncol=3, labelcolor=INK)
        fig.suptitle("All runs of all scaling jobs. The first run on a GPU usually starts on a node whose file cache does "
                     "not yet hold the model's input files.", x=0.01, ha="left", fontsize=9, color=INK2, y=0.995)
        fig.tight_layout(rect=(0, 0, 1, 0.97), h_pad=2.5)
        p = os.path.join(out, "fig3_time_per_run.png")
        fig.savefig(p, dpi=200)
        plt.close(fig)
        written.append(p)

    # 4. GPU use: utilisation while computing, share of run time computing, energy per simulated year.
    if any(weak.values()):
        g = sorted({r["gpus"] for v in weak.values() for r in v})
        fig, ax = plt.subplots(1, 3, figsize=(14, 4.2))
        for m in models:
            s = weak[m]
            if not s:
                continue
            xs = [r["gpus"] for r in s]
            line(ax[0], xs, [r["gpu_util_active_pct"] for r in s], m)
            line(ax[1], xs, [100 * r["gpu_active_fraction"] for r in s], m)
            line(ax[2], xs, [r["gpu_kwh_per_sim_year"] for r in s], m, f"mean {mean([r['gpu_kwh_per_sim_year'] for r in s]):.3f}")
        ax[0].set_ylim(0, 105)
        ax[1].set_ylim(0, 105)
        ax[2].set_ylim(0, None)
        ax[0].set_ylabel("GPU utilisation while computing (%)")
        ax[1].set_ylabel("share of run time the GPU computes (%)")
        ax[2].set_ylabel("GPU energy per simulated year (kWh)")
        for a in ax:
            log2_axis(a, g)
            a.set_xticks(g, [gpu_label(x) for x in g])
            a.set_xlabel("GPUs")
        style(ax[0], "GPU busy while the model runs")
        style(ax[1], "GPU time spent computing")
        style(ax[2], "Energy (GPU boards only)")
        ax[0].legend(frameon=False, fontsize=9, loc="lower left", labelcolor=INK)
        fig.suptitle("Weak-scaling jobs; nvidia-smi sampled once per second on every GPU", x=0.01, ha="left",
                     fontsize=9.5, color=INK2, y=0.995)
        fig.tight_layout(rect=(0, 0, 1, 0.95))
        p = os.path.join(out, "fig4_gpu_use_energy.png")
        fig.savefig(p, dpi=200)
        plt.close(fig)
        written.append(p)

    # 5. Compact 2x3 summary for a one-page report (printed about 18 cm wide).
    if any(strong.values()) and any(weak.values()):
        fig, ax = plt.subplots(2, 3, figsize=(8.0, 4.9))
        gs_ = sorted({r["gpus"] for v in strong.values() for r in v})
        gw = sorted({r["gpus"] for v in weak.values() for r in v})
        ax[0][0].plot(gs_, gs_, "--", color=IDEAL, lw=1, zorder=2)
        for a in (ax[0][1], ax[1][0]):
            a.axhline(100, ls="--", color=IDEAL, lw=1, zorder=2)
        for m in models:
            s, w = strong[m], weak[m]
            if s:
                xs = [r["gpus"] for r in s]
                line(ax[0][0], xs, [r["speedup"] for r in s], m, f"{s[-1]['speedup']:.1f}×")
                line(ax[0][1], xs, [100 * r["efficiency"] for r in s], m, f"{100 * s[-1]['efficiency']:.0f} %")
            if w:
                xs = [r["gpus"] for r in w]
                line(ax[0][2], xs, [r["gpu_util_active_pct"] for r in w], m)
                line(ax[1][0], xs, [100 * r["efficiency"] for r in w], m)
                b = w[0]
                ax[1][1].plot(xs, [b["sypd"] * x / b["gpus"] for x in xs], "--", color=COLOR[m], lw=0.8, alpha=0.6, zorder=2)
                line(ax[1][1], xs, [r["sypd"] for r in w], m, f"{w[-1]['sypd']:,.0f}")
                line(ax[1][2], xs, [r["gpu_kwh_per_sim_year"] for r in w], m)
        panels = [
            (ax[0][0], gs_, "a  Strong scaling: speed-up", "speed-up"),
            (ax[0][1], gs_, "b  Strong scaling: efficiency", "efficiency (%)"),
            (ax[0][2], gw, "c  GPU busy (computing)", "GPU utilisation (%)"),
            (ax[1][0], gw, "d  Weak scaling: efficiency", "efficiency (%)"),
            (ax[1][1], gw, "e  Weak scaling: throughput", "simulated years / day"),
            (ax[1][2], gw, "f  Energy / simulated year", "kWh (GPU boards)"),
        ]
        for a, g, title, ylab in panels:
            log2_axis(a, g)
            a.set_xticks(g, [f"{x:g}" for x in g])
            a.set_xlabel("GPUs (4 per node)", fontsize=8)
            a.set_ylabel(ylab, fontsize=8)
            style(a)
            a.tick_params(labelsize=7.5)
            a.set_title(title, loc="left", fontsize=9, color=INK, fontweight="bold", pad=6)
            for c in a.get_children():
                if c.__class__.__name__ == "Annotation":
                    c.set_fontsize(7.5)
            for l in a.get_lines():
                if l.get_marker() == "o":
                    l.set_markersize(5)
                    l.set_markeredgewidth(1.3)
                elif l.get_linestyle() == "-":
                    l.set_linewidth(1.6)
        log2_axis(ax[0][0], gs_, axis="y")
        ax[0][1].set_ylim(0, 110)
        ax[0][2].set_ylim(0, 105)
        ax[1][0].set_ylim(0, max([110.0] + [100 * r["efficiency"] + 8 for v in weak.values() for r in v]))
        ax[1][1].set_yscale("log")
        ax[1][1].tick_params(which="both", colors=INK2)
        ax[1][2].set_ylim(0, None)
        for a in (ax[0][0], ax[0][1], ax[1][1]):
            a.set_xlim(a.get_xlim()[0], a.get_xlim()[1] * 1.45)  # room for end labels
        handles = [plt.Line2D([], [], color=COLOR[m], lw=1.8, marker="o", ms=5, mec="white") for m in models]
        handles.append(plt.Line2D([], [], color=IDEAL, lw=1, ls="--"))
        fig.legend(handles, models + ["ideal"], loc="upper center", ncol=len(handles), frameon=False, fontsize=8.5,
                   labelcolor=INK, bbox_to_anchor=(0.5, 1.0))
        fig.tight_layout(rect=(0, 0, 1, 0.95), h_pad=1.2, w_pad=1.0)
        p = os.path.join(out, "fig5_report_summary.png")
        fig.savefig(p, dpi=250)
        plt.close(fig)
        written.append(p)

    # 6. Inference scaling in one row, for the CLAIMA EuroHPC proposal (section 3.1). Uses the proposal's figure
    # style: navy / cyan series, grey axes without grid, navy headline, Avenir Next where installed.
    if any(weak.values()):
        navy, cyan, ink, muted, axis_c, ideal_c = "#003e6b", "#00ace5", "#4e4e4e", "#9a9e9f", "#c0cbcc", "#333333"
        pcol = {"ACE2-ERA5": navy, "ArchesWeatherGen": cyan}
        pmark = {"ACE2-ERA5": "s", "ArchesWeatherGen": "o"}
        from matplotlib import font_manager
        fam = "Avenir Next" if any(f.name == "Avenir Next" for f in font_manager.fontManager.ttflist) else "DejaVu Sans"
        with plt.rc_context({"font.family": fam, "figure.facecolor": "white"}):
            fig, ax = plt.subplots(1, 3, figsize=(8.0, 3.25))
            gw = sorted({r["gpus"] for v in weak.values() for r in v})
            ax[0].plot([gw[0], gw[-1]], [100, 100], ls=(0, (4, 3)), color=ideal_c, lw=0.9, zorder=2)
            ax[0].annotate("ideal", (gw[0], 100), xytext=(0, 4), textcoords="offset points", fontsize=7.5,
                           color=ink, va="bottom")
            effs = {}
            for m in models:
                w = weak[m]
                if not w:
                    continue
                xs = [r["gpus"] for r in w]
                c, mk = pcol[m], pmark[m]
                kw = dict(color=c, lw=1.8, marker=mk, ms=4.8, mec="white", mew=1.0, zorder=4, label=m)
                ys = [100 * r["efficiency"] for r in w]
                effs[m] = ys[-1]
                ax[0].plot(xs, ys, **kw)
                ax[0].annotate(f"{ys[-1]:.0f} %", (xs[-1], ys[-1]), xytext=(7, 0), textcoords="offset points",
                               va="center", fontsize=8, color=c, fontweight="bold")
                b = w[0]
                ax[1].plot(xs, [b["sypd"] * x / b["gpus"] for x in xs], ls=(0, (4, 3)), color=c, lw=0.8, alpha=0.55,
                           zorder=2)
                ax[1].plot(xs, [r["sypd"] for r in w], **kw)
                ax[1].annotate(f"{w[-1]['sypd']:,.0f}", (xs[-1], w[-1]["sypd"]), xytext=(7, 0),
                               textcoords="offset points", va="center", fontsize=8, color=c, fontweight="bold")
                ax[2].plot(xs, [r["gpu_util_active_pct"] for r in w], **kw)
            titles = [("a  Weak-scaling efficiency", "weak-scaling efficiency, %"),
                      ("b  Throughput", "simulated years / day"),
                      ("c  GPU busy (computing)", "GPU utilisation, %")]
            for a, (title, ylab) in zip(ax, titles):
                log2_axis(a, gw)
                a.set_xticks(gw, [f"{x:g}" for x in gw])
                a.set_facecolor("white")
                for s in ("top", "right"):
                    a.spines[s].set_visible(False)
                for s in ("left", "bottom"):
                    a.spines[s].set_color(axis_c)
                    a.spines[s].set_linewidth(1.0)
                a.tick_params(colors=axis_c, labelcolor=ink, labelsize=7.5, which="both")
                a.set_xlabel("H100 GPUs (4 per node)", fontsize=8, color=ink)
                a.set_ylabel(ylab, fontsize=8, color=ink)
                a.set_title(title, loc="left", fontsize=9.5, color=navy, fontweight="bold", pad=8)
            ax[0].set_ylim(0, max([115.0] + [100 * r["efficiency"] + 8 for v in weak.values() for r in v]))
            ax[1].set_yscale("log")
            ax[2].set_ylim(0, 105)
            for a in (ax[0], ax[1]):
                a.set_xlim(a.get_xlim()[0], a.get_xlim()[1] * 1.7)  # room for end labels
            handles = [plt.Line2D([], [], color=pcol[m], lw=1.8, marker=pmark[m], ms=4.8, mec="white") for m in models]
            handles.append(plt.Line2D([], [], color=ideal_c, lw=0.9, ls=(0, (4, 3))))
            ax[2].legend(handles, models + ["ideal"], loc="lower right", frameon=False, fontsize=7.5, labelcolor=ink,
                         handlelength=2.4)
            lo, hi = min(effs.values()), max(effs.values())
            fig.text(0.012, 0.975, f"MN5 H100 INFERENCE: {lo:.0f}–{hi:.0f} % WEAK-SCALING EFFICIENCY ON {gw[-1]} GPUS",
                     fontsize=11.5, color=navy, fontweight="bold", va="top")
            fig.text(0.012, 0.895, "Measured December 2026 on MareNostrum 5 ACC; independent single-GPU runs, 2 per GPU",
                     fontsize=8, color=muted, va="top")
            fig.tight_layout(rect=(0, 0, 1, 0.84), w_pad=1.2)
            p = os.path.join(out, "fig6_inference_scaling.png")
            fig.savefig(p, dpi=300)
            plt.close(fig)
            written.append(p)
    return written


def main(results: str, out: str) -> None:
    os.makedirs(out, exist_ok=True)
    rows, runs = [], []
    for d in sorted(os.listdir(results)):
        jt = os.path.join(results, d, "job.txt")
        if os.path.exists(jt) and "end" in kv(jt):
            r, u = summarise_job(os.path.join(results, d))
            rows.append(r)
            runs.extend(u)
    # Keep the latest job per label (a rerun replaces an earlier attempt).
    latest: dict[str, dict] = {}
    for r in rows:
        if r["label"] not in latest or int(r["jobid"]) > int(latest[r["label"]]["jobid"]):
            latest[r["label"]] = r
    rows = sorted(latest.values(), key=lambda r: (r["model"], r["mode"], r["gpus"]))
    keep = {(r["label"], r["jobid"]) for r in rows}
    runs = [u for u in runs if (u["label"], u["jobid"]) in keep]

    for model in sorted({r["model"] for r in rows}):
        strong = [r for r in rows if r["model"] == model and r["mode"] == "strong"]
        weak = [r for r in rows if r["model"] == model and r["mode"] == "weak"]
        if strong:
            b = min(strong, key=lambda r: r["gpus"])
            for r in strong:
                r["speedup"] = b["wall_s"] / r["wall_s"] * b["gpus"]
                r["efficiency"] = r["speedup"] / r["gpus"]
        if weak:
            b = min(weak, key=lambda r: r["gpus"])
            for r in weak:
                r["efficiency"] = b["wall_s"] / r["wall_s"]

    keys = list(rows[0].keys()) + [k for k in ("speedup", "efficiency") if k not in rows[0]]
    with open(os.path.join(out, "summary.csv"), "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=keys, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({k: (round(v, 4) if isinstance(v, float) else v) for k, v in r.items()})
    with open(os.path.join(out, "runs.csv"), "w", newline="") as fh:
        rk = ["label", "jobid", "model", "unit", "task", "order_on_gpu", "wall", "rc", "compute", "setup", "other"]
        w = csv.DictWriter(fh, fieldnames=rk, extrasaction="ignore")
        w.writeheader()
        for u in runs:
            w.writerow({k: (round(v, 2) if isinstance(v, float) else v) for k, v in u.items()})
    with open(os.path.join(out, "summary.json"), "w") as fh:
        json.dump(rows, fh, indent=1)
    for p in figures(rows, runs, out):
        print("wrote", p)
    for r in rows:
        print(f"{r['label']:18s} job {r['jobid']} gpus={r['gpus']:3d} ok={r['units_ok']}/{r['units']} "
              f"wall={r['wall_s']:7.1f}s run={r['run_wall_mean_s']:6.1f}s compute={r['run_compute_mean_s']:6.1f}s "
              f"eff={r.get('efficiency', float('nan')):.3f} util={r['gpu_util_active_pct']:.0f}% "
              f"active={100 * r['gpu_active_fraction']:.0f}% P={r['gpu_power_mean_w']:.0f}W "
              f"kWh/simyr={r['gpu_kwh_per_sim_year']:.3f} SYPD={r['sypd']:.0f}")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
