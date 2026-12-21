import unittest
import numpy as np
from motionforge.blender.cast import validate_actors
from motionforge.blender.wardrobe import binding
from motionforge.blender.soma import controls


class CastTests(unittest.TestCase):
    def test_fit(self):
        hidden, weights, xyz = binding("verts 0\n0 1 2 0.2 0.3 0.5 0 1 0\ndelete_verts\n1 - 3",
            {i:{str(i):1} for i in range(3)}, [(i,0,0) for i in range(3)])
        self.assertEqual(hidden,{1,2,3})
        self.assertEqual(weights[0]["2"],.5)
        self.assertEqual(xyz[0],(1.3,0,.1))

    def test_actor_plan(self):
        with self.assertRaises(ValueError):
            validate_actors({"actors":[{"lod":5}]})

    def test_tokens(self):
        with self.assertRaises(ValueError):
            controls([],np.eye(4),.5,17)

