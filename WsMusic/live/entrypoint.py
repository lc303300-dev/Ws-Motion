"""Shared user library. Older Live versions must not claim the OSC port."""


def create_instance(c_instance):
    import Live

    if Live.Application.get_application().get_major_version() != 12:
        from ableton.v2.control_surface import ControlSurface

        return ControlSurface(c_instance)
    from .bridge import Surface

    return Surface(c_instance)
