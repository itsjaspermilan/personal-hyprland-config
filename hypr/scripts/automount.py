#!/usr/bin/env python3
import sys

import gi

gi.require_version("UDisks", "2.0")
from gi.repository import GLib, UDisks


def mounted(filesystem, result, device):
    try:
        filesystem.call_mount_finish(result)
    except GLib.Error as error:
        print(f"Cannot mount {device}: {error.message}", file=sys.stderr)


def scan(client, present):
    # UDisks also signals manual unmounts. Only mount newly seen filesystems.
    current = set()
    for obj in client.get_object_manager().get_objects():
        filesystem = obj.get_filesystem()
        block = obj.get_block()
        if not filesystem or not block:
            continue
        info = block.props
        if info.hint_system or info.hint_ignore or not info.hint_auto:
            continue
        drive = client.get_drive_for_block(block)
        if not drive or not drive.props.removable:
            continue
        identity = (obj.get_object_path(), info.id_uuid)
        current.add(identity)
        if identity not in present and not filesystem.props.mount_points:
            options = GLib.Variant("a{sv}", {"auth.no_user_interaction": GLib.Variant("b", True)})
            filesystem.call_mount(options, None, mounted, info.device)
    present.clear()
    present.update(current)


if __name__ == "__main__":
    client = UDisks.Client.new_sync(None)
    present = set()
    client.connect("changed", scan, present)
    scan(client, present)
    GLib.MainLoop().run()
