"""M00 契约层公共引擎。

全部数据契约统一走这里：
  * ContractModel —— pydantic 基类，禁止未声明字段（extra=forbid），缺字段/多余字段都会抛错；
  * json_safe —— 任意契约转纯 JSON 类型结构，保证可序列化落入 trace / SSE / storage；
  * 版本 —— 契约整体带一个版本，用于"升级不破坏旧调用"的兼容检查。
"""

from __future__ import annotations

import json
from typing import Any, TypeVar

from pydantic import BaseModel, ConfigDict

# 当前契约版本。契约字段做不兼容变更时递增，并保留旧版本的兼容分支。
CONTRACT_VERSION = "1.0"
# 本版本引擎向后兼容的历史契约版本（现在只有自己）。
SUPPORTED_VERSIONS = (CONTRACT_VERSION,)

T = TypeVar("T", bound=BaseModel)


class ContractModel(BaseModel):
    """所有数据契约的统一基类。

    extra=forbid：契约是"必需的不能猜"——调用方多传、少传字段都会立刻报错，
    避免把写错的边界一直藏着，直到运行深处才炸。
    """

    model_config = ConfigDict(extra="forbid")

    def to_dict(self) -> dict[str, Any]:
        """转成普通 dict（值为纯 JSON 类型），给 trace / SSE / 存储用。"""
        return self.model_dump(mode="json")

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, sort_keys=True)


def json_safe(value: Any) -> Any:
    """把任意契约/字典/标量转成纯 JSON 类型结构；转不了的类型抛出 TypeError。

    用途：封装边界（trace、SSE 帧、DB）在不了解具体契约时，也能确认数据可序列化。
    """
    if isinstance(value, ContractModel):
        return value.to_dict()
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    if isinstance(value, (list, tuple)):
        return [json_safe(v) for v in value]
    if isinstance(value, dict):
        return {str(k): json_safe(v) for k, v in value.items()}
    raise TypeError(f"type {type(value).__name__} is not JSON-serializable")


def require_version(version: str, supported: tuple[str, ...] = SUPPORTED_VERSIONS) -> None:
    """版本兼容检查：不在支持列表里就抛错，防止不兼容的契约悄悄流进去。"""
    if version not in supported:
        raise ValueError(f"不支持的契约版本 {version!r}，支持：{', '.join(supported)}")