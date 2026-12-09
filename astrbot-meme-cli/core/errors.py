"""Typed domain errors with stable SCREAMING_SNAKE codes."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(slots=True)
class NearbyRef:
    id: str
    name: str
    score: float


class MemeError(Exception):
    def __init__(
        self,
        code: str,
        message: str,
        suggestion: str | None = None,
        nearby: list[NearbyRef] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.suggestion = suggestion
        self.nearby = nearby or []

    def render(self) -> str:
        lines = [f"meme: {self.code}: {self.message}"]
        for nb in self.nearby[:3]:
            lines.append(f"  ~ {nb.id} {nb.name}（相似度 {nb.score}）")
        if self.suggestion:
            lines.append(f"  建议：{self.suggestion}")
        return "\n".join(lines)

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.suggestion:
            d["suggestion"] = self.suggestion
        if self.nearby:
            d["nearby"] = [
                {"id": nb.id, "name": nb.name, "score": nb.score}
                for nb in self.nearby[:3]
            ]
        return d


class MatcherError(Exception):
    """Raised when a matcher specification is invalid."""


def not_found(query: str, nearby: list[NearbyRef] | None = None) -> MemeError:
    return MemeError(
        "MEME_NOT_FOUND",
        f"未找到词条：{query}",
        "确认是梗后写 entry JSON 再 add 收录（observing 入库），或 note 记录疑点。",
        (nearby or [])[:3],
    )


def candidate_not_found(cid: str) -> MemeError:
    return MemeError(
        "CANDIDATE_NOT_FOUND",
        f"未找到候选：{cid}",
        "确认 cid 拼写；候选可能已休眠或被收割——用 check 查看当前窗口过门条目，或 search 核对是否已有同形词条。",
    )


def db_foreign(path: str) -> MemeError:
    return MemeError(
        "MEME_DB_FOREIGN",
        f"数据库文件不是本版本创建的梗库：{path}",
        "schema 无迁移路径：删除该文件重建，或把 db_path 指向新库。",
    )
