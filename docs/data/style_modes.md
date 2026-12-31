# Style: plain LoRA vs reference photos

Same gate for both: SigLIP style lift / vision-model lift over the plain render, building and windows kept.
Reference photos change the windows, which the live photo step repairs (exact window mask + LaMa), so their
lift is the number to compare. An edit LoRA (trained on flattened photo -> photo) was tried on Georgian:
110 min of training, no lift; dropped.

Passing styles: LoRA 8, reference photos 0.

| Style | LoRA | Reference photos |
|---|---|---|
| art_deco | fail +0.01/+0.00 (windows changed) | fail +0.00/+0.33 (windows changed) |
| bauhaus | pass +0.22/+0.00 (windows changed) | fail +0.66/+0.00 (windows changed) |
| bengali_traditional | fail +0.00/+0.00 (windows changed) | fail +0.00/+0.33 (windows changed) |
| cape_cod | fail +0.00/+0.00 (windows changed) | fail +0.00/+0.00 (windows changed) |
| chettinad | - | fail +0.00/+0.00 (windows changed) |
| contemporary | fail +0.04/+0.00 (windows changed) | fail +0.07/+0.33 (windows changed) |
| craftsman | pass +0.43/+0.00 (windows changed) | fail +0.50/+0.33 (windows changed) |
| eco_passive | fail +0.00/+0.00 (windows changed) | fail +0.01/+0.00 (windows changed) |
| english_cottage | pass +0.30/+0.00 (windows changed) | fail +0.72/+1.00 (windows changed) |
| farmhouse | fail +0.00/+0.00 (windows changed) | fail +0.00/+0.00 (windows changed) |
| french_provincial | fail +0.01/+0.00 (windows changed) | fail +0.68/+0.00 (windows changed) |
| georgian | fail +0.00/+0.00 (windows changed) | fail +0.00/+0.00 (windows changed) |
| goan_portuguese | - | fail +0.00/+0.00 (windows changed) |
| greek_cycladic | pass +0.57/+0.00 (windows changed) | fail +0.00/+0.33 (windows changed) |
| indian_contemporary | pass +0.38/+0.00 (windows changed) | fail +0.04/+0.67 (windows changed) |
| japanese | pass +0.84/+0.00 (windows changed) | fail +0.36/+1.00 (windows changed) |
| kerala_nalukettu | fail +0.00/+0.00 (windows changed) | fail +0.20/+0.00 (windows changed) |
| konkan | fail +0.00/+0.00 (windows changed) | fail +0.00/+0.00 (windows changed) |
| korean_hanok | pass +0.91/+0.00 (windows changed) | fail +0.88/+1.00 (windows changed) |
| mediterranean | pass +0.54/+0.00 (windows changed) | fail +0.10/+0.67 (windows changed) |
| mid_century_modern | fail +0.00/+0.00 (windows changed) | fail +0.00/+0.00 (windows changed) |
| persian | - | fail +0.00/+0.00 (windows changed) |
| prairie | fail +0.07/+0.00 (windows changed) | fail +0.00/+0.00 (windows changed) |
| pueblo | fail +0.00/+0.00 (windows changed) | fail +0.29/+1.00 (windows changed) |
| ranch | fail +0.00/+0.00 (windows changed) | fail +0.00/+0.00 (windows changed) |
| scandinavian | fail +0.00/+0.00 (windows changed) | fail +0.00/+0.00 (windows changed) |
| spanish_colonial | fail +0.04/+0.00 (windows changed) | fail +0.03/+0.67 (windows changed) |
| thai_traditional | fail +0.01/+0.00 (windows changed) | fail -0.00/+0.00 (windows changed) |
