import json
import os
import shutil
import time
import platform
from functools import lru_cache
from pathlib import Path
from datetime import datetime

try:
    import send2trash
    _SEND2TRASH = True
except ImportError:
    _SEND2TRASH = False

from core.undo import push_undo

_OS = platform.system()  # "Windows" | "Darwin" | "Linux"

# Undo keeps a file's previous contents in memory so `write` can be reversed.
# Above this size it does not — a 200 MB log would sit in RAM for the rest of
# the session to protect an edit nobody is going to take back.
_UNDO_CONTENT_LIMIT = 1_000_000


def _undo_move(src: Path, dst: Path):
    """Reverse of a move: put it back where it came from."""
    def _fn():
        if not dst.exists():
            return f"'{dst.name}' is no longer there — nothing moved back."
        src.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(dst), str(src))
        return f"'{src.name}' is back in {src.parent.name}/."
    return _fn


def _undo_create(target: Path):
    """Reverse of a create: remove what we made — and only if we still made it.

    Deliberately refuses to touch a directory that has since been filled: the
    undo for 'create a folder' is not 'delete whatever ended up in it'."""
    def _fn():
        if not target.exists():
            return f"'{target.name}' is already gone."
        if target.is_dir():
            if any(target.iterdir()):
                return (f"'{target.name}' is not empty any more — "
                        f"leaving it alone rather than deleting your files.")
            target.rmdir()
        else:
            target.unlink()
        return f"Removed '{target.name}'."
    return _fn


def _undo_write(target: Path, previous: str | None):
    """Reverse of a write: restore the old contents, or remove a file that did
    not exist before the write created it."""
    def _fn():
        if previous is None:
            if target.exists():
                target.unlink()
                return f"Removed '{target.name}' — it did not exist before."
            return f"'{target.name}' is already gone."
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(previous, encoding="utf-8")
        return f"Restored the previous contents of '{target.name}'."
    return _fn


def _restore_from_trash(original: Path) -> str:
    """Best-effort undelete — success is claimed only when the file is back.

    delete_file uses send2trash, which is the right call: the file lands in the
    Recycle Bin / Trash where the person can also find it themselves. Getting it
    back out again is shell work and only reliable on Windows, where pywin32 is
    already a dependency. The shell verb is asynchronous: after UNDELETE the
    file is polled for before anything is claimed. Everywhere else (and on any
    miss) this says where the file is instead of pretending it worked — the
    file is not lost either way."""
    if _OS == "Windows":
        try:
            import win32com.client
            shell = win32com.client.Dispatch("Shell.Application")
            bin_folder = shell.NameSpace(10)      # ssfBITBUCKET
            orig_parent = str(original.parent).strip().lower()
            orig_name = original.name.strip().lower()
            for item in bin_folder.Items():
                # System.ItemPathDisplay is the shell's full original path;
                # GetDetailsOf(1) is the parent folder — older fallback.
                item_path = str(item.ExtendedProperty("System.ItemPathDisplay")
                                or "").strip().lower()
                parent = str(bin_folder.GetDetailsOf(item, 1)).strip().lower()
                if (item_path == str(original).strip().lower()
                        or (parent == orig_parent
                            and str(item.Name).strip().lower() == orig_name)):
                    item.InvokeVerb("UNDELETE")
                    for _ in range(30):   # ponytail: 3 s fixed poll
                        if original.exists():
                            return f"'{original.name}' restored from the Recycle Bin."
                        time.sleep(0.1)
                    break
        except Exception as e:
            print(f"[file] Recycle Bin restore failed: {e}")
    return (f"'{original.name}' is in the Recycle Bin — I could not pull it back "
            f"automatically, but it is there and can be restored by hand.")


# The shell moves the standard folders: with OneDrive backup on, "Documents" is
# redirected to %USERPROFILE%\OneDrive\Documents while the old
# %USERPROFILE%\Documents lingers (and is usually empty). Path.home()/"Documents"
# therefore writes somewhere the user cannot find, so ask the shell where these
# folders actually are. GUID = FOLDERID_*, XDG = the Linux equivalent.
_KNOWN_FOLDERS: dict[str, tuple[str, str, str]] = {
    "desktop":   ("B4BFCC3A-DB2C-424C-B029-7FE99A87C641", "Desktop",   "XDG_DESKTOP_DIR"),
    "downloads": ("374DE290-123F-4565-9164-39C4925E467B", "Downloads", "XDG_DOWNLOAD_DIR"),
    "documents": ("FDD39AD0-238F-46AF-ADB4-6C85480369C7", "Documents", "XDG_DOCUMENTS_DIR"),
    "pictures":  ("33E28130-4E1E-4676-835A-98395C3BC3BB", "Pictures",  "XDG_PICTURES_DIR"),
    "music":     ("4BD8D571-6D19-48D3-BE97-422220080E43", "Music",     "XDG_MUSIC_DIR"),
    "videos":    ("18989B1D-99B5-455B-841C-AB7C74E4DDFC", "Videos",    "XDG_VIDEOS_DIR"),
}


def _windows_known_folder(guid: str):
    """Ask Windows for a standard folder's real location (None if unavailable)."""
    try:
        import ctypes
        from uuid import UUID

        class _GUID(ctypes.Structure):
            _fields_ = [("Data1", ctypes.c_ulong), ("Data2", ctypes.c_ushort),
                        ("Data3", ctypes.c_ushort), ("Data4", ctypes.c_ubyte * 8)]

        u = UUID(guid)
        g = _GUID(u.time_low, u.time_mid, u.time_hi_version,
                  (ctypes.c_ubyte * 8)(*u.bytes[8:]))
        out = ctypes.c_wchar_p()
        if ctypes.windll.shell32.SHGetKnownFolderPath(
                ctypes.byref(g), 0, None, ctypes.byref(out)) != 0 or not out.value:
            return None
        try:
            return Path(out.value)
        finally:
            ctypes.windll.ole32.CoTaskMemFree(out)
    except Exception:
        return None


@lru_cache(maxsize=None)
def _standard_folder(key: str) -> Path:
    """Resolve one standard folder the way the user's file manager reports it."""
    guid, fallback, xdg_var = _KNOWN_FOLDERS[key]
    if _OS == "Windows":
        found = _windows_known_folder(guid)
        if found and found.is_dir():
            return found
    elif _OS == "Linux":
        xdg = os.environ.get(xdg_var, "").strip()
        if xdg and Path(xdg).is_dir():
            return Path(xdg)
    return Path.home() / fallback


# Every standard folder is also a place the user's own files legitimately live,
# so they stay writable even when OneDrive puts them on another drive.
_SAFE_ROOTS: list[Path] = [Path.home()] + [_standard_folder(k) for k in _KNOWN_FOLDERS]

def _is_safe_path(target: Path) -> bool:
    """Is the given path inside _SAFE_ROOTS? If not, reject the operation."""
    try:
        resolved = target.resolve()
        return any(
            resolved == root.resolve() or resolved.is_relative_to(root.resolve())
            for root in _SAFE_ROOTS
        )
    except Exception:
        return False

def _get_desktop() -> Path:
    return _standard_folder("desktop")

def _get_downloads() -> Path:
    return _standard_folder("downloads")

def _get_documents() -> Path:
    return _standard_folder("documents")

def _get_pictures() -> Path:
    return _standard_folder("pictures")

def _get_music() -> Path:
    return _standard_folder("music")

def _get_videos() -> Path:
    return _standard_folder("videos")


def _resolve_path(raw: str) -> Path:
    shortcuts: dict[str, Path] = {
        "desktop":   _get_desktop(),
        "downloads": _get_downloads(),
        "documents": _get_documents(),
        "pictures":  _get_pictures(),
        "music":     _get_music(),
        "videos":    _get_videos(),
        "home":      Path.home(),
    }
    raw   = raw.strip().strip('"').strip("'")
    lower = raw.lower()
    if lower in shortcuts:
        return shortcuts[lower]

    # "desktop/notes/a.md" and "desktop\notes\a.md" — a shortcut followed by a
    # sub-path.  Without this branch the whole string falls through to the
    # relative-path return below and is resolved against the process CWD instead
    # of the real Desktop: an "Access denied" when the project lives outside the
    # home directory, or — worse — a silent write into a stray "desktop" folder
    # inside the project when it lives inside it.
    head, sep, rest = raw.replace("\\", "/").partition("/")
    if sep and head.lower() in shortcuts:
        rest = rest.strip("/")
        return shortcuts[head.lower()] / rest if rest else shortcuts[head.lower()]

    return _follow_known_folder(Path(raw).expanduser())


def _follow_known_folder(target: Path) -> Path:
    """Re-home <home>/Documents (etc.) onto the folder the shell actually shows.

    The model usually asks for "~/Documents/notes.md" rather than the bare
    shortcut, and that spelling never reached the shortcut table above: with
    OneDrive backup on, Windows keeps the old %USERPROFILE%\\Documents around as
    an empty leftover while the real folder moves under OneDrive\\Documents, so
    the write succeeds into a folder the user cannot find. Rewrite the standard
    folder component to the shell's answer so "says created" means "is here".
    """
    try:
        home = Path.home()
        if not target.is_absolute() or not target.is_relative_to(home):
            return target
        parts = target.parts[len(home.parts):]
        if not parts:
            return target
        for key, (_guid, fallback, _xdg) in _KNOWN_FOLDERS.items():
            if parts[0].lower() != fallback.lower():
                continue
            real = _standard_folder(key)
            if os.path.normcase(str(real)) == os.path.normcase(str(home / fallback)):
                return target          # not redirected — leave the user's path alone
            return real.joinpath(*parts[1:]) if len(parts) > 1 else real
        return target
    except Exception:
        return target

def _names_a_file(raw: str) -> bool:
    """Does this path argument already name a FILE (the canonical contract's
    path=<file> half)? A suffix is the only evidence for paths that do not
    exist yet; an existing path answers for itself — dotted folder names are
    therefore not misread as files."""
    try:
        p = _resolve_path(raw)
        return p.suffix != "" and (not p.exists() or p.is_file())
    except Exception:
        return False

def _format_size(b: int) -> str:
    for unit in ["B", "KB", "MB", "GB", "TB"]:
        if b < 1024:
            return f"{b:.1f} {unit}"
        b /= 1024
    return f"{b:.1f} TB"

def _safe_trash(target: Path) -> str:

    if not _SEND2TRASH:
        return (
            "send2trash is not installed. "
            "Run: pip install send2trash — "
            "Permanent deletion is disabled for safety."
        )
    send2trash.send2trash(str(target))
    return f"Moved to Trash: {target.name}"


def list_files(path: str = "desktop", show_hidden: bool = False) -> str:
    try:
        target = _resolve_path(path)
        if not _is_safe_path(target):
            return f"Access denied: {target}"
        if not target.exists():
            return f"Path not found: {target}"
        if not target.is_dir():
            return f"Not a directory: {target}"

        items = []
        for item in sorted(target.iterdir()):
            if not show_hidden and item.name.startswith("."):
                continue
            if item.is_dir():
                items.append(f"📁 {item.name}/")
            else:
                size = _format_size(item.stat().st_size)
                items.append(f"📄 {item.name} ({size})")

        if not items:
            return f"Directory is empty: {target.name}/"

        # Listing sets the working folder: "find the screenshot" after
        # "list downloads" searches Downloads, not Desktop.
        _ctx_note(folder=str(target))
        return f"Contents of {target.name}/ ({len(items)} items):\n" + "\n".join(items)

    except PermissionError:
        return f"Permission denied: {path}"
    except Exception as e:
        return f"Error listing files: {e}"


def create_file(path: str, name: str = "", content: str = "") -> str:
    try:
        base   = _resolve_path(path)
        target = (base / name) if name else base
        if not _is_safe_path(target):
            return f"Access denied: {target}"
        target.parent.mkdir(parents=True, exist_ok=True)
        existed = target.exists()
        previous = None
        if existed:
            try:
                previous = target.read_text(encoding="utf-8", errors="ignore")
            except Exception:
                previous = None
        target.write_text(content, encoding="utf-8")
        push_undo(f"created {target.name}",
                  _undo_write(target, previous) if existed else _undo_create(target))
        # Report the real location: "file created" with no path is how a file in a
        # redirected (OneDrive) Documents folder reads as "there is no file".
        return f"File created: {target}"
    except Exception as e:
        return f"Could not create file: {e}"


def create_folder(path: str, name: str = "") -> str:
    try:
        base   = _resolve_path(path)
        target = (base / name) if name else base
        if not _is_safe_path(target):
            return f"Access denied: {target}"
        already = target.exists()
        target.mkdir(parents=True, exist_ok=True)
        # Only offer to undo a folder we actually made. "mkdir -p" on something
        # that was already there is not a change, and undoing it would delete a
        # directory the user has had for years.
        if not already:
            push_undo(f"created folder {target.name}", _undo_create(target))
        return f"Folder created: {target}"
    except Exception as e:
        return f"Could not create folder: {e}"


def delete_file(path: str, name: str = "") -> str:
    try:
        base   = _resolve_path(path)
        target = (base / name) if name else base
        if not _is_safe_path(target):
            return f"Access denied: {target}"
        if not target.exists():
            return f"Not found: {target.name}"

        # Safe-directory check — protect critical user folders
        protected = {
            _get_desktop(), _get_downloads(), _get_documents(),
            _get_pictures(), _get_music(), _get_videos(), Path.home()
        }
        if target.resolve() in {p.resolve() for p in protected}:
            return f"Protected directory, cannot delete: {target.name}"

        original = target.resolve()
        result   = _safe_trash(target)
        if result.startswith("Moved to Trash"):
            push_undo(f"deleted {original.name}",
                      lambda p=original: _restore_from_trash(p))
        return result

    except PermissionError:
        return f"Permission denied: {path}"
    except Exception as e:
        return f"Could not delete: {e}"


def move_file(path: str, name: str = "", destination: str = "") -> str:
    try:
        base   = _resolve_path(path)
        src    = (base / name) if name else base
        dst    = _resolve_path(destination) if destination else None

        if not src.exists():
            return f"Source not found: {src.name}"
        if dst is None:
            return "No destination specified."
        if not _is_safe_path(src):
            return f"Access denied (source): {src}"
        if not _is_safe_path(dst):
            return f"Access denied (destination): {dst}"

        if dst.is_dir():
            dst = dst / src.name

        dst.parent.mkdir(parents=True, exist_ok=True)
        origin = src.resolve()
        shutil.move(str(src), str(dst))
        push_undo(f"moved {origin.name} to {dst.parent.name}/",
                  _undo_move(origin, dst.resolve()))
        return f"Moved: {src.name} → {dst.parent.name}/"

    except Exception as e:
        return f"Could not move: {e}"


def copy_file(path: str, name: str = "", destination: str = "") -> str:
    try:
        base = _resolve_path(path)
        src  = (base / name) if name else base
        dst  = _resolve_path(destination) if destination else None

        if not src.exists():
            return f"Source not found: {src.name}"
        if dst is None:
            return "No destination specified."
        if not _is_safe_path(src):
            return f"Access denied (source): {src}"
        if not _is_safe_path(dst):
            return f"Access denied (destination): {dst}"

        if dst.is_dir():
            dst = dst / src.name

        dst.parent.mkdir(parents=True, exist_ok=True)

        if src.is_dir():
            shutil.copytree(str(src), str(dst))
        else:
            shutil.copy2(str(src), str(dst))

        # The undo for a copy is deleting the copy — never the original.
        _copy = dst.resolve()
        def _undo_copy():
            if not _copy.exists():
                return f"The copy '{_copy.name}' is already gone."
            if _copy.is_dir():
                shutil.rmtree(_copy)
            else:
                _copy.unlink()
            return f"Removed the copy in {_copy.parent.name}/."
        push_undo(f"copied {src.name} to {dst.parent.name}/", _undo_copy)

        return f"Copied: {src.name} → {dst.parent.name}/"

    except Exception as e:
        return f"Could not copy: {e}"


def rename_file(path: str, name: str = "", new_name: str = "") -> str:
    try:
        base     = _resolve_path(path)
        target   = (base / name) if name else base
        if not _is_safe_path(target):
            return f"Access denied: {target}"
        if not target.exists():
            return f"Not found: {target.name}"
        if not new_name:
            return "No new name provided."

        new_path = target.parent / new_name
        if new_path.exists():
            return f"A file named '{new_name}' already exists here."

        old_path = target.resolve()
        target.rename(new_path)
        push_undo(f"renamed {old_path.name} to {new_name}",
                  _undo_move(old_path, new_path.resolve()))
        return f"Renamed: {target.name} → {new_name}"

    except Exception as e:
        return f"Could not rename: {e}"


def read_file(path: str, name: str = "", max_chars: int = 4000) -> str:
    try:
        base   = _resolve_path(path)
        target = (base / name) if name else base
        if not _is_safe_path(target):
            return f"Access denied: {target}"
        if not target.exists():
            return f"File not found: {target.name}"
        if not target.is_file():
            return f"Not a file: {target.name}"

        content = target.read_text(encoding="utf-8", errors="ignore")
        if len(content) > max_chars:
            content = content[:max_chars] + f"\n\n[Truncated — {len(content)} total chars]"
        # Existence checked above → verified=True; "read it" resolves here next.
        _ctx_note(kind="file", identifier=str(target), label=target.name,
                  folder=str(target.parent), verified=True)
        return content

    except Exception as e:
        return f"Could not read file: {e}"


def write_file(path: str, name: str = "", content: str = "",
               append: bool = False) -> str:
    try:
        base   = _resolve_path(path)
        target = (base / name) if name else base
        if not _is_safe_path(target):
            return f"Access denied: {target}"
        target.parent.mkdir(parents=True, exist_ok=True)

        # Snapshot before writing. None means "did not exist", which is a
        # different undo (delete it) from "existed and had this in it".
        previous: str | None = None
        undoable = True
        if target.exists():
            try:
                if target.stat().st_size > _UNDO_CONTENT_LIMIT:
                    undoable = False       # too large to hold in memory
                else:
                    previous = target.read_text(encoding="utf-8", errors="ignore")
            except Exception:
                undoable = False           # binary, locked, unreadable

        mode = "a" if append else "w"
        with open(target, mode, encoding="utf-8") as f:
            f.write(content)

        action = "Appended to" if append else "Written to"
        if undoable:
            push_undo(f"wrote to {target.name}", _undo_write(target, previous))
            return f"{action}: {target.name}"
        return (f"{action}: {target.name}. "
                f"(Too large to keep a copy of the old contents, so this one "
                f"cannot be undone.)")
    except Exception as e:
        return f"Could not write file: {e}"


def rank_matches(name: str, items: list) -> list:
    """Best match first: exact filename > filename prefix > substring >
    extension-only hits — and within a tier, the MOST RECENTLY MODIFIED file
    first, so "the report" lands on the file actually being worked on.
    Stable and deterministic: no timestamps missing means tier order only.
    """
    if not name:
        return sorted(items, key=lambda i: -_mtime(i))
    n = name.lower()

    def tier(item) -> int:
        base = getattr(item, "name", str(item)).lower()
        if base == n:
            return 0
        if base.startswith(n):
            return 1
        if n in base:
            return 2
        return 3

    return sorted(items, key=lambda it: (tier(it), -_mtime(it)))


def _mtime(item) -> float:
    try:
        return float(item.stat().st_mtime)
    except Exception:
        return 0.0


def _ctx_note(kind: str = "", identifier: str = "", folder: str = "",
              verified: bool = False, label: str = "") -> None:
    """Tell the current-task context what was just found/opened, so the next
    request ('the screenshot', 'it') resolves without another broad search."""
    try:
        from core.context import task_ctx
        tc = task_ctx()
        if folder:
            tc.note_folder(folder)
        if identifier:
            tc.note_resource(kind, identifier, label=label, verified=verified)
    except Exception:
        pass


def _ctx_results(kind: str, items: list) -> None:
    """Record the ORDERED result list so ordinals ('the second result',
    'open the third one') resolve against what was actually shown."""
    try:
        from core.context import task_ctx
        task_ctx().note_results(kind, items)
    except Exception:
        pass


def find_files(name: str = "", extension: str = "",
               path: str = "home", max_results: int = 20) -> str:
    try:
        search_path = _resolve_path(path)
        if not _is_safe_path(search_path):
            return f"Access denied: {search_path}"
        if not search_path.exists():
            return f"Search path not found: {path}"

        matches    = []
        dir_count  = 0
        max_dirs   = 500  # performance + safety limit
        max_scan   = 200  # collect enough to rank, then cut to max_results

        for item in search_path.rglob("*"):
            if item.is_dir():
                dir_count += 1
                if dir_count > max_dirs:
                    break
                continue
            if not item.is_file():
                continue
            if extension and item.suffix.lower() != extension.lower():
                continue
            if name and name.lower() not in item.name.lower():
                continue
            matches.append(item)
            if len(matches) >= max_scan:
                break

        if not matches:
            query = name or extension or "files"
            return f"No {query} found in {search_path.name}/"

        ordered = rank_matches(name, matches)[:max_results]
        results = []
        for item in ordered:
            try:
                size = _format_size(item.stat().st_size)
            except OSError:
                size = "?"
            results.append(f"📄 {item.name} ({size}) — {item.parent}")

        # Remember what was found (and where) for follow-up references.
        top = ordered[0]
        _ctx_note(kind="file", identifier=str(top), label=top.name, folder=str(search_path))
        _ctx_results("file", [i.name for i in ordered])   # ordinals resolve here

        header = f"Found {len(matches)} match(es)"
        if len(matches) > len(results):
            header += f", showing top {len(results)} best-first"
        return header + ":\n" + "\n".join(results)

    except Exception as e:
        return f"Search error: {e}"


def get_largest_files(path: str = "downloads", count: int = 10) -> str:
    count = min(count, 50)  # maksimum 50
    try:
        search_path = _resolve_path(path)
        if not _is_safe_path(search_path):
            return f"Access denied: {search_path}"
        if not search_path.exists():
            return f"Path not found: {path}"

        files = []
        for item in search_path.rglob("*"):
            if item.is_file():
                try:
                    files.append((item.stat().st_size, item))
                except Exception:
                    continue

        files.sort(reverse=True)
        top = files[:count]

        if not top:
            return "No files found."

        lines = [f"Top {len(top)} largest files in {search_path.name}/:"]
        for size, f in top:
            lines.append(f"  {_format_size(size):>10}  {f.name}  ({f.parent})")
        _ctx_results("file", [f.name for _, f in top])

        return "\n".join(lines)

    except Exception as e:
        return f"Error: {e}"


def get_disk_usage(path: str = "home") -> str:
    try:
        target = _resolve_path(path)
        usage  = shutil.disk_usage(target)
        pct    = usage.used / usage.total * 100
        return (
            f"Disk usage ({target}):\n"
            f"  Total : {_format_size(usage.total)}\n"
            f"  Used  : {_format_size(usage.used)} ({pct:.1f}%)\n"
            f"  Free  : {_format_size(usage.free)}"
        )
    except Exception as e:
        return f"Could not get disk usage: {e}"


def organize_desktop(mode: str = "by_type") -> str:
    from actions.desktop_organizer_mcp import get_organizer_engine
    return get_organizer_engine().organize(target="desktop", mode=mode)


def organize_folder(folder_path: str, mode: str = "by_type") -> str:
    from actions.desktop_organizer_mcp import get_organizer_engine
    target = folder_path or "downloads"
    return get_organizer_engine().organize(target=target, mode=mode)


def get_file_info(path: str, name: str = "") -> str:
    try:
        base   = _resolve_path(path)
        target = (base / name) if name else base
        if not _is_safe_path(target):
            return f"Access denied: {target}"
        if not target.exists():
            return f"Not found: {target.name}"

        stat = target.stat()
        info = {
            "Name":      target.name,
            "Type":      "Folder" if target.is_dir() else "File",
            "Size":      _format_size(stat.st_size),
            "Location":  str(target.parent),
            "Created":   datetime.fromtimestamp(stat.st_ctime).strftime("%Y-%m-%d %H:%M"),
            "Modified":  datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M"),
            "Extension": target.suffix or "—",
        }
        return "\n".join(f"  {k}: {v}" for k, v in info.items())

    except Exception as e:
        return f"Could not get file info: {e}"

def file_controller(
    parameters: dict = None,
    response=None,
    player=None,
    session_memory=None,
) -> str:
    params = parameters or {}
    action = params.get("action", "").lower().strip()
    name   = params.get("name", "")
    path   = params.get("path") or params.get("folder") or ""

    # ── canonical target contract ────────────────────────────────────────
    # One form only: path=<folder> + name=<file>, or path=<file> with no
    # name. Both halves naming the same file ("path=sales.xlsx,
    # name=sales.xlsx" — dispatched live) is a double target; reject it
    # with a structured error rather than silently preferring one half.
    if name and _names_a_file(path):
        return json.dumps({
            "status": "invalid_args",
            "error": (f"path {path!r} already names a file and name {name!r} "
                      f"was also given — conflicting targets. Send "
                      f"path=<folder> with name=<file>, or path=<file> alone."),
        })

    if not path:
        # No path given: search the folder this task is currently working in
        # (set by earlier list/find/read), else the historical Desktop default.
        try:
            from core.context import task_ctx
            path = task_ctx().current_folder or "desktop"
        except Exception:
            path = "desktop"

    if player:
        player.write_log(f"[file] {action} {name or path}")

    try:
        if action == "list":
            return list_files(path)

        elif action == "create_file":
            return create_file(path, name=name, content=params.get("content", ""))

        elif action == "create_folder":
            return create_folder(path, name=name)

        elif action == "delete":
            return delete_file(path, name=name)

        elif action == "move":
            return move_file(path, name=name, destination=params.get("destination", ""))

        elif action == "copy":
            return copy_file(path, name=name, destination=params.get("destination", ""))

        elif action == "rename":
            return rename_file(path, name=name, new_name=params.get("new_name", ""))

        elif action == "read":
            return read_file(path, name=name)

        elif action == "write":
            return write_file(
                path, name=name,
                content=params.get("content", ""),
                append=params.get("append", False)
            )

        elif action == "find":
            return find_files(
                name=name or params.get("name", ""),
                extension=params.get("extension", ""),
                path=path,
                max_results=min(int(params.get("max_results", 20)), 50),
            )

        elif action == "largest":
            return get_largest_files(
                path=path,
                count=int(params.get("count", 10)),
            )

        elif action == "disk_usage":
            return get_disk_usage(path)

        elif action == "organize_desktop":
            return organize_desktop(mode=params.get("mode", "by_type"))

        elif action in ("organize_folder", "organize"):
            return organize_folder(path or params.get("folder", ""), mode=params.get("mode", "by_type"))

        elif action in ("preview_organize", "organize_preview", "preview"):
            from actions.desktop_organizer_mcp import get_organizer_engine
            return get_organizer_engine().preview(target=path or "desktop", mode=params.get("mode", "by_type"))

        elif action in ("undo_organize", "organize_undo", "undo"):
            from actions.desktop_organizer_mcp import get_organizer_engine
            return get_organizer_engine().undo()

        elif action in ("find_duplicates", "duplicates", "dupes"):
            from actions.desktop_organizer_mcp import get_organizer_engine
            return get_organizer_engine().find_duplicates(target=path or "downloads")

        elif action == "info":
            return get_file_info(path, name=name)

        else:
            return f"Unknown action: '{action}'"

    except Exception as e:
        return f"File controller error ({action}): {e}"


# ── Tool declaration (auto-discovered by core/action_loader.py) ──────────────
TOOL = {
    "name": "file_controller",
    "description": "Manages files and folders: list, create, delete, move, copy, rename, read, write, find, disk usage. find ranks best-first and (when path is omitted) searches the folder the current task last touched; list/read update that folder for follow-ups like 'now open it'.",
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "description": "list | create_file | create_folder | delete | move | copy | rename | read | write | find | largest | disk_usage | organize_desktop | organize_folder | preview_organize | undo_organize | find_duplicates | info"
            },
            "path": {
                "type": "STRING",
                "description": "File/folder path or shortcut: desktop, downloads, documents, home. Omit to use the folder the current task is working in (falls back to desktop)."
            },
            "folder": {
                "type": "STRING",
                "description": "Alias for path."
            },
            "destination": {
                "type": "STRING",
                "description": "Destination path for move/copy"
            },
            "new_name": {
                "type": "STRING",
                "description": "New name for rename"
            },
            "content": {
                "type": "STRING",
                "description": "Content for create_file/write"
            },
            "name": {
                "type": "STRING",
                "description": "File name (or fragment) — used by find (best matches first: exact > prefix > substring), read, delete, rename, info"
            },
            "extension": {
                "type": "STRING",
                "description": "File extension to search (e.g. .pdf)"
            },
            "max_results": {
                "type": "INTEGER",
                "description": "Max results for find (default 20, cap 50)"
            },
            "count": {
                "type": "INTEGER",
                "description": "Number of results for largest"
            }
        },
        "required": [
            "action"
        ]
    },
    "handler": file_controller,
}
