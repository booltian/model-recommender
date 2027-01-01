# Blender scene builder

**The job:** the model gets a written brief ("a table 1.6 wide, four legs flush with its corners, a vase in the middle") and
returns the scene as data: a list of boxes, cylinders, spheres and cones with a size, a location and a colour.
`to_blender.py` builds that scene in Blender. The model never writes Blender code.

**A pass means:** the reply is one valid scene with exactly the asked objects, nothing below the floor, no overlapping
bounding boxes, and every size and position from the brief right to within 2 mm.

**A pass does not mean:** that the model can design a good-looking scene, write `bpy` code, model real meshes, turn objects,
or light and render. The briefs say exactly what is wanted. The models answer at once, with thinking off.

**Items:** 48 generated, 8 skills with 6 steps each. Later steps have more objects (up to 13) or more arithmetic, so the
passes per skill show where a model stops. There are no real items: scenes from the user's own
projects come in a later version (user decision 2026-12-28).

| Skill | What it needs | Step 1 | Step 6 |
| --- | --- | --- | --- |
| direct | Put given numbers in the right fields | one box | 12 boxes given by their edges in cm |
| stacking | Add up heights | vase on a table | a tower of 12 parts |
| spacing | Rows, gaps, grids | three trees | 12 columns on a slab |
| furniture | Work out parts from the whole | a stool | a desk with a computer |
| mirror | Matching left and right halves | two speakers | a castle |
| fit | Find free places; many answers are right | three things in a room | nine jars on one shelf |
| circle | Angles around a point | four candles | a spiral staircase |
| edit | Change a given scene, keep the rest | move a vase | turn a whole room |

**Audit, before the freeze (2026-12-28):**

- A fresh Claude Sonnet answered all 48 from the question sheet alone, without seeing the key. All 48 passed the checker.
- All 48 worked answers were built in Blender 4.4. The bounding boxes of all 318 objects match what `check.py` reads.
- A Claude Opus review tried to fool the checker. It found that the first tolerance, 1 cm, let wrong arithmetic through (a
  bookcase divided without its boards). The tolerance is now 2 mm, the brief asks for millimetres, and the tops of the
  stacks are checked. It recomputed all 48 keys and found none wrong.
- Moving or resizing any single object of a worked answer by 3 cm, or changing its shape or asked colour, makes it fail,
  except where the brief leaves the place open.

**Audit, after the run:** this checker does more than compare answers, so take at least 20 passed and 20 failed real replies,
hide the verdict and the model, and judge the pictures from `to_blender.py`. Agreement needed: 38 of 40. Do this before the
registry entry.

**Frozen:** 2026-12-28, section 58 of `NOTES_PIPELINE_HARNESS.md`. The result goes in section 58.R, not here.

## What other tests found (read 2026-12-28)

Only results for models of a size this PC can run (16 GB), and what they mean for this role.

| Test | The model writes | Judged by | Small models | Best models in the same test |
| --- | --- | --- | --- | --- |
| [CADBench](https://arxiv.org/abs/2412.14203) (2024) | Blender Python | GPT-4o, from pictures and code | No picture at all: Qwen2.5-Coder-7B 31-37% of prompts, Llama 3.1 8B 66-76%, Mistral 7B 93-97% | o1-preview 16-18% |
| [BlenderGym](https://arxiv.org/abs/2504.01786) (2025) | Changes to a Blender script | Difference from a goal picture | Qwen2-VL-7B and InternVL2-8B: no working script in over 75% of geometry and material tasks | GPT-4o finished every task type, still well behind people |
| [bpy-drift-bench](https://github.com/Rustam335/bpy-drift-bench) (2026) | Blender Python for one version | Running it in that version | None tested | 61% (gpt-oss-120b) to 95% (GPT-5.5) run |
| [FloorplanQA](https://arxiv.org/abs/2507.07644) (2025) | Answers about a room given as data | Exact, 2% tolerance | Devstral Small 30% right overall: distances 56-62%, moving things 10-25%, largest free box 0.5-4.5%. gpt-oss-20b, thinking, 60% | gpt-oss-120b 75% |

Six Blender projects that run on Ollama (qwen2.5-coder 3b to 32b, qwen3.5:9b and others) were read too. None publishes a
pass rate, and two of them patch the code that small models get wrong.

What this pack takes from it:

- **Code is the first limit.** Small models often fail before the scene matters, and Blender's Python changes between
  versions. So the model writes data and one fixed script does the building.
- **Space is the second limit.** Distances mostly work; moving things and finding free room mostly don't. `fit` and `edit`
  test that directly.
- **Nobody measured this.** No published pass rate was found for 4 to 14B models that describe a scene as data. The numbers
  above can't be compared one to one with this pack: other tasks, other judges, often full-size models without 4-bit
  compression.
- **One shared model.** `qwen2.5-coder:7b` is in the run because CADBench tested it. If it fails here for other reasons than
  invalid output, writing data instead of code took the first limit away.
