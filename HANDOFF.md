# Nestora backend engineering handoff

**For Bidipta Nandan**

**Reviewed** December 1, 2026

**Baseline** `bnbidipta/nestora` at `63dd79de4c787b8b06f96271c295792530cfb9ae`. The local checkout and GitHub `master` matched when this handoff was written. [Reviewed commit](https://github.com/bnbidipta/nestora/commit/63dd79de4c787b8b06f96271c295792530cfb9ae)

## Goal

Nestora should generate homes people are excited to live in and show whether each design meets the household’s requirements and the rules that actually apply to the site. A family should be able to compare two viable homes that live differently. An architect or engineer should be able to inspect a specific revision, find the geometry that supports each result, and see what still requires survey data, professional analysis or approval.

Start with one surveyed, single-frontage, rectangular plot under BMC jurisdiction and one detached ground-plus-one home. Use a known workable design for that site to distinguish what Nestora cannot represent, what it fails to verify, and what its search fails to find. The higher-value pilot includes a ground-floor elder bedroom and bath, a real pedestrian route, and at least one car. Keep the Bengaluru comparisons as regression inputs for the current model and as design references.

## Start here

1. **Make success truthful.** Preserve the submitted brief, check the actual candidate against its required items, and stop treating an empty search as proof the site cannot work. Add the regressions in [PR 1](#pr-1--preserve-the-brief-and-report-search-results-accurately).
2. **Prove one measured parking and entry arrangement.** Correct the contradictory bay dimensions and cap. Then use a surveyed local fixture to prove the approach, pedestrian path and elder route together. [PR 2](#pr-2--model-parking-and-entry-as-site-geometry)
3. **Make geometry checkable before expanding the rule set.** Add explicit openings and levels to the House Twin. Use those facts to check movement, ventilation and applicability. [PR 3](#pr-3--put-openings-stairs-and-rule-evidence-in-the-house-twin)
4. **Add architectural choice and engineering proof in successive passes.** Compare two designs on the same site, then require coordinated structure, electrical, plumbing and life-safety evidence against the same revision. [PR 4](#pr-4--generate-two-architecturally-different-homes) · [PR 5](#pr-5--add-coordinated-engineering-and-release-gates)

## Current state and evidence

### What works today

- `Brief`, the rectangular generator, the CP-SAT solver, and the precomputed library already form a useful proposal pipeline. Reuse those entry points. The library checks basic reachability during adaptation, and solver candidates can carry `opens_to` hints. The Judge supplies useful early checks for overlap, room sizes and some envelope constraints. [Option orchestration](https://github.com/bnbidipta/nestora/blob/63dd79d/backend/app/services/orchestrator.py#L82) · [Library adaptation](https://github.com/bnbidipta/nestora/blob/63dd79d/backend/app/services/library.py#L73)
- The House Twin is the shared persistence format across the plan, cost, engineering diagrams and export. The existing-plan importer can already represent polygons and individual doors in its input. Its output is stored as metadata and does not participate in generation or validation. That is a useful source of fixture data once a plan has been manually checked. [House Twin](https://github.com/bnbidipta/nestora/blob/63dd79d/backend/app/models/twin.py#L160) · [Plan import contract](https://github.com/bnbidipta/nestora/blob/63dd79d/backend/app/api/design.py#L115)
- GitHub CI passed with 50 backend tests at the reviewed commit. A local full run passed 49 of 50. The failing what-if test returned HTTP 200 for adding a study, and the preview contained no study. The same test passed on an isolated rerun. A subsequent local run of `test_solver.py` and `test_plot_check.py` passed all five tests. [GitHub CI run](https://github.com/bnbidipta/nestora/actions/runs/46360752120) · [What-if test](https://github.com/bnbidipta/nestora/blob/63dd79d/backend/tests/test_api.py#L93)

### Published-plan comparison

The review ran the normal initial and background options paths on two reconstructed briefs, at seeds 0, 1 and 2. Each brief was run with hypothetical 9 m and 12 m roads against Nestora’s unverified Mumbai pack. Both published examples are in Bengaluru. Plot dimensions and orientation came from the drawings. Household details, road widths and budget were test assumptions. The reference plans show design possibilities and do not establish applicability under Mumbai rules.

| Case | Test brief | Observed result at 9 m |
|---|---|---|
| Villa Petunia | 30 × 40 ft, west-facing, G+1, 3 bedrooms, 3 baths as a reference target, 1 car, elder at ground, utility requested | All six initial options had 3 bedrooms, 3 baths and the elder bedroom at ground. All six cleared the current reachability screen. Every option switched to two-wheeler parking, and the six later options added a storey. |
| Premium Family Residence | 30 × 50 ft, north-facing, G+1, 4 bedrooms, 4 baths as a reference target, 2 cars, elder at ground, study and utility requested | Every first-wave option had a reachability flag despite passing the Judge. All six later library options cleared that screen. Three kept the requested storeys and 4 beds and baths. Those three dropped the study, utility and cars. |

Across both road settings, **48 of 48 options passed the internal Judge**, **0 of 48 offered car parking**, and **0 of 48 met the full reference program within the screening criteria**. The 12 m setting increased the pack’s recorded floor-area allowance and left the envelope unchanged. The source plans use different area definitions, so avoid comparing published built-up area directly with Nestora’s FSI area. [Villa Petunia drawing](https://img.staticmb.com/mbimages/project/1396677851758brouchure.pdf#page=9) · [Premium Family Residence concept](https://builtontrustconstruction.com/house-floor-plans?floors=g1)

For replay, both briefs used `city="mumbai"`, `floors_wanted=2`, `parking="car"`, `traditions={}`, `adults=2`, `kids=1`, `elders=1`, `laundry=True`, and `budget_inr=10_000_000`. The 30 × 40 used `facing="W"`, `bedrooms=3`, `cars=1`, and `puja="nook"`. The 30 × 50 used `facing="N"`, `bedrooms=4`, `cars=2`, `puja="room"`, and `wfh_people=1`. The current `Brief` has no bath-count input. Record that count as an external benchmark target until the field exists. Use fresh temporary storage per run, call `orchestrator.start_options` with a seed and a deferred background callback, then execute the callback and inspect both sets of candidates without changing their order.

### What was attempted and what it established

| Probe | Result | Meaning for the fix |
|---|---|---|
| Increase the test road width to 12 m | On both briefs the pack’s FSI cap increased and the envelope stayed the same. No car option appeared. | Ground-floor geometry and program are binding in addition to floor area. |
| Force a G+1 non-stilt car strategy directly through `solver.solve` | CP-SAT reported `INFEASIBLE` on floor 0 for both cases, at both road settings, during the fixed-step diagnostic. | These were proofs about the encoded model. The current fallback text does not explain its constraints. |
| Isolate the two-car rectangle and increase only the 18 m² cap in memory | The isolated rectangle became feasible. The full plan remained infeasible. | Correct the cap and the shared-frontage constraint. A cap-only patch leaves this case broken. |
| Force only the porch and living rectangle onto the same front edge after lifting the cap | Still infeasible. Their grid minimum widths are 5.4 m and 2.8 m against 6.0 m available. | The planner needs a real entry and another circulation arrangement. |
| Force a requested 15 m² optional study absent | A minimal CP-SAT model remained infeasible against the study’s 12 m² cap. | A room’s contradictory dimension constraints remain active when presence is false. |
| Recheck the 30 × 50 rapid options with `solver.reachable` | All six first-wave 9 m options had flags. All six later library options cleared the same check. | The fast candidate path needs the same validation contract. The library is a useful source of better proposals. |

On an additional deterministic brief of 30 × 40 ft with one elder and otherwise default inputs, an initial option passed the Judge while the reachability screen flagged the elder bedroom. Calling `orchestrator.choose` saved it as `ready`. This is distinct from the published-plan benchmark and makes a good fixed-seed regression. [Initial options](https://github.com/bnbidipta/nestora/blob/63dd79d/backend/app/services/orchestrator.py#L211) · [Commit status](https://github.com/bnbidipta/nestora/blob/63dd79d/backend/app/services/orchestrator.py#L369) · [Reachability](https://github.com/bnbidipta/nestora/blob/63dd79d/backend/app/services/solver.py#L426)

## Files in play

| Area | Start in | What to look for |
|---|---|---|
| Intake and API | [`models/brief.py`](https://github.com/bnbidipta/nestora/blob/63dd79d/backend/app/models/brief.py#L11), [`api/design.py`](https://github.com/bnbidipta/nestora/blob/63dd79d/backend/app/api/design.py#L149) | Brief defaults, unsupported scope, submit, options, choose, edit, what-if and DXF. |
| Program and fast proposals | [`services/generator.py`](https://github.com/bnbidipta/nestora/blob/63dd79d/backend/app/services/generator.py#L30) | Room taxonomy and caps, band minimums, parking and floor alternatives, optional room dropping. |
| Constraints and library | [`services/solver.py`](https://github.com/bnbidipta/nestora/blob/63dd79d/backend/app/services/solver.py#L39), [`services/library.py`](https://github.com/bnbidipta/nestora/blob/63dd79d/backend/app/services/library.py#L43), [`scripts/build_plan_library.py`](https://github.com/bnbidipta/nestora/blob/63dd79d/scripts/build_plan_library.py) | CP-SAT room bounds, presence, floor placement, result statuses and precomputed format. |
| Ranking and selection | [`services/orchestrator.py`](https://github.com/bnbidipta/nestora/blob/63dd79d/backend/app/services/orchestrator.py#L36), [`services/rank.py`](https://github.com/bnbidipta/nestora/blob/63dd79d/backend/app/services/rank.py#L20) | Candidate evaluation, common eligibility, option ordering and final commit. |
| Site and evidence | [`services/pack.py`](https://github.com/bnbidipta/nestora/blob/63dd79d/backend/app/services/pack.py#L17), [`mumbai.draft.json`](https://github.com/bnbidipta/nestora/blob/63dd79d/backend/app/data/packs/mumbai.draft.json), [`models/twin.py`](https://github.com/bnbidipta/nestora/blob/63dd79d/backend/app/models/twin.py) | Inputs, units, rule selection, source version and canonical geometry. |
| Engineering | [`services/derive.py`](https://github.com/bnbidipta/nestora/blob/63dd79d/backend/app/services/derive.py#L69), [`services/judge.py`](https://github.com/bnbidipta/nestora/blob/63dd79d/backend/app/services/judge.py#L54), [`engines/mep.py`](https://github.com/bnbidipta/nestora/blob/63dd79d/backend/app/services/engines/mep.py#L99) | Derivation assumptions, measured checks, constructability and service coordination. |
| Storage and sharing | [`services/repository.py`](https://github.com/bnbidipta/nestora/blob/63dd79d/backend/app/services/repository.py#L51), [`api/house.py`](https://github.com/bnbidipta/nestora/blob/63dd79d/backend/app/api/house.py#L50), [Supabase migrations](https://github.com/bnbidipta/nestora/tree/63dd79d/supabase/migrations) | Versioning, whole-twin writes, project reads and retention. |
| Verification | [`backend/tests`](https://github.com/bnbidipta/nestora/tree/63dd79d/backend/tests), [`backend/eval/run.py`](https://github.com/bnbidipta/nestora/blob/63dd79d/backend/eval/run.py), [architect review packet](https://github.com/bnbidipta/nestora/blob/63dd79d/docs/architect-review-packet.md) | Existing unit tests, production-path benchmark, local professional review. |

## Target backend flow

```mermaid
flowchart LR
    A["Confirmed brief and site evidence"] --> B["Applicable rules and search constraints"]
    B --> C["Generator, library and solver propose layouts"]
    C --> D["House Twin geometry for the candidate revision"]
    D --> E["Independent geometry and engineering checks"]
    A --> E
    B --> E
    E --> F["Rank eligible concepts"]
    E --> G["Report missing evidence or describe a trade-off"]
    F --> H["Save and review that exact revision"]
    G --> A
```

The first iteration can stay in the existing FastAPI application and Supabase database. Preserve proposal generation, rule selection, validation and ranking as distinct steps. A validator receives the confirmed site, the applicable rule and the resulting geometry or engineering evidence. For example, a window validator measures defined openings in available exterior walls. A required ratio may guide generation, but its computed target is never proof that the openings exist.

## PR 1 — Preserve the brief and report search results accurately

**Priority.** Implement this before expanding the option library or tuning aesthetic rank. The first PR can keep the current rectangular representation and use reachability as a screening check. A concept that clears this screen still needs explicit openings to prove physical access.

**Changes**

1. Trace callers of `start_options`, `choose`, `commit_edit`, `solver.solve` and `JudgeService.validate_house`. Include option replacement, background appends, mirror and resize, exterior changes, what-if, version restore and DXF in the audit. Route all decisions about brief fit through the same calculation. Preserve exploratory output for callers that use it to compare alternatives.
2. Preserve the original normalized brief. Record which inputs came from the user, which came from a default, and which came from a site document when that evidence exists. Add explicit priority only where a choice changes an outcome. Examples include storeys, bedroom count, the ground-floor elder route, car count and a dedicated study. Keep law and physical safety outside the preferences the user can waive. Extend the bath-count contract when there is a requirement to preserve.
3. After deriving each candidate, compute any differences from the brief. A requested bathroom counts only when it is attached to a usable route. A parking requirement records the number of bays and whether access was checked. A study request compares the actual room or explicitly accepted alternative with the brief. Exclude guest and rental bedrooms from the family count when the brief lists them separately. Run the same fit check again when selecting or applying an edit.
4. Carry solver outcomes from `solver.py` through `orchestrator.py`. Preserve feasible, proven infeasible under the encoded constraints, time limit or unknown, busy and internal model error. A failed floor solve proves a conflict under that model and placement. A bottom-up search that gives up after fixing a stair does not prove that every stair placement would fail. Return a specific geometric explanation only when an explicit bound or verified conflict supports it. [OR-Tools status definitions](https://developers.google.com/optimization/cp/cp_solver)
5. Keep the fast path for a validated library candidate that meets the brief. If the library returns only compromises, continue a bounded search for the requested scheme or report that search as pending. Keep car, scooter and extra-storey options distinguishable by the precise requirement each changes. Preserve the strict-tradition result through rescoring and selection. Ask for acceptance only when the family has authority to change the requirement.
6. Add a common screen using existing reachability for every eligible candidate path while explicit doors are being implemented. The screen should stop known contradictions from reaching a concept-ready state. Use the start of the route and room names in the diagnostic. Preserve the result across the fast response, appended results, selection and export.
7. For `what_if`, check the actual result before reporting the requested change. Keep the current design if the requested object is missing or the brief would change without acceptance. Bind the preview to its base revision. If the project changed first, require a new preview. Apply the preview and consume it as one operation.

**Proposed response shape**

Keep the current envelope for existing callers and add structured fields behind it. These field names are illustrative.

```json
{
  "search_status": "search_limit",
  "brief_revision_id": "brief-7",
  "options": [
    {
      "id": "candidate-4",
      "requirements": [
        {
          "id": "household.car_count",
          "priority": "required",
          "requested": 2,
          "observed": 0,
          "status": "unmet",
          "evidence": ["parking_schedule"]
        }
      ],
      "requires_acceptance": true
    }
  ]
}
```

**Acceptance tests**

- Submitted `bedrooms=4` produces an exact brief match only with four qualifying family bedrooms. An option with three plus a guest room is a compromise. Repeat for bath and car counts as those contracts are implemented.
- Every surface shows the same compromise for a scooter fallback. Selection cannot silently promote it. A valid acceptance is bound to its brief revision and candidate.
- The fixed 30 × 40 elder-room counterexample cannot be marked concept-ready. A known good layout clears the screen. Verify both the fast lane and later options.
- The 15 m² study contradiction yields the intended specific outcome. A truly optional absent study contributes no spatial restrictions. If a family marks the study as required, an incompatible size returns a conflict or a specific search outcome.
- A what-if response reports a study only when the returned geometry contains one. Cover correct apply, repeated retry, new intervening revision and a rejected apply.
- Given a compromised library result and an exact valid solver result, the latter remains reachable through the normal options endpoint. A controlled timeout fixture returns a search-limit outcome. A controlled contradiction returns an infeasibility outcome with its scope.

## PR 2 — Model parking and entry as site geometry

**Root cause for 30 × 40.** `generator._row_depths` reserves a 5.00 m porch band and a 3.15 m stair band, totaling 8.15 m against a 7.692 m envelope. The live solver is constrained separately. Its grid fits 6.0 × 7.6 m or 45.60 m². The mandatory ground-floor rectangles sum to at least 47.44 m² under its encoding.

| Encoded ground-floor item | Minimum area |
|---|---:|
| Car porch | 14.00 m² |
| Stair | 6.40 m² |
| Living | 9.48 m² |
| Kitchen | 5.48 m² |
| Elder bedroom | 9.48 m² |
| Elder bath | 2.60 m² |
| Total before circulation | **47.44 m²** |

**Root cause for 30 × 50.** `generator.program` expresses two car bays as a single minimum width of 5.4 m. `solver._rect` makes the depth at least that width, so the required area becomes 29.16 m². `generator.MAX_AREA` caps the porch at 18 m² and takes precedence over the solver’s local cap. The fast generator also checks the shared cap. Independently, the solver forces the porch and living room to the front because the car strategy adds no entrance room. Their widths sum to 8.2 m on a 6.0 m grid. [Parking program](https://github.com/bnbidipta/nestora/blob/63dd79d/backend/app/services/generator.py#L94) · [Room caps and bounds](https://github.com/bnbidipta/nestora/blob/63dd79d/backend/app/services/generator.py#L221) · [Solver bounds and front edge](https://github.com/bnbidipta/nestora/blob/63dd79d/backend/app/services/solver.py#L39)

**Changes**

1. Create one measured fixture with a known workable gate, car bay, entrance, stair and ground-floor route. Record the survey boundary, verified frontage and levels, the scope and version of the rule pack, what the reference plan proves and any permission required to use its data. Capture enough dimensions that a negative version can be made by moving a constraint or an object.
2. Give bay width and length their own axes. Keep minimum dimensions and applicable setbacks explicit. Replace the inherited interior-room cap for parking with constraints derived for the bay arrangement. Keep the entry independent from the living room so the search can place living behind it, beside it or elsewhere when the site permits.
3. Model the garage or carport as physical space with coverage classification. Model the approach and gate separately. Consider tandem or side-by-side arrangements only when the brief and local rules allow them. Keep a distinction between fitting a rectangle and having evidence that the car can get to it.
4. Keep the generator as a fast proposal path. Add only the parking arrangements needed to represent and solve the measured reference first. Update the library key, serialization and adaptation when the parking model changes so older results cannot inherit new guarantees. Use the existing offline build path once the contract and tests stabilize.
5. Add a cheap preflight for justified conflicts. The proven area and frontage bounds above can identify contradictions in the current model. Treat a modeling dead end as a model result and preserve the ability to try a different legal arrangement.

**Acceptance tests**

- A two-car bay is no longer rejected by an inherited 18 m² cap or made artificially deeper because it got wider. A separate front entry removes the forced living-front conflict when the reference layout calls for it.
- With the measured site’s constraints, represent the reference layout, independently validate it, and generate a candidate with the same required program. Run these as three tests so a failure points to the right layer.
- Moving a gate, column, wall or stair into the path fails for the correct reason. A tandem plan cannot satisfy a requirement for independent car departures.
- The 30 × 40 regression reports the proved limiting constraints if no option meets the brief. The 30 × 50 regression reaches search without the artificial cap and frontage contradictions. Both remain comparative fixtures until their site assumptions are verified.
- Stilt parking and an extra storey are explicit project changes. The elder’s route is checked from the street entrance at actual levels, including any change in plinth height.

## PR 3 — Put openings, stairs and rule evidence in the House Twin

**Why this is needed.** `solver.reachable` uses shared wall contact. `derive.build_floors` assigns window area from the required area ratio and a binary exterior flag. `pack.rules` reads setbacks by area even though the rows contain road thresholds. In the reviewed pack, the maximum FSI changes from 1.0 at 9.000 m to 2.0 at 9.001 m, and from 2.0 at 12.000 m to 2.2 at 12.001 m. The cutoffs differ from the interval language in the same draft data. `/plot-check` falls back to Mumbai for other cities. [Reachability implementation](https://github.com/bnbidipta/nestora/blob/63dd79d/backend/app/services/solver.py#L426) · [Derived openings](https://github.com/bnbidipta/nestora/blob/63dd79d/backend/app/services/derive.py#L69) · [Pack lookup](https://github.com/bnbidipta/nestora/blob/63dd79d/backend/app/services/pack.py#L32)

**Smallest geometry to add**

- **Site and levels.** Survey boundary, frontage edge and reported road width, ground and finished-floor levels, orientation and units. Add neighboring conditions where they affect openings, privacy or access. Keep a value’s source and whether it has been verified. Handle corner plots and missing surveys explicitly.
- **Rooms and walls.** Keep rectangular rooms for the first fixture. Add stable space and boundary identifiers, wall thickness and the spaces on either side. A physical wall may separate spaces even when their room polygons touch.
- **Doors and windows.** Record the host wall, opening position and dimensions, adjoining spaces or exterior, and usable clear opening. Add door swing, threshold and sill where the check depends on them. Reuse `opens_to` as a proposal hint and validate the placed opening.
- **Stairs, circulation and outdoor space.** Record stair flights, landings, level connections, rise, run and overhead clearance. Represent accessible terraces and voids as real spaces once needed in PR 4. Treat the route to sanitary rooms, vehicle paths and fire egress as separate checks against the applicable facts.

**Rule and validation contract**

1. Review the BMC rules with a local architect for the exact typology. Identify which provisions apply, what needs verification, and which conditional permissions are assumed. Tie each check to an authority, applicable clause, edition and documented input. An unsupported jurisdiction returns an explicit scope outcome, including when the API is called directly. [BMC building-proposal circulars](https://portal.mcgm.gov.in/irj/portal/anonymous/qlbucircular?guest_user=english) · [BIS National Building Code](https://www.bis.gov.in/standards/national-building-code/?lang=en) · [Maharashtra fire rules](https://mahafireservice.gov.in/fire-act.php) · [CEA electrical safety regulations](https://cea.nic.in/regulations-subcategory/ad9da247-723a-4a60-9182-fc2753458916?lang=en)
2. Persist the evaluation input revision and exact rules version. Separate base entitlement from site-dependent allowances that require confirmation or purchase. A default city, assumed soil or provisional level remains a declared assumption. Use a consistent geometry unit internally and test conversions at inputs and exports.
3. Keep rule results machine-readable. Store the affected element, the measurement, the requirement, the rule source and whether evidence was available. Use pass, fail, unknown and not applicable with a reason. Preserve human review and authority approval as separate, revision-specific records.
4. Generate routes through actual portals. Ground-floor elder access means a route from street entry to the elder bedroom and bathroom with no unaccounted change in level, measured clear widths and a usable door arrangement. Guest WC access must not require walking through a private bedroom. Check ventilation against the real opening, host wall and exposure rather than an assigned area.

**Acceptance tests**

- Boundary fixtures around every verified interval exercise values below, at and above the cutoff. Same plot area with different road or frontage inputs can select different rules where the source says it should.
- A valid door connects two rooms. Removing the door or blocking its clear opening changes the result even though the rectangles still touch.
- A stair box with no verified landing or headroom stays unknown. Adding an intersecting beam fails the relevant spatial check when both elements are modeled.
- A room with an adequate numerical window target and insufficient wall length fails to demonstrate compliant opening geometry. A legal-sized opening looking into an unsupported boundary condition stays unknown until that condition is resolved.
- Rules from an unsupported city are never applied as Mumbai by substitution. Verification from an older revision is invalidated by a site or geometry change.

## PR 4 — Generate two architecturally different homes

The generator maps courtyard to `None` when creating arrangements and the solver models the floor as one rectangle substantially filled by rooms. Derivation gives the floor a uniform clear height. The ranker uses the absence of a dining room as an open-plan feature and unused floor-envelope area as a terrace proxy. In the fixed 30 × 40 run at 9 m, all 15 fast candidates received the open-plan feature despite the submitted closed-kitchen brief. The evaluation’s diversity metric counts moved room rectangles, including mirrors. These measures help with proposal heuristics and do not establish that the family experiences a different house. [Template mapping](https://github.com/bnbidipta/nestora/blob/63dd79d/backend/app/services/generator.py#L55) · [Solver footprints](https://github.com/bnbidipta/nestora/blob/63dd79d/backend/app/services/solver.py#L181) · [Ranker](https://github.com/bnbidipta/nestora/blob/63dd79d/backend/app/services/rank.py#L20) · [Diversity metric](https://github.com/bnbidipta/nestora/blob/63dd79d/backend/eval/run.py#L22)

1. Co-author two design strategies for the same fixture with a local architect. Start with a layout arranged around a shaded outdoor room and a layout organized for intergenerational privacy. Specify the daily activities each serves and the trade-off it takes on.
2. Extend the shared geometry for the specific spatial feature being tested. A double-height void or courtyard needs a defined area, floors it crosses, openings onto it and how occupants access or see it. An accessible terrace needs usable dimensions, a connection and the relevant structure, drainage and safety evidence.
3. Keep learning in proposal and preference ranking. Move aesthetic and lifestyle scoring after hard eligibility. Use actual door connections and daylight exposure, and distinguish a closed kitchen from a genuinely connected living and dining space. Keep building design and roof-view rendering derived from the same site and volume decisions.
4. Deduplicate mirrors and roof-only variations when measuring lifestyle diversity. Supply anonymized drawings and sections to architects. Ask families to explain what they would do differently in each option. Record verdicts and the concrete spatial evidence behind them.

**Acceptance.** One surveyed brief yields two materially different options that both satisfy the same required program. The two options differ in how people use the home. Each has a plan and section that explain the site response. Aishi Residence is a reference for how a park view and a skylit void can organize a design on a small plot. [Aishi project and drawings](https://aaikyaarchitects.com/project/aishi/)

## PR 5 — Add coordinated engineering and release gates

### Discipline evidence

| Discipline | Current baseline | Required before claiming the corresponding check passes |
|---|---|---|
| Architecture and life safety | Room rectangles, preliminary opening dimensions, broad checks and assumed stair geometry | Actual clear openings, stairs, levels, route distances and applicable life-safety constraints. Model any material effect of shafts, landings, enclosure or fire separation for the verified scope. |
| Structure | Preliminary grid and member sizing with assumed load, soil and safety factor | Real load paths, member positions and design inputs, including site and soil evidence where relevant. Attach independently reviewed design analysis. Any future-floor claim requires its own evidence. |
| Electrical | Point counts, estimated demand and drawn routes. A constant is compared with a separation threshold. | Circuit and load schedule, relevant protection and earthing evidence, and measured clearances against coordinated geometry. Keep professional design and commissioning evidence distinct. |
| Plumbing | Schematic pipe routes, nominal slopes and a sewer point inferred from the road. Pump head is derived from the check’s own estimate. | Verified utility location and level, route elevations, fall, clearance, venting and maintenance access as applicable. Keep actual records for drainage and water connections. |
| Cost | Thumb-rule quantities, regional draft rates, and GST exclusions | Measured quantities with rate provenance, scope and exclusions. Include conditional entitlements and costs when applicable. Test the range against an independent estimate for the same revision and scope. |

The shared coordination pass should identify conflicts that discipline-specific checks miss. Examples are a beam crossing required stair headroom, a shaft conflicting with a column, a drain without sufficient fall to the site connection, or electrical equipment occupying a restricted wet location. Use the approved CIDCO row-house sheet as an example of the evidence a professional expects in schedules, sections and services drawings. Its project conditions are specific to Wardoli. [Current structural and MEP derivation](https://github.com/bnbidipta/nestora/blob/63dd79d/backend/app/services/derive.py#L112) · [Judge checks](https://github.com/bnbidipta/nestora/blob/63dd79d/backend/app/services/judge.py#L201) · [CIDCO drawing](https://cidco.maharashtra.gov.in/Upload/20250706172015670.pdf#page=2)

### Persistence, privacy and job lifecycle

- Tie every candidate, cached result, export, status and professional review to an immutable design revision and rule version. A result may advance the active design only when its base revision still matches. Keep previous revisions available for restore with their original evidence.
- Supabase persistence currently reads the old house, inserts its version and patches the active row through separate calls. Use one transactional revision check with the version insertion. A zero-row compare must be handled as a conflict or as an idempotent retry of the same operation. Exercise two concurrent writers, an interrupted update and an old background result. [Repository implementation](https://github.com/bnbidipta/nestora/blob/63dd79d/backend/app/services/repository.py#L78)
- Make project reads private before storing real surveys or addresses. A share or vote link receives the smallest intentionally exposed representation. Preserve the ability for existing owners to recover their drafts and define how pre-existing links are handled. Test export and associated object retention alongside project deletion. [House read and delete](https://github.com/bnbidipta/nestora/blob/63dd79d/backend/app/api/house.py#L50)
- Record generation progress and terminal status by revision. Apply retry rules to expensive operations, keep completed early drafts, and prevent job completion from overwriting a newer brief or design. Start with the existing database and worker where sufficient. Add infrastructure when restart, load or latency tests establish the need. [Background option updates](https://github.com/bnbidipta/nestora/blob/63dd79d/backend/app/services/orchestrator.py#L266)
- Restrict the claims made by the export. A concept can include pending calculations, but its document must identify the revision, date, site inputs, checked scope and remaining review. Keep professional verification and approval explicit. Gate public compliance claims on local professional evidence.

## Regression and release checklist

| Test layer | Required coverage |
|---|---|
| Unit and geometry | The exact cap and width conflicts, room presence, axis-specific bay limits, distinct CP-SAT outcomes, FSI boundaries, portal geometry, level changes and scope rejection. |
| API and data | Closed-loop submit → options → choose → edit → export. Verify exact match versus accepted changes, immutability of briefs, what-if postconditions, version restore and stale worker results. Use isolated test storage and staging fixtures for database tests. |
| Published-plan benchmarks | Replay both existing test briefs through the production entry points and report where they fail. Keep missing and timed-out cases in the denominator, and retain per-candidate deltas. |
| Local reference set | Add known workable and deliberately broken variants for parking access, elder route, opening fit, stair clearance, ventilation, drainage fall and clashes. Arrange independent review of the site evidence and reference plans. |
| Architectural quality | On the surveyed pilot site, reviewers compare anonymized plans and sections. Measure materially distinct layouts and the trade-offs families can identify. Use a holdout set by project and site when the pilot expands. |
| Release | Require the relevant CI and database checks before rollout. Hold a reproducible plan, enough negative cases to catch overclaiming, and direct professional evidence for whatever the release claims. |

Record at least **complete eligible brief rate**, **false success count**, **search-limit rate**, **time to first eligible concept**, **number of materially different eligible options**, and **professional acceptance on a held-out fixture set**. A false success is any candidate promoted with a failed applicable hard check, an unaccepted change to the brief, or required proof missing for the status displayed. Target zero false successes on the release fixtures. Calibrate coverage and performance targets against the first local reference set. The existing synthetic metrics remain useful for regression comparisons within their original scope.

### Local verification

The backend CI uses Python 3.12. Run from the repo root in an isolated environment. The following PowerShell example passes no production credentials to the tests. The version check and all assertions should be recorded with the commit when repeating a benchmark.

```powershell
py -3.12 -m venv .venv
$python = ".\.venv\Scripts\python.exe"
& $python -m pip install -r backend/requirements-dev.txt pillow
foreach ($name in @("RENDER", "SUPABASE_URL", "SUPABASE_ANON_KEY",
    "SUPABASE_SERVICE_ROLE_KEY", "GROQ_API_KEY", "SENTRY_DSN",
    "PHOTO_GPU_URL", "NESTORA_STORAGE_DIR")) {
    [Environment]::SetEnvironmentVariable($name, $null, "Process")
}
$env:NESTORA_RATE_LIMIT = "off"
& $python -m pytest backend/tests/test_solver.py backend/tests/test_plot_check.py -q
& $python -m pytest backend/tests -q
```

In a standalone local probe, set `NESTORA_STORAGE_DIR` to a newly created temporary directory **before importing the repository or app**. The test suite already does this through `backend/tests/conftest.py` when no storage path is set. Capture which runtime and model path produced each result. CP-SAT can return different valid solutions across timing and worker conditions, so assert invariants and fix the seed for diagnostic fixtures. Avoid depending on the coordinates of whichever candidate happened to rank first.

To reproduce the isolated two-car conflict with a minimal regression, obtain `porch` from `generator.program` for the 30 × 50 brief, then pass it to `solver._rect` under the production bounds and solve. Assert that the current model reports `INFEASIBLE`. In the fixed model, expect the isolated bay to fit when its verified dimensions permit it. Add the frontage constraint on the living room as a separate fixture so changing the bay cap cannot hide the second bug. For the optional study, force presence false on a 15 m² request and confirm the absent object introduces no conflicting dimensions in the fixed model.

## Decisions needed from the project team

- **Pilot reference.** Select a surveyed BMC site and confirm permission to use its drawings for evaluation. Obtain a local architect’s review of the constraints and a known workable design.
- **Release claims.** Agree which kinds of concept evidence are required now and which structural, electrical, plumbing and life-safety claims need professional review before release.
- **Requirements.** Decide how the family marks priorities and what counts as an accepted trade-off. Keep all applicable safety and regulatory constraints mandatory.
- **Review ownership.** Assign owners for planning and architecture, structure, electrical and plumbing, cost, and backend release. Each role signs off against the exact design and rule revision it reviewed.

This review changed no product code. The numerical findings establish properties of the reviewed model and its test inputs. Actual site conditions, applicable clauses, professional sign-off and construction readiness remain open.
