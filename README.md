# Codex CLI + Sentaurus 2025 联动包

## 1. 补全远程 `~/.codex/config.toml`

在你现有 `[features]` 下，补充 `sandbox_mode`（CentOS 7.9 + Sentaurus License Server 必需）以及你的中转站 `model` / `model_provider`：

```toml
# 保留你已有的 model / model_provider / [model_providers.*] 配置
sandbox_mode = "danger-full-access"
approval_policy = "on-request"   # 跑熟后可改为 "never"

[features]
api_key_model_discovery = true
image_generation = true
goals = true
code_mode_host = false
daemon_auto_start = false
```

## 2. 上传到服务器项目目录

```powershell
scp -r .\codex-sentaurus-kit\* <user>@<server-ip>:/path/to/your/workspace/
```

## 3. 服务器端一次性准备与自检

```bash
cd /path/to/your/workspace/
cp project_map.example.json project_map.json
cp opt_config.example.json opt_config.json
# 按实际 SWB 项目路径、队列名和参数范围修改这两个 json

export TCAD_PYTHON="$STROOT/tcad/$STRELEASE/linux64/bin/python3.11"
"$TCAD_PYTHON" tcad_ctl.py inspect --map project_map.json
```

## 4. 启动 Codex CLI 直接对话

建议在 `tmux` 中启动（防止 SSH 断开中断会话）：

```bash
tmux new -s tcad_ai
cd /path/to/your/workspace/
codex
```

Codex CLI 会自动读取当前目录的 `AGENTS.md`。直接中文对话即可，例如：

> “先用 `tcad_ctl.py inspect` 检查当前 SWB 项目，阅读 `sde_dvs.cmd` 和 `sdevice_des.cmd` 确认可优化参数；然后更新 `opt_config.json`，用 `bo_engine.py` 生成 2 组候选参数，通过 `tcad_ctl.py add-run` 提交到 SWB 并监控到完成。”
