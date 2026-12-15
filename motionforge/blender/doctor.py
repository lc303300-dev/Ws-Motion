"""Read-only runtime probe executed by the installed Blender."""
import json


def main():
    import bpy

    devices = {}
    cycles = bpy.context.preferences.addons.get("cycles")
    if cycles:
        prefs = cycles.preferences
        for backend, *_ in prefs.get_device_types(bpy.context):
            if backend != "NONE":
                devices[backend] = [d.name for d in prefs.get_devices_for_type(backend) if d.type == backend]
    result = dict(version=bpy.app.version_string, cycles=bool(cycles), devices=devices,
                  ffmpegBuiltIn=bool(bpy.app.build_options.codec_ffmpeg))
    print("MOTIONFORGE_BLENDER="+json.dumps(result))


if __name__ == "__main__":
    main()
