"""Synthetic calibrated views; no footage, models, network or desktop required."""
import json
import math
import unittest

import cv2
import numpy as np

from motionforge.core.camera_geometry import analyze


W, H, F = 512, 320, 450.
K = np.array([[F, 0., (W - 1) / 2], [0., F, (H - 1) / 2], [0., 0., 1.]])


def _orientation(yaw, pitch, roll):
    def rotate(axis):
        return cv2.Rodrigues(np.radians(np.array(axis, float)))[0]

    return rotate((0, yaw, 0)) @ rotate((pitch, 0, 0)) @ rotate((0, 0, roll))


def _views(shift=(.22, 0, 0), angles=(0, 0, 0), *, depth="varied", arc=0.,
           count=7, seed=23, zoom=0., regular=False):
    """Independent projection of fixed 3D marks from actual camera centers."""
    rng = np.random.default_rng(seed)
    x, y = np.meshgrid(np.arange(8, W, 15), np.arange(8, H, 15))
    uv = np.c_[x.ravel(), y.ravel()].astype(float)
    if not regular:
        uv += rng.uniform(-4, 4, uv.shape)
    if depth == "flat":
        z = np.full(len(uv), 4.)
    elif depth == "two":
        z = np.where(uv[:, 1] < H / 2, 3., 6.)
    else:
        z = 1 / rng.uniform(.12, .39, len(uv))
    world = (np.c_[uv, np.ones(len(uv))] @ np.linalg.inv(K).T) * z[:, None]
    colors = rng.integers(85, 255, len(uv)) if not regular else np.full(len(uv), 255)
    frames = []
    for s in np.linspace(0., 1., count) ** 1.16:
        c = s * np.asarray(shift)
        q = _orientation(*(s * np.asarray(angles)))
        if arc:
            theta = math.radians(arc * s)
            c = 4 * np.array([math.sin(theta), 0, 1 - math.cos(theta)])
            q = _orientation(-arc * s, 0, 0)
        xyz = (world - c) @ q
        pixels = xyz[:, :2] / xyz[:, 2:] * F * (1. + s * zoom) + K[:2, 2]
        gray = np.zeros((H, W), np.uint8)
        for pt, value in zip(np.rint(pixels * 16).astype(int).tolist(), colors):
            cv2.circle(gray, pt, 34, int(value), -1, cv2.LINE_AA, 4)
        frames.append((float(1.25 + s * 2.5), gray))
    return frames


def _surface(*, tiled=False):
    """Inverse warp a textured surface of continuously varying depth."""
    h, w = H // 2, W // 2
    rng = np.random.default_rng(14)
    texture = rng.integers(0, 256, (h, w), np.uint8)
    if tiled:
        texture = np.tile(texture[:16, :16], (h // 16, w // 16))
    texture = cv2.GaussianBlur(texture, (5, 5), .85)
    v, u = np.indices((h, w), dtype=np.float32)
    frames = []
    for s in np.linspace(0., 1., 8):
        x = u
        for _ in range(8):
            inverse_depth = .255 + .08 * np.sin(x * 6 * np.pi / w) + .05 * np.cos(v * 5 * np.pi / h)
            x = u + np.float32(F / 2 * .23 * s) * inverse_depth
        g = cv2.remap(texture, x, v, cv2.INTER_LINEAR)
        jpeg = cv2.imencode(".jpg", g, [cv2.IMWRITE_JPEG_QUALITY, 70])[1]
        frames.append((float(s), cv2.imdecode(jpeg, cv2.IMREAD_GRAYSCALE)))
    return frames


class CameraGeometryTests(unittest.TestCase):
    def check(self, frames, **kwargs):
        result = analyze(frames, focal=F, **kwargs)
        self.assertEqual(result["scale"], "unknown")
        self.assertLess(len(json.dumps(result, allow_nan=False)), 1600)
        return result

    def unknown(self, frames, **kwargs):
        result = self.check(frames, **kwargs)
        self.assertEqual(result["status"], "unknown", result)
        self.assertTrue(result["reason"])
        self.assertNotIn("cameraUnitXYZ", result)
        return result

    def test_displacement_sign_and_scale(self):
        for shift, label in (((.22, 0, 0), "right"), ((-.22, 0, 0), "left"),
                             ((0, -.18, 0), "up"), ((0, .18, 0), "down"),
                             ((0, 0, .49), "forward"), ((0, 0, -.49), "backward")):
            with self.subTest(shift=shift):
                out = self.check(_views(shift))
                self.assertEqual(out["status"], "relative", out)
                self.assertEqual(out["move"], label, out)
                self.assertEqual(out["spanSec"], [1.25, 3.75])
                self.assertGreater(np.dot(out["cameraUnitXYZ"], shift) / np.linalg.norm(shift), .99)
                self.assertLess(out["quality"]["medianReprojPx"], .45)
                self.assertGreater(out["quality"]["positive"], .82)
                self.assertGreater(out["quality"]["parallaxDeg"], .5)

    def test_rotation_convention(self):
        out = self.check(_views((-.18, .04, .08), angles=(2.5, 1.4, -2.1)))
        self.assertEqual(out["status"], "relative", out)
        self.assertAlmostEqual(out["yawRightDeg"], 2.5, delta=.3)
        self.assertAlmostEqual(out["pitchUpDeg"], 1.4, delta=.3)
        self.assertAlmostEqual(out["rollCwDeg"], -2.1, delta=.3)

    def test_two_views_and_working_resolution(self):
        frames = _views(shift=(.09, 0, 0), count=2)
        for scale in (1, 2):
            enlarged = [(t, cv2.resize(g, (scale * W, scale * H))) for t, g in frames]
            out = analyze(enlarged, focal=F * scale)
            self.assertEqual(out["status"], "relative", out)
            self.assertEqual(out["move"], "right")
            self.assertEqual(out["arcEvidence"], "unknown")
            self.assertNotIn("minMidSupport", out["quality"])

    def test_compressed_surface_and_repetition(self):
        out = analyze(_surface(), focal=F / 2)
        self.assertEqual(out["status"], "relative", out)
        self.assertEqual(out["move"], "right")
        repeated = analyze(_surface(tiled=True), focal=F / 2)
        self.assertEqual(repeated["status"], "unknown", repeated)
        self.assertEqual(repeated["reason"], "repeated_texture")

    def test_arc_vs_straight_counterpan(self):
        straight = self.check(_views((.92, 0, .11), angles=(-13, 0, 0), count=13))
        self.assertEqual(straight["status"], "relative", straight)
        self.assertEqual(straight["arcEvidence"], "unknown")
        for theta in (13., -13.):
            with self.subTest(theta=theta):
                out = self.check(_views(arc=theta, count=13))
                self.assertEqual(out["status"], "relative", out)
                self.assertEqual(out["arcEvidence"], "centered_target_consistent", out)
                self.assertAlmostEqual(out["yawRightDeg"], -theta, delta=.4)

    def test_unobservable(self):
        for opts in (dict(depth="flat"), dict(depth="two"), dict(shift=(.005, 0, 0)),
                     dict(shift=(0, 0, 0), zoom=.12), dict(shift=(0, 0, 0), angles=(4, -1, 2)),
                     dict(shift=(0, 0, 0)), dict(depth="flat", regular=True)):
            with self.subTest(**opts):
                self.unknown(_views(**opts))

    def test_ambiguous_layers_and_mixed_zoom(self):
        out = self.unknown(_views(depth="two"))
        self.assertEqual(out["reason"], "two_plane_ambiguity")
        self.assertGreater(out["quality"]["twoH"], .91)
        out = self.unknown(_views(shift=(.18, 0, 0), zoom=.03))
        self.assertEqual(out["reason"], "inconsistent_calibration_or_motion")
        self.assertGreater(out["quality"]["axisGapDeg"], 12)

    def test_moving_foreground_and_exclusion(self):
        foreground = _views((.19, 0, 0), seed=56)
        for shift in ((0, 0, 0), (-.2, 0, 0), (0, .19, 0)):
            for width in (.65, .85, .9):
                with self.subTest(shift=shift, width=width):
                    frames = _views(shift)
                    x, y = round((1 - width) * W / 2), round((1 - width) * H / 2)
                    for (_, g), (_, fg) in zip(frames, foreground):
                        g[y:H-y, x:W-x] = fg[y:H-y, x:W-x]
                    self.unknown(frames)
                    if width == .65 and any(shift):
                        box = [x / W, y / H, 1 - 2*x / W, 1 - 2*y / H]
                        out = self.check(frames, exclude=box)
                        self.assertEqual(out["status"], "relative", out)
                        self.assertEqual(out["move"], "left" if shift[0] else "down")

    def test_occlusion_cut_and_weak_texture(self):
        frames = _views()
        other = _views(seed=91)
        self.unknown(frames[:3] + other[3:4] + frames[4:])
        self.unknown(frames[:3] + other[3:])
        frames[3][1][:] = 0
        self.unknown(frames)
        self.unknown([(t, np.zeros_like(g)) for t, g in frames])

    def test_intermediate_frame_can_veto_good_endpoints(self):
        frames = _views()
        g = frames[3][1]
        transform = cv2.getRotationMatrix2D((W/2, H/2), 0, 1.05)
        g[:] = cv2.warpAffine(g, transform, (W, H))
        out = self.unknown(frames)
        self.assertEqual(out["reason"], "weak_temporal_support")
        self.assertGreater(out["quality"]["feSupport"], .95)
        self.assertLess(out["quality"]["minMidSupport"], .75)

    def test_parallel_sliding_layers_can_fool_epipolar_geometry(self):
        h,w = 192,320
        rand = np.random.default_rng(217).integers(0,256,(h,w),np.uint8)
        tex = cv2.GaussianBlur(rand,(5,5),.85)
        yy,xx = np.indices((h,w),dtype=np.float32)
        for bands, step in ((2,7),(2,9),(2,12),(2,14),(3,7)):
            dx = 6+(yy//(h//bands))*step
            frames = [(t,cv2.remap(tex,xx+dx*np.float32(t),yy,cv2.INTER_LINEAR,
                                  borderMode=cv2.BORDER_WRAP)) for t in np.linspace(0,1,16)]
            out = analyze(frames,focal=.9*w)
            self.assertEqual(out["status"],"unknown",out)
            self.assertNotIn("cameraUnitXYZ",out)

    def test_scaled_neighbourhood_and_misaligned_stripes(self):
        for width in (320,384,480):
            height = round(width*.55)
            rng = np.random.default_rng(228)
            tex = cv2.GaussianBlur(rng.integers(0,256,(height,width),np.uint8),(5,5),.85)
            yy,xx = np.indices(tex.shape,dtype=np.float32)
            dx = 5 + np.floor(yy*4/height)*7
            frames = [(t,cv2.remap(tex,xx+dx*np.float32(t),yy,cv2.INTER_LINEAR,
                                  borderMode=cv2.BORDER_WRAP)) for t in np.linspace(0,1,16)]
            self.assertEqual(analyze(frames,focal=.9*width)["status"],"unknown")
        seq = _views(arc=13,count=75,seed=23)
        for width in (320,384):
            frames = [(i/25,cv2.resize(seq[i][1],(width,round(width*H/W)),interpolation=cv2.INTER_AREA))
                      for i in (0,5,10,15,20,25,30,35,40,45,50,55,60,65,70,74)]
            out = analyze(frames,focal=F*width/W)
            self.assertEqual(out["status"],"relative",out)
            self.assertAlmostEqual(out["yawRightDeg"],-13,delta=.6)

    def test_optional_three_path_reprojects_known_poses(self):
        shift = np.array([-.18,.04,.08])
        angles = np.array([2.5,1.4,-2.1])
        frames = _views(shift,angles,count=9)
        self.assertNotIn("three",analyze(frames,focal=F))
        self.assertNotIn("three",analyze(_views(depth="flat"),focal=F,detail=True))
        data = analyze(frames,focal=F,detail=True)["three"]
        self.assertEqual(len(data["poses"]),9)
        self.assertAlmostEqual(data["verticalFovDeg"], math.degrees(2*math.atan(.5*H/F)),3)
        flip = np.diag([1.,-1.,-1.])
        point = np.array([.25,.35,4.5])
        for row,(t,_) in zip(data["poses"],frames):
            self.assertAlmostEqual(row["sec"],t,places=6)
            s = (t-1.25)/2.5
            world = np.array(row["matrixWorld"]).reshape(4,4).T
            expected = _orientation(*(s*angles))
            np.testing.assert_allclose(world[:3,:3],flip@expected@flip,atol=.008)
            np.testing.assert_allclose(world[:3,3],flip@shift*s/np.linalg.norm(shift),atol=.03)
            local = np.linalg.inv(world) @ np.r_[flip@point/np.linalg.norm(shift),1]
            estimate = K @ (flip @ local[:3])
            actual = K @ (expected.T @ (point-shift*s))
            np.testing.assert_allclose(estimate[:2]/estimate[2],actual[:2]/actual[2],atol=1.6)

    def test_validation(self):
        frames = _views(count=2)
        for f in (0., -1., np.nan, np.inf, None, True):
            self.assertEqual(analyze(frames, focal=f)["reason"], "invalid_focal")
        for f in (1e-300, 1e300):
            self.assertEqual(analyze(frames, focal=f)["reason"], "ill_conditioned_focal")
        for invalid in (frames[:1], frames[::-1], frames * 9, [frames[0]] * 2,
                        [frames[0], (np.nan, frames[1][1])],
                        [frames[0], (4., frames[1][1].astype(float))],
                        [frames[0], (4., frames[1][1][:100])]):
            self.unknown(invalid)
        for box in ([0, .1, 1.1, .2], [-.1, 0, .2, .8], [0, 0, 1, np.nan],
                    [0, 0, 0, 0], [0, 0, 1, 1], []):
            self.unknown(frames, exclude=box)
