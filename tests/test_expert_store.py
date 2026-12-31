"""Expert Store 的定向单测（Phase 92 补账：此前只有 API 烟测）。

覆盖：frontmatter 解析、字段校验、坏定义跳过、未知技能过滤、默认专家回落。
全部用临时目录 + monkeypatch，不碰真实 experts/ 目录，不需要模型服务。

跑法：python -m pytest -q test_expert_store.py
"""

import shutil
from pathlib import Path

import pytest

import config
import expert_store
import tools

TEST_ROOT = Path(__file__).parent / "_tmp_expert_test"


def _fresh_experts_dir():
    shutil.rmtree(TEST_ROOT, ignore_errors=True)
    (TEST_ROOT / "experts").mkdir(parents=True)
    return TEST_ROOT / "experts"


def _write_expert(root: Path, expert_id: str, text: str):
    d = root / expert_id
    d.mkdir(parents=True)
    (d / "expert.md").write_text(text, encoding="utf-8")


VALID = """---
id: coder
name: 编码助手
description: 帮忙写代码
skills:
  - general
model_name: spark-x2.5-4b
max_turns: 6
budget_tokens: 4000
---
你是编码助手，只谈代码。
"""


@pytest.fixture()
def experts_env(monkeypatch):
    root = _fresh_experts_dir()
    monkeypatch.setattr(expert_store, "EXPERTS_DIR", root)
    monkeypatch.setattr(tools, "skill_table", lambda: {"general": {"name": "通用"}})
    yield root
    shutil.rmtree(TEST_ROOT, ignore_errors=True)


# ---------------- 解析器 ----------------

def test_parse_valid_expert():
    m = expert_store.parse_expert_md(VALID, known_skills={"general"})
    assert m.id == "coder"
    assert m.name == "编码助手"
    assert m.skills == ["general"]
    assert m.system_prompt == "你是编码助手，只谈代码。"
    assert m.model_name == "spark-x2.5-4b"
    assert m.max_turns == 6
    assert m.budget_tokens == 4000


def test_parse_inline_list_normalization():
    text = VALID.replace("skills:\n  - general\n", "skills: general, extra\n")
    m = expert_store.parse_expert_md(text, known_skills={"general", "extra"})
    assert m.skills == ["general", "extra"]


def test_parse_missing_id_rejected():
    text = VALID.replace("id: coder\n", "")
    with pytest.raises(expert_store.ExpertError):
        expert_store.parse_expert_md(text, known_skills=set())


def test_parse_missing_body_rejected():
    text = VALID.split("---\n")[-2]  # 只留 frontmatter
    text = "---\n" + text + "---\n"
    with pytest.raises(expert_store.ExpertError):
        expert_store.parse_expert_md(text, known_skills=set())


def test_parse_unknown_skill_rejected():
    with pytest.raises(expert_store.ExpertError, match="未知技能"):
        expert_store.parse_expert_md(VALID, known_skills={"other"})


def test_parse_bad_max_turns_rejected():
    with pytest.raises(expert_store.ExpertError, match="max_turns"):
        expert_store.parse_expert_md(
            VALID.replace("max_turns: 6", "max_turns: 六"), known_skills={"general"})


def test_parse_no_frontmatter_rejected():
    with pytest.raises(expert_store.ExpertError):
        expert_store.parse_expert_md("没有 frontmatter 的正文", known_skills=set())


# ---------------- 发现/加载 ----------------

def test_load_installed_skips_bad_definitions(experts_env, capsys):
    _write_expert(experts_env, "good", VALID)
    _write_expert(experts_env, "broken", "---\nid: nope\nskills:\n  - ghost\n---\n正文")
    (experts_env / "not_a_dir.txt").write_text("忽略文件", encoding="utf-8")
    loaded = expert_store.load_installed()
    assert [m.id for m in loaded] == ["coder"]  # 以 frontmatter id 为准，不是目录名
    assert "ghost" in capsys.readouterr().out  # 坏定义有提示，不静默


def test_load_one_and_resolve_default(experts_env, monkeypatch):
    _write_expert(experts_env, "notes-butler", VALID.replace("id: coder", "id: notes-butler"))
    _write_expert(experts_env, "coder", VALID)
    monkeypatch.setattr(config, "DEFAULT_EXPERT", "notes-butler")
    assert expert_store.load_one("coder").id == "coder"
    assert expert_store.load_one("missing") is None
    assert expert_store.resolve_expert("coder").id == "coder"
    assert expert_store.resolve_expert(None).id == "notes-butler"


def test_resolve_expert_missing_returns_none(experts_env, monkeypatch):
    monkeypatch.setattr(config, "DEFAULT_EXPERT", "ghost")
    assert expert_store.resolve_expert(None) is None


def test_get_experts_frontend_shape(experts_env):
    _write_expert(experts_env, "coder", VALID)
    items = expert_store.get_experts()
    assert items == [{
        "id": "coder", "name": "编码助手", "description": "帮忙写代码",
        "skills": ["general"], "model_name": "spark-x2.5-4b", "max_turns": 6,
    }]
