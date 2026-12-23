"""Capture a single window with Hyprland's hyprland-toplevel-export-v1 protocol, in pure Python.

Unlike grim, which copies a screen region (and so also gets whatever overlaps the window or is sliding past),
this asks the compositor for the window's own surface, even when it is on another workspace.

    with Capture() as capture:
        image = capture.window(address)   # address as in `hyprctl clients`, e.g. "0x55fa58dce1e0"

`image` is (width, height, stride, bgra_bytes) or None if the compositor refused. The Wayland wire format is
small enough to speak directly: a request is (object id, size << 16 | opcode, arguments) and file descriptors
travel as SCM_RIGHTS ancillary data. Opcodes below follow wayland.xml and hyprland-toplevel-export-v1.xml.
"""
import array
import mmap
import os
import socket
import struct

DISPLAY, REGISTRY = 1, 2  # object ids must be allocated in order, so the rest come from new_id()
WL_SHM_ARGB8888, WL_SHM_XRGB8888 = 0, 1


class WaylandError(Exception):
    pass


def pad(data):
    return data + b"\0" * (-len(data) % 4)


def string(text):
    data = text.encode() + b"\0"
    return struct.pack("<I", len(data)) + pad(data)


class Capture:
    def __init__(self):
        path = os.path.join(os.environ["XDG_RUNTIME_DIR"], os.environ.get("WAYLAND_DISPLAY", "wayland-0"))
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.connect(path)
        self.next_id = 3
        self.buffer = b""
        self.globals = {}
        self.send(DISPLAY, 1, struct.pack("<I", REGISTRY))  # get_registry
        self.roundtrip()
        self.shm = self.bind("wl_shm", 1)
        self.manager = self.bind("hyprland_toplevel_export_manager_v1", 1)
        self.roundtrip()

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.sock.close()

    def new_id(self):
        self.next_id += 1
        return self.next_id - 1

    def send(self, obj, opcode, args=b"", fd=None):
        message = struct.pack("<II", obj, (8 + len(args)) << 16 | opcode) + args
        ancillary = [(socket.SOL_SOCKET, socket.SCM_RIGHTS, array.array("i", [fd]))] if fd is not None else []
        self.sock.sendmsg([message], ancillary)

    def events(self):
        """Yield (object id, opcode, payload) for each incoming event, blocking for more. Consumers stop it."""
        while True:
            if len(self.buffer) >= 8:
                obj, word = struct.unpack_from("<II", self.buffer)
                size = word >> 16
                if len(self.buffer) >= size:
                    payload, self.buffer = self.buffer[8:size], self.buffer[size:]
                    if obj == DISPLAY and word & 0xFFFF == 0:  # wl_display.error
                        code, length = struct.unpack_from("<II", payload, 4)
                        raise WaylandError(payload[12:12 + length - 1].decode(errors="replace"))
                    yield obj, word & 0xFFFF, payload
                    continue
            data = self.sock.recv(65536)
            if not data:
                raise WaylandError("the compositor closed the connection")
            self.buffer += data

    def roundtrip(self):
        callback = self.new_id()
        self.send(DISPLAY, 0, struct.pack("<I", callback))  # sync
        for obj, opcode, payload in self.events():
            if obj == REGISTRY and opcode == 0:
                name, length = struct.unpack_from("<II", payload)
                self.globals[payload[8:8 + length - 1].decode()] = name
            elif obj == callback:
                return

    def bind(self, interface, version):
        obj = self.new_id()
        if interface not in self.globals:
            raise WaylandError(f"the compositor doesn't offer {interface}")
        self.send(REGISTRY, 0, struct.pack("<I", self.globals[interface]) + string(interface)
                  + struct.pack("<II", version, obj))
        return obj

    def window(self, address):
        """The window's current picture as (width, height, stride, bgra_bytes), or None."""
        frame = self.new_id()
        self.send(self.manager, 0, struct.pack("<IiI", frame, 0, int(address, 16) & 0xFFFFFFFF))
        shape, picture = None, None
        for obj, opcode, payload in self.events():
            if obj != frame:
                continue
            if opcode == 0 and shape is None:  # buffer: the first one is always wl_shm
                shape = struct.unpack("<IIII", payload)
            elif opcode == 6 and shape:  # buffer_done
                picture = self.copy(frame, shape)
                break
            elif opcode == 4 or opcode == 6:  # failed
                break
        self.send(frame, 1)  # destroy
        return picture

    def copy(self, frame, shape):
        shm_format, width, height, stride = shape
        if shm_format not in (WL_SHM_ARGB8888, WL_SHM_XRGB8888):
            return None
        size = stride * height
        fd = os.memfd_create("toplevel")
        try:
            os.ftruncate(fd, size)
            pool, buffer = self.new_id(), self.new_id()
            self.send(self.shm, 0, struct.pack("<II", pool, size), fd=fd)  # create_pool
            self.send(pool, 0, struct.pack("<IiiiiI", buffer, 0, width, height, stride, shm_format))
            self.send(frame, 0, struct.pack("<Ii", buffer, 1))  # copy, ignoring damage
            for obj, opcode, _payload in self.events():
                if obj == frame and opcode == 4:  # failed
                    return None
                if obj == frame and opcode == 3:  # ready
                    with mmap.mmap(fd, size, prot=mmap.PROT_READ) as pixels:
                        return width, height, stride, bytes(pixels)
        finally:
            os.close(fd)
            self.send(buffer, 0)  # wl_buffer.destroy
            self.send(pool, 1)  # wl_shm_pool.destroy
