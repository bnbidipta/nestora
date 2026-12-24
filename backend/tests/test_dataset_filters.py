import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "scripts"))
from dataset_filters import KEEP, attribution, licence, quality  # noqa: E402

GOOD = {"licence": "CC BY-SA 4.0", "author": "A. Person", "page": "https://commons.wikimedia.org/wiki/File:x.jpg",
        "title": "Goa house", "src": "commons", "width": 1024, "height": 768}
LABEL = {"real_photo": True, "is_ai_render": False, "style": "goan_portuguese", "wall": ["plaster_paint"]}


def test_licences():
    for ok in ("CC0", "CC CC0 1.0", "Public domain", "CC PDM 1.0", "CC BY 2.0", "CC BY-SA 2.0 fr", "MIT", "Apache-2.0"):
        assert licence(ok)["license_for_production"], ok
    for bad in ("CC BY-NC 4.0", "CC BY-ND 2.0", "CC BY-NC-SA 3.0", "Attribution-NonCommercial", "Attribution", "", None):
        r = licence(bad)
        assert r["research_only"] and not r["license_pass"], bad
    assert licence("CC BY 3.0 pl")["license_url"] == "https://creativecommons.org/licenses/by/3.0/"


def test_quality_keeps_a_good_real_photo():
    score, checks, skips = quality(GOOD, LABEL)
    assert score >= KEEP and skips == [] and "license_pass" in checks


def test_quality_hard_gates_and_skips():
    assert quality({**GOOD, "licence": "CC BY-NC 2.0"}, LABEL)[0] == 0.0
    assert "ai_render" in quality(GOOD, {**LABEL, "is_ai_render": True})[2]
    assert "low_res" in quality({**GOOD, "width": 640, "height": 480}, LABEL)[2]
    assert "watermark" in quality(GOOD, {**LABEL, "watermark": True})[2]
    assert "personal_data" in quality(GOOD, {**LABEL, "personal_data": True})[2]
    bare = {"licence": "CC0"}  # licence only: 0.30 + real photo 0.15 + no AI 0.10 = 0.55, below the keep line
    s, _, skips = quality(bare, {"real_photo": True})
    assert s < KEEP and "low_quality_score" in skips and "no_attribution" in skips


def test_attribution():
    assert attribution({**GOOD, "license": "CC BY-SA 4.0"}) == "Goa house by A. Person, CC BY-SA 4.0, via commons"
