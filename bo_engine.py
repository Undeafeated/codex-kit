#!/usr/bin/env python3
"""Lightweight optimization & Pareto engine for Codex-Sentaurus loop.

Prefers Optuna (if installed) for Bayesian/TPE optimization.
Falls back cleanly to pure-stdlib adaptive LHS + Pareto ranking so it works
out-of-the-box on CentOS 7.9 with zero extra dependencies.
"""

import argparse
import json
import math
import random
from pathlib import Path


def load_json(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def load_history(path: str) -> list[dict]:
    p = Path(path)
    if not p.exists():
        return []
    rows = []
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            rows.append(json.loads(line))
    return rows


def dominates(a: dict, b: dict, objectives: dict) -> bool:
    """Return True if record a Pareto-dominates record b."""
    better_in_one = False
    for metric, direction in objectives.items():
        if metric not in a["metrics"] or metric not in b["metrics"]:
            return False
        va, vb = float(a["metrics"][metric]), float(b["metrics"][metric])
        if direction == "max":
            if va < vb:
                return False
            if va > vb:
                better_in_one = True
        else:
            if va > vb:
                return False
            if va < vb:
                better_in_one = True
    return better_in_one


def compute_pareto(history: list[dict], objectives: dict) -> list[dict]:
    ok_rows = [r for r in history if r.get("status") == "completed" and r.get("metrics")]
    front = []
    for i, a in enumerate(ok_rows):
        if not any(dominates(b, a, objectives) for j, b in enumerate(ok_rows) if i != j):
            front.append(a)
    return front


def round_param(val: float, spec: dict):
    if spec.get("type") == "int":
        return int(round(val))
    return round(val, int(spec.get("precision", 5)))


def propose_with_optuna(cfg: dict, history: list[dict], n: int) -> list[dict]:
    import optuna

    optuna.logging.set_verbosity(optuna.logging.WARNING)
    objs = cfg["objectives"]
    directions = ["maximize" if d == "max" else "minimize" for d in objs.values()]
    study = optuna.create_study(
        directions=directions,
        sampler=optuna.samplers.TPESampler(seed=int(cfg.get("seed", 42))),
    )
    params_spec = cfg["parameters"]

    # Feed historical completed evaluations
    for row in history:
        if row.get("status") != "completed" or not row.get("metrics"):
            continue
        if any(k not in row["metrics"] for k in objs):
            continue
        if any(k not in row.get("params", {}) for k in params_spec):
            continue
        dist = {}
        for k, spec in params_spec.items():
            if spec.get("type") == "int":
                dist[k] = optuna.distributions.IntDistribution(int(spec["low"]), int(spec["high"]))
            else:
                dist[k] = optuna.distributions.FloatDistribution(float(spec["low"]), float(spec["high"]))
        values = [float(row["metrics"][k]) for k in objs]
        trial = optuna.trial.create_trial(params=row["params"], distributions=dist, values=values)
        study.add_trial(trial)

    candidates = []
    for _ in range(n):
        trial = study.ask()
        cand = {}
        for k, spec in params_spec.items():
            if spec.get("type") == "int":
                cand[k] = trial.suggest_int(k, int(spec["low"]), int(spec["high"]))
            else:
                cand[k] = round_param(trial.suggest_float(k, float(spec["low"]), float(spec["high"])), spec)
        candidates.append(cand)
    return candidates


def propose_fallback(cfg: dict, history: list[dict], n: int) -> list[dict]:
    rng = random.Random(int(cfg.get("seed", 42)) + len(history))
    params_spec = cfg["parameters"]
    explore_ratio = float(cfg.get("exploration_ratio", 0.35))
    front = compute_pareto(history, cfg["objectives"])

    candidates = []
    for _ in range(n):
        cand = {}
        use_explore = (not front) or (rng.random() < explore_ratio)
        if use_explore:
            for k, spec in params_spec.items():
                lo, hi = float(spec["low"]), float(spec["high"])
                cand[k] = round_param(rng.uniform(lo, hi), spec)
        else:
            anchor = rng.choice(front)["params"]
            for k, spec in params_spec.items():
                lo, hi = float(spec["low"]), float(spec["high"])
                span = (hi - lo) * max(0.08, explore_ratio * 0.5)
                base = float(anchor.get(k, (lo + hi) * 0.5))
                val = min(hi, max(lo, rng.gauss(base, span)))
                cand[k] = round_param(val, spec)
        candidates.append(cand)
    return candidates


def main() -> None:
    parser = argparse.ArgumentParser(description="BO / Pareto engine for Sentaurus")
    sub = parser.add_subparsers(dest="command", required=True)

    p_next = sub.add_parser("next-batch", help="生成下一批候选参数")
    p_next.add_argument("--config", required=True)
    p_next.add_argument("--history", required=True)
    p_next.add_argument("--out", required=True)
    p_next.add_argument("--n", type=int, default=1)

    p_par = sub.add_parser("pareto", help="计算当前帕累托前沿")
    p_par.add_argument("--config", required=True)
    p_par.add_argument("--history", required=True)
    p_par.add_argument("--out", required=True)

    args = parser.parse_args()
    cfg = load_json(args.config)
    history = load_history(args.history)

    if args.command == "next-batch":
        backend = "optuna_tpe"
        try:
            import optuna  # noqa: F401
            candidates = propose_with_optuna(cfg, history, args.n)
        except Exception:
            backend = "stdlib_adaptive_pareto_fallback"
            candidates = propose_fallback(cfg, history, args.n)
        out_obj = {
            "backend": backend,
            "history_count": len(history),
            "candidates": candidates,
        }
        Path(args.out).write_text(json.dumps(out_obj, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(out_obj, ensure_ascii=False, indent=2))
    else:
        front = compute_pareto(history, cfg["objectives"])
        out_obj = {
            "objectives": cfg["objectives"],
            "completed_count": sum(1 for r in history if r.get("status") == "completed"),
            "pareto_count": len(front),
            "pareto_front": front,
        }
        Path(args.out).write_text(json.dumps(out_obj, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(out_obj, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
