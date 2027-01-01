# Blender scene builder, version 2

The 48 generated items of [blender_scene_v1](../blender_scene_v1/README.md), byte for byte the same, plus 12 items taken from the
user's own Blender scenes. The job, what a pass means, the 8 skills and the comparison with other tests are in that README. This set
replaces a full run of v1: v1 has only had its smoke run, and one run of v2 answers both (user decision 2026-12-28).

**The 12 own items** have skill `own` and ids `r01` to `r12`, so the report counts them apart from the generated ones. Each is a
scene the user built, simplified: sizes rounded, anything lying or turned made an upright shape, small parts left out.

| Items | From | What the model must build |
| --- | --- | --- |
| r01, r03, r09, r12 | a foggy street at night | post and mailbox; street lamp; change a given street; a whole street, 12 objects |
| r02, r08, r10 | a space station | three stacked parts; eight modules that touch; a truss with eight solar wings |
| r05, r07 | a tank test | a shooting target; a tank |
| r04, r06, r11 | a canal town | a two-storey house; a boat with a sunshade; a five-storey pagoda |

The street follows a real place. Its name is not in the items and stays out.

**Same as v1:** the checker (`check.py` loads the one of v1), the instruction, the settings and the five models. To look at a reply, use
`to_blender.py` of v1. **Different:** the floor is 30 (half of 60), the ceiling is 54, and the smoke run asks r01, r09 and r12.

**Audit of the own items, before the freeze (2026-12-28):** the 48 generated ones were audited for v1.

- A fresh Claude Sonnet answered all 12 from the question sheet alone, without seeing the key. All 12 passed the checker.
- All 12 worked answers were built in Blender 4.4. The bounding boxes of all 76 objects match what `check.py` reads.
- A Claude Opus review worked out all 12 keys from the text and found none wrong. It tried 8,401 changed scenes; the wrong ones that
  passed were all invented colours. Only r09 ("change nothing else") forbids those, so its road and house now have a colour that is checked.
- Unclear sentences that either helper named were reworded in r04, r07, r09, r11 and r12, such as a pole whose shape was not stated. No
  size or position changed. A second fresh Sonnet answered these five blind, and all five passed.
- Known: r01 is close to copying numbers, and its post and mailbox come back in r09 and r12.

**Audit, after the run:** as in v1: at least 20 passed and 20 failed real replies, verdict and model hidden, judged from pictures. Agreement
needed: 38 of 40. Do this before the registry entry.

**Frozen:** 2026-12-28, section 59 of `NOTES_PIPELINE_HARNESS.md`. The result goes in section 59.R, not here.
