"""Independent 3D renderer regression with a custom raw-pixel postprocess."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import av

from motionforge.__main__ import parser
from motionforge.export.dlss5 import Frames
from motionforge.export.three import render_script
from scripts.test_studio_animation import BROWSER, ROOT


@unittest.skipUnless(BROWSER, "Chromium required")
class ThreeCLI(unittest.TestCase):
    def test_direct_script(self):
        cache = ROOT / "tasks/_cache"
        cache.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=cache,ignore_cleanup_errors=True) as folder:
            root = Path(folder)
            module = root / "scene.mjs"
            assets = root / "assets"
            assets.mkdir()
            (assets / "color.js").write_text("export const color=190;",encoding="utf-8")
            module.write_text("""
                import {color} from './assets/color.js';
                export default ({width,height}) => ({frame}) => {
                  const data=new Uint8Array(width*height*4);
                  for (let i=0;i<data.length;i+=4) {
                    data[i]=color;
                    data[i+3]=i<data.length/2 ? 32+frame*32 : 255;
                  }
                  return data;
                };
            """,encoding="utf-8")
            output = root / "custom.mov"
            args = parser().parse_args(["render-3d",str(module),"-o",str(output),"--assets",str(assets),
                                        "--width","160","--height","90","--duration","1","--fps","3","--software",
                                        "--no-dlss5"])
            result=render_script(args)
            self.assertEqual(result["frames"],3)
            self.assertFalse(result["dlss5"])
            with av.open(str(output)) as video:
                frames=[f.to_ndarray(format="rgba") for f in video.decode(video=0)]
            for i,frame in enumerate(frames):
                self.assertAlmostEqual(int(frame[2,2,3]),32+32*i,delta=2)
                self.assertAlmostEqual(int(frame[2,2,0]),190,delta=4)
                self.assertEqual(frame[-1,2,3],255)

            # Default processing may alter RGB. Compare to the actual single-pass
            # output, then check that translucent and opaque coverage survived.
            enhanced, apply = [], Frames.apply
            def record(worker, pixels):
                data = apply(worker, pixels)
                enhanced.append(data)
                return data

            args.output = root / "default.mov"
            args.dlss5 = None
            with patch.object(Frames, "apply", record):
                plan = render_script(args)
            self.assertEqual(len(enhanced), 3 if plan["dlss5"] else 0)
            with av.open(str(args.output)) as movie:
                processed = [frame.to_ndarray(format="rgba") for frame in movie.decode(video=0)]
            self.assertEqual(len(processed), 3)
            for i, frame in enumerate(processed):
                expected = enhanced[i][4 * (2 * 160 + 2)] if enhanced else 190
                self.assertAlmostEqual(int(frame[2,2,0]), expected, delta=4)
                self.assertTrue((frame[:,:,3] == frames[i][:,:,3]).all())

            args.output, args.dlss5 = output, False
            old=output.read_bytes()
            with self.assertRaises(ValueError):
                render_script(args)
            args.replace=True
            module.write_text("export default () => () => { throw Error('expected-test-error'); };",encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError,"expected-test-error"):
                render_script(args)
            self.assertEqual(output.read_bytes(),old)
            self.assertFalse(list(root.glob("*.tmp.mov")))
