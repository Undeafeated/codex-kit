#!/usr/bin/env python3
"""Sentaurus 2025 SWB/gsub safe controller for Codex CLI.

Uses only Python stdlib + Sentaurus built-in swbpy2 (for inspect/add-run).
"""

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path


def load_map(map_path: str) -> dict:
    with open(map_path, "r", encoding="utf-8") as f:
        return json.load(f)


def count_running_sdevice() -> int:
    try:
        out = subprocess.check_output(["ps", "-eo", "comm"], text=True, stderr=subprocess.DEVNULL)
        return sum(1 for line in out.splitlines() if "sdevice" in line.strip())
    except Exception:
        return 0


def open_swb_deck(cfg: dict):
    try:
        from swbpy2 import Deck
    except ImportError as exc:
        print(
            json.dumps(
                {
                    "ok": False,
                    "error": f"无法导入 swbpy2 ({exc})。请使用 Sentaurus 自带 Python 运行此脚本。",
                },
                ensure_ascii=False,
            )
        )
        sys.exit(2)
    project_path = os.path.expandvars(cfg["project_path"])
    traditional = bool(cfg.get("traditional_org", True))
    # swbpy2: False = traditional organization, True = hierarchical
    deck = Deck(project_path, not traditional)
    return deck, project_path


def get_leaf_nodes(tree) -> list:
    for method_name in ("AllLeafNodes", "LeafNodes", "AllNodes"):
        fn = getattr(tree, method_name, None)
        if callable(fn):
            try:
                nodes = list(fn())
                if nodes:
                    return nodes
            except Exception:
                continue
    return []


def cmd_inspect(args) -> None:
    cfg = load_map(args.map)
    deck, project_path = open_swb_deck(cfg)
    tree = deck.getGtree()
    pnames = list(tree.AllPnames())
    leaf_nodes = [str(n) for n in get_leaf_nodes(tree)]
    result = {
        "ok": True,
        "project_path": project_path,
        "queue": cfg.get("queue", "local:default"),
        "running_sdevice": count_running_sdevice(),
        "param_names": pnames,
        "leaf_nodes": leaf_nodes[-20:],
        "total_leaf_nodes": len(leaf_nodes),
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))


def validate_params(params: dict, cfg: dict, pnames: list) -> list:
    bounds = cfg.get("param_bounds", {})
    fixed = cfg.get("fixed_params", {})
    merged = {}
    for name in pnames:
        if name in params:
            val = params[name]
        elif name in fixed:
            val = fixed[name]
        else:
            raise ValueError(f"缺少参数 '{name}'（SWB 要求顺序为 {pnames}）")
        if name in bounds:
            lo, hi = float(bounds[name][0]), float(bounds[name][1])
            fval = float(val)
            if not (lo <= fval <= hi):
                raise ValueError(f"参数 '{name}'={fval} 越界，允许范围 [{lo}, {hi}]")
            merged[name] = fval
        else:
            merged[name] = val
    return [str(merged[name]) for name in pnames]


def cmd_add_run(args) -> None:
    cfg = load_map(args.map)
    max_jobs = int(cfg.get("max_concurrent_sdevice", 3))
    running = count_running_sdevice()
    if running >= max_jobs and not args.dry_run:
        print(
            json.dumps(
                {
                    "ok": False,
                    "error": f"当前运行中的 sdevice 数量为 {running}，已达到并发上限 {max_jobs}，请稍后再提交。",
                },
                ensure_ascii=False,
            )
        )
        sys.exit(3)

    params = json.loads(args.params)
    deck, project_path = open_swb_deck(cfg)
    tree = deck.getGtree()
    pnames = list(tree.AllPnames())
    pvalues = validate_params(params, cfg, pnames)

    if args.dry_run:
        print(
            json.dumps(
                {"ok": True, "dry_run": True, "param_names": pnames, "pvalues": pvalues},
                ensure_ascii=False,
                indent=2,
            )
        )
        return

    tree.AddPath(pvalues=pvalues)
    deck.save()

    leaf_nodes = [str(n) for n in get_leaf_nodes(tree)]
    if not leaf_nodes:
        raise RuntimeError("未能获取新增的 SWB 叶节点号。")
    node = leaf_nodes[-1]

    queue = cfg.get("queue", "local:default")
    cmd = ["gsub", "-q", queue, "-e", node, project_path]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    print(
        json.dumps(
            {
                "ok": proc.returncode == 0,
                "node": node,
                "params": dict(zip(pnames, pvalues)),
                "command": " ".join(cmd),
                "returncode": proc.returncode,
                "stdout_tail": proc.stdout[-500:],
                "stderr_tail": proc.stderr[-500:],
            },
            ensure_ascii=False,
            indent=2,
        )
    )


def find_node_log(project_path: str, node: str) -> Path | None:
    proj = Path(project_path)
    candidates = [
        proj / f"n{node}_des.log",
        proj / f"n{node}_dvs.log",
        proj / f"n{node}_vis.log",
    ]
    for p in candidates:
        if p.exists():
            return p
    matches = sorted(proj.glob(f"n{node}_*.log"))
    return matches[0] if matches else None


def cmd_status(args) -> None:
    cfg = load_map(args.map)
    project_path = os.path.expandvars(cfg["project_path"])
    log_path = find_node_log(project_path, str(args.node))
    if not log_path:
        print(
            json.dumps(
                {
                    "ok": True,
                    "node": str(args.node),
                    "status": "no_log_yet",
                    "running_sdevice": count_running_sdevice(),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return

    with open(log_path, "r", encoding="utf-8", errors="replace") as f:
        lines = f.readlines()
    content_tail = "".join(lines[-25:])
    full_tail = "".join(lines[-200:])

    if "Good Bye" in full_tail:
        status = "completed"
    elif "FATAL" in full_tail or "Step-size is too small" in full_tail:
        status = "failed"
    else:
        status = "running"

    print(
        json.dumps(
            {
                "ok": True,
                "node": str(args.node),
                "log_file": str(log_path),
                "status": status,
                "running_sdevice": count_running_sdevice(),
                "tail": content_tail,
            },
            ensure_ascii=False,
            indent=2,
        )
    )


def parse_dfise_plt(file_path: str) -> dict:
    """Minimal DF-ISE .plt parser returning dataset names, point count, min/max/last."""
    text = Path(file_path).read_text(encoding="utf-8", errors="replace")
    m_ds = re.search(r"datasets\s*=\s*\[(.*?)\]", text, re.S)
    datasets = re.findall(r'"([^"]+)"', m_ds.group(1)) if m_ds else []
    m_data = re.search(r"Data\s*\{(.*)\}", text, re.S)
    if not m_data:
        return {"ok": False, "error": "未找到 Data { ... } 区块"}

    nums = [float(x) for x in re.findall(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?", m_data.group(1))]
    ncols = len(datasets)
    if ncols == 0 or len(nums) < ncols:
        return {"ok": False, "error": f"列数({ncols})与数据长度({len(nums)})不匹配"}

    nrows = len(nums) // ncols
    summary = {}
    for ci, name in enumerate(datasets):
        col = [nums[ri * ncols + ci] for ri in range(nrows)]
        summary[name] = {
            "min": min(col),
            "max": max(col),
            "first": col[0],
            "last": col[-1],
        }
    return {"ok": True, "file": file_path, "rows": nrows, "datasets": datasets, "summary": summary}


def cmd_parse_plt(args) -> None:
    print(json.dumps(parse_dfise_plt(args.file), ensure_ascii=False, indent=2))


def main() -> None:
    parser = argparse.ArgumentParser(description="Sentaurus 2025 SWB/gsub controller")
    sub = parser.add_subparsers(dest="command", required=True)

    p_ins = sub.add_parser("inspect", help="查看 SWB 项目参数与节点")
    p_ins.add_argument("--map", required=True, help="project_map.json 路径")
    p_ins.set_defaults(func=cmd_inspect)

    p_run = sub.add_parser("add-run", help="校验边界、写入 SWB 并用 gsub 提交")
    p_run.add_argument("--map", required=True, help="project_map.json 路径")
    p_run.add_argument("--params", required=True, help="JSON 字符串，如 '{\"t_EBL\": 0.025}'")
    p_run.add_argument("--dry-run", action="store_true", help="仅校验参数不提交")
    p_run.set_defaults(func=cmd_add_run)

    p_st = sub.add_parser("status", help="查看节点状态与末尾日志")
    p_st.add_argument("--map", required=True, help="project_map.json 路径")
    p_st.add_argument("--node", required=True, help="纯数字节点号")
    p_st.set_defaults(func=cmd_status)

    p_plt = sub.add_parser("parse-plt", help="解析 DF-ISE .plt 曲线摘要")
    p_plt.add_argument("--file", required=True, help=".plt 文件路径")
    p_plt.set_defaults(func=cmd_parse_plt)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
