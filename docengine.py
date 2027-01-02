"""Shared, host-independent generation of large PDFs (class results today; any "many records -> one PDF" document).

    path = generate(ids, load=..., render=..., version=..., scope=..., work_dir=...)

``load(ids)`` returns the data for a few records, ``render(data)`` returns the PDF bytes for them.  Each batch is written to
disk, the batches are merged one at a time, and the finished file is reused until the data or ``version`` changes.

Nothing here knows which company hosts the app.  Limits come from the container (cgroup v2 / v1) or the machine, and every
one can be overridden:
    DOC_MEMORY_LIMIT_MB   memory this app may use             DOC_RESERVE_MB       kept free for normal requests
    DOC_BATCH_SIZE        fixed batch size (else automatic; PDF_BATCH_SIZE is also honoured)
    DOC_MAX_BATCH         largest automatic batch (15)        DOC_MAX_JOBS         heavy tasks at the same time (1)
    DOC_CACHE_DIR         finished files (persistent disk if you want them kept)
    DOC_CACHE_MAX_MB      size of that folder (300)           DOC_CACHE_DAYS       how long a file is kept (7)
"""
from __future__ import annotations

import contextlib
import ctypes
import gc
import glob
import hashlib
import io
import logging
import os
import shutil
import tempfile
import threading
import time

from pypdf import PdfReader
from pypdf.generic import ArrayObject, DictionaryObject, IndirectObject, NameObject, NumberObject, StreamObject

try:
    import fcntl
except ImportError:                     # Windows local install: threads of one process only
    fcntl = None

log = logging.getLogger("docengine")
MB = 1024 * 1024


class LowResources(RuntimeError):
    """Text is written for the user."""


class Cancelled(RuntimeError):
    pass


# ---------------------------------------------------------------- resources
def _int_env(name, default):
    try:
        return int((os.environ.get(name) or "").strip())
    except ValueError:
        return default


def _read(path):
    try:
        with open(path) as fh:
            return fh.read()
    except OSError:
        return ""


def _field(text, name):
    for line in text.splitlines():
        parts = line.replace(":", " ").split()
        if parts and parts[0] == name:
            return int(parts[1])
    return None


CGROUPS = (("/sys/fs/cgroup/memory.max", "/sys/fs/cgroup/memory.current", "/sys/fs/cgroup/memory.stat", "inactive_file"),
           ("/sys/fs/cgroup/memory/memory.limit_in_bytes", "/sys/fs/cgroup/memory/memory.usage_in_bytes",
            "/sys/fs/cgroup/memory/memory.stat", "total_inactive_file"))


def memory(cgroups=CGROUPS, meminfo="/proc/meminfo"):
    """-> (limit bytes, available bytes).  The smaller of what the container and the machine allow."""
    info = _read(meminfo)
    total, free = _field(info, "MemTotal"), _field(info, "MemAvailable")
    limit = total * 1024 if total else 512 * MB                 # unknown platform: assume a small one
    available = free * 1024 if free else limit // 2
    for max_file, used_file, stat_file, cache_key in cgroups:
        raw, used = _read(max_file).strip(), _read(used_file).strip()
        if raw.isdigit() and used.isdigit() and int(raw) < limit:
            limit = int(raw)
            available = min(available, limit - int(used) + (_field(_read(stat_file), cache_key) or 0))
            break
    override = _int_env("DOC_MEMORY_LIMIT_MB", 0) * MB
    if override > 0:
        used = max(limit - available, rss())
        limit, available = override, override - min(used, rss() + 60 * MB)
    return limit, max(0, available)


def rss():
    kb = _field(_read("/proc/self/status"), "VmRSS")
    return kb * 1024 if kb else 0


def reserve_bytes(limit):
    return _int_env("DOC_RESERVE_MB", 0) * MB or max(48 * MB, limit // 10)


def batch_size(item_bytes=4 * MB):
    fixed = _int_env("DOC_BATCH_SIZE", 0) or _int_env("PDF_BATCH_SIZE", 0)
    if fixed > 0:
        return min(fixed, 50)
    limit, available = memory()
    size = int((available - reserve_bytes(limit)) // max(1, item_bytes))
    return max(1, min(size, _int_env("DOC_MAX_BATCH", 15)))


def release():
    """Give memory back to the system between batches (glibc only; harmless elsewhere)."""
    gc.collect()
    with contextlib.suppress(Exception):
        ctypes.CDLL(None).malloc_trim(0)


# ---------------------------------------------------------------- one heavy task at a time
_thread_slots = threading.BoundedSemaphore(max(1, _int_env("DOC_MAX_JOBS", 1)))


@contextlib.contextmanager
def heavy_task(lock_dir, wait_s=900, cancelled=None):
    """Held while building a large document or a backup, across threads and processes of this host."""
    deadline = time.monotonic() + wait_s
    busy = LowResources("The server is busy with another large task. Please try again in a few minutes.")
    if not _thread_slots.acquire(timeout=wait_s):
        raise busy
    fd = None
    try:
        if fcntl is not None:
            os.makedirs(lock_dir, exist_ok=True)
            while fd is None:
                for slot in range(max(1, _int_env("DOC_MAX_JOBS", 1))):
                    candidate = os.open(os.path.join(lock_dir, f".heavy{slot}.lock"), os.O_RDWR | os.O_CREAT, 0o600)
                    try:
                        fcntl.flock(candidate, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        fd = candidate
                        break
                    except OSError:
                        os.close(candidate)
                if fd is None:
                    if time.monotonic() >= deadline or (cancelled and cancelled()):
                        raise busy
                    time.sleep(0.5)
        yield
    finally:
        if fd is not None:
            os.close(fd)
        _thread_slots.release()


# ---------------------------------------------------------------- merge to disk
def _serialise(obj, out):
    if hasattr(obj, "write_to_stream"):                       # pypdf 4+
        if isinstance(obj, StreamObject):                     # head only: the caller appends the raw bytes
            DictionaryObject(obj).write_to_stream(out)
        else:
            obj.write_to_stream(out)
    else:                                                     # older PyPDF
        obj.write_to(out)


class PdfAppender:
    """Writes pages straight to a file.  Only one input part is in memory; repeated images and fonts are stored once."""

    def __init__(self, path):
        self.fh = os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb")
        self.fh.write(b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n")
        self.offsets, self.kids, self.seen, self.next = {}, [], {}, 3        # 1 = catalog, 2 = page tree

    def _number(self):
        self.next += 1
        return self.next - 1

    def _emit(self, number, body):
        self.offsets[number] = self.fh.tell()
        self.fh.write(b"%d 0 obj\n" % number + body + b"\nendobj\n")

    def _convert(self, obj, memo):
        if isinstance(obj, IndirectObject):
            return IndirectObject(self._copy(obj, memo), 0, None)
        if isinstance(obj, StreamObject):
            head = DictionaryObject({k: self._convert(v, memo) for k, v in obj.items() if k != "/Length"})
            head[NameObject("/Length")] = NumberObject(len(obj._data))
            return head
        if isinstance(obj, DictionaryObject):
            return DictionaryObject({k: self._convert(v, memo) for k, v in obj.items()})
        if isinstance(obj, ArrayObject):
            return ArrayObject(self._convert(v, memo) for v in obj)
        return obj

    def _bytes(self, obj, memo):
        out = io.BytesIO()
        _serialise(self._convert(obj, memo), out)
        if isinstance(obj, StreamObject):
            out.write(b"\nstream\n" + obj._data + b"\nendstream")
        return out.getvalue()

    def _copy(self, ref, memo):
        key = ref.idnum
        if key in memo:
            if memo[key] is None:                   # a cycle: give it a number now
                memo[key] = self._number()
            return memo[key]
        memo[key] = None
        body = self._bytes(ref.get_object(), memo)
        digest = hashlib.sha256(body).digest()
        if memo[key] is None:
            if digest in self.seen:
                memo[key] = self.seen[digest]
                return memo[key]
            memo[key] = self.seen[digest] = self._number()
        self._emit(memo[key], body)
        return memo[key]

    def add(self, source):
        reader, memo = PdfReader(source), {}
        pages = [(page, self._number()) for page in reader.pages]
        for page, number in pages:
            memo[page.indirect_reference.idnum] = number
        for page, number in pages:
            entries = {k: v for k, v in page.items() if k not in ("/Parent", "/StructParents")}
            for inherited in ("/MediaBox", "/CropBox", "/Resources", "/Rotate"):
                node = page
                while inherited not in entries and "/Parent" in node:
                    node = node["/Parent"]
                    if inherited in node:
                        entries[NameObject(inherited)] = node.raw_get(inherited)
            body = self._convert(DictionaryObject(entries), memo)
            body[NameObject("/Parent")] = IndirectObject(2, 0, None)
            out = io.BytesIO()
            _serialise(body, out)
            self._emit(number, out.getvalue())
            self.kids.append(number)

    def close(self):
        kids = b" ".join(b"%d 0 R" % k for k in self.kids)
        self._emit(2, b"<< /Type /Pages /Count %d /Kids [%s] >>" % (len(self.kids), kids))
        self._emit(1, b"<< /Type /Catalog /Pages 2 0 R >>")
        start = self.fh.tell()
        self.fh.write(b"xref\n0 %d\n0000000000 65535 f \n" % self.next)
        for number in range(1, self.next):
            self.fh.write(b"%010d 00000 n \n" % self.offsets[number] if number in self.offsets else b"0000000000 65535 f \n")
        self.fh.write(b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (self.next, start))
        self.fh.close()


# ---------------------------------------------------------------- generation
def _feed(digest, value):
    """Stable hashing of nested result data (dicts, database rows, lists)."""
    if hasattr(value, "keys"):
        digest.update(b"{")
        for key in sorted(value.keys(), key=str):
            digest.update(str(key).encode() + b":")
            _feed(digest, value[key])
        digest.update(b"}")
    elif isinstance(value, (list, tuple)):
        digest.update(b"[")
        for item in value:
            _feed(digest, item)
        digest.update(b"]")
    elif isinstance(value, (set, frozenset)):
        _feed(digest, sorted(value, key=repr))
    else:
        digest.update(repr(value).encode("utf-8", "replace") + b";")


def fingerprint(ids, load, version):
    digest = hashlib.sha256(repr((list(ids), version)).encode())
    size = batch_size()
    for start in range(0, len(ids), size):
        for record in load(ids[start:start + size]):
            _feed(digest, record)
    return digest.hexdigest()[:32]


def cache_dir(default_dir):
    path = os.environ.get("DOC_CACHE_DIR") or default_dir or os.path.join(tempfile.gettempdir(), "doc_cache")
    os.makedirs(path, exist_ok=True)
    return path


def cleanup(folder, keep=()):
    """Remove expired files, then the oldest finished files until the folder is within its limit."""
    ttl, cap = _int_env("DOC_CACHE_DAYS", 7) * 86400, _int_env("DOC_CACHE_MAX_MB", 300) * MB
    files = []
    for path in glob.glob(os.path.join(folder, "doc-*")):
        with contextlib.suppress(OSError):
            stat = os.stat(path)
            age = time.time() - stat.st_mtime
            if path not in keep and (age > ttl or (path.endswith((".part", ".tmp")) and age > 86400)):
                os.remove(path)
            else:
                files.append((stat.st_mtime, stat.st_size, path))
    total = sum(size for _m, size, _p in files)
    for _mtime, size, path in sorted(files):
        if total <= cap:
            break
        if path not in keep and path.endswith(".pdf"):
            with contextlib.suppress(OSError):
                os.remove(path)
                total -= size


def _write(path, data):
    with os.fdopen(os.open(path + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as fh:
        fh.write(data)
    os.replace(path + ".tmp", path)


def _ensure_room(need_bytes):
    limit, available = memory()
    floor = min(reserve_bytes(limit), 96 * MB) // 2 + need_bytes
    for _attempt in range(10):
        if available >= floor:
            return
        release()
        time.sleep(1)
        limit, available = memory()
    raise LowResources("The server is low on memory just now. Your finished pages are saved: please try again shortly.")


def generate(ids, *, load, render, version, scope, work_dir, progress=None, cancelled=None, wait_s=900):
    """-> path of the complete PDF.  Safe to call again after any failure: finished batches are reused."""
    ids, folder = list(ids), cache_dir(work_dir)
    if not ids:
        raise ValueError("nothing to generate")

    def check():
        if cancelled and cancelled():
            raise Cancelled("Cancelled.")

    with heavy_task(folder, wait_s, cancelled):
        check()
        started, total = time.monotonic(), len(ids)
        safe_scope = "".join(c for c in str(scope) if c.isalnum() or c in "-_")[:60]
        base = os.path.join(folder, f"doc-{safe_scope}-{fingerprint(ids, load, version)}")
        final = base + ".pdf"
        if os.path.exists(final):
            os.utime(final)
            log.info("document reused: %s records", total)
            if progress:
                progress(total, total)
            return final
        cleanup(folder)
        if shutil.disk_usage(folder).free < 30 * MB + total * 100 * 1024:
            raise LowResources("There is not enough free disk space to prepare this document.")
        parts, start, peak = [], 0, rss()
        while start < total:
            check()
            done = glob.glob(f"{glob.escape(base)}.{start:06d}-*.part")
            if done:
                path, end = done[0], int(done[0].rsplit("-", 1)[1].split(".")[0])
            else:
                release()
                size = min(batch_size(), total - start)
                _ensure_room(8 * MB)
                end = start + size
                data = render(load(ids[start:end]))
                path = f"{base}.{start:06d}-{end:06d}.part"
                _write(path, data)
                peak = max(peak, rss())
                del data
            parts.append(path)
            start = end
            if progress:
                progress(start, total)
        release()
        merged = PdfAppender(final + ".tmp")
        try:
            for path in parts:
                check()
                merged.add(path)
        finally:
            merged.close()
        os.replace(final + ".tmp", final)
        for path in parts:
            with contextlib.suppress(OSError):
                os.remove(path)
        release()
        cleanup(folder, keep=(final,))
        log.info("document built: records=%s batches=%s seconds=%.1f peak_rss_mb=%s bytes=%s",
                 total, len(parts), time.monotonic() - started, max(peak, rss()) // MB, os.path.getsize(final))
        return final
