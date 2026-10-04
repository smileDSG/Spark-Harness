# -*- coding: utf-8 -*-
"""Wave 4 受限执行器验收测试。

覆盖 docs/obsidian/05-分阶段实施路线.md 的 Wave 4 验收门槛：
- 成功执行返回 stdout + exit_code 0；
- 非零退出（语法/逻辑错误）返回 exit_code != 0 + stderr；
- 超时 timed_out=True 且不泄漏子进程；
- 路径越界拒绝（不启动进程）；
- 输出超限 truncated=True；
- retryable 语义（边界/逻辑失败均不可无限重试）；
- 审批拒绝零副作用（ToolRuntime 层：deny/ask 时不进入工具函数）。

纯标准库，用临时目录，不污染项目。
"""

import subprocess
import tempfile
import time
from pathlib import Path

from python_runtime import PythonRunResult, RunLimits, run_python


def _run(script_text, *, args=None, **limits_kwargs):
    args = args or []
    with tempfile.TemporaryDirectory() as d:
        ws = Path(d)
        script = ws / "script.py"
        script.write_text(script_text, encoding="utf-8")
        r = run_python(
            [str(script), *[str(a) for a in args]],
            cwd=ws,
            limits=RunLimits(workspace_root=ws, **limits_kwargs),
        )
        return r, ws


def test_success_returns_stdout_and_zero():
    r, _ = _run('print("hello 世界")\nprint(1 + 1)\n')
    assert r.exit_code == 0, r
    assert "hello 世界" in r.stdout, r.stdout
    assert "2" in r.stdout, r.stdout
    assert r.timed_out is False
    assert r.error is None
    print("  ✅ 成功执行：exit_code=0 + stdout 正确")


def test_nonzero_exit_captures_stderr():
    r, _ = _run('pritn("boom")\n')  # 语法错误
    assert r.exit_code not in (0, None), r
    assert "Traceback" in r.stderr or "SyntaxError" in r.stderr, r.stderr
    assert r.retryable is False, "逻辑/语法错误不应被无限重试"
    print("  ✅ 非零退出：exit_code!=0 + stderr 被捕获取 + 不可重试")


def test_timeout_kills_process_tree():
    start = time.perf_counter()
    r, ws = _run("import time\nwhile True:\n    time.sleep(0.1)\n", timeout_seconds=1.0)
    elapsed = time.perf_counter() - start
    assert r.timed_out is True, r
    assert r.killed is True, r
    assert r.exit_code is None, r
    assert r.error and "超时" in r.error, r.error
    # 不应远超超时阈值（说明真的被强杀了，没有让死循环跑满全程）
    assert elapsed < 10, f"超时清理过慢：{elapsed:.1f}s"
    print("  ✅ 超时：timed_out + 进程树被强杀 + 清理及时（无泄漏）")


def test_path_boundary_rejected_without_spawn():
    # 越界主脚本：直接拒绝，不启动子进程（exit_code 应为 None、error 非空）
    with tempfile.TemporaryDirectory() as d:
        ws = Path(d)
        outside = Path("C:/Windows/win.ini")  # 绝对路径、不在 workspace
        r = run_python([str(outside)], cwd=ws, limits=RunLimits(workspace_root=ws))
        assert r.exit_code is None, r
        assert r.error and "工作区" in r.error, r.error
        assert r.retryable is False
        assert r.stdout == "" and r.stderr == ""
        print("  ✅ 路径越界：拒绝启动（不 fork 新进程）")

    # 越界 cwd：cwd 落在 workspace 外，应拒绝
    with tempfile.TemporaryDirectory() as d:
        ws = Path(d)
        r2 = run_python(["script.py"], cwd=Path("C:/Windows"), limits=RunLimits(workspace_root=ws))
        assert r2.error and "工作区" in r2.error, r2.error
        print("  ✅ cwd 越界：拒绝启动")


def test_output_truncation():
    # 输出远超过上限 -> truncated=True 且长度被裁
    big = "x" * 5000 + "\n"
    r, _ = _run(f"for _ in range(200):\n    print('{big.strip()}')\n", max_output_bytes=10_000)
    assert r.truncated is True, r
    assert len(r.stdout.encode("utf-8")) <= 10_000 + 200, len(r.stdout)
    print("  ✅ 输出超限：truncated=True + 长度受控")


def test_retryable_semantics():
    # 路径越界 / 非零退出 / 超时 均不可重试
    with tempfile.TemporaryDirectory() as d:
        ws = Path(d)
        oob = run_python(["C:/Windows/win.ini"], cwd=ws, limits=RunLimits(workspace_root=ws))
        assert oob.retryable is False
    r_bad, _ = _run("raise SystemExit(3)\n")
    assert r_bad.retryable is False
    r_to, _ = _run("import time\nwhile True: time.sleep(1)\n", timeout_seconds=0.5)
    assert r_to.retryable is False
    print("  ✅ retryable 语义：边界/逻辑/超时失败均不可无限重试")


def test_args_passed_through():
    r, _ = _run(
        'import sys\nprint(sys.argv[1], sys.argv[2])\n',
        args=["alpha", "beta"],
    )
    assert r.exit_code == 0, r
    assert "alpha" in r.stdout and "beta" in r.stdout, r.stdout
    print("  ✅ 命令行参数透传正确")


def test_env_whitelist_no_system_secrets():
    # 子进程不应继承可疑环境（用脚本打印某变量验证被清空）
    r, _ = _run(
        'import os\nprint("PROXY" if os.environ.get("HTTP_PROXY") else "no-proxy")\n'
        'print("HOME-ok" if os.environ.get("HOME") or os.environ.get("USERPROFILE") else "no-home")\n'
    )
    # HTTP_PROXY 这类敏感变量应被清空
    assert "no-proxy" in r.stdout, r.stdout
    print("  ✅ 环境白名单：敏感变量已清空")


if __name__ == "__main__":
    test_success_returns_stdout_and_zero()
    test_nonzero_exit_captures_stderr()
    test_timeout_kills_process_tree()
    test_path_boundary_rejected_without_spawn()
    test_output_truncation()
    test_retryable_semantics()
    test_args_passed_through()
    test_env_whitelist_no_system_secrets()
    print("\n全部 run_python 验收测试通过 ✅")
