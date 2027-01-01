"""role_packs/blender_scene_v1/check.py: what counts as a scene, and the rules every item shares. No model calls."""
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "experiments"))
import role_pack as rp  # noqa: E402

PACK = ROOT / "role_packs" / "blender_scene_v1"
check = rp.load_check(PACK)
ACCEPTED = {"names": ["table", "cup"], "checks": [["on", "table", "cup"], ["color", "grey", "cup"]]}


def scene(**changes) -> str:
    """A cup on a table; changes: name=dict of fields to replace, or name=None to leave the object out."""
    objects = {"table": {"shape": "box", "size": [1, 1, 0.5], "location": [0, 0, 0.25]},
               "cup": {"shape": "cylinder", "size": [0.1, 0.1, 0.1], "location": [0.2, 0, 0.55], "color": "gray"}}
    for name, fields in changes.items():
        objects[name] = None if fields is None else {**objects.get(name, {}), **fields}
    return json.dumps({"objects": [{"name": n, **o} for n, o in objects.items() if o]})


class TestSceneCheck(unittest.TestCase):
    def test_a_right_scene_passes_alone_or_in_a_fence(self):
        for reply in (scene(), f"```json\n{scene()}\n```", f"```\n{scene()}\n```\n", f"``` json\n{scene()}```", scene(cup={"shape": "Cylinder"}),
                      json.dumps(json.loads(scene()), indent=2)):
            self.assertEqual(check.why(reply, ACCEPTED), "")

    def test_extra_text_fails_and_counts_as_verbose(self):
        reply = f"Here is the scene:\n{scene()}\nEnjoy!"
        self.assertFalse(check.passes(reply, ACCEPTED))
        self.assertTrue(check.verbose(reply, ACCEPTED))
        self.assertFalse(check.verbose(scene(), ACCEPTED))

    def test_rules_every_item_shares(self):
        for reply, reason in ((scene(cup=None), "names: missing ['cup']"),
                              (scene(plate={"shape": "box", "size": [1, 1, 1], "location": [5, 5, 5]}), "extra ['plate']"),
                              (scene(table={"location": [0, 0, 0.2]}), "below the floor: table"),
                              (scene(cup={"location": [0.2, 0, 0.5]}), "overlap: table and cup"),
                              (scene(cup={"location": [0.2, 0, 0.6]}), "on: "),
                              (scene(cup={"location": [3, 0, 0.55]}), "on: "),
                              (scene(cup={"color": "red"}), "color: ")):
            self.assertIn(reason, check.why(reply, ACCEPTED))

    def test_two_millimetres_off_passes_and_three_fail(self):
        self.assertTrue(check.passes(scene(cup={"location": [0.2, 0, 0.552]}), ACCEPTED))
        self.assertFalse(check.passes(scene(cup={"location": [0.2, 0, 0.553]}), ACCEPTED))

    def test_replies_that_are_not_a_scene_fail_without_a_crash(self):
        twice = json.loads(scene())
        twice["objects"].append(twice["objects"][1])
        for reply in ("", "{", "[]", "null", "{\"objects\": 5}", "[" * 100000, "```json" + "\n" * 100000 + "x", json.dumps(twice), scene(cup={"size": [0.1, 0.1]}),
                      scene(cup={"size": [0.1, 0.1, 0]}), scene(cup={"size": ["0.1", 0.1, 0.1]}), scene(cup={"size": [True, 0.1, 0.1]}),
                      scene(cup={"shape": "torus"}), scene(cup={"shape": ["box"]}), scene(cup={"location": [float("nan"), 0, 0.55]}),
                      scene(cup={"location": [10 ** 400, 0, 0.55]})):
            self.assertIn("not a scene", check.why(reply, ACCEPTED), reply[:60])
            self.assertFalse(check.verbose(reply, ACCEPTED))


if __name__ == "__main__":
    unittest.main()
