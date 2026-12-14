# Image + open dataset

This is built to `Nestora-Image-Dataset-Spec.md`. Photos and data live outside git: photos in `../nestora-photos/`, built files in `data/images/`, `data/floorplans/` and `data/research_only/`. Only this README and `image_scorecard.md` (counts only) are committed. The Reddit spec was dropped (see the scorecard).

## How to run
1. **Collect photos.** Exteriors per style:
   ```
   python scripts/collect_house_photos.py [--styles ...]
   ```
   Interiors and materials:
   ```
   python scripts/collect_house_photos.py --kind interior|material
   ```
   Only CC0, PD, CC BY and CC BY-SA from Openverse and Wikimedia Commons are kept, with author, licence and page per photo.
2. **Label.** Uses Gemini through the agy CLI, read-only.
   ```
   python scripts/label_house_photos.py [--kind interior|material]
   python scripts/label_house_photos.py --flags
   ```
   The `--flags` run adds the AI-render, watermark and personal-data flags to photos labelled before those flags existed. It needs `agy` to be signed in.
3. **Build images.**
   ```
   python scripts/build_image_dataset.py
   ```
   This applies the licence and quality filters (`scripts/dataset_filters.py`), re-fetches the kept photos at 1024 px, and writes `images_filtered.jsonl`, `skipped_reasons.json` and the `train_{taste,color,material,render_negative}.jsonl` splits.
4. **Floor plans.**
   ```
   python scripts/fetch_floorplans.py
   ```
   This downloads the licensed datasets, maps the cleaned plans (`data/{resplan,swiss,msd,mlstruct}`) to the spec's schema, and writes `train_{layout,furniture,3d}.jsonl`.
5. **QA and scorecard.**
   ```
   python scripts/qa_dataset.py
   ```
   This writes `docs/data/image_scorecard.md`. The QA is done by the model (Gemini re-labels samples blind), not by a human.

**Monthly refresh:** re-run steps 1 to 5. Every step resumes and skips what it already has.

## Licences

| Source | Licence | Use |
|---|---|---|
| Wikimedia Commons, Openverse photos | CC0, PD, CC BY, CC BY-SA, per photo | taste, color, material, exterior |
| Plain "Attribution" or anything unrecognised | unknown | not used |
| ResPlan | CC BY 4.0 (annotations; the underlying listings are not licensed by the authors) | layout |
| Swiss Dwellings, MSD | CC BY 4.0 | layout |
| MLSTRUCT-FP | MIT | layout |
| ProcTHOR-10K | Apache-2.0 | 3d, furniture |
| synthetic-bedroom-layouts | CC BY 4.0 (layouts only, no meshes) | furniture |
| synthetic-floorplans-furnished-qa | CC BY 4.0 | layout |
| CubiCasa5K | CC BY-NC-SA 4.0 | RESEARCH_ONLY |
| AntPlan | CC BY-NC 4.0 | RESEARCH_ONLY |
| M3DLayout | CC BY-NC 4.0 | RESEARCH_ONLY |
| Nestora's own renders | own work | render_negative only |

## Rules kept from the spec
- Every kept row has a licence, licence URL, attribution, source, `use_for` and `never_for`. `never_for` always includes `structure_numbers`, `code` and `exact_cost`.
- NC, ND and unknown licences never reach a production split.
- AI renders go only to `render_negative`.
- No item is in more than 2 splits.
- Photos showing personal data, a watermark, or under 800 px on the long edge are skipped.
- **Takedown:** if a source removes an image, delete it from `../nestora-photos/` and re-run the build within 7 days.
