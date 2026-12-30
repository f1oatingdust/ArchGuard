"""Read a closed, flat Python source tree on POSIX without loading its code."""

import hashlib
import json
import keyword
import os
import stat
import unicodedata
from contextlib import contextmanager

MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_SOURCE_BYTES = 16 * 1024 * 1024


def _object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate JSON field")
    return result


def _json(data):
    try:
        return json.loads(data.decode("utf-8"), object_pairs_hook=_object)
    except RecursionError as exc:
        raise ValueError("excessive JSON nesting") from exc


def _keys(obj, *names):
    if not isinstance(obj, dict) or set(obj) != set(names):
        raise ValueError(f"expected only fields {', '.join(names)}")


def _identifier(name):
    # Python normalizes identifiers when parsing. Reject ambiguous spellings.
    return (name.isidentifier() and not keyword.iskeyword(name)
            and unicodedata.normalize("NFKC", name) == name)


def _module(name):
    return isinstance(name, str) and name.endswith(".py") and _identifier(name[:-3])


def _qualified(name, *, local=True):
    if not isinstance(name, str):
        return False
    parts = name.split(".")
    return (len(parts) == 2 if local else len(parts) >= 2) and all(map(_identifier, parts))


def _items(obj, key, valid):
    items = obj[key]
    if not isinstance(items, list) or not items or not all(map(valid, items)):
        raise ValueError(f"invalid or empty {key}")
    if len(set(items)) != len(items):
        raise ValueError(f"duplicate {key}")
    return items


@contextmanager
def _directory(path):
    # O_NOFOLLOW applies only to the last component of each open.
    path = os.fspath(path)
    flags = os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW
    fd = os.open("/" if os.path.isabs(path) else ".", flags)
    try:
        for component in path.split("/"):
            if component not in ("", "."):
                mode = os.stat(component, dir_fd=fd, follow_symlinks=False).st_mode
                if not (stat.S_ISDIR(mode) or stat.S_ISREG(mode)):
                    raise ValueError("symlink or special file in directory path")
                child = os.open(component, flags, dir_fd=fd)
                os.close(fd)
                fd = child
        yield fd
    finally:
        os.close(fd)


def _stamp(info):
    return (info.st_dev, info.st_ino, info.st_mode, info.st_size,
            info.st_mtime_ns, info.st_ctime_ns)


def _read(directory, name, info, remaining=None):
    if not stat.S_ISREG(info.st_mode):
        raise ValueError("not a regular file")
    if info.st_size > MAX_FILE_BYTES:
        raise ValueError(f"file exceeds {MAX_FILE_BYTES} bytes")
    if remaining is not None and info.st_size > remaining:
        raise ValueError(f"source tree exceeds {MAX_SOURCE_BYTES} bytes")
    # A FIFO or symlink could have replaced the file since the first stat.
    fd = os.open(name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=directory)
    try:
        if _stamp(os.fstat(fd)) != _stamp(info):
            raise ValueError("file changed before read")
        with open(fd, "rb", closefd=False) as stream:
            data = stream.read(info.st_size + 1)
        if len(data) != info.st_size or _stamp(os.fstat(fd)) != _stamp(info):
            raise ValueError("file changed during read")
        return data
    finally:
        os.close(fd)


def read_policy(path: str) -> dict:
    """Validate the caller's protected policy independently of the candidate."""
    parent, name = os.path.split(path)
    try:
        with _directory(parent or ".") as directory:
            info = os.stat(name, dir_fd=directory, follow_symlinks=False)
            policy = _json(_read(directory, name, info))
    except OSError as exc:
        raise ValueError(f"cannot read policy: {exc.strerror}") from exc
    _keys(policy, "schema", "profile", "resource", "files", "contract")
    if type(policy["schema"]) is not int or policy["schema"] != 1:
        raise ValueError("unsupported schema")
    if policy["profile"] != "production":
        raise ValueError("unsupported profile")
    resource = policy["resource"]
    if (not isinstance(resource, str) or not resource.isprintable() or "\\" in resource
            or any(not part.strip() or part in (".", "..") for part in resource.split("/"))):
        raise ValueError("resource must be a canonical relative POSIX path")
    _items(policy, "files", _module)
    contract = policy["contract"]
    _keys(contract, "id", "entries", "provider", "sinks")
    cap = contract["id"]
    if not isinstance(cap, str) or not cap or not cap.isprintable() or " " in cap:
        raise ValueError("invalid capability id")
    provider = contract["provider"]
    if not _qualified(provider):
        raise ValueError("invalid provider")
    entries = _items(contract, "entries", _qualified)
    sinks = _items(contract, "sinks", lambda value: _qualified(value, local=False))
    roles = [provider, *entries, *sinks]
    if len(set(roles)) != len(roles):
        raise ValueError("overlapping contract roles")
    return policy


def _include(digest, name, kind, data):
    # Frame every path and file type. A skipped item has length -1, not zero.
    path = os.fsencode(name)
    digest.update(len(path).to_bytes(8, "big"))
    digest.update(path)
    digest.update(kind.to_bytes(4, "big"))
    size = -1 if data is None else len(data)
    digest.update(size.to_bytes(8, "big", signed=True))
    if data:
        digest.update(data)


def _scan(root):
    contents, stamps, files, gaps = {}, {}, [], []
    digest = hashlib.sha256()
    remaining = MAX_SOURCE_BYTES
    with _directory(root) as directory:
        stamps["."] = _stamp(os.fstat(directory))
        for name in sorted(os.listdir(directory)):
            label = name if name.isprintable() else ascii(name)
            kind = 0
            try:
                info = os.stat(name, dir_fd=directory, follow_symlinks=False)
                if name == ".git" and (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)):
                    continue
                kind = stat.S_IFMT(info.st_mode)
                stamps[name] = _stamp(info)
                if not stat.S_ISREG(info.st_mode):
                    gaps.append(f"not a regular file: {label}")
                elif name == "routes.json":
                    contents[name] = _read(directory, name, info)
                elif _module(name):
                    files.append(name)
                    contents[name] = _read(directory, name, info, remaining)
                    remaining -= len(contents[name])
                else:
                    gaps.append(f"unexpected file: {label}")
            except (OSError, ValueError) as exc:
                reason = exc.strerror if isinstance(exc, OSError) else str(exc)
                gaps.append(f"cannot read {label}: {reason}")
            _include(digest, name, kind, contents.get(name))
        if stamps["."] != _stamp(os.fstat(directory)):
            gaps.append("directory changed during capture")
    return contents, stamps, files, gaps, digest.hexdigest()


def capture(root: str) -> dict:
    """Take two independent observations. A stable read is not an atomic checkout."""
    if not os.fspath(root):
        raise ValueError("empty source root")
    contents, files, gaps = {}, [], []
    first, tree = None, hashlib.sha256().hexdigest()
    try:
        first = _scan(root)
        contents, _, files, gaps, tree = first
        if _scan(root) != first:
            gaps.append("tree changed during capture")
    except (OSError, ValueError) as exc:
        reason = exc.strerror if isinstance(exc, OSError) else str(exc)
        if first is None and isinstance(exc, OSError):
            raise ValueError(f"cannot open source root: {reason}") from exc
        gaps.append(f"cannot inspect source root: {reason}")

    routes = contents.pop("routes.json", None)
    entries = []
    if routes is None:
        gaps.append("missing or unreadable routes.json")
    else:
        try:
            registration = _json(routes)
            _keys(registration, "entries")
            entries = _items(registration, "entries", _qualified)
        except ValueError as exc:
            gaps.append(f"invalid routes.json: {exc}")
    return dict(sources=contents, entries=entries, tree=tree, files=files, gaps=gaps)


def reconcile(snapshot, policy) -> list[str]:
    """Return only manifest differences. The caller also keeps capture gaps."""
    gaps = []
    for label, observed, expected in (
        ("file", snapshot["files"], policy["files"]),
        ("entry", snapshot["entries"], policy["contract"]["entries"]),
    ):
        gaps.extend(f"unclassified {label}: {name}" for name in sorted(set(observed) - set(expected)))
        gaps.extend(f"missing {label}: {name}" for name in sorted(set(expected) - set(observed)))
    return gaps
