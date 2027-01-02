"""Moect storage, with compatibility for an existing pre-rename installation."""
import os
import stat
import uuid
from pathlib import Path


def atomic_write_bytes(path, data):
    """Publish a cache entry only after the full value has been written."""
    temporary = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
    try:
        temporary.write_bytes(data)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def sqlite_stamp(path):
    """Detect in-place backup edits even on copies preserving size and mtime."""
    info = path.stat()
    # On Windows ctime is the birth time. Use SQLite's file change counter.
    # On Unix avoid closing another descriptor while SQLite holds process locks.
    if os.name == 'nt':
        with path.open('rb', buffering=0) as stream:
            change = int.from_bytes(stream.read(28)[24:28], 'big')
    else:
        change = info.st_ctime_ns
    return info.st_size, info.st_mtime_ns, info.st_dev, info.st_ino, change


def is_link(path):
    """Include Windows junctions and other reparse points in link checks."""
    try:
        return is_link_stat(Path(path).lstat())
    except OSError:
        return True


def is_link_stat(info):
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, 'st_file_attributes', 0)
                                            & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0))


def _has_saved_binding(root):
    folder = root/'entitlements'
    if is_link(root) or is_link(folder):
        return False
    try:
        for name in ('device.bin', 'pass.json'):
            info = (folder/name).lstat()
            if is_link_stat(info) or not stat.S_ISREG(info.st_mode) or not info.st_size:
                return False
    except OSError:
        return False
    return True


def app_data_root():
    # Portable and installed builds share the Windows user's persistent profile.
    local = Path(os.environ.get('LOCALAPPDATA', ''))
    if not local.is_absolute():
        local = Path.home()/'AppData'/'Local'
    current = local/'Moect'
    legacy = local/'WeChatExporter'
    if (current/'config.json').is_file():
        return current
    if (legacy/'config.json').is_file():
        return legacy
    # A reset may have removed only the old profile's settings. Reuse the whole
    # profile without copying credentials or overriding an existing identity.
    try:
        (current/'entitlements').lstat()
    except FileNotFoundError:
        if _has_saved_binding(legacy):
            return legacy
    except OSError:
        pass
    return current
