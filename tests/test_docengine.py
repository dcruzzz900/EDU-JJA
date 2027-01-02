"""The shared document engine: merge, reuse, invalidation, resume after a failure, cancel, one heavy task, limits."""
import io, os, sys, tempfile, threading, time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import docengine as D
from pypdf import PdfReader
from reportlab.pdfgen import canvas


def _render(data):
    out = io.BytesIO(); c = canvas.Canvas(out)
    for record in data:
        c.drawString(72, 720, f"student-{record['id']}-mark-{record['mark']}"); c.showPage()
    c.save(); return out.getvalue()


def test_engine():
    folder, marks, calls = tempfile.mkdtemp(), {i: 50 for i in range(47)}, []
    os.environ["DOC_BATCH_SIZE"] = "10"
    load = lambda ids: [{"id": i, "mark": marks[i]} for i in ids]

    def render(data):
        calls.append(data[0]["id"]); return _render(data)
    kw = dict(load=load, version="v1", scope="1-1", work_dir=folder)
    text = lambda path: [p.extract_text() for p in PdfReader(path).pages]

    def failing(data):
        if data[0]["id"] == 20:
            raise RuntimeError("boom")
        return render(data)
    try:
        D.generate(range(47), render=failing, **kw)
        raise AssertionError("should have failed")
    except RuntimeError:
        pass
    assert calls == [0, 10]
    first = D.generate(range(47), render=render, **kw)
    assert calls == [0, 10, 20, 30, 40], "finished batches are not rebuilt"
    assert [t.strip() for t in text(first)] == [f"student-{i}-mark-50" for i in range(47)], text(first)[:12]
    assert D.generate(range(47), render=render, **kw) == first and len(calls) == 5, "unchanged data is reused"
    marks[3] = 99
    second = D.generate(range(47), render=render, **kw)
    assert second != first and "student-3-mark-99" in text(second)[3], "a corrected mark makes a new file"
    assert D.generate(range(47), render=render, **{**kw, "version": "v2"}) != second
    try:
        D.generate(range(47), render=render, cancelled=lambda: True, **{**kw, "version": "v3"})
        raise AssertionError("should be cancelled")
    except D.Cancelled:
        pass

    running, worst = [0], [0]

    def job():
        with D.heavy_task(folder, 30):
            running[0] += 1; worst[0] = max(worst[0], running[0]); time.sleep(0.2); running[0] -= 1
    threads = [threading.Thread(target=job) for _ in range(4)]
    [t.start() for t in threads]; [t.join() for t in threads]
    assert worst == [1], "one heavy task at a time"

    del os.environ["DOC_BATCH_SIZE"]
    saved = os.environ.get("DOC_MEMORY_LIMIT_MB")
    sizes = {}
    for mb in (192, 512, 8192):
        os.environ["DOC_MEMORY_LIMIT_MB"] = str(mb)
        sizes[mb] = D.batch_size()
    os.environ.pop("DOC_MEMORY_LIMIT_MB") if saved is None else os.environ.update(DOC_MEMORY_LIMIT_MB=saved)
    assert 1 <= sizes[192] <= sizes[512] <= sizes[8192] == 15, sizes

    os.environ["DOC_CACHE_MAX_MB"] = "0"
    D.cleanup(folder)
    assert not [f for f in os.listdir(folder) if f.endswith(".pdf")], "the cache respects its size limit"
    del os.environ["DOC_CACHE_MAX_MB"]
