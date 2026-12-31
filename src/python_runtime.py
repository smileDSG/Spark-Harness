"""受限 Python 执行器（Wave 4 子步骤 1-3）。

对应 docs/obsidian/05-分阶段实施路线.md 的 Wave 4 与 docs/plans/2026-09-18-harness-modular-blueprint.md
的 M06/python-task：在端侧跑模型生成的 Python 脚本，但把"能跑多野"锁死在宿主边界内。

边界（不是完整沙箱，是执行边界 + 人工审批的纵深）：
  - workspace 路径限制：cwd 与脚本必须在 workspace_root 内，否则拒绝启动（不 fork 新进程）；
  - 超时：subprocess 超时即强杀进程树；
  - 输出上限：stdout/stderr 超过 max_output_bytes 截断并标记 truncated；
  - 资源限制：Unix 用 RLIMIT_CPU/RLIMIT_AS（尽力），Windows 靠超时 + 进程组兜底；
  - 环境白名单：子进程只拿到显式放行的变量，清空代理/凭据等敏感环境。

返回结构化的 PythonRunResult，供工具层把结果（含 stderr）回喂给模型做"错误 -> 修复 -> 重跑"
（T9 闭环），也供 ToolRuntime 做 retryable 分类。
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Sequence


# 只放行运行标准 Python 脚本必需、且不含敏感信息的变量；
# 其余（代理、云令牌、HOME 下的私密路径等）一律清空，避免脚本读到宿主凭据。
_ALLOWED_ENV_KEYS = frozenset(
    {
        "PATH", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "PATHEXT",
        "PYTHONIOENCODING", "PYTHONUTF8", "PYTHONPATH", "PYTHONHOME",
        "TEMP", "TMP", "TMPDIR", "LANG", "LC_ALL", "LC_CTYPE",
        "HOME", "USER", "USERNAME", "NUMBER_OF_PROCESSORS",
        "PROCESSOR_ARCHITECTURE", "OS", "TZ",
    }
)


@dataclass
class RunLimits:
    """执行边界参数。"""

    timeout_seconds: float = 30.0
    max_output_bytes: int = 200_000
    max_memory_bytes: Optional[int] = None
    max_cpu_seconds: Optional[int] = None
    workspace_root: Optional[Path] = None


@dataclass
class PythonRunResult:
    """一次受限执行的结构化结果。

    exit_code 为 None 表示进程被强杀/拒绝（没正常退出）；其余字段对应文档验收项：
    timed_out / truncated / killed / retryable / error。
    """

    stdout: str = ""
    stderr: str = ""
    exit_code: Optional[int] = None
    elapsed_seconds: float = 0.0
    timed_out: bool = False
    truncated: bool = False
    killed: bool = False
    retryable: bool = False
    error: Optional[str] = None

    def to_text(self) -> str:
        """把结果整理成模型可读的文本（T9 需要把 stderr 回喂给模型）。"""
        parts: list[str] = []
        if self.error:
            parts.append(f"[执行器] {self.error}")
        parts.append(f"exit_code={self.exit_code}")
        if self.timed_out:
            parts.append("timed_out=true")
        if self.killed:
            parts.append("killed=true")
        if self.truncated:
            parts.append("output_truncated=true")
        parts.append("--- stdout ---")
        parts.append(self.stdout or "(空)")
        parts.append("--- stderr ---")
        parts.append(self.stderr or "(空)")
        return "\n".join(parts)


def _safe_env() -> dict[str, str]:
    env: dict[str, str] = {}
    for key in _ALLOWED_ENV_KEYS:
        value = os.environ.get(key)
        if value is not None:
            env[key] = value
    # 强制子进程 UTF-8 输出，避免中文在 Windows 默认编码下乱码。
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    env["PYTHONUNBUFFERED"] = "1"
    return env


def _within_root(path: Path, root: Optional[Path]) -> bool:
    if root is None:
        return True
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def _kill_tree(proc: subprocess.Popen) -> None:
    """跨平台杀掉进程及其子进程树。"""
    if os.name == "nt":
        try:
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
            )
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
    else:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            try:
                proc.kill()
            except Exception:
                pass
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass


def _preexec_set_limits(limits: RunLimits) -> None:
    """Unix only：在子进程里设资源上限，超过即被内核终止。"""
    import resource

    if limits.max_cpu_seconds:
        resource.setrlimit(
            resource.RLIMIT_CPU,
            (limits.max_cpu_seconds, limits.max_cpu_seconds),
        )
    if limits.max_memory_bytes:
        resource.setrlimit(
            resource.RLIMIT_AS,
            (limits.max_memory_bytes, limits.max_memory_bytes),
        )


def _apply_output(result: PythonRunResult, out_b: bytes, err_b: bytes, limits: RunLimits) -> None:
    max_b = limits.max_output_bytes
    if len(out_b) > max_b:
        out_b = out_b[:max_b]
        result.truncated = True
    if len(err_b) > max_b:
        err_b = err_b[:max_b]
        result.truncated = True
    result.stdout = out_b.decode("utf-8", errors="replace")
    result.stderr = err_b.decode("utf-8", errors="replace")


def run_python(
    argv: Sequence[str],
    cwd,
    limits: Optional[RunLimits] = None,
) -> PythonRunResult:
    """用固定解释器跑一段 Python 脚本，强制落在执行边界内。

    参数：
      argv   ：子进程参数，第一个通常是脚本路径（.py），其后为命令行参数；
      cwd    ：工作目录（必须在 workspace_root 内）；
      limits ：执行边界；workspace_root 不为空时做路径限制。

    返回 PythonRunResult。任何边界违反（路径越界、启动失败）都不会启动子进程，
    exit_code 为 None、error 非空、retryable=False —— 这类不是瞬态错误，重跑无用。
    """
    limits = limits or RunLimits()
    result = PythonRunResult()

    # 路径限制：cwd 与脚本必须在 workspace 内，否则拒绝启动（不 fork 新进程）。
    if limits.workspace_root is not None:
        root = Path(limits.workspace_root)
        if not _within_root(Path(cwd), root):
            result.error = "执行目录不在允许的工作区内，已拒绝执行。"
            result.retryable = False
            return result
        # 主脚本（argv[0]）必须落在 workspace 内，不论扩展名——否则越界文件可能被当成脚本执行。
        if argv:
            first = Path(argv[0])
            if not first.is_absolute():
                first = Path(cwd) / first
            if not _within_root(first, root):
                result.error = f"脚本路径 {argv[0]} 不在允许的工作区内，已拒绝执行。"
                result.retryable = False
                return result
        # 其余绝对路径参数也必须在 workspace 内，避免脚本被诱导去读写工作区外。
        for arg in argv[1:]:
            if isinstance(arg, str):
                other = Path(arg)
                if other.is_absolute() and not _within_root(other, root):
                    result.error = f"参数路径 {arg} 不在允许的工作区内，已拒绝执行。"
                    result.retryable = False
                    return result

    cmd = [sys.executable, "-X", "utf8", *[str(a) for a in argv]]
    env = _safe_env()
    preexec_fn = None
    creationflags = 0
    if os.name != "nt":
        if limits.max_cpu_seconds or limits.max_memory_bytes:
            preexec_fn = lambda: _preexec_set_limits(limits)  # noqa: E731
    else:
        creationflags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)

    started = time.perf_counter()
    proc: Optional[subprocess.Popen] = None
    try:
        proc = subprocess.Popen(
            cmd,
            cwd=str(cwd),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            stdin=subprocess.DEVNULL,
            preexec_fn=preexec_fn,
            creationflags=creationflags,
        )
        try:
            out_b, err_b = proc.communicate(timeout=limits.timeout_seconds)
        except subprocess.TimeoutExpired:
            result.timed_out = True
            result.killed = True
            result.retryable = False
            if proc is not None:
                _kill_tree(proc)
                try:
                    out_b, err_b = proc.communicate(timeout=2)
                except Exception:
                    out_b, err_b = b"", b""
            else:
                out_b, err_b = b"", b""
            result.elapsed_seconds = round(time.perf_counter() - started, 4)
            _apply_output(result, out_b, err_b, limits)
            result.error = "执行超时，已被强制终止。"
            return result

        result.exit_code = proc.returncode
        result.elapsed_seconds = round(time.perf_counter() - started, 4)
        _apply_output(result, out_b, err_b, limits)
        # 非零退出（语法/逻辑错误）属于"需要修复"，不是瞬态错误，不应被上层无限重跑。
        result.retryable = False
        return result
    except Exception as exc:  # 启动失败（解释器缺失、权限等）
        result.retryable = False
        result.error = f"执行器启动失败：{exc}"
        result.elapsed_seconds = round(time.perf_counter() - started, 4)
        return result
    finally:
        if proc is not None and proc.poll() is None:
            try:
                _kill_tree(proc)
            except Exception:
                pass
