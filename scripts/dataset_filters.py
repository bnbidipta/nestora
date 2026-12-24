"""
Licence and quality filters for the image + floor-plan dataset (Nestora-Image-Dataset-Spec.md, sections 6-8).
Pure functions, shared by the photo collectors, scripts/build_image_dataset.py and scripts/fetch_floorplans.py.

licence(raw)            -> licence fields; production only for CC0 / public domain / CC BY / CC BY-SA / MIT / Apache-2.0
quality(item, label)    -> (score, checks_passed, skip_reasons); keep when score >= KEEP and the licence passes
attribution(item)       -> "<title> by <creator>, <licence>, via <source>"
"""
import re

KEEP = 0.6
MIN_LONG_EDGE = 800
NEVER_FOR = ["structure_numbers", "code", "exact_cost"]

_CC = re.compile(r"^(?:cc\s+)?(by|by-sa)(?:\s+(\d(?:\.\d)?))?(?:\s+[a-z]{2})?$")  # "cc by-sa 2.0 fr", "by 4.0"
_RESTRICT = re.compile(r"\b(nc|nd|non-?commercial|noderiv\w*|no derivatives)\b", re.I)


def licence(raw):
    """Normalises a licence string. NC / ND / unknown go to research_only, never to production."""
    s = " ".join(str(raw or "").lower().replace("_", " ").split())
    out = {"license": str(raw or "unknown"), "license_url": None, "license_pass": False, "license_for_production": False,
           "research_only": True}
    if not s or _RESTRICT.search(s):
        return out
    url = None
    if s in ("cc0", "cc cc0 1.0", "cc0 1.0", "cc-zero"):
        url = "https://creativecommons.org/publicdomain/zero/1.0/"
    elif s in ("public domain", "pd", "pdm-owner", "cc pdm 1.0", "pdm") or s.startswith("public domain"):
        url = "https://creativecommons.org/publicdomain/mark/1.0/"
    elif s in ("mit", "mit license"):
        url = "https://opensource.org/license/mit"
    elif s in ("apache-2.0", "apache 2.0", "apache license 2.0"):
        url = "https://www.apache.org/licenses/LICENSE-2.0"
    else:
        m = _CC.match(s)
        if m:
            url = f"https://creativecommons.org/licenses/{m.group(1)}/{m.group(2) or '4.0'}/"
    if url:  # bare "Attribution" and anything else unrecognised stays unknown
        out.update(license_url=url, license_pass=True, license_for_production=True, research_only=False)
    return out


def attribution(item):
    title = item.get("title") or "Untitled"
    who = item.get("creator") or item.get("author") or "unknown author"
    return f"{title} by {who}, {item.get('license') or item.get('licence')}, via {item.get('source') or item.get('src')}"


def quality(item, label):
    """Spec section 6 score and section 7 skips. item: manifest row (+ width/height once re-fetched);
    label: the Gemini label row (is_ai_render, watermark, personal_data, real_photo, ...)."""
    lic = licence(item.get("licence") or item.get("license"))
    checks, skips = [], []
    if not lic["license_pass"]:
        skips.append("license_nc_nd_or_unknown")
        return 0.0, checks, skips
    score = 0.30
    checks.append("license_pass")
    if label.get("is_ai_render"):
        skips.append("ai_render")
    elif label.get("real_photo", True):
        score += 0.15
        checks.append("real_photo")
    if (item.get("author") or item.get("creator")) and (item.get("page") or item.get("source_url")):
        score += 0.15
        checks.append("attribution_present")
    else:
        skips.append("no_attribution")
    if label.get("room_type") or label.get("style") or label.get("materials"):
        score += 0.10
        checks.append("dimensions_or_tags")
    if any(label.get(k) for k in ("materials", "roof_material", "wall", "colors", "window")):
        score += 0.10
        checks.append("specific_detail")
    if not label.get("is_ai_render"):
        score += 0.10
        checks.append("no_ai_artifacts")
    if item.get("page") or item.get("source_url"):
        score += 0.10
        checks.append("source_verifiable")
    if label.get("watermark"):
        skips.append("watermark")
    if label.get("personal_data"):
        skips.append("personal_data")
    w, h = item.get("width"), item.get("height")
    if w and h and max(w, h) < MIN_LONG_EDGE:
        skips.append("low_res")
    if item.get("duplicate_of"):
        skips.append("duplicate")
    if score < KEEP:
        skips.append("low_quality_score")
    return round(score, 2), checks, skips


if __name__ == "__main__":
    assert licence("CC BY-SA 2.0 fr")["license_url"] == "https://creativecommons.org/licenses/by-sa/2.0/"
    assert licence("Attribution-NonCommercial")["research_only"]
    print("ok")
