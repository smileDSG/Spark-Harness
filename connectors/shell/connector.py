"""参照连接器：本地终端执行。

这是 Codex / Claude / Trae / WorkBuddy 都共有、而 spark-assistant 原先没有的能力：
让 Agent 跑 shell 命令（编译、测试、git、包管理……）。

安全边界（和用户的安全偏好一致，显式启用才生效）：
  * 仅在 ENABLED_CONNECTORS 含 shell 时加载；
  * 命令以 tools.PROJECT_DIR 为根运行，cwd 只能是该目录下（越界拒绝）；
  * 单次超时受 capability.timeout_seconds 约束（tool_runtime 已强制）；
  * approval 默认 ask（strict 策略下会先问用户；legacy 下由宿主放行）。
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import config
import tools
from connector_source import ConnectorSource
from schemas.tool import ToolResult, ToolSpec


class ShellConnector(ConnectorSource):
    id = "shell"

    def list_tools(self) -> list[ToolSpec]:
        return [
            ToolSpec(
                name="run",
                description=(
                    "在本地终端执行一条 shell 命令并返回输出。用于编译、跑测试、git 操作、"
                    "安装依赖等。cwd 必须是允许目录内（相对项目根）。"
                ),
                parameters={
                    "command": {"type": "string", "description": "要执行的 shell 命令（必填）"},
                    "cwd": {
                        "type": "string",
                        "description": "工作目录（选填），相对项目根，例如 connectors；必须在允许范围内",
                    },
                    "timeout": {"type": "integer", "description": "超时秒数（选填），默认 30"},
                },
                required=["command"],
            ),
        ]

    def tool_metadata(self, name: str) -> dict:
        return {
            "kind": "execute",
            "risk": "high",
            "approval": "ask",
            "timeout_seconds": 30,
            "max_output_tokens": 2000,
            "idempotent": False,
        }

    def call_tool(self, name: str, args: dict) -> ToolResult:
        if name != "run":
            return ToolResult(ok=False, error=f"未知工具：{name}")
        command = args.get("command")
        if not isinstance(command, str) or not command.strip():
            return ToolResult(ok=False, error="缺少 command 参数")

        work_root = tools.PROJECT_DIR.resolve()
        configured = str(getattr(config, "SHELL_WORK_DIR", "") or "").strip()
        if configured:
            base = Path(configured)
            if not base.is_absolute():
                base = work_root / base
            base = base.resolve()
            if not base.is_dir():
                return ToolResult(ok=False, error=f"SHELL_WORK_DIR 目录不存在：{configured}")
            work_root = base
        cwd_arg = args.get("cwd")
        if isinstance(cwd_arg, str) and cwd_arg.strip():
            candidate = (work_root / cwd_arg).resolve()
            if candidate != work_root and work_root not in candidate.parents:
                return ToolResult(ok=False, error="cwd 超出允许范围（必须在工作目录内）")
            work_root = candidate

        timeout = int(args.get("timeout") or 30)
        try:
            proc = subprocess.run(
                command,
                shell=True,
                cwd=str(work_root),
                capture_output=True,
                text=True,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired:
            return ToolResult(ok=False, error=f"命令超时（>{timeout}s）", retryable=True)
        except Exception as err:  # noqa: BLE001
            return ToolResult(ok=False, error=f"{type(err).__name__}: {err}")

        out = (proc.stdout or "") + (proc.stderr or "")
        if proc.returncode != 0:
            return ToolResult(
                ok=False,
                error=f"退出码 {proc.returncode}\n{out[:4000]}",
            )
        return ToolResult(ok=True, content=out[:8000] or "（命令执行成功，无输出）")


def build(cfg: dict) -> ConnectorSource:
    return ShellConnector()
