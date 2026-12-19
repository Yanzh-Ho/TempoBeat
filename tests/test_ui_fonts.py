"""確認內附字型涵蓋介面用到的每個字，避免畫面出現方框（缺字）。"""

from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest

pygame = pytest.importorskip("pygame")

from tempobeat.ui.theme import load_cjk_font  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
SOURCES = [
    ROOT / "tempobeat" / "__main__.py",
    ROOT / "tempobeat" / "audio_link.py",
    *sorted((ROOT / "tempobeat" / "ui").glob("*.py")),
    *sorted((ROOT / "tempobeat" / "game").glob("*.py")),
]


def _string_literals(path: Path) -> list[str]:
    """Return the string literals in a source file, without docstrings."""
    tree = ast.parse(path.read_text(encoding="utf-8-sig"))
    docstrings = {
        id(node.value)
        for node in ast.walk(tree)
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)
    }
    return [
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstrings
    ]


def _missing_glyphs(font: pygame.font.Font, chars: list[str]) -> list[str]:
    """Return the chars drawn as the font's placeholder box.

    Font.metrics() 對缺字也會回傳方框的數值，不會是 None，所以改成比對畫出來的圖。
    """

    def pixels(char: str) -> tuple[tuple[int, int], bytes]:
        surface = font.render(char, True, (255, 255, 255))
        return surface.get_size(), pygame.image.tobytes(surface, "RGBA")

    placeholder = pixels("\U0010fffd")  # 私用區字元，字型一定沒有
    return [f"U+{ord(char):04X}" for char in chars if pixels(char) == placeholder]


@pytest.fixture(params=[False, True], ids=["medium", "bold"])
def font(request: pytest.FixtureRequest) -> pygame.font.Font:
    pygame.font.init()
    return load_cjk_font(17, bold=request.param)


def test_missing_glyph_is_detected(font: pygame.font.Font) -> None:
    assert _missing_glyphs(font, ["拍", "\u23f8"]) == ["U+23F8"]


def test_bundled_font_covers_all_ui_text(font: pygame.font.Font) -> None:
    texts = [text for path in SOURCES for text in _string_literals(path)]
    for chart in (ROOT / "charts").glob("*.json"):
        data = json.loads(chart.read_text(encoding="utf-8"))
        texts += [data["title"], data["artist"]]
    chars = sorted({char for text in texts for char in text if char.isprintable()})
    assert "拍" in chars  # 確認真的有收集到介面文字
    assert _missing_glyphs(font, chars) == []
