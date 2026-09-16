import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from monitor import Model, compare, model_from_href  # noqa: E402


def test_model_from_href():
    m = model_from_href(
        "https://infron.ai/models/deepseek/deepseek-v4-flash%3Afree",
        "DeepSeek: Deepseek V4 Flash (Free)",
        "https://infron.ai/models?free=true",
    )
    assert m is not None
    assert m.id == "deepseek/deepseek-v4-flash:free"


def test_compare_added_removed_changed():
    old = [
        {"id": "a/one", "name": "One", "url": "x"},
        {"id": "b/two", "name": "Two", "url": "y"},
    ]
    new = [
        Model("a/one", "One renamed", "x"),
        Model("c/three", "Three", "z"),
    ]
    added, removed, changed = compare(old, new)
    assert [x.id for x in added] == ["c/three"]
    assert [x["id"] for x in removed] == ["b/two"]
    assert changed[0]["id"] == "a/one"
