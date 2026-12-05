"""Create a new operator-owned secret file. Never replace or unlink recovery material."""
import os
from pathlib import Path


def _windows_open(path):
    import ctypes
    from ctypes import wintypes as w
    import msvcrt

    class Attributes(ctypes.Structure):
        _fields_ = [('length', w.DWORD), ('descriptor', w.LPVOID), ('inherit', w.BOOL)]

    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    advapi = ctypes.WinDLL('advapi32', use_last_error=True)
    convert = advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW
    convert.argtypes = [w.LPCWSTR, w.DWORD, ctypes.POINTER(w.LPVOID), ctypes.POINTER(w.DWORD)]
    create = kernel.CreateFileW
    create.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD, ctypes.POINTER(Attributes), w.DWORD, w.DWORD, w.HANDLE]
    create.restype = w.HANDLE
    kernel.LocalFree.argtypes = [w.LPVOID]
    kernel.LocalFree.restype = w.LPVOID
    kernel.CloseHandle.argtypes = [w.HANDLE]
    volume = kernel.GetVolumeInformationByHandleW
    volume.argtypes = [w.HANDLE, w.LPWSTR, w.DWORD, ctypes.POINTER(w.DWORD),
                       ctypes.POINTER(w.DWORD), ctypes.POINTER(w.DWORD), w.LPWSTR, w.DWORD]
    descriptor = w.LPVOID()
    # Protected DACL at creation. OW = owner rights, SY = Local System.
    if not convert('D:P(A;;FA;;;OW)(A;;FA;;;SY)', 1, ctypes.byref(descriptor), None):
        raise OSError('Cannot create private security descriptor')
    try:
        attrs = Attributes(ctypes.sizeof(Attributes), descriptor, False)
        # GENERIC_WRITE, no sharing, CREATE_NEW, FILE_FLAG_WRITE_THROUGH
        handle = create(str(path), 0x40000000, 0, ctypes.byref(attrs), 1, 0x80000000, None)
    finally:
        kernel.LocalFree(descriptor)
    if handle == w.HANDLE(-1).value:
        raise OSError('Cannot exclusively create secret file')
    try:
        flags = w.DWORD()
        if not volume(handle, None, 0, None, None, ctypes.byref(flags), None, 0) or not flags.value & 8:
            raise OSError('Secret file requires a volume with persistent ACLs')
        return msvcrt.open_osfhandle(handle, os.O_WRONLY | os.O_BINARY)
    except BaseException:
        kernel.CloseHandle(handle)
        raise


def open_secret(path, database):
    if os.name == 'nt':
        # os.path.isreserved was added in Python 3.13.
        is_reserved = getattr(os.path, 'isreserved', lambda part: Path(part).is_reserved())
        parts = (part for part in path.parts if part not in (path.anchor, '..'))
        if path.drive.startswith('\\\\') or any(':' in p or p.endswith((' ', '.')) or is_reserved(p) for p in parts):
            raise ValueError('Choose an ordinary local file path')
    # Resolve only the parent: an existing leaf (including a symlink) must fail O_EXCL.
    parent = path.parent.resolve(strict=True)
    target = parent / path.name
    repo = Path(__file__).resolve().parents[1]
    if target.is_relative_to(repo) or any((p / '.git').exists() for p in (parent, *parent.parents)):
        raise ValueError('Choose a private output directory outside Git')
    if target in {Path(str(database) + s) for s in ('', '-wal', '-shm', '-journal')}:
        raise ValueError('Output conflicts with database files')
    if os.name == 'nt':
        fd = _windows_open(target)
    else:
        info = parent.stat()
        if info.st_uid != os.geteuid() or info.st_mode & 0o022:
            raise ValueError('Use an operator-owned output directory with restricted write access')
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    return os.fdopen(fd, 'wb')


def save_secret(out, path, secret):
    out.write(secret.encode('utf-8'))
    out.flush()
    os.fsync(out.fileno())
    if os.name != 'nt':
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
