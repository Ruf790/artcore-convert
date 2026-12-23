"""2.7: a video made of pictures — the frames of a render (ComfyUI, Blender …) or a slide show.

The pictures become the task's source as a concat list (data/images/<key>/<name>.ffconcat), as a disc title does:
every other part of the program — the preview, the filters, the queue — works with it as with a film. Beside it lies
<name>.txt, the same list for mpv (mf://@…). Job.images = {n, fps, mixed, w, h, alpha, list}: fps is the rate of the
pictures (a slide show: 1 / seconds). They are made even in size,
of one size, and BT.709 with the usual range."""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import time
from collections import Counter

from . import config

EXT = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff", ".tga", ".exr", ".dpx")
KIND = {".jpeg": ".jpg", ".tiff": ".tif"}                 # the same decoder
FPS_MIN, FPS_MAX = 1 / 600, 240.0


def natural(path: str) -> list:
    """frame_2.png before frame_10.png."""
    return [int(x) if x.isdigit() else x.lower() for x in re.split(r"(\d+)", os.path.basename(path))]


def kind(path: str) -> str:
    e = os.path.splitext(path)[1].lower()
    return KIND.get(e, e)


def collect(paths: list[str]) -> tuple[list[str], int]:
    """Files and folders (not their subfolders) → (the pictures in order, how many were left out: a list is read by
    one decoder, so it holds pictures of one type — the one most of them have)."""
    out = []
    for p in paths:
        if os.path.isdir(p):
            try:
                out += [os.path.join(p, f) for f in os.listdir(p) if f.lower().endswith(EXT)]
            except OSError:
                pass
        elif p.lower().endswith(EXT) and os.path.isfile(p):
            out.append(p)
    out = sorted(dict.fromkeys(os.path.abspath(p) for p in out), key=lambda p: (natural(p), p))
    if not out:
        return [], 0
    main = Counter(kind(p) for p in out).most_common(1)[0][0]
    keep = [p for p in out if kind(p) == main]
    return keep, len(out) - len(keep)


def only_images(paths: list[str]) -> bool:
    """Dropped things that are pictures and nothing else: 2 pictures or more, or folders with pictures and no video."""
    from . import AUDIO_EXT, VIDEO_EXT
    n = 0
    for p in paths:
        if os.path.isdir(p):
            try:
                names = [f.lower() for f in os.listdir(p)]
            except OSError:
                return False
            if any(f.endswith(VIDEO_EXT + AUDIO_EXT) or os.path.isdir(os.path.join(p, f)) for f in names):
                return False
            n += sum(f.endswith(EXT) for f in names)
        elif p.lower().endswith(EXT):
            n += 1
        else:
            return False
    return n >= 2


def common_name(files: list[str]) -> str:
    """shot_0001.png … shot_0240.png → «shot»; numbers alone → the folder's name."""
    stem = os.path.commonprefix([os.path.splitext(os.path.basename(f))[0] for f in files])
    stem = re.sub(r"[\s._\-(\[]*\d*[\s._\-(\[]*$", "", stem)
    if len(stem) < 2:
        stem = os.path.basename(os.path.dirname(files[0])) or "images"
    return re.sub(r'[\\/:*?"<>|]+', " ", stem).strip(" .") or "images"


def _jpeg_kind(path: str) -> str:
    """The colour sampling of a JPEG ("222111"…): its decoder gives another pixel format for each."""
    try:
        with open(path, "rb") as f:
            d = f.read(262144)
    except OSError:
        return ""
    i = 2
    while i + 9 < len(d) and d[i] == 0xFF:
        m, n = d[i + 1], int.from_bytes(d[i + 2:i + 4], "big")
        if m in (0xC0, 0xC1, 0xC2):
            return f"{m:x}:" + "".join(f"{d[p]:02x}" for p in range(i + 11, min(len(d), i + 10 + 3 * d[i + 9]), 3))
        i += 2 + n
    return ""


def look(path: str) -> tuple:
    """(width, height, transparency, what the decoder will give, turned) from the header; (0, …) when Qt can't tell."""
    try:
        from PySide6.QtGui import QImage, QImageIOHandler, QImageReader
        r = QImageReader(path)
        s, f = r.size(), r.imageFormat()
        t = r.transformation()
        quarter = bool(t & QImageIOHandler.Transformation.TransformationRotate90)
        turned = "quarter" if quarter else "" if t == QImageIOHandler.Transformation.TransformationNone else "half"
        k = _jpeg_kind(path) if kind(path) == ".jpg" else str(getattr(f, "name", f))
        return (max(0, s.width()), max(0, s.height()),
                f != QImage.Format.Format_Invalid and QImage(1, 1, f).hasAlphaChannel(), k, turned)
    except Exception:                                     # noqa: BLE001
        return 0, 0, False, "", ""


def _same(path: str, out: str, w: int, h: int) -> bool:
    """One picture of a mixed list → w×h, black around and behind it, turned as the camera held it."""
    from PySide6.QtCore import QSize, Qt
    from PySide6.QtGui import QImage, QImageReader, QPainter
    r = QImageReader(path)
    r.setAutoTransform(True)
    r.setAllocationLimit(0)
    img = r.read()
    if img.isNull():
        return False
    s = img.size().scaled(QSize(w, h), Qt.AspectRatioMode.KeepAspectRatio)
    if s != img.size():
        img = img.scaled(s, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
    page = QImage(w, h, QImage.Format.Format_RGB888)
    page.fill(Qt.GlobalColor.black)
    p = QPainter(page)
    p.drawImage((w - s.width()) // 2, (h - s.height()) // 2, img)
    p.end()
    return page.save(out, "PNG", 85)                      # quick to write, not small


def make(files: list[str], fps: float, name: str = "", progress=None) -> tuple[str, dict]:
    """The pictures → (the source of the task, Job.images). Pictures that differ in size or kind are first copied to
    one (ffmpeg would start its filters anew at each change and lose frames). progress(done, all) → False stops."""
    if not files:
        raise ValueError("no pictures")
    fps = max(FPS_MIN, min(FPS_MAX, float(fps)))
    name = name or common_name(files)
    marks = []
    for p in files:
        try:
            st = os.stat(p)
            marks.append(f"{p}|{st.st_size}|{int(st.st_mtime)}")
        except OSError:
            marks.append(p)
    key = hashlib.sha1("\n".join([f"{fps:.6f}"] + marks).encode("utf-8", "replace")).hexdigest()[:12]
    d = os.path.join(config.data_dir(), "images", key)
    os.makedirs(d, exist_ok=True)
    seen = [look(p) for p in files]
    size = sum(int(m.split("|")[-2]) for m in marks if m.count("|") >= 2)
    known = [(s[1], s[0]) if s[4] == "quarter" else (s[0], s[1]) for s in seen if s[0]]
    w, h = Counter(known).most_common(1)[0][0] if known else (0, 0)
    alpha = any(s[2] for s in seen)
    mixed = bool(known) and (len({s[:4] for s in seen}) > 1 or any(s[4] for s in seen))
    folder = os.path.dirname(files[0])
    use, bad = files, 0
    if mixed:
        w, h, use = max(2, w // 2 * 2), max(2, h // 2 * 2), []
        for i, p in enumerate(files):
            out = os.path.join(d, f"{i + 1:06d}.png")
            if os.path.isfile(out) or _same(p, out, w, h):
                use.append(out)
            else:
                bad += 1
            if progress is not None and progress(i + 1, len(files)) is False:
                raise InterruptedError
        alpha = False
        if not use:
            raise ValueError("no pictures")
    from .filters import ntsc
    rate = ntsc(fps) if fps >= 1 else f"1000/{round(1000 / fps)}"
    a, _s, b = rate.partition("/")
    each = float(b or 1) / float(a)
    path = os.path.join(d, name + ".ffconcat")
    with open(path, "w", encoding="utf-8") as f:
        f.write("ffconcat version 1.0\n")
        for p in use:
            q = p.replace("\\", "/").replace("'", "'\\''")
            f.write(f"file '{q}'\noption framerate {rate}\nduration {each:.9f}\n")
    listing = os.path.join(d, name + ".txt")
    with open(listing, "w", encoding="utf-8") as f:
        f.write("\n".join(use) + "\n")
    return path, {"n": len(use), "fps": float(a) / float(b or 1), "w": w, "h": h, "list": listing, "mixed": mixed,
                  "alpha": alpha, "folder": folder, "bad": bad, "bytes": size}


def clean(used: list[str], days: float = 30) -> None:
    """The lists (and the copies) no task uses, a month old: a saved task list may still want the newer ones."""
    root = os.path.join(config.data_dir(), "images")
    keep = {os.path.basename(os.path.dirname(p)) for p in used}
    try:
        for name in os.listdir(root):
            if name not in keep and re.fullmatch(r"[0-9a-f]{12}", name) and \
                    time.time() - os.path.getmtime(os.path.join(root, name)) > days * 86400:
                shutil.rmtree(os.path.join(root, name), ignore_errors=True)
    except OSError:
        pass


def fix_info(job) -> None:
    """What ffprobe says of the list made what the rest of the task gets: an even size, square pixels, BT.709."""
    im, info = job.images, job.info
    if not im or info is None or info.error or info.video is None:
        return
    v = info.video
    if not im.get("pix"):
        im["pix"] = v.pix_fmt
    v.width, v.height = max(2, v.width // 2 * 2), max(2, v.height // 2 * 2)
    v.sar = v.dar = ""
    v.fps = float(im["fps"])
    v.interlaced = False
    v.color = {"color_space": "bt709", "color_primaries": "bt709", "color_transfer": "bt709", "color_range": "tv"}
    v.bits = 10 if "16" in im["pix"] or "48" in im["pix"] or "64" in im["pix"] or "f32" in im["pix"] or \
        "p10" in im["pix"] or "p12" in im["pix"] else 8
    info.duration = im["n"] / float(im["fps"])
    if im.get("bytes"):
        info.size = im["bytes"]


def source_filters(job) -> list[str]:
    """The first filters of a task made of pictures: one even size, black behind transparency, YUV BT.709."""
    im = job.images
    if not im or job.info is None or job.info.video is None:
        return []
    fix_info(job)
    v = job.info.video
    w, h = v.width, v.height
    out = []
    if im.get("alpha"):
        out += ["format=gbrap", "premultiply=inplace=1", "format=gbrp"]
    yuv = "yuv" in str(im.get("pix") or "")
    src = "in_color_matrix=bt601:in_range=pc:" if yuv and not im.get("alpha") else ""
    end = f"{src}out_color_matrix=bt709:out_range=tv:flags=lanczos+accurate_rnd+full_chroma_int"
    out += [f"scale={w}:{h}:{end}", f"format=yuv444p{'10le' if v.bits > 8 else ''}"]
    return out + ["setsar=1", "setparams=range=tv:colorspace=bt709:color_primaries=bt709:color_trc=bt709"]
