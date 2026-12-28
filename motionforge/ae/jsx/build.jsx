// Editable After Effects builder adapted from the local hf2ae native builder.
// MotionForge's Python runner sets MOTIONFORGE and evaluates this file.
// Progress: <out>/ae_status.txt (current step), <out>/ae_build_log.txt (per composition, timings, problems).
// ExtendScript is ES3: no let/const, arrow functions, Array.map/indexOf or JSON.
// Never writes Source Text keyframes: they make every later scripted edit in the project crawl (see text recipes).
(function () {
  var CFG = $.global.MOTIONFORGE;
  var OUT = CFG.out.replace(/\\/g, "/").replace(/\/$/, "") + "/";
  var MEDIA = CFG.media ? CFG.media.replace(/\\/g, "/").replace(/\/$/, "") + "/" : OUT;
  var T0 = new Date().getTime();
  function sec() { return ((new Date().getTime() - T0) / 1000).toFixed(1) + "s"; }
  function writeFile(p, s, mode) { var f = new File(p); f.encoding = "UTF-8"; f.open(mode || "w"); f.write(s); f.close(); }
  function log(s) { writeFile(OUT + "ae_build_log.txt", "[" + sec() + "] " + s + "\n", "a"); }
  function status(s, progress) {
    writeFile(OUT + "ae_status.txt", "[" + sec() + "] " + s + (progress === undefined ? "" : "\nprogress=" + progress.toFixed(5)));
  }
  function readJSON(p) {
    var f = new File(p); f.encoding = "UTF-8";
    if (!f.open("r")) throw new Error("Cannot read " + p);
    var s = f.read(); f.close();
    var tokens = s.replace(/\\(?:["\\\/bfnrt]|u[0-9a-fA-F]{4})/g, "@").replace(/"[^"\\\n\r]*"|true|false|null|-?\d+(?:\.\d+)?(?:[eE][+\-]?\d+)?/g, "]").replace(/(?:^|:|,)(?:\s*\[)+/g, "");
    if (!/^[\],:{}\s]*$/.test(tokens)) throw new Error("Invalid JSON in " + p);
    return eval("(" + s + ")");
  }

  writeFile(OUT + "ae_build_log.txt", "");
  log("start, After Effects " + app.version);
  app.beginSuppressDialogs();
  try { build(); log("DONE"); status("DONE"); }
  catch (e) { log("FAILED: " + e.toString() + (e.line ? " (line " + e.line + ")" : "")); status("FAILED: " + e.toString()); }
  finally { app.endSuppressDialogs(false); }

  function build() {
    var M = readJSON(OUT + "manifest.json");
    var FPS = M.fps;
    var proj = app.project || app.newProject();
    if (!CFG.intoOpen && proj.numItems > 0) throw new Error("After Effects has a project open with items in it; save and close it (File > Close Project), or build with --into-open");
    // Spec colors are sRGB code values. Use display-referred compositing to avoid an implicit
    // Rec.709-to-sRGB transfer on decoded video that the Skia path does not perform.
    try {
      if (CFG.srgb || proj.numItems === 0) {
        proj.workingSpace = "";
        proj.linearBlending = false;
        log("display-referred sRGB compositing; AE working-space conversion disabled");
      }
    } catch (eW) { log("working space: " + eW.toString()); }
    var aepFile = new File(CFG.aep);
    proj.save(aepFile);
    log("saving to " + aepFile.fsName);

    var HOLD = KeyframeInterpolationType.HOLD, LINEAR = KeyframeInterpolationType.LINEAR, BEZIER = KeyframeInterpolationType.BEZIER;
    function folder(name, parent) { var f = proj.items.addFolder(name); if (parent) f.parentFolder = parent; return f; }
    var projName = M.project.replace(/\\/g, "/").split("/").pop();
    var fRoot = folder(projName), fMaster = folder("01_Master", fRoot), fScenes = folder("02_Scenes", fRoot),
      fComps = folder("03_Components", fRoot), fAssets = folder("04_Assets", fRoot),
      fImages = folder("Images", fAssets), fVideo = folder("Video", fAssets), fSeq = folder("Sequences", fAssets),
      fAudio = folder("Audio", fAssets), fSolids = folder("Solids", fAssets), fFoot = fImages;

    // ------------------------------------------------------------ helpers
    function cssRGB(s) { var m = String(s).match(/[\d.]+/g); if (!m) return null; return { c: [m[0] / 255, m[1] / 255, m[2] / 255], a: m.length > 3 ? +m[3] : 1 }; }
    function isStatic(tr) { return tr.v !== undefined; }
    function first(tr) { return tr.v !== undefined ? tr.v : tr.k[0][1]; }
    function anyOf(tr, fn) { if (!tr) return false; if (tr.v !== undefined) return fn(tr.v); for (var i = 0; i < tr.k.length; i++) if (fn(tr.k[i][1])) return true; return false; }
    // dim: which exported dimension feeds a scalar property (Position X / Y from one track)
    function apply(prop, tr, map, hold, dim) {
      if (!tr) return;
      if (tr.v !== undefined) { prop.setValue(map(tr.v)); return; }
      var times = [], vals = [];
      for (var i = 0; i < tr.k.length; i++) { times.push(tr.k[i][0] / FPS); vals.push(map(tr.k[i][1])); }
      prop.setValuesAtTimes(times, vals);
      if (hold) holdAll(prop);
      else if (tr.e) {
        easeKeys(prop, tr, vals, dim);
        for (var j = 0; j + 1 < tr.k.length; j++) if (tr.k[j][2] && tr.k[j][2].hold) {
          prop.setInterpolationTypeAtKey(j + 1, prop.keyInInterpolationType(j + 1), HOLD);
        }
        fxExpression(prop, tr);
      }
    }
    // elastic / bounce segments and repeat / yoyo loops (keys.mjs) -> one expression on the property. The ease formulas are
    // GSAP's; segments are tied to their keys (move the keys to retime, change their values to change the move), loops are
    // [start, duration, cycle, yoyo, end] in seconds. One elastic segment gets Amplitude / Period sliders.
    var FX_LIB = [
      "function hfOut(n, u, a, p) {",
      "  if (n == \"loop\") return (u * a) % 1;",
      "  if (n == \"elastic\") { if (u >= 1) return 1; var p1 = a >= 1 ? a : 1, p2 = p / (a < 1 ? a : 1), p3 = p2 / (2 * Math.PI) * (Math.asin(1 / p1) || 0);",
      "    return p1 * Math.pow(2, -10 * u) * Math.sin((u - p3) * (2 * Math.PI / p2)) + 1; }",
      "  var k = 7.5625; if (u < 1 / 2.75) return k * u * u; if (u < 2 / 2.75) { u -= 1.5 / 2.75; return k * u * u + .75; }",
      "  if (u < 2.5 / 2.75) { u -= 2.25 / 2.75; return k * u * u + .9375; } u -= 2.625 / 2.75; return k * u * u + .984375;",
      "}",
      "function hfEase(n, type, u, a, p) { if (type == \"out\") return hfOut(n, u, a, p); if (type == \"in\") return 1 - hfOut(n, 1 - u, a, p);",
      "  return u < .5 ? (1 - hfOut(n, 1 - u * 2, a, p)) / 2 : .5 + hfOut(n, (u - .5) * 2, a, p) / 2; }"
    ].join("\n");
    function fxExpression(prop, tr) {
      var segs = [], j;
      for (j = 0; j < tr.k.length - 1; j++) { var b = tr.k[j][2]; if (b && b.fx) segs.push([j + 1, b.fx]); }
      if (!segs.length && !tr.loop) return;
      if (!prop.canSetExpression || prop.numKeys !== tr.k.length) return;
      // adding a slider invalidates every property reference on the layer: remember the path, resolve it again after
      var layer = prop.propertyGroup(prop.propertyDepth), rows = [], loops = [], nEl = 0, path = [], pp = prop;
      while (pp.propertyDepth > 0) { path.unshift(pp.propertyIndex); pp = pp.parentProperty; }
      for (j = 0; j < segs.length; j++) if (segs[j][1].n === "elastic") nEl++;
      for (j = 0; j < segs.length; j++) {
        var f = segs[j][1], a = String(f.a), p = String(f.p);
        if (f.n === "elastic" && nEl === 1) {
          // each addProperty invalidates the references before it: names are kept as strings, the group fetched again
          var base = prop.name + " " + path.join("."), nA = base + " Amplitude", nP = base + " Period";
          var sa = layer.property("ADBE Effect Parade").addProperty("ADBE Slider Control"); sa.name = nA; sa.property("ADBE Slider Control-0001").setValue(f.a);
          var sp = layer.property("ADBE Effect Parade").addProperty("ADBE Slider Control"); sp.name = nP; sp.property("ADBE Slider Control-0001").setValue(f.p);
          a = "effect(" + jsStr(nA) + ")(1)"; p = "effect(" + jsStr(nP) + ")(1)";
        }
        rows.push("[" + segs[j][0] + ", \"" + f.n + "\", \"" + f.type + "\", " + a + ", " + p + "]");
      }
      prop = layer; for (j = 0; j < path.length; j++) prop = prop.property(path[j]);
      if (tr.loop) for (j = 0; j < tr.loop.length; j++) { var q = tr.loop[j]; loops.push("[" + [q[0] / FPS, q[1] / FPS, q[2] / FPS, q[3], Math.min(q[4] / FPS, 1e6)].join(", ") + "]"); }
      prop.expression = "// MotionForge eases and loops\n" + FX_LIB + "\n" +
        "// repeat / yoyo: [start, duration, cycle, yoyo, end] in seconds\nvar LOOPS = [" + loops.join(", ") + "];\n" +
        "// eases between keys: [first key, ease, type, amplitude, period]\nvar EASES = [" + rows.join(", ") + "];\n" +
        "var t = time;\n" +
        "for (var i = 0; i < LOOPS.length; i++) { var q = LOOPS[i]; if (t > q[0] + q[2] && t < q[4]) { var r = t - q[0], c = Math.floor(r / q[2]), w = Math.min(r - c * q[2], q[1]); t = (q[3] && c % 2) ? q[0] + q[1] - w : q[0] + w; break; } }\n" +
        "var v = (t == time) ? value : valueAtTime(t);\n" +
        "for (var i = 0; i < EASES.length; i++) { var f = EASES[i], ka = key(f[0]), kb = key(f[0] + 1); if (t > ka.time && t < kb.time) { v = add(ka.value, mul(sub(kb.value, ka.value), hfEase(f[1], f[2], (t - ka.time) / (kb.time - ka.time), f[3], f[4]))); break; } }\n" +
        "v;";
    }
    // fitted eases (keys.mjs) -> Bezier keys: for the segment a -> b with normalized ease [x1, y1, x2, y2],
    // out of a: influence x1, speed (y1 / x1) * delta / dt; into b: influence 1 - x2, speed ((1 - y2) / (1 - x2)) * delta / dt.
    // Speeds come from the values actually set (after map), so footage scale and other linear maps stay exact.
    function easeKeys(prop, tr, vals, dim) {
      var pvt = prop.propertyValueType, nd;
      if (pvt === PropertyValueType.OneD) nd = 1; else if (pvt === PropertyValueType.TwoD) nd = 2; else if (pvt === PropertyValueType.ThreeD) nd = 3; else return;
      var n = tr.k.length;
      if (prop.numKeys !== n) return; // keys merged by After Effects (same time): leave them linear
      var ins = [], outs = [];
      function arr(v) { return (v instanceof Array) ? v : [v]; }
      function infl(x) { return Math.max(0.1, Math.min(100, x * 100)); }
      for (var j = 0; j < n - 1; j++) {
        var bz = tr.k[j][2]; if (!bz || bz.hold || bz.fx) continue;
        var dt = (tr.k[j + 1][0] - tr.k[j][0]) / FPS, a = arr(vals[j]), b = arr(vals[j + 1]), o = [], im = [];
        for (var d = 0; d < nd; d++) {
          var q = bz[dim !== undefined ? dim : Math.min(d, bz.length - 1)];
          var delta = (d < a.length && d < b.length) ? b[d] - a[d] : 0;
          if (!q) q = [1 / 3, 1 / 3, 2 / 3, 2 / 3];
          var x1 = Math.max(0.001, q[0]), x2 = Math.min(0.999, q[2]);
          o.push(new KeyframeEase((q[1] / x1) * delta / dt, infl(x1)));
          im.push(new KeyframeEase(((1 - q[3]) / (1 - x2)) * delta / dt, infl(1 - x2)));
        }
        outs[j] = o; ins[j + 1] = im;
      }
      for (var k = 0; k < n; k++) {
        if (!ins[k] && !outs[k]) continue;
        var inE = ins[k] || prop.keyInTemporalEase(k + 1), outE = outs[k] || prop.keyOutTemporalEase(k + 1);
        prop.setTemporalEaseAtKey(k + 1, inE, outE);
        prop.setInterpolationTypeAtKey(k + 1, ins[k] ? BEZIER : LINEAR, outs[k] ? BEZIER : LINEAR);
      }
    }
    function holdAll(prop) { for (var j = 1; j <= prop.numKeys; j++) prop.setInterpolationTypeAtKey(j, HOLD, HOLD); }
    // position split into X / Y so nothing curves in space; scale multiplied by [mx, my] (footage scale, fit).
    // anchor: the layer-space point of the element's top-left; the anchor point sits at the transform-origin (L.org,
    // element px) on top of it, and the exported position is already at that origin.
    function transform(layer, L, mul, anchor) {
      // fetched fresh every time: an expression slider added by apply() invalidates earlier references
      function tp(name) { return layer.property("ADBE Transform Group").property(name); }
      var m = mul || [1, 1], a0 = anchor || [0, 0], org = L.org || [0, 0];
      tp("ADBE Anchor Point").setValue([a0[0] + org[0] / m[0], a0[1] + org[1] / m[1]]);
      tp("ADBE Position").dimensionsSeparated = true;
      if (L.px) { apply(tp("ADBE Position_0"), L.px, function (v) { return v[0]; }); apply(tp("ADBE Position_1"), L.py, function (v) { return v[0]; }); }
      else { apply(tp("ADBE Position_0"), L.pos, function (v) { return v[0]; }, false, 0); apply(tp("ADBE Position_1"), L.pos, function (v) { return v[1]; }, false, 1); }
      apply(tp("ADBE Scale"), L.scale, function (v) { return [v[0] * m[0], v[1] * m[1]]; });
      apply(tp("ADBE Rotate Z"), L.rot, function (v) { return v[0]; });
      apply(tp("ADBE Opacity"), L.op, function (v) { return v[0]; });
    }
    function shearTransform(layer, L) {
      var control = 'effect("MotionForge Skew")(1)';
      if (L.shearPart === "left") {
        var effect = layer.property("ADBE Effect Parade").addProperty("ADBE Slider Control");
        effect.name = "MotionForge Skew";
        apply(effect.property(1), L.shear, function (v) { return v[0]; });
      } else control = "thisLayer.parent." + control;
      var math = "var k=Math.tan(degreesToRadians(" + control + "));\n" +
        "var a=(k==0)?0:Math.atan2(2*k,k*k)/2;\n";
      var tr = layer.property("ADBE Transform Group");
      tr.property("ADBE Rotate Z").expression = math + (L.shearPart === "left" ? "radiansToDegrees(a);" :
        "radiansToDegrees(Math.atan2(-Math.cos(a)*k-Math.sin(a),Math.cos(a))); ");
      if (L.shearPart === "left") tr.property("ADBE Scale").expression = math +
        "var s=Math.sqrt(1+k*k/2+Math.abs(k)*Math.sqrt(1+k*k/4)); [s*100,100/s];";
    }
    // CSS blur(σ) -> Gaussian Blur; mix-blend-mode -> blending mode
    function blendMode(name) {
      var key = name.toUpperCase().replace(/-/g, "_");
      // Older AE scripting dictionaries spell this with a single T.
      if (key === "SILHOUETTE_ALPHA" && BlendingMode[key] === undefined) key = "SILHOUETE_ALPHA";
      if (BlendingMode[key] === undefined) throw Error("Unsupported AE blending mode: " + name);
      return BlendingMode[key];
    }
    var BLUR_K = 2.0; // After Effects Blurriness per CSS blur px (calibrated by verify)
    function effects(layer, L) {
      if (L.blur && anyOf(L.blur, function (v) { return v[0] > 0.05; })) {
        var gb = layer.property("ADBE Effect Parade").addProperty("ADBE Gaussian Blur 2");
        gb.property("ADBE Gaussian Blur 2-0003").setValue(0); // before apply(): a slider it may add invalidates gb
        apply(gb.property("ADBE Gaussian Blur 2-0001"), L.blur, function (v) { return v[0] * BLUR_K; });
      }
      if (L.blend && L.blend !== "normal") layer.blendingMode = blendMode(L.blend);
      // a two-colour gradient: the shape's Gradient Fill (white -> black) is mapped onto the two colours by Tint
      if (L.grad) {
        var tn = layer.property("ADBE Effect Parade").addProperty("ADBE Tint");
        tn.name = "Gradient colours";
        layer.property("ADBE Effect Parade").property(tn.propertyIndex).property("ADBE Tint-0001").setValue([L.grad.c2[0], L.grad.c2[1], L.grad.c2[2]]);
        layer.property("ADBE Effect Parade").property(tn.propertyIndex).property("ADBE Tint-0002").setValue([L.grad.c1[0], L.grad.c1[1], L.grad.c1[2]]);
      }
      // CSS colour filters -> one Channel Mixer: each output channel = coefficients x input + constant (percent)
      if (L.cm && anyOf(L.cm, function (v) { for (var i = 0; i < 12; i++) if (Math.abs(v[i] - [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0][i]) > 0.002) return true; return false; })) {
        layer.property("ADBE Effect Parade").addProperty("ADBE CHANNEL MIXER").name = "CSS filter";
        var cmi = layer.property("ADBE Effect Parade").numProperties;
        for (var ci2 = 0; ci2 < 12; ci2++) (function (idx) {
          apply(layer.property("ADBE Effect Parade").property(cmi).property(idx + 1), L.cm, function (v) { return v[idx] * 100; });
        })(ci2);
      }
      // shadows: Layer Styles (what a designer would use); a second drop shadow on the same layer falls back to the effect
      var hasDS = false;
      if (L.soft) { shadowStyle(layer, "dropShadow", L.soft); hasDS = true; }
      if (L.ins) shadowStyle(layer, "innerShadow", L.ins);
      if (L.fds) { if (!hasDS) shadowStyle(layer, "dropShadow", L.fds); else shadowEffect(layer, L.fds); }
    }
    // Layer Styles cannot be added with addProperty: Layer > Layer Styles menu commands on the selected layer of the active
    // composition (9000 Drop Shadow, 9001 Inner Shadow, 9002 Outer Glow, 9008 Stroke; verified on After Effects 26.5)
    var STYLE_CMD = { dropShadow: 9000, innerShadow: 9001, outerGlow: 9002, frameFX: 9008 };
    function addStyle(layer, key) {
      var c = layer.containingComp;
      if (app.project.activeItem !== c) c.openInViewer();
      var sel = c.selectedLayers;
      for (var i = 0; i < sel.length; i++) sel[i].selected = false;
      layer.selected = true;
      app.executeCommand(STYLE_CMD[key]);
      layer.selected = false;
      return function (name) { return layer.property("ADBE Layer Styles").property(key + "/enabled").property(key + "/" + name); };
    }
    // CSS shadow [x, y, blur, spread, r, g, b, a] -> Drop / Inner Shadow: angle points the light away from the offset,
    // size = blur + spread, spread % = the solid part of that size
    function shadowStyle(layer, key, tr) {
      var P = addStyle(layer, key);
      try { P("mode2").setValue(1); } catch (eM) {}
      try { P("useGlobalAngle").setValue(0); } catch (eG) {}
      // AE 25.x hides some Layer Style sub-properties until twirled open; fall back cleanly to Drop Shadow effect when inaccessible.
      try {
        apply(P("color"), tr, function (v) { return [v[4], v[5], v[6], 1]; });
        apply(P("opacity"), tr, function (v) { return v[7] * 100; });
        apply(P("localLightingAngle"), tr, function (v) { return (Math.atan2(v[1], -v[0]) * 180) / Math.PI; });
        apply(P("distance"), tr, function (v) { return Math.sqrt(v[0] * v[0] + v[1] * v[1]); });
        apply(P("blur"), tr, function (v) { return v[2] + Math.max(0, v[3]); });
        apply(P("chokeMatte"), tr, function (v) { var s = v[2] + Math.max(0, v[3]); return s > 0 ? (Math.max(0, v[3]) / s) * 100 : 0; });
      } catch (eS) {
        try { layer.property("ADBE Layer Styles").property(key + "/enabled").enabled = false; } catch (eD) {}
        if (key === "dropShadow") {
          try { shadowEffect(layer, tr); log("  shadow style -> ADBE Drop Shadow effect fallback"); }
          catch (eF) { log("  shadow skipped: " + eF.toString()); }
        } else {
          log("  shadow style skipped: " + eS.toString());
        }
      }
    }
    function shadowEffect(layer, tr) {
      layer.property("ADBE Effect Parade").addProperty("ADBE Drop Shadow");
      var di = layer.property("ADBE Effect Parade").numProperties, D = function (n) { return layer.property("ADBE Effect Parade").property(di).property("ADBE Drop Shadow-000" + n); };
      apply(D(1), tr, function (v) { return [v[4], v[5], v[6]]; });
      apply(D(2), tr, function (v) { return v[7] * 255; });
      apply(D(3), tr, function (v) { return (Math.atan2(v[0], -v[1]) * 180) / Math.PI; });
      apply(D(4), tr, function (v) { return Math.sqrt(v[0] * v[0] + v[1] * v[1]); });
      apply(D(5), tr, function (v) { return v[2]; });
    }
    function rectGroup(contents, name) {
      var g = contents.addProperty("ADBE Vector Group"); g.name = name;
      var c = g.property("ADBE Vectors Group");
      return { g: g, c: c, r: c.addProperty("ADBE Vector Shape - Rect") };
    }
    // a rounded rectangle as a bezier Shape (masks have no roundness of their own)
    function rrectShape(x, y, w, h, r) {
      r = Math.max(0, Math.min(r, w / 2, h / 2));
      var s = new Shape(), k = 0.5523 * r;
      if (r < 0.01) { s.vertices = [[x, y], [x + w, y], [x + w, y + h], [x, y + h]]; s.closed = true; return s; }
      s.vertices = [[x + r, y], [x + w - r, y], [x + w, y + r], [x + w, y + h - r], [x + w - r, y + h], [x + r, y + h], [x, y + h - r], [x, y + r]];
      s.inTangents = [[-k, 0], [0, 0], [0, -k], [0, 0], [k, 0], [0, 0], [0, k], [0, 0]];
      s.outTangents = [[0, 0], [k, 0], [0, 0], [0, k], [0, 0], [-k, 0], [0, 0], [0, -k]];
      s.closed = true; return s;
    }
    function ellipseShape(cx, cy, rx, ry) {
      var s = new Shape(), kx = 0.5523 * rx, ky = 0.5523 * ry;
      s.vertices = [[cx, cy - ry], [cx + rx, cy], [cx, cy + ry], [cx - rx, cy]];
      s.inTangents = [[-kx, 0], [0, -ky], [kx, 0], [0, ky]];
      s.outTangents = [[kx, 0], [0, ky], [-kx, 0], [0, -ky]];
      s.closed = true; return s;
    }
    function polyShape(pts) { var s = new Shape(); s.vertices = pts.length ? pts : [[0, 0]]; s.closed = true; return s; }

    // ------------------------------------------------------------ fonts: the real face when After Effects has it,
    // else the closest installed face of the same kind (and its width is fitted to the original, per text layer)
    var AEF = [];
    try { var all = app.fonts.allFonts; for (var a = 0; a < all.length; a++) for (var b = 0; b < all[a].length; b++) AEF.push(all[a][b]); } catch (eF) {}
    function styleWeight(s) {
      s = String(s).toLowerCase().replace(/[\s_-]/g, "");
      var w = 400;
      if (/thin|hairline/.test(s)) w = 100; else if (/extralight|ultralight/.test(s)) w = 200; else if (/light/.test(s)) w = 300;
      else if (/semibold|demibold/.test(s)) w = 600; else if (/extrabold|ultrabold/.test(s)) w = 800; else if (/black|heavy/.test(s)) w = 900;
      else if (/bold/.test(s)) w = 700; else if (/medium/.test(s)) w = 500;
      return w;
    }
    function faceIn(family, weight, italic) {
      var best = null, bs = 1e9, fam = String(family).toLowerCase();
      for (var i = 0; i < AEF.length; i++) {
        var f = AEF[i];
        if (String(f.familyName).toLowerCase() !== fam && String(f.nativeFamilyName || "").toLowerCase() !== fam) continue;
        var it = /italic|oblique/i.test(f.styleName);
        var s = Math.abs(styleWeight(f.styleName) - weight) + (it !== italic ? 1000 : 0) + (f.isSubstitute ? 5000 : 0);
        if (s < bs) { bs = s; best = f; }
      }
      return best;
    }
    function faceByPs(ps) {
      if (!ps) return null;
      for (var i = 0; i < AEF.length; i++) if (AEF[i].postScriptName === ps) return AEF[i];
      return null;
    }
    var FALLBACK = { sans: ["Inter", "Helvetica Neue", "Helvetica", "Arial", "Segoe UI", "Roboto"], serif: ["Playfair Display", "Georgia", "Times New Roman", "Times"],
      mono: ["JetBrains Mono", "Roboto Mono", "SF Mono", "Menlo", "Consolas", "Courier New"] };
    var FALLBACK_CJK = {
      sans: ["Source Han Sans CN", "Source Han Sans SC", "Noto Sans CJK SC", "Microsoft YaHei", "Microsoft YaHei UI", "PingFang SC", "SimHei", "DengXian"],
      serif: ["Source Han Serif CN", "Source Han Serif SC", "Noto Serif CJK SC", "SimSun", "STSong", "FangSong", "Microsoft YaHei", "PingFang SC"],
      mono: ["Microsoft YaHei Mono", "Sarasa Mono SC", "Consolas", "Microsoft YaHei"]
    };
    function isCjkRec(R) {
      return !!(R.cjk || /MiSans|Dream\s*Han|Han\s*(Serif|Sans)|Source\s*Han|Noto.*CJK|PingFang|YaHei|SimSun|SimHei|FangSong|KaiTi|Nanxi|SYSY|Muyao|WenYue|Alibaba|HarmonyOS|ZCOOL/i.test((R.family || "") + " " + (R.cssFamily || "")));
    }
    var FONTS = {}, fontNotes = [];
    for (var fi = 0; fi < M.fonts.length; fi++) {
      var R = M.fonts[fi], face = faceByPs(R.ps) || faceIn(R.family, R.weight, R.italic), sub = false;
      if (!face && R.cssFamily !== R.family) face = faceIn(R.cssFamily, R.weight, R.italic);
      if (!face) {
        var stripped = String(R.family || "").replace(/\s+(Thin|ExtraLight|UltraLight|Light|Regular|Book|Medium|SemiBold|DemiBold|Bold|ExtraBold|UltraBold|Black|Heavy|W\d+)$/i, "");
        if (stripped && stripped !== R.family) face = faceIn(stripped, R.weight, R.italic);
      }
      if (!face) {
        var fb = isCjkRec(R) ? (FALLBACK_CJK[R.category] || FALLBACK_CJK.sans).concat(FALLBACK[R.category] || FALLBACK.sans) : (FALLBACK[R.category] || FALLBACK.sans);
        for (var li = 0; li < fb.length && !face; li++) face = faceIn(fb[li], R.weight, R.italic);
        sub = true;
      }
      FONTS[R.css] = { ps: face ? face.postScriptName : "MicrosoftYaHei", sub: sub || !face, name: face ? face.familyName + " " + face.styleName : "Microsoft YaHei" };
      if (sub) fontNotes.push(R.family + " " + R.style + " -> " + FONTS[R.css].name + (R.file ? " (install " + R.file + " to use the original)" : ""));
    }
    if (fontNotes.length) log("fonts substituted (width fitted per layer): " + fontNotes.join("; "));

    // ------------------------------------------------------------ footage (imported once each)
    var footage = {};
    function importFile(rel, opts) {
      var key = rel + (opts && opts.seq ? "#seq" : "");
      if (footage[key]) return footage[key];
      var io = new ImportOptions(new File(MEDIA + rel));
      if (opts && opts.seq) { io.sequence = true; io.forceAlphabetical = true; }
      var it = proj.importFile(io);
      it.parentFolder = opts && opts.folder ? opts.folder : fFoot;
      if (opts && opts.name) try { it.name = opts.name; } catch (eNm) {}
      if (opts && opts.seq && opts.fps) it.mainSource.conformFrameRate = opts.fps;
      footage[key] = it; return it;
    }

    // ------------------------------------------------------------ text
    function jsStr(s) { return '"' + String(s).replace(/\\/g, "\\\\").replace(/"/g, '\\"').replace(/\r?\n/g, "\\r") + '"'; }
    function srcOf(layer) { return layer.property("ADBE Text Properties").property("ADBE Text Document"); }
    function makeText(comp, L, txt) {
      var D = L.doc0, F = FONTS[D.ff + "|" + D.fw + "|" + D.fst] || { ps: "ArialMT", sub: true };
      var layer = comp.layers.addText(txt || " ");
      var sp = srcOf(layer), td = sp.value;
      td.resetCharStyle(); td.resetParagraphStyle();
      td.text = (txt || " ").replace(/\r?\n/g, "\r");
      try { td.font = F.ps; } catch (e) {}
      td.fontSize = D.fs;
      td.applyFill = true; td.fillColor = D.col;
      if (L.stroke) { td.applyStroke = true; td.strokeColor = [L.stroke.c[0], L.stroke.c[1], L.stroke.c[2]]; td.strokeWidth = L.stroke.w; td.strokeOverFill = false; }
      else td.applyStroke = false;
      td.tracking = Math.round(D.ls * 1000);
      td.justification = D.justify === "center" ? ParagraphJustification.CENTER_JUSTIFY :
        (D.justify === "right" ? ParagraphJustification.RIGHT_JUSTIFY : ParagraphJustification.LEFT_JUSTIFY);
      if (D.leading) { td.autoLeading = false; td.leading = D.leading; }
      // a substitute face is fitted to the width the text had in the film; measure the string the film measured
      var fitK = 1;
      if (F.sub && D.tw > 0 && D.txt) {
        td.text = D.txt; sp.setValue(td);
        var rw = layer.sourceRectAtTime(0, false).width;
        if (rw > 0) fitK = D.tw / rw;
        td.text = txt || " ";
      }
      sp.setValue(td);
      transform(layer, L);
      apply(layer.property("ADBE Transform Group").property("ADBE Anchor Point"), L.anchor, function (v) { return [v[0], v[1]]; });
      effects(layer, L);
      layer.comment = "font: " + F.ps + (F.sub ? " (stands in for " + D.ff.split(",")[0] + ")" : "");
      // so words set side by side keep their spaces
      if (F.sub && txt) {
        var k = fitK;
        if (k > 0.6 && k < 1.4 && Math.abs(k - 1) > 0.005) {
          var sc = layer.property("ADBE Transform Group").property("ADBE Scale");
          if (sc.numKeys === 0) { var sv = sc.value; sc.setValue([sv[0] * k, sv[1]]); }
          else for (var j = 1; j <= sc.numKeys; j++) { var kv = sc.keyValue(j); sc.setValueAtKey(j, [kv[0] * k, kv[1]]); }
          layer.comment += ", width x" + k.toFixed(3);
        }
      }
      if (D.alpha !== undefined && D.alpha < 1) {
        var opacity = layer.property("ADBE Transform Group").property("ADBE Opacity");
        opacity.expression = (opacity.expression ? opacity.expression + "\nv" : "value") + "*" + D.alpha + ";";
      }
      layer.name = L.label || (txt || "text").substr(0, 40);
      if (L.textAnimator) motionTextAnimator(layer, L.textAnimator);
      return layer;
    }
    function trim(layer, from, to) { layer.inPoint = from / FPS; if (to !== null && to !== undefined) layer.outPoint = to / FPS; return { l: layer, trimmed: true }; }
    function animator(layer, name) {
      var an = layer.property("ADBE Text Properties").property("ADBE Text Animators").addProperty("ADBE Text Animator");
      an.name = name;
      return { an: an, sel: an.property("ADBE Text Selectors").addProperty("ADBE Text Selector"), props: an.property("ADBE Text Animator Properties") };
    }
    function motionTextAnimator(layer, S) {
      for (var i = 0; i < S.ranges.length; i++) {
        var range = S.ranges[i], an = animator(layer, "MotionForge Stagger " + (i + 1));
        an.props.addProperty("ADBE Text Position 3D").setValue([S.offset[0], S.offset[1], 0]);
        an.props.addProperty("ADBE Text Opacity").setValue(S.opacity);
        if (S.scale[0] !== 100 || S.scale[1] !== 100)
          an.props.addProperty("ADBE Text Scale 3D").setValue([S.scale[0], S.scale[1], 100]);
        if (S.rotation) an.props.addProperty("ADBE Text Rotation").setValue(S.rotation);
        var select = an.sel, advanced = select.property("ADBE Text Range Advanced");
        advanced.property("ADBE Text Range Type2").setValue(2); // characters excluding spaces
        advanced.property("ADBE Text Range Units").setValue(2); // index
        select.property("ADBE Text Index End").setValue(range.last);
        select.property("ADBE Text Index Start").setValue(range.first);
        apply(advanced.property("ADBE Text Selector Max Amount"), range.amount, scalarValue);
      }
    }
    function colourAnimator(layer, colors) {
      var fc = animator(layer, "Colour").props.addProperty("ADBE Text Fill Color");
      var t = [], v = [];
      for (var i = 0; i < colors.length; i++) { t.push(colors[i][0] / FPS); v.push(colors[i][1]); }
      fc.setValuesAtTimes(t, v);
      for (var j = 0; j < colors.length; j++) if (colors[j][2]) fc.setInterpolationTypeAtKey(j + 1, LINEAR, HOLD);
    }
    function shimmerTextLayers(comp, L, dur) {
      var S = L.shimmer;
      var tl = makeText(comp, L, L.plan ? (L.plan.txt || L.doc0.txt) : L.doc0.txt);
      tl.name = "ShimmerText · " + L.k;
      var mt = tl.duplicate();
      mt.name = "Shimmer Matte · " + L.k;
      srcOf(mt).expression = "thisComp.layer(" + jsStr(tl.name) + ").text.sourceText;";
      // Soft-feathered tilted gradient sweep bar (live Text Layer acts as ALPHA Track Matte)
      var sb = comp.layers.addShape();
      sb.name = "ShimmerSweep · " + L.k;
      sb.moveBefore(tl);
      var gp = sb.property("ADBE Root Vectors Group").addProperty("ADBE Vector Group");
      gp.name = "SweepBar";
      var vc = gp.property("ADBE Vectors Group");
      var rc = vc.addProperty("ADBE Vector Shape - Rect");
      rc.property("ADBE Vector Rect Size").setValue([Math.max(16, S.w * 0.34), Math.max(40, S.h * 1.6)]);
      var fl = vc.addProperty("ADBE Vector Graphic - Fill");
      fl.property("ADBE Vector Fill Color").setValue([S.peak[0], S.peak[1], S.peak[2]]);
      fl.property("ADBE Vector Fill Opacity").setValue(S.peak[3] * 100);
      var gb = sb.property("ADBE Effect Parade").addProperty("ADBE Gaussian Blur 2");
      gb.property("ADBE Gaussian Blur 2-0003").setValue(0);
      gb.property("ADBE Gaussian Blur 2-0002").setValue(2); // Horizontal blur for smooth gradient falloff
      gb.property("ADBE Gaussian Blur 2-0001").setValue(Math.max(20, S.w * 0.36));
      var tr = sb.property("ADBE Transform Group");
      tr.property("ADBE Anchor Point").setValue([0, 0]);
      tr.property("ADBE Rotate Z").setValue(S.angle);
      tr.property("ADBE Position").dimensionsSeparated = true;
      apply(tr.property("ADBE Position_0"), S.cx, function (v) { return v[0]; });
      apply(tr.property("ADBE Position_1"), S.cy, function (v) { return v[0]; });
      sb.setParentWithJump(tl);
      sb.setTrackMatte(mt, TrackMatteType.ALPHA);
      mt.enabled = false;
      return [{ l: tl, internalMatte: true }, { l: mt, internalMatte: true },
              { l: sb, internalMatte: true, innerParent: true }];
    }
    function textLayers(comp, L, dur) {
      if (L.shimmer) return shimmerTextLayers(comp, L, dur);
      var P = L.plan, out = [], lay, i;
      if (P.mode === "static") out.push({ l: makeText(comp, L, P.txt) });
      else if (P.mode === "counter") {
        lay = makeText(comp, L, L.doc0.txt);
        var src;
        if (P.linear) src = "// the number follows time\nvar v = Math.floor(" + P.linear.a.toFixed(6) + " + " + P.linear.b.toFixed(6) + " * time + 1e-6);\n";
        else {
          var sl = lay.property("ADBE Effect Parade").addProperty("ADBE Slider Control"); sl.name = "Count";
          var spp = sl.property("ADBE Slider Control-0001"), ts = [], vs = [];
          for (i = 0; i < P.keys.length; i++) { ts.push(P.keys[i][0] / FPS); vs.push(P.keys[i][1]); }
          spp.setValuesAtTimes(ts, vs); holdAll(spp);
          src = "// the Count slider drives the number\nvar v = Math.round(effect(\"Count\")(1));\n";
        }
        var rad = [], pads = [], parts = [];
        for (i = 0; i < P.rad.length; i++) { rad.push(P.rad[i] === null ? 0 : P.rad[i]); pads.push(P.pads[i]); }
        for (i = 0; i < P.parts.length; i++) parts.push(jsStr(P.parts[i]));
        src += "var rad = [" + rad.join(",") + "], pads = [" + pads.join(",") + "], parts = [" + parts.join(",") + "];\n" +
          "var g = [];\nfor (var i = rad.length - 1; i > 0; i--) { g[i] = v % rad[i]; v = Math.floor(v / rad[i]); }\ng[0] = v;\n" +
          "var s = parts[0];\nfor (i = 0; i < g.length; i++) { var t = String(g[i]); while (t.length < pads[i]) t = \"0\" + t; s += t + parts[i + 1]; }\ns;";
        srcOf(lay).expression = src;
        out.push({ l: lay });
      } else if (P.mode === "typing") {
        for (i = 0; i < P.before.length; i++) if (P.before[i][0] !== "") { lay = makeText(comp, L, P.before[i][0]); out.push(trim(lay, P.before[i][1], P.before[i][2])); }
        lay = makeText(comp, L, P.final);
        out.push(trim(lay, P.from, null));
        var ty = animator(lay, "Typing");
        ty.props.addProperty("ADBE Text Opacity").setValue(0);
        var st = ty.sel.property("ADBE Text Percent Start"), tt = [], tv = [];
        for (i = 0; i < P.keys.length; i++) { tt.push(P.keys[i][0] / FPS); tv.push(100 * P.keys[i][1] / P.final.length); }
        st.setValuesAtTimes(tt, tv); holdAll(st);
      } else if (P.mode === "split") {
        for (i = 0; i < P.parts.length; i++) if (P.parts[i][0] !== "") { lay = makeText(comp, L, P.parts[i][0]); out.push(trim(lay, P.parts[i][1], P.parts[i][2])); }
      } else if (P.mode === "table") {
        lay = makeText(comp, L, P.rows[P.rows.length - 1][1]);
        var rows = [];
        for (i = 0; i < P.rows.length; i++) rows.push("[" + (P.rows[i][0] / FPS).toFixed(4) + ", " + jsStr(P.rows[i][1]) + "]");
        srcOf(lay).expression = "// [time, text] steps: edit the strings or times\nvar K = [" + rows.join(",\n  ") + "];\n" +
          "var s = K[0][1];\nfor (var i = 0; i < K.length && K[i][0] <= time + 0.0001; i++) s = K[i][1];\ns;";
        out.push({ l: lay });
      }
      if (P.colors) for (i = 0; i < out.length; i++) colourAnimator(out[i].l, P.colors);
      return out;
    }

    // ------------------------------------------------------------ shapes
    // a rectangle drawn from its top-left: its centre is (size + c) / 2. Static size: a value; animated size: an expression
    // tied to the Size property, so the eased Size keys drive it (spatial properties cannot carry fitted eases)
    function centreRect(rect, sizeTr, c) {
      var pos = rect.property("ADBE Vector Rect Position");
      if (sizeTr.v !== undefined) { var sz = rect.property("ADBE Vector Rect Size").value; pos.setValue([(sz[0] + c) / 2, (sz[1] + c) / 2]); return; }
      pos.expression = "// centred on the box: follows the Size keys\nvar s = thisProperty.propertyGroup(1).size;\n[(s[0] + " + c + ") / 2, (s[1] + " + c + ") / 2];";
    }
    function boxLayer(comp, L) {
      var layer = comp.layers.addShape();
      var contents = layer.property("ADBE Root Vectors Group");
      var main = rectGroup(contents, "Box");
      var bw0 = first(L.border)[0];
      apply(main.r.property("ADBE Vector Rect Size"), L.size, function (v) { return [Math.max(0, v[0] - bw0), Math.max(0, v[1] - bw0)]; });
      centreRect(main.r, L.size, bw0);
      apply(main.r.property("ADBE Vector Rect Roundness"), L.r, function (v) { return Math.max(0, v[0] - bw0 / 2); });
      if (anyOf(L.border, function (v) { return v[0] > 0 && v[4] > 0.001; })) {
        var st = main.c.addProperty("ADBE Vector Graphic - Stroke");
        apply(st.property("ADBE Vector Stroke Width"), L.border, function (v) { return v[0]; });
        apply(st.property("ADBE Vector Stroke Color"), L.border, function (v) { return [v[1], v[2], v[3]]; });
        apply(st.property("ADBE Vector Stroke Opacity"), L.border, function (v) { return v[0] > 0 ? v[4] * 100 : 0; });
        if (anyOf(L.dash, function (v) { return v === 1; })) {
          var ds = st.property("ADBE Vector Stroke Dashes");
          ds.addProperty("ADBE Vector Stroke Dash 1").setValue(10);
          apply(ds.addProperty("ADBE Vector Stroke Gap 1"), L.dash, function (v) { return v === 1 ? 7 : 0; }, true);
        }
      }
      if (L.grad) { // Gradient Fill white -> black along the CSS gradient line; Tint (effects) maps it onto the two colours
        var gfl = main.c.addProperty("ADBE Vector Graphic - G-Fill");
        gfl.property("ADBE Vector Grad Type").setValue(L.grad.type);
        gfl.property("ADBE Vector Grad Start Pt").setValue(L.grad.a);
        gfl.property("ADBE Vector Grad End Pt").setValue(L.grad.b);
      } else if (anyOf(L.bg, function (v) { return v[3] > 0.001; })) {
        var fl = main.c.addProperty("ADBE Vector Graphic - Fill");
        apply(fl.property("ADBE Vector Fill Color"), L.bg, function (v) { return [v[0], v[1], v[2]]; });
        apply(fl.property("ADBE Vector Fill Opacity"), L.bg, function (v) { return v[3] * 100; });
      }
      if (anyOf(L.outline, function (v) { return v[0] > 0 && v[4] > 0.001; })) {
        var o = first(L.outline), ol = rectGroup(contents, "Outline");
        apply(ol.r.property("ADBE Vector Rect Size"), L.size, function (v) { return [v[0] + 2 * o[5] + o[0], v[1] + 2 * o[5] + o[0]]; });
        centreRect(ol.r, L.size, -(2 * o[5] + o[0]));
        apply(ol.r.property("ADBE Vector Rect Roundness"), L.r, function (v) { return v[0] + o[5] + o[0] / 2; });
        var os = ol.c.addProperty("ADBE Vector Graphic - Stroke");
        apply(os.property("ADBE Vector Stroke Width"), L.outline, function (v) { return Math.max(0.01, v[0]); });
        apply(os.property("ADBE Vector Stroke Color"), L.outline, function (v) { return [v[1], v[2], v[3]]; });
        apply(os.property("ADBE Vector Stroke Opacity"), L.outline, function (v) { return v[0] > 0 ? v[4] * 100 : 0; });
      }
      if (L.shadow) { // hard offset shadow: a copy of the box under it
        var sh = rectGroup(contents, "Shadow");
        apply(sh.r.property("ADBE Vector Rect Size"), L.size, function (v) { return [v[0], v[1]]; });
        centreRect(sh.r, L.size, 0);
        apply(sh.r.property("ADBE Vector Rect Roundness"), L.r, function (v) { return v[0]; });
        var sf = sh.c.addProperty("ADBE Vector Graphic - Fill");
        apply(sf.property("ADBE Vector Fill Color"), L.shadow, function (v) { return [v[2], v[3], v[4]]; });
        apply(sf.property("ADBE Vector Fill Opacity"), L.shadow, function (v) { return v[5] * 100; });
        apply(sh.g.property("ADBE Vector Transform Group").property("ADBE Vector Position"), L.shadow, function (v) { return [v[0], v[1]]; });
      }
      transform(layer, L);
      effects(layer, L);
      return layer;
    }

    // ------------------------------------------------------------ inline svg as a shape layer: one group per svg shape,
    // later shapes first (the top of a group list paints in front), each with its paths, Trim Paths, Stroke, Fill.
    // Groups are fetched by index after every addition (adding properties can invalidate earlier references).
    function subsOf(flat, struct) {
      var out = [], p = 0;
      for (var s = 0; s < struct.length; s++) {
        var n = struct[s][0], v = [], ii = [], oo = [], j;
        for (j = 0; j < n; j++) v.push([flat[p + 2 * j], flat[p + 2 * j + 1]]); p += 2 * n;
        for (j = 0; j < n; j++) ii.push([flat[p + 2 * j] - v[j][0], flat[p + 2 * j + 1] - v[j][1]]); p += 2 * n;
        for (j = 0; j < n; j++) oo.push([flat[p + 2 * j] - v[j][0], flat[p + 2 * j + 1] - v[j][1]]); p += 2 * n;
        var sh = new Shape(); sh.vertices = v; sh.inTangents = ii; sh.outTangents = oo; sh.closed = struct[s][1] === 1;
        out.push(sh);
      }
      return out;
    }
    function vsvgLayer(comp, L) {
      var layer = comp.layers.addShape();
      function root() { return layer.property("ADBE Root Vectors Group"); }
      for (var ii = L.items.length - 1; ii >= 0; ii--) {
        var it = L.items[ii];
        root().addProperty("ADBE Vector Group").name = it.name;
        var gi = root().numProperties;
        var G = function () { return root().property(gi); }, C = function () { return G().property("ADBE Vectors Group"); };
        // paths: static, or keys (linear: path values carry no temporal ease)
        var nS = it.struct.length, keyed = it.geom.v === undefined, s, j;
        for (s = 0; s < nS; s++) C().addProperty("ADBE Vector Shape - Group");
        if (!keyed) { var st0 = subsOf(it.geom.v, it.struct); for (s = 0; s < nS; s++) C().property(s + 1).property("ADBE Vector Shape").setValue(st0[s]); }
        else {
          var tms = [], per = [];
          for (j = 0; j < it.geom.k.length; j++) { tms.push(it.geom.k[j][0] / FPS); per.push(subsOf(it.geom.k[j][1], it.struct)); }
          for (s = 0; s < nS; s++) {
            var vs = []; for (j = 0; j < per.length; j++) vs.push(per[j][s]);
            var pp2 = C().property(s + 1).property("ADBE Vector Shape");
            pp2.setValuesAtTimes(tms, vs);
            // a straight morph with an in-out ease: influence from the fitted ease, speed 0 at both ends
            if (it.geom.shapeEase && pp2.numKeys === it.geom.k.length) for (j = 0; j < it.geom.k.length - 1; j++) {
              var se = it.geom.k[j][2]; if (!se) continue;
              pp2.setTemporalEaseAtKey(j + 1, pp2.keyInTemporalEase(j + 1), [new KeyframeEase(0, Math.max(0.1, Math.min(100, se[0] * 100)))]);
              pp2.setTemporalEaseAtKey(j + 2, [new KeyframeEase(0, Math.max(0.1, Math.min(100, se[1] * 100)))], pp2.keyOutTemporalEase(j + 2));
              pp2.setInterpolationTypeAtKey(j + 1, pp2.keyInInterpolationType(j + 1), BEZIER);
              pp2.setInterpolationTypeAtKey(j + 2, BEZIER, pp2.keyOutInterpolationType(j + 2));
            }
          }
        }
        if (it.trim) {
          C().addProperty("ADBE Vector Filter - Trim");
          var ti = C().numProperties;
          apply(C().property(ti).property("ADBE Vector Trim Start"), it.trim.s, function (v) { return v[0]; });
          apply(C().property(ti).property("ADBE Vector Trim End"), it.trim.e, function (v) { return v[0]; });
          apply(C().property(ti).property("ADBE Vector Trim Offset"), it.trim.o, function (v) { return v[0]; });
        }
        if (it.stroke) {
          C().addProperty("ADBE Vector Graphic - Stroke");
          var si = C().numProperties;
          apply(C().property(si).property("ADBE Vector Stroke Color"), it.stroke, function (v) { return [v[0], v[1], v[2]]; });
          apply(C().property(si).property("ADBE Vector Stroke Opacity"), it.stroke, function (v) { return v[3] * 100; });
          apply(C().property(si).property("ADBE Vector Stroke Width"), it.sw, function (v) { return Math.max(0, v[0]); });
          C().property(si).property("ADBE Vector Stroke Line Cap").setValue(it.cap);
          C().property(si).property("ADBE Vector Stroke Line Join").setValue(it.join);
          if (it.join === 1) C().property(si).property("ADBE Vector Stroke Miter Limit").setValue(it.ml); // hidden for round / bevel joins
          if (it.dash) {
            var dn = ["Dash 1", "Gap 1", "Dash 2", "Gap 2", "Dash 3", "Gap 3"], arr = it.dash.arr.length % 2 ? it.dash.arr.concat(it.dash.arr) : it.dash.arr;
            for (j = 0; j < Math.min(6, arr.length); j++) C().property(si).property("ADBE Vector Stroke Dashes").addProperty("ADBE Vector Stroke " + dn[j]).setValue(arr[j]);
            C().property(si).property("ADBE Vector Stroke Dashes").addProperty("ADBE Vector Stroke Offset").setValue(it.dash.off);
          }
        }
        if (it.fill) {
          C().addProperty("ADBE Vector Graphic - Fill");
          var fi2 = C().numProperties;
          C().property(fi2).property("ADBE Vector Fill Rule").setValue(it.fr);
          apply(C().property(fi2).property("ADBE Vector Fill Color"), it.fill, function (v) { return [v[0], v[1], v[2]]; });
          apply(C().property(fi2).property("ADBE Vector Fill Opacity"), it.fill, function (v) { return v[3] * 100; });
        }
        apply(G().property("ADBE Vector Transform Group").property("ADBE Vector Group Opacity"), it.op, function (v) { return v[0]; });
      }
      transform(layer, L);
      effects(layer, L);
      return layer;
    }

    // ------------------------------------------------------------ footage layers
    function fitOf(L) { // object-fit -> footage scale [sx, sy] and the box offset of the scaled content
      var nw = L.nw || L.w, nh = L.nh || L.h, sx = L.w / nw, sy = L.h / nh, s;
      if (L.fit === "contain" || L.fit === "scale-down") { s = Math.min(sx, sy); if (L.fit === "scale-down") s = Math.min(1, s); sx = sy = s; }
      else if (L.fit === "cover") { s = Math.max(sx, sy); sx = sy = s; }
      else if (L.fit === "none") { sx = sy = 1; }
      var cw = nw * sx, ch = nh * sy;
      function off(v, free) { v = String(v); if (v === "left" || v === "top") return 0; if (v === "right" || v === "bottom") return free; if (v === "center") return free / 2; if (/%$/.test(v)) return free * parseFloat(v) / 100; return parseFloat(v) || 0; }
      // footage pixels per natural pixel (a rasterised SVG is larger than its natural size)
      var kx = L.fileW ? nw / L.fileW : 1, ky = L.fileH ? nh / L.fileH : 1;
      return { sx: sx * kx, sy: sy * ky, ox: off(L.opos[0], L.w - cw), oy: off(L.opos[1], L.h - ch), cw: cw, ch: ch };
    }
    // Keep the plate 2D. The outer layer retimes the whole shot, including any
    // user-added 3D annotations. A separate camera space also isolates dissolves.
    function cameraShot(L, item) {
      var data = readJSON(MEDIA + L.cameraSync), frames = data.samples;
      var w = data.width, h = data.height, s = data.units, duration = frames.length / data.fps;
      var shot = proj.items.addComp("3D - " + L.label, w, h, 1, duration, data.fps);
      shot.parentFolder = fComps;
      shot.preserveNestedFrameRate = true;
      var plate = shot.layers.add(item);
      plate.threeDLayer = false;
      var cam = shot.layers.addCamera("Three Camera", [w/2,h/2]);
      cam.autoOrient = AutoOrientType.CAMERA_OR_POINT_OF_INTEREST;
      var times = [], pos = [], poi = [], roll = [], zoom = [], i, j, pose, m;
      function xyz(v) { return [w/2+s*v[0], h/2-s*v[1], -s*v[2]]; }
      function keys(prop, values) {
        prop.setValuesAtTimes(times, values);
        for (var k=1; k<=prop.numKeys; k++) prop.setInterpolationTypeAtKey(k,HOLD,HOLD);
      }
      for (i=0; i<frames.length; i++) {
        pose = frames[i].data;
        m = pose.matrixWorld;
        times.push(i/data.fps);
        pos.push(xyz([m[12],m[13],m[14]]));
        poi.push(xyz([m[12]-m[8],m[13]-m[9],m[14]-m[10]]));
        roll.push(Math.atan2(-m[1],m[5])*180/Math.PI);
        zoom.push(h*pose.projectionMatrix[5]/2);
      }
      var tr = cam.property("ADBE Transform Group");
      keys(tr.property("ADBE Position"),pos);
      keys(tr.property("ADBE Anchor Point"),poi);
      keys(tr.property("ADBE Rotate Z"),roll);
      keys(cam.property("ADBE Camera Options Group").property("ADBE Camera Zoom"),zoom);
      for (j=0; j<frames[0].data.points.length; j++) {
        var node = shot.layers.addNull(duration), values = [];
        node.source.parentFolder = fSolids;
        node.threeDLayer = true;
        node.name = "Anchor - " + frames[0].data.points[j].id;
        for (i=0; i<frames.length; i++) values.push(xyz(frames[i].data.points[j].world));
        keys(node.property("ADBE Transform Group").property("ADBE Position"),values);
      }
      return shot;
    }
    function footageLayer(comp, L, item) {
      var layer = comp.layers.add(item), f = fitOf(L);
      transform(layer, L, [f.sx, f.sy], [-f.ox / f.sx, -f.oy / f.sy]);
      // crop to the element box (cover / fixed size) and round its corners
      if (f.cw > L.w + 0.5 || f.ch > L.h + 0.5 || f.ox < -0.5 || f.oy < -0.5 || L.r > 0.5) {
        var mk = layer.property("ADBE Mask Parade").addProperty("ADBE Mask Atom");
        mk.name = "Element box";
        mk.property("ADBE Mask Shape").setValue(rrectShape(-f.ox / f.sx, -f.oy / f.sy, L.w / f.sx, L.h / f.sy, (L.r || 0) / f.sx));
      }
      effects(layer, L);
      return layer;
    }
    function motionMasks(layer, L) {
      if (!L.masks) return;
      var fit = (L.t === "image" || L.t === "video") ? fitOf(L) : null;
      var masks = layer.property("ADBE Mask Parade");
      for (var m = 0; m < L.masks.length; m++) {
        var spec = L.masks[m];
        if (spec.empty) { layer.enabled = false; return; }
        var data = spec.flat.slice(0);
        if (fit) for (var k = 0; k < data.length; k += 2) {
          data[k] = (data[k] - fit.ox) / fit.sx;
          data[k + 1] = (data[k + 1] - fit.oy) / fit.sy;
        }
        var shapes = subsOf(data, spec.structure);
        for (var j = 0; j < shapes.length; j++) {
          var mode = spec.inverted ? MaskMode.SUBTRACT : (!masks.numProperties ? MaskMode.ADD : MaskMode.INTERSECT);
          if (spec.evenOdd && j) mode = MaskMode.DIFFERENCE;
          var item = masks.addProperty("ADBE Mask Atom");
          item.maskMode = mode;
          item.property("ADBE Mask Shape").setValue(shapes[j]);
        }
      }
    }
    function scalarValue(v) { return v[0]; }
    function motionEffects(layer, L) {
      if (!L.motionEffects) return;
      // Re-resolve after every apply: an elastic slider can invalidate the effect reference.
      var idx, name;
      function param(n) {
        return layer.property("ADBE Effect Parade").property(idx).property(name + "-000" + n);
      }
      for (var i = 0; i < L.motionEffects.length; i++) {
        var e = L.motionEffects[i], group = layer.property("ADBE Effect Parade");
        if (e.type === "blur") name = "ADBE Gaussian Blur 2";
        else if (e.type === "ramp") name = "ADBE Ramp";
        else if (e.type === "tint") name = "ADBE Tint";
        else if (e.type === "hue_saturation") name = "ADBE Color Balance (HLS)";
        else name = "ADBE Drop Shadow";
        if (!group.canAddProperty(name) && e.type === "blur" && group.canAddProperty("ADBE Gaussian Blur")) {
          name = "ADBE Gaussian Blur";
          log("  " + L.k + ": using legacy Gaussian Blur");
        }
        if (!group.canAddProperty(name)) throw Error(L.k + ": effect unavailable: " + name);
        idx = group.addProperty(name).propertyIndex;
        if (e.type === "blur") {
          if (param(3)) param(3).setValue(0);
          apply(param(1), e.radius, scalarValue);
        } else if (e.type === "ramp") {
          param(1).setValue(e.start);
          param(2).setValue(e.rgb);
          param(3).setValue(e.end);
          param(4).setValue(e.rgb2);
          apply(param(7), e.opacity, function (v) { return (1-v[0])*100; });
        } else if (e.type === "tint") {
          param(1).setValue(e.rgb);
          param(2).setValue(e.rgb);
          apply(param(3), e.opacity, function (v) { return v[0]*100; });
        } else if (e.type === "hue_saturation") {
          apply(param(1), e.hue, scalarValue);
          apply(param(3), e.saturation, scalarValue);
        } else {
          param(1).setValue(e.rgb);
          apply(param(2), e.opacity, function (v) { return v[0]*255; });
          apply(param(3), e.angle, scalarValue);
          apply(param(4), e.distance, scalarValue);
          apply(param(5), e.radius, scalarValue);
        }
      }
    }
    function remapTime(layer, L, duration, sourceFps) {
      if (!duration) return;
      var rate = L.rate === undefined ? 1 : L.rate, t0 = L.inF / FPS, inMedia = L.mediaStart || 0;
      var end = Math.max(0, duration - (sourceFps ? 1 / sourceFps : 1 / FPS));
      if (rate < 0 && !inMedia) inMedia = end;
      if (L.reverseTrim) inMedia += L.reverseTrim * rate;
      layer.timeRemapEnabled = true;
      var remap = layer.property("ADBE Time Remapping");
      var prefix = "var m=" + inMedia + " + (time-" + t0 + ")*" + rate + ";\n";
      if (L.timeRemap) {
        // Seed real keys first. Removing the last default key can disable remapping.
        var wanted = [], j, k;
        for (j = 0; j < L.timeRemap.k.length; j++) {
          wanted.push(L.timeRemap.k[j][0] / FPS);
          remap.setValueAtTime(wanted[j], L.timeRemap.k[j][1][0]);
        }
        for (j = remap.numKeys; j > 0; j--) {
          for (k = 0; k < wanted.length; k++) if (Math.abs(remap.keyTime(j)-wanted[k]) < 1e-6) break;
          if (k === wanted.length) remap.removeKey(j);
        }
        apply(remap, L.timeRemap, scalarValue);
        remap = layer.property("ADBE Time Remapping");
        prefix = remap.expression ? remap.expression + "\nvar m=v;\n" : "var m=value;\n";
      }
      remap.expression = prefix +
        (L.loop ? "Math.max(0,m-Math.floor((m+1e-9)/" + duration + ")*" + duration + ")" : "Math.max(0,Math.min(m," + end + "))") + ";";
      layer.inPoint = t0;
      layer.outPoint = L.outF / FPS;
    }
    function seqLayer(comp, L, dur) {
      var item = L.pngs > 1 ? importFile(L.dir + "/f_00000.png", { seq: true, fps: L.seqFps, folder: fSeq }) : importFile(L.dir + "/f_00000.png", { folder: fSeq });
      var layer = comp.layers.add(item);
      if (L.pngs > 1 && L.startF) layer.startTime = L.startF / FPS;
      if (L.pngs > 1 && L.seq && L.seq.length) {
        // a frame that holds reuses its PNG: Time Remap maps each sequence frame to its PNG; keys only where the step changes.
        // After Effects' two default keys are overwritten in place, never removed (removing them can loop forever)
        layer.timeRemapEnabled = true;
        var tr = layer.property("ADBE Time Remapping"), seq = L.seq, n = seq.length, sf = L.seqFps;
        var times = [], vals = [];
        for (var f = 0; f < n; f++) {
          var steady = f > 0 && f < n - 1 && seq[f] - seq[f - 1] === seq[f + 1] - seq[f];
          if (!steady) { times.push(f / sf); vals.push(Math.max(0, seq[f]) / sf); }
        }
        tr.setValuesAtTimes(times, vals);
        for (var j = 1; j <= tr.numKeys; j++) {
          var fr = Math.min(n - 1, Math.max(0, Math.round(tr.keyTime(j) * sf))), want = Math.max(0, seq[fr]) / sf;
          if (Math.abs(tr.keyValue(j) - want) > 1e-4) tr.setValueAtKey(j, want);
        }
      }
      layer.outPoint = dur;
      var m = L.scaleMul || 1;
      transform(layer, L, [m, m], L.offset ? [-L.offset[0] / m, -L.offset[1] / m] : null); // the PNG starts pad px before the box
      effects(layer, L);
      return layer;
    }

    // ------------------------------------------------------------ compositions
    // the root composition's name must be unique in the project (a build into an open project may meet an earlier one):
    // verify renders it by name, written to ae_root.txt
    var rootName = projName, taken = {};
    for (var ii = 1; ii <= proj.numItems; ii++) if (proj.item(ii) instanceof CompItem) taken[proj.item(ii).name] = true;
    for (var sfx = 2; taken[rootName]; sfx++) rootName = projName + " " + sfx;
    writeFile(OUT + "ae_root.txt", rootName);
    var COMP = {}, META = {};
    for (var ci = 0; ci < M.comps.length; ci++) {
      var mc = M.comps[ci];
      var cc = proj.items.addComp(mc.parent ? mc.label : rootName, mc.w || M.width, mc.h || M.height, 1, Math.max(1, mc.frames) / FPS, FPS);
      cc.parentFolder = (!mc.parent || mc.folder === "master") ? fMaster : (mc.folder === "scenes" ? fScenes : fComps);
      var bg = cssRGB(mc.bg);
      cc.bgColor = bg && bg.a > 0.01 ? bg.c : [0, 0, 0];
      COMP[mc.cid] = cc; META[mc.cid] = mc;
    }
    var totals = { layers: 0, failed: 0 };
    for (var cj = 0; cj < M.comps.length; cj++) {
      var meta = M.comps[cj], comp = COMP[meta.cid], C = readJSON(OUT + meta.file), dur = comp.duration;
      status(meta.cid + ": building", cj / M.comps.length);
      var bgc = cssRGB(meta.bg);
      if (bgc && bgc.a > 0.01) {
        var solid = comp.layers.addSolid(bgc.c, meta.label + " background", comp.width, comp.height, 1, dur);
        solid.source.parentFolder = fSolids; solid.name = "Background"; solid.locked = true;
        try { solid.label = 12; } catch (eLb) {}
        if (bgc.a < 0.999) solid.property("ADBE Transform Group").property("ADBE Opacity").setValue(bgc.a * 100);
      }
      var made = {}, order = [], nl = C.layers.length, failed = 0;
      for (var i = 0; i < nl; i++) {
        var L = C.layers[i], outL = null, tl = new Date().getTime();
        status(meta.cid + ": layer " + (i + 1) + "/" + nl + " (" + L.t + ") " + L.k,
               (cj + i / Math.max(1, nl + (C.nodes || []).length + 1)) / M.comps.length);
        try {
          if (L.t === "box") {
            var bl = boxLayer(comp, L);
            outL = [{ l: bl }];
            // backdrop-filter: blur() -> an adjustment layer under the box blurring what is behind it, matted by a copy of the
            // box's shape (parented like the box, hidden)
            if (L.bd) {
              var adj = comp.layers.addSolid([1, 1, 1], "Backdrop blur", comp.width, comp.height, 1, dur);
              adj.adjustmentLayer = true; adj.source.parentFolder = fSolids; adj.moveAfter(bl);
              adj.property("ADBE Effect Parade").addProperty("ADBE Gaussian Blur 2");
              adj.property("ADBE Effect Parade").property(1).property("ADBE Gaussian Blur 2-0003").setValue(1); // repeat edge pixels: no dark rim
              apply(adj.property("ADBE Effect Parade").property(1).property("ADBE Gaussian Blur 2-0001"), L.bd, function (v) { return v[0] * BLUR_K; });
              var bm = boxLayer(comp, { size: L.size, r: L.r, bg: { v: [1, 1, 1, 1] }, border: { v: [0, 0, 0, 0, 0] }, dash: { v: 0 }, outline: { v: [0, 0, 0, 0, 0, 0] },
                px: L.px, py: L.py, scale: L.scale, rot: L.rot, op: { v: [100] }, org: L.org });
              bm.name = "Backdrop matte"; bm.enabled = false;
              adj.setTrackMatte(bm, TrackMatteType.ALPHA);
              outL.push({ l: bm });
            }
          }
          else if (L.t === "vsvg") outL = [{ l: vsvgLayer(comp, L) }];
          else if (L.t === "text") outL = textLayers(comp, L, dur);
          else if (L.t === "still") { var ly = comp.layers.add(importFile(L.src, { folder: fImages, name: L.assetName })); var m = L.scaleMul; transform(ly, L, [m, m], [-L.offset[0] / m, -L.offset[1] / m]); effects(ly, L); outL = [{ l: ly }]; }
          else if (L.t === "image") outL = [{ l: footageLayer(comp, L, importFile(L.src, { folder: fImages, name: L.assetName })) }];
          else if (L.t === "video") {
            var videoItem = importFile(L.src, { folder: fVideo, name: L.assetName });
            if (L.straightAlpha && videoItem.mainSource.hasAlpha) videoItem.mainSource.alphaMode = AlphaMode.STRAIGHT;
            else if (L.premulAlpha && videoItem.mainSource.hasAlpha) { videoItem.mainSource.alphaMode = AlphaMode.PREMULTIPLIED; videoItem.mainSource.premulColor = [0, 0, 0]; }
            var vl = footageLayer(comp, L, L.cameraSync ? cameraShot(L, videoItem) : videoItem);
            remapTime(vl, L, L.sourceDuration || vl.source.duration, L.sourceFps);
            if (vl.hasAudio) {
              if (L.muted || !L.audio) vl.audioEnabled = false;
              else if (L.vol !== 1) { var dB = L.vol > 0 ? 20 * Math.log(L.vol) / Math.LN10 : -96; vl.property("ADBE Audio Group").property("ADBE Audio Levels").setValue([dB, dB]); }
            }
            outL = [{ l: vl, trimmed: true }];
          }
          else if (L.t === "canvas" || L.t === "seq") outL = [{ l: seqLayer(comp, L, dur) }];
          else if (L.t === "comp") {
            var pl = comp.layers.add(COMP[L.cid]);
            if (L.collapse) pl.collapseTransformation = true;
            pl.startTime = L.startF / FPS;
            transform(pl, L);
            effects(pl, L);
            if (L.inF !== null && L.inF !== undefined) pl.inPoint = Math.max(0, L.inF / FPS);
            if (L.outF !== null && L.outF !== undefined) pl.outPoint = Math.min(dur, L.outF / FPS);
            if (L.timeRemap || L.loop || L.mediaStart || (L.rate !== undefined && L.rate !== 1)) remapTime(pl, L, pl.source.duration, FPS);
            pl.name = META[L.cid].label;
            outL = [{ l: pl, trimmed: true }];
          }
        } catch (err) {
          failed++;
          log("  " + meta.cid + ": " + L.t + " " + L.k + " -> " + err.toString() + (err.line ? " (line " + err.line + ")" : ""));
          outL = null;
        }
        if (outL && outL.length) {
          for (var u = 0; u < outL.length; u++) {
            var lay = outL[u].l;
            if (L.t !== "text" && lay.name !== "Backdrop matte") lay.name = L.label || L.k;
            if (!outL[u].trimmed) {
              lay.inPoint = L.inF === undefined ? 0 : L.inF / FPS;
              lay.outPoint = L.outF === undefined ? dur : Math.min(dur, L.outF / FPS);
            }
            if (!outL[u].innerParent) {
              try {
                motionMasks(lay, L);
                motionEffects(lay, L);
              } catch (errFX) {
                failed++;
                log("  " + meta.cid + ": masks/effects " + L.k + " -> " + errFX.toString());
              }
            }
            if (L.enabled === false) lay.enabled = false;
            if (L.shy) lay.shy = true;
            if (L.labelColor) try { lay.label = L.labelColor; } catch (eLb) {}
          }
          made[L.k] = { layers: outL, clip: L.clip, parent: L.parent }; order.push(L.k);
        }
        var took = (new Date().getTime() - tl) / 1000;
        if (took > 3) log("  slow layer " + meta.cid + " " + (i + 1) + " (" + L.t + "): " + took.toFixed(1) + "s");
      }
      // mattes: overflow-hidden boxes and clip-path shapes, nested mattes matted by their own container
      var mattes = {}, CL = {}, nm = 0;
      for (var z = 0; z < C.clips.length; z++) CL[C.clips[z].k] = C.clips[z];
      var matteFor = function (key) {
        if (mattes[key]) return mattes[key];
        var c = CL[key]; if (!c) return null;
        status(meta.cid + ": matte " + key);
        var ml = comp.layers.addShape(); ml.name = "matte " + key.split("/").slice(-1)[0];
        var grp = ml.property("ADBE Root Vectors Group").addProperty("ADBE Vector Group"); grp.name = "Matte";
        var vec = grp.property("ADBE Vectors Group");
        if (c.kind === "rrect") {
          var rr = vec.addProperty("ADBE Vector Shape - Rect");
          apply(rr.property("ADBE Vector Rect Size"), c.rect, function (v) { return [v[2], v[3]]; });
          apply(rr.property("ADBE Vector Rect Position"), c.rect, function (v) { return [v[0] + v[2] / 2, v[1] + v[3] / 2]; });
          apply(rr.property("ADBE Vector Rect Roundness"), c.rect, function (v) { return v[4]; });
        } else if (c.kind === "ellipse") {
          var el = vec.addProperty("ADBE Vector Shape - Ellipse");
          apply(el.property("ADBE Vector Ellipse Size"), c.ellipse, function (v) { return [v[2] * 2, v[3] * 2]; });
          apply(el.property("ADBE Vector Ellipse Position"), c.ellipse, function (v) { return [v[0], v[1]]; });
        } else {
          var pg = vec.addProperty("ADBE Vector Shape - Group");
          apply(pg.property("ADBE Vector Shape"), c.path, function (v) { return polyShape(v); }, false);
        }
        vec.addProperty("ADBE Vector Graphic - Fill").property("ADBE Vector Fill Color").setValue([1, 1, 1]);
        transform(ml, c);
        ml.enabled = false;
        ml.shy = true;
        ml.locked = true;
        try { ml.label = 6; } catch (eLb) {}
        ml.outPoint = dur;
        mattes[key] = ml; nm++;
        if (c.clip) { var outer = matteFor(c.clip); if (outer) try { ml.setTrackMatte(outer, TrackMatteType.ALPHA); } catch (eM) {} }
        return ml;
      };
      for (var q = 0; q < order.length; q++) {
        var k = order[q], cl = made[k].clip;
        if (!cl) continue;
        var mm = matteFor(cl);
        if (!mm) continue;
        for (var w = 0; w < made[k].layers.length; w++) {
          if (made[k].layers[w].internalMatte) continue;
          try { made[k].layers[w].l.setTrackMatte(mm, TrackMatteType.ALPHA); } catch (e2) { log("  " + meta.cid + ": matte " + k + " -> " + e2.toString()); }
        }
      }
      // parents: Nulls for wrappers that move their children (created last, so they sit on top), then every layer is
      // parented with setParentWithJump: its exported transform is already in the parent's space
      var NODES = C.nodes || [], nullL = {}, npar = 0;
      for (var nd = 0; nd < NODES.length; nd++) {
        var N = NODES[nd];
        status(meta.cid + ": null " + N.k, (cj + (nl + nd) / (nl + NODES.length + 1)) / M.comps.length);
        var nl0 = comp.layers.addNull(dur);
        nl0.name = N.label || "group";
        try { nl0.source.parentFolder = fSolids; } catch (eS) {}
        transform(nl0, N);
        if (N.shearPart) shearTransform(nl0, N);
        nl0.comment = "moves its children: " + N.k.replace(/^node:/, "");
        if (N.shy) nl0.shy = true;
        if (N.labelColor) try { nl0.label = N.labelColor; } catch (eLb) {}
        nullL[N.k] = nl0;
      }
      var layerFor = function (ref) { if (!ref) return null; if (nullL[ref]) return nullL[ref]; if (made[ref]) return made[ref].layers[0].l; return null; };
      var parentTo = function (child, ref, what) {
        var p = layerFor(ref); if (!p) { if (ref) log("  " + meta.cid + ": parent " + ref + " of " + what + " not found"); return; }
        try { child.setParentWithJump(p); npar++; } catch (eP) { log("  " + meta.cid + ": parenting " + what + " -> " + eP.toString()); }
      };
      for (var nd2 = 0; nd2 < NODES.length; nd2++) parentTo(nullL[NODES[nd2].k], NODES[nd2].parent, NODES[nd2].k);
      for (var q2 = 0; q2 < order.length; q2++) {
        var mk2 = made[order[q2]];
        if (mk2.parent) for (var w2 = 0; w2 < mk2.layers.length; w2++) if (!mk2.layers[w2].innerParent) parentTo(mk2.layers[w2].l, mk2.parent, order[q2]);
      }
      for (var mkey in mattes) if (mattes.hasOwnProperty(mkey) && CL[mkey] && CL[mkey].parent) parentTo(mattes[mkey], CL[mkey].parent, mkey);
      // audio owned by this composition (and optional SFX precomps on root)
      var audioPrecomps = {};
      for (var au = 0; au < M.audio.length; au++) {
        var A = M.audio[au];
        if (A.cid !== meta.cid) continue;
        var targetComp = comp;
        if (A.precomp) {
          if (!audioPrecomps[A.precomp]) {
            var ac = proj.items.addComp(A.precomp, comp.width, comp.height, 1, dur, FPS);
            ac.parentFolder = fComps;
            var apl = comp.layers.add(ac);
            apl.name = A.precomp;
            try { apl.label = 9; } catch (eLb) {}
            apl.moveToEnd();
            audioPrecomps[A.precomp] = ac;
          }
          targetComp = audioPrecomps[A.precomp];
        }
        var al = targetComp.layers.add(importFile(A.file, { folder: fAudio, name: A.assetName }));
        al.name = A.label || A.id || "audio";
        try { al.label = A.labelColor || 9; } catch (eLb) {}
        al.startTime = (A.start || 0) - (A.mediaStart || 0);
        al.inPoint = Math.max(0, A.start || 0);
        if (A.dur > 0) al.outPoint = Math.min(targetComp.duration, (A.start || 0) + A.dur);
        if (A.vol !== undefined && A.vol !== 1) { var db = A.vol > 0 ? 20 * Math.log(A.vol) / Math.LN10 : -96; al.property("ADBE Audio Group").property("ADBE Audio Levels").setValue([db, db]); }
        if (A.fadeIn || A.fadeOut) {
          al.property("ADBE Audio Group").property("ADBE Audio Levels").expression =
            "var f=" + (A.fadeIn || 0) + ", g=" + (A.fadeOut || 0) + ";\n" +
            "var a=Math.min(1,f?(time-inPoint)/f:1,g?(outPoint-time)/g:1);\n" +
            "var d=20*Math.log(Math.max(1e-5,a))/Math.LN10; [value[0]+d,value[1]+d];";
        }
        if (A.comment) al.comment = A.comment;
        if (A.enabled === false) { al.audioEnabled = false; al.enabled = false; }
        al.moveToEnd();
      }
      if (meta.hideShy !== false) try { comp.hideShyLayers = true; } catch (eHy) {}
      totals.layers += order.length; totals.failed += failed;
      log(meta.cid + ": " + order.length + " elements, " + nm + " mattes, " + NODES.length + " nulls, " + npar + " parented" + (failed ? ", " + failed + " FAILED" : ""));
      proj.save();
      $.gc();
    }
    var rootComp = COMP[M.root];
    if (!CFG.headless && !M.cameraSync) rootComp.openInViewer();
    if (CFG.frames) {
      // Save the deliverable before adding machine-specific verification settings.
      proj.save();
      try {
        var opts = ["\u5e26\u6709 Alpha \u7684 TIFF \u5e8f\u5217", "TIFF Sequence with Alpha"];
        var sampleTemplate = "";
        for (var vi = 0; vi < CFG.indices.length; vi++) {
          var sample = proj.renderQueue.items.add(rootComp), om = sample.outputModule(1);
          if (!sampleTemplate) {
            var available = om.templates;
            for (var op = 0; op < opts.length && !sampleTemplate; op++) for (var it = 0; it < available.length; it++) {
              if (opts[op] === available[it].replace(/^\s+|\s+$/g, "")) sampleTemplate = available[it];
            }
            for (var ti = 0; ti < available.length && !sampleTemplate; ti++) {
              if (/^\s*[^_]*\bTIFF\b/i.test(available[ti])) sampleTemplate = available[ti];
            }
            if (!sampleTemplate) throw new Error("No lossless TIFF output-module template: " + available.join(", "));
          }
          om.applyTemplate(sampleTemplate);
          om.file = new File(CFG.frames + "/sample-" + CFG.indices[vi] + "-[#####].tif");
          sample.timeSpanStart = CFG.indices[vi] / FPS;
          sample.timeSpanDuration = 1 / FPS;
        }
        proj.save(new File(CFG.verificationAep));
        log("verification template: " + sampleTemplate + " (" + CFG.indices.length + " single frames)");
      } catch (eVerify) { log("VERIFICATION UNAVAILABLE: " + eVerify.toString()); }
    } else if (CFG.movie) {
      var job = proj.renderQueue.items.add(rootComp), output = job.outputModule(1), list = output.templates;
      var selected = "", options = ["H.264 - \u5339\u914d\u6e32\u67d3\u8bbe\u7f6e - 40 Mbps", "H.264 - Match Render Settings - 40 Mbps",
                                       "H.264 - \u5339\u914d\u6e32\u67d3\u8bbe\u7f6e - 15 Mbps", "H.264 - Match Render Settings - 15 Mbps"];
      for (var oi = 0; oi < options.length && !selected; oi++) for (var mi = 0; mi < list.length; mi++) if (options[oi] === list[mi]) selected = list[mi];
      if (!selected) throw new Error("No suitable H.264 output-module template: " + list.join(", "));
      output.applyTemplate(selected);
      output.file = new File(CFG.movie);
      log("output template: " + selected);
    }
    if (!CFG.frames) proj.save();
    var audit = [], counts = { trim: 0, text: 0, shimmer: 0, animators: 0, audio: 0, precomp: 0, shy: 0, comps: 0, keyframes: [] };
    function walk(group) {
      if (group.matchName === "ADBE Vector Filter - Trim") counts.trim++;
      if (group.matchName === "ADBE Text Animator") counts.animators++;
      if (group.matchName === "ADBE Text Document") counts.text++;
      if (group.propertyType === PropertyType.PROPERTY && group.numKeys) counts.keyframes.push(group.numKeys);
      for (var pi = 1; pi <= group.numProperties; pi++) if (group.property(pi)) walk(group.property(pi));
    }
    for (var ci2 = 1; ci2 <= proj.numItems; ci2++) {
      var co = proj.item(ci2);
      if (!(co instanceof CompItem)) continue;
      counts.comps++;
      for (var li = 1; li <= co.numLayers; li++) {
        var lr = co.layer(li);
        if (lr.name.indexOf("ShimmerSweep") === 0 && lr.hasTrackMatte) counts.shimmer++;
        if (lr instanceof AVLayer && lr.source instanceof CompItem) counts.precomp++;
        if (lr.hasAudio) counts.audio++;
        if (lr.shy) counts.shy++;
        audit.push(co.name + " / " + lr.name + (lr.shy ? " [shy]" : ""));
        walk(lr);
      }
    }
    counts.keyframes.sort(function (a, b) { return a-b; });
    writeFile(OUT + "native_audit.txt", "Compositions=" + counts.comps + "\nTrim Paths=" + counts.trim + "\nText layers=" + counts.text +
      "\nText animators=" + counts.animators + "\nShimmer alpha mattes=" + counts.shimmer + "\nAudio layers=" + counts.audio +
      "\nPrecomp layers=" + counts.precomp + "\nShy layers=" + counts.shy + "\nKeyframe counts=" + counts.keyframes.join(",") + "\n" + audit.join("\n"));
    log("saved " + aepFile.fsName + ": " + M.comps.length + " compositions, " + totals.layers + " elements, " + totals.failed + " FAILED");
    if (totals.failed) throw new Error(totals.failed + " native layers failed");
  }
})();
