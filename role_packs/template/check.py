"""TODO: one sentence, what a pass means in this role.

The runner calls two functions. `accepted` is whatever the item has under that name, so it can be a list of answers, a
number with a tolerance, or the fields a JSON reply must have.
- passes(answer, accepted) -> bool: the score.
- verbose(answer, accepted) -> bool: information only, a failed answer that holds a right one inside extra text. Many of
  these mean the prompt or the checker is wrong, not the model.

vqa_check is the ready-made checker for short answers: exact match after clean-up. Keep it if it fits, or write both
functions here: standard library only, no model calls, same input same result, and an empty answer never passes.
"""
from vqa_check import passes, verbose  # noqa: F401
