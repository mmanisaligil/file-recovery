"""Opens the Windows folder window and prints the choice. Runs as its own process, started by the server.

It calls the Windows dialog directly, because the Python that comes with the installer has no tkinter.
"""
import ctypes
import sys
import uuid
from ctypes import POINTER, byref, c_long, c_uint32, c_void_p, c_wchar_p

CANCELLED = 0x800704C7 - (1 << 32)
FOLDERS, FILE_SYSTEM = 0x20, 0x40
FULL_PATH = 0x80058000 - (1 << 32)
TOPMOST = 0x8


def guid(text):
    return (ctypes.c_byte * 16).from_buffer_copy(uuid.UUID(text).bytes_le)


def call(obj, index, *args, types=()):
    """Call method number `index` of a COM object. A failure raises OSError."""
    table = ctypes.cast(obj, POINTER(POINTER(c_void_p))).contents
    return ctypes.WINFUNCTYPE(ctypes.HRESULT, c_void_p, *types)(table[index])(obj, *args)


def choose(title):
    """The chosen folder, or '' when the window was closed."""
    ole, user = ctypes.OleDLL('ole32'), ctypes.WinDLL('user32')
    user.CreateWindowExW.restype = c_void_p
    user.CreateWindowExW.argtypes = [c_uint32, c_wchar_p, c_wchar_p, c_uint32, *[ctypes.c_int] * 4, *[c_void_p] * 4]
    ole.CoTaskMemFree.argtypes, ole.CoTaskMemFree.restype = [c_void_p], None
    ole.CoInitializeEx(None, 2)
    dialog, item, path, options = c_void_p(), c_void_p(), c_void_p(), c_uint32()
    ole.CoCreateInstance(guid('DC1C5A9C-E88A-4dde-A5A1-60F82A20AEF7'), None, 1,
                         guid('42f85136-db7e-439c-85f1-e4075d135fc8'), byref(dialog))
    # An invisible window that stays on top owns the dialog, so the dialog can't open behind the page.
    owner = user.CreateWindowExW(TOPMOST, 'STATIC', title, 0, 0, 0, 0, 0, None, None, None, None)
    call(dialog, 10, byref(options), types=[c_void_p])                                      # GetOptions
    call(dialog, 9, options.value | FOLDERS | FILE_SYSTEM, types=[c_uint32])                # SetOptions
    call(dialog, 17, title, types=[c_wchar_p])                                              # SetTitle
    try:
        call(dialog, 3, owner, types=[c_void_p])                                            # Show
    except OSError as e:
        if e.winerror == CANCELLED:
            return ''
        raise
    call(dialog, 20, byref(item), types=[c_void_p])                                         # GetResult
    call(item, 5, c_long(FULL_PATH), byref(path), types=[c_long, c_void_p])                 # GetDisplayName
    text = ctypes.wstring_at(path.value)
    ole.CoTaskMemFree(path)
    return text


if __name__ == '__main__':
    sys.stdout.buffer.write(choose(sys.argv[1] if len(sys.argv) > 1 else 'Choose a folder').encode('utf-8'))
