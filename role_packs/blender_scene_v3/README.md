# Blender scene builder, version 3

The same job as [blender_scene_v1](../blender_scene_v1/README.md) and [v2](../blender_scene_v2/README.md), asked in clearer words. What a
pass means, the 8 skills and the comparison with other tests are in the README of v1; where the 12 own scenes come from is in the one of v2.

**Why a third version:** v2 ended with NO PICK: the best model, Qwen3.8-27B, passed 27 of 60 and the floor is 30. After the run a flaw
turned up. 25 questions said things like "0.3 in diameter", and that model read it as 0.3 inch in four of them, which cost it 2 or 3
passes (section 59.R of `NOTES_PIPELINE_HARNESS.md`). That result stands. This is a new set, not a new score for the old one.

| | v2 | v3 |
| --- | --- | --- |
| A length in the text | 0.3 in diameter and 7.4 high | with diameter 0.3 m and height 7.4 m |
| 48 generated items, g01 to g48 | the ones of v1 | the same scenes, all with new numbers |
| 12 own items, r01 to r12 | | the same scenes and answers, only the wording changed |
| Smoke run | r01, r09, r12 | g02 and g40 (read as inches in v2) and r12 |

Coordinates such as "x 1.5, y 0" have no unit in the text; the instruction says that everything is in metres.

**Same as v2:** the checker (`check.py` loads the one of v1), the instruction, the settings, the five models, the floor of 30, the ceiling
of 54 and the decision rule.

**New model:** [BlenderLLM](https://huggingface.co/FreedomIntelligence/BlenderLLM) (Apache-2.0, build Q4_K_M from
[mradermacher](https://huggingface.co/mradermacher/BlenderLLM-GGUF)). It is qwen2.5-coder:7b trained to write Blender scripts, and it raised
that model's CADBench score from 0.353 to 0.748 ([paper](https://arxiv.org/abs/2412.14203)). It gets the same message as the others, so it has
to answer with data too. An answer with code fails. With it the Holm correction is over 5 challengers instead of 4.

**Limits, known before the run:** the set was made after seeing the v2 result, and its best model was close to the floor there. So the
generated items got new numbers instead of being asked again, and nothing was made easier on purpose. The 12 own items were seen by
these models in v2 in the old wording. **This is the last version made to settle this question:** if no model reaches the floor, the
role ends with NO PICK.

**Audit, before the freeze (2026-12-28):**

- Every question and its key come from the same variables, and one function writes the units. A script found no length without a unit.
- All 60 worked answers pass, and all 120 near misses fail. The own items have the same keys as in v2.
- Two fresh Claude Sonnets answered 30 questions each from the text alone, without the key: 60 of 60 pass. Asked to look for wording
  that can be misread, they found none that changes an answer.
- Not repeated from v1 and v2: building the worked answers in Blender, and the second review of the checker, which has not changed.

**Audit, after the run:** as in v1: at least 20 passed and 20 failed real replies, verdict and model hidden, judged from pictures. Agreement
needed: 38 of 40. Do this before the registry entry.

**Frozen:** 2026-12-28, section 60 of `NOTES_PIPELINE_HARNESS.md`. The result goes in section 60.R, not here.
