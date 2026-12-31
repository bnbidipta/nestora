# Image + open dataset scorecard

QA: not run (--no-model).

| | images | floor plans |
|---|---|---|
| Fetched | 30204 | 0 cleaned + 0 downloaded datasets |
| Kept | 3542 (3518 photos, 24 own renders) | 0 |
| Skipped | 26682 | - |

Skipped reasons: not_labelled 17797, not_a_home 8885

| Check | Result | Target |
|---|---|---|
| Model agreement on 200 kept | - | >= 90% |
| Licence leak (all kept + 50 skipped) | 0 PASS | 0 |
| AI leak on 50 kept | - | <= 5% |
| Personal-data patterns in kept text | 0 PASS | 0 |

Splits: train_taste 3518, train_color 0, train_material 0, train_render_negative 24, train_layout 0, train_furniture 0, train_3d 0

Image sources: commons 1814, openverse 1704, nestora_render 24
Floor-plan sources: 
Top styles: english_cottage 639, craftsman 304, spanish_colonial 298, georgian 274, prairie 206, mid_century_modern 170, thai_traditional 138, japanese 134
Top materials: wood_cladding 1151, plaster_paint 1085, exposed_brick 895, slate 736, clay_barrel 731, stone_cladding 579, wood_shingle 428, textured_stucco 365

Downloaded datasets:

MISSING:
- Reddit: dropped. Reddit's Responsible Builder Policy needs approval for API access, a contract for commercial use, and written permission for AI training.
- Unsplash Lite: internal-use-only terms (no redistribution, indemnity); not used.
- Mumbai-specific interiors with an open licence are scarce; a local shoot or partner would fill it.
- ResPlan: CC BY 4.0 covers the annotations; the authors do not claim rights over the underlying listing layouts.

RESEARCH_ONLY (never in a production split): CubiCasa5K (CC BY-NC-SA 4.0), AntPlan (CC BY-NC 4.0), M3DLayout (CC BY-NC 4.0, layout JSON only).
