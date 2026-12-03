"""Build a disposable AEP and render it with an actual localized template."""

import argparse
import csv
import json
import os
import subprocess
import time
from pathlib import Path


def run(args, **kwargs):
    return subprocess.run(args, capture_output=True, encoding="utf-8", errors="replace", **kwargs)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--support-files", type=Path, default=Path(os.environ["ProgramFiles"]) /
                        "Adobe/Adobe After Effects 2025/Support Files")
    args = parser.parse_args()
    afterfx = args.support_files / "AfterFX.exe"
    aerender = args.support_files / "aerender.exe"
    for executable in (afterfx, aerender):
        if not executable.is_file():
            raise FileNotFoundError(executable)

    processes = run(["tasklist", "/FO", "CSV", "/NH"], check=True).stdout
    engine_names = {"afterfx.exe", "afterfx.com", "aerender.exe"}
    if any(row and row[0].lower() in engine_names for row in csv.reader(processes.splitlines())):
        raise RuntimeError("An After Effects session is already running. Use a cold session for this probe.")

    output = Path(__file__).resolve().parent / "results" / "D"
    output.mkdir(parents=True, exist_ok=True)
    attempt = output / str(time.time_ns())
    attempt.mkdir()
    jsx = attempt / "probe.jsx"
    status = attempt / "status.txt"
    project = attempt / "probe.aep"
    movie = attempt / "localized.mp4"
    paths = json.dumps({"status": status.as_posix(), "project": project.as_posix(), "movie": movie.as_posix()})
    jsx.write_text("var paths = " + paths + ";\n" + r'''
var statusFile = new File(paths.status);
statusFile.encoding = "UTF-8";
function saveStatus(text) {
    if (!statusFile.open("w")) throw new Error("Unable to open probe status file");
    statusFile.write(text);
    statusFile.close();
}

app.beginSuppressDialogs();
try {
    if (app.project && (app.project.file || app.project.numItems)) {
        throw new Error("Expected an empty cold-start project");
    }
    if (!app.project) app.newProject();
    var comp = app.project.items.addComp("MotionForge_Phase0", 320, 180, 1, 0.5, 24);
    comp.layers.addSolid([0.82, 0.26, 0.08], "Probe solid", 320, 180, 1);
    var item = app.project.renderQueue.items.add(comp);
    var module = item.outputModule(1);
    var templates = module.templates.join("\n");
    var preferred = "H.264 - \u5339\u914d\u6e32\u67d3\u8bbe\u7f6e - 15 Mbps";
    var fallback = "H.264 - Match Render Settings - 15 Mbps";
    var chosen = templates.split("\n");
    var template = "";
    for (var i = 0; i < chosen.length; i++) if (chosen[i] === fallback) template = fallback;
    for (var j = 0; j < chosen.length; j++) if (chosen[j] === preferred) template = preferred;
    if (!template) throw new Error("H.264 template unavailable:\n" + templates);
    module.applyTemplate(template);
    module.file = new File(paths.movie);
    app.project.save(new File(paths.project));
    saveStatus("DONE\n" + app.version + "\n" + app.isoLanguage + "\n" + template + "\n" + templates);
    app.quit();
} catch (e) {
    saveStatus("FAILED\n" + e.toString());
} finally {
    app.endSuppressDialogs(false);
}
''', encoding="utf-8")

    started = time.perf_counter()
    launch = subprocess.Popen([str(afterfx), "-r", str(jsx)], stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, encoding="utf-8")
    deadline = started + 135
    while time.perf_counter() < deadline:
        if status.is_file():
            lines = status.read_text(encoding="utf-8-sig").splitlines()
            if lines and lines[0] == "FAILED":
                raise RuntimeError("\n".join(lines))
            if len(lines) >= 5 and lines[0] == "DONE" and project.is_file():
                break
        time.sleep(0.25)
    else:
        raise TimeoutError(f"AfterFX -r did not save the probe. See {attempt}")
    try:
        launch.wait(timeout=25)
    except subprocess.TimeoutExpired:
        raise TimeoutError(f"AfterFX saved the AEP but did not exit. See {attempt}") from None
    build_seconds = time.perf_counter() - started

    started = time.perf_counter()
    render = run([str(aerender), "-project", str(project), "-rqindex", "1"], timeout=100)
    render_seconds = time.perf_counter() - started
    (attempt / "aerender.log").write_text(render.stdout + "\n" + render.stderr, encoding="utf-8")
    if render.returncode or not movie.is_file() or not movie.stat().st_size:
        raise RuntimeError(f"aerender failed. See {attempt / 'aerender.log'}")
    inspect = run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_frames", "-show_entries",
                   "stream=codec_name,width,height,nb_read_frames", "-of", "json", str(movie)], check=True)
    stream = json.loads(inspect.stdout)["streams"][0]
    run(["ffmpeg", "-v", "error", "-i", str(movie), "-frames:v", "1", "-vf",
         "scale=1:1", "-pix_fmt", "rgb24", "-f", "rawvideo", str(attempt / "solid.rgb")], check=True)
    rgb = list((attempt / "solid.rgb").read_bytes())
    passed = (lines[2] == "zh_CN" and "匹配渲染设置" in lines[3]
              and stream == {"codec_name": "h264", "width": 320, "height": 180, "nb_read_frames": "12"}
              and len(rgb) == 3 and rgb[0] > rgb[1] + 60 and rgb[1] > rgb[2] + 15)
    report = {"passed": passed, "afterfx": str(afterfx), "aerender": str(aerender), "version": lines[1],
              "locale": lines[2], "template": lines[3], "templates": lines[4:], "stream": stream,
              "decoded_solid_rgb": rgb, "build_seconds": build_seconds, "render_seconds": render_seconds,
              "aep": str(project), "movie": str(movie)}
    raw = json.dumps(report, ensure_ascii=False, indent=2)
    (output / "metrics.json").write_text(raw + "\n", encoding="utf-8")
    print(raw)
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
