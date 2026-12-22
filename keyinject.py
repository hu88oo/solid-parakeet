"""Minimal uinput keyboard injector (no deps). Needs write access to /dev/uinput."""
import os, struct, fcntl, errno, time

UI_SET_EVBIT = 0x40045564
UI_SET_KEYBIT = 0x40045565
UI_DEV_SETUP = 0x405C5503
UI_DEV_CREATE = 0x5501
UI_DEV_DESTROY = 0x5502

EV_SYN, EV_KEY, EV_REP = 0x00, 0x01, 0x14
SYN_REPORT = 0
KEY_UP, KEY_LEFT, KEY_RIGHT, KEY_DOWN = 103, 105, 106, 108


class UInputKeyboard:
    def __init__(self, keys, name="CMCC Voice Remote", vendor=0x0416, product=0x0300):
        self.fd = os.open("/dev/uinput", os.O_WRONLY)
        fcntl.ioctl(self.fd, UI_SET_EVBIT, EV_KEY)
        fcntl.ioctl(self.fd, UI_SET_EVBIT, EV_SYN)
        for k in sorted(set(keys)):
            fcntl.ioctl(self.fd, UI_SET_KEYBIT, k)
        setup = struct.pack("<HHHH", 0x03, vendor, product, 0x0110)
        setup += name.encode()[:79].ljust(80, b"\x00")
        setup += struct.pack("<I", 0)
        fcntl.ioctl(self.fd, UI_DEV_SETUP, setup)
        fcntl.ioctl(self.fd, UI_DEV_CREATE)
        time.sleep(0.15)
        self.held = set()

    def _emit(self, etype, code, value):
        if self.fd is None:
            return
        try:
            os.write(self.fd, struct.pack("<qqHHi", 0, 0, etype, code, value))
        except OSError as e:
            print("uinput write error: %s" % e, flush=True)

    def _sync(self):
        self._emit(EV_SYN, SYN_REPORT, 0)

    def key_down(self, code):
        if code in self.held:
            return
        self.held.add(code)
        self._emit(EV_KEY, code, 1)
        self._sync()

    def key_up(self, code):
        if code not in self.held:
            return
        self.held.discard(code)
        self._emit(EV_KEY, code, 0)
        self._sync()

    def repeat(self, code):
        if code in self.held:
            self._emit(EV_KEY, code, 2)
            self._sync()

    def tap(self, code):
        self.key_down(code)
        self.key_up(code)

    def release_all(self):
        for code in list(self.held):
            self.key_up(code)

    def close(self):
        try:
            self.release_all()
            fcntl.ioctl(self.fd, UI_DEV_DESTROY)
        finally:
            try:
                os.close(self.fd)
            except OSError:
                pass
            self.fd = None
