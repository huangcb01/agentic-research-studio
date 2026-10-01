"""Parser 公共数据结构。"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Segment:
    kind: str  # para | slide | section | speaker-turn
    text: str
    heading_path: str = ""
    locator: dict = field(default_factory=dict)


@dataclass
class ParseResult:
    title: str
    authors: str
    segments: list[Segment]
    meta: dict = field(default_factory=dict)

    @property
    def n_segments(self) -> int:
        return len(self.segments)
