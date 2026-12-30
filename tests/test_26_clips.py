"""2.6: the result cut into short clips of N seconds — the maths, exact cuts with every CPU encoder, the rest at the
end, names and folders, the queue and the window."""
import os
import subprocess

import pytest

from conftest import ff as mk, pump
from convert import chunks as CH
from convert import encoders as E
from convert import job as J
from convert import probe as P

AV = E.Available({"x264": True, "x265": True, "svtav1": True, "vp9": True, "mpeg4": True})


@pytest.fixture(scope="module")
def film(tmp_path_factory):
    p = str(tmp_path_factory.mktemp("clips") / "Клип 100%.mkv")
    mk("-f", "lavfi", "-i", "testsrc2=s=320x180:r=24000/1001:d=13", "-f", "lavfi", "-i", "sine=f=440:d=13:r=48000",
       "-c:v", "libx264", "-preset", "ultrafast", "-g", "250", "-sc_threshold", "0", "-c:a", "aac", p)
    return p


def _job(path, sp, **st):
    j = J.Job(src=path, settings=J.merged({"container": "mkv", "video": {"encoder": "x264", "speed": 7}} | st,
                                          {"split": {"mode": "clips"} | sp}))
    j.info = P.probe(path)
    return j


def _frames(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_frames", "-show_entries",
                        "stream=nb_read_frames", "-of", "csv=p=0", path], capture_output=True, text=True, check=True)
    return int(r.stdout.split()[0].strip(","))


def test_clip_cuts():
    def cuts(d, s, tail="join"):
        return J.clip_cuts(d, {"seconds": s, "tail": tail})
    assert cuts(13, 5) == ([5, ], False)                        # 5 + 8: every clip is 5 … 10 s
    assert cuts(13, 5, "keep") == ([5, 10], False)
    assert cuts(13, 5, "drop") == ([5, 10], True)
    assert cuts(15.02, 5, "keep") == cuts(14.98, 5, "drop") == ([5, 10], False)      # the sound's padding: no clip
    assert cuts(4, 5) == ([], False) and cuts(4, 5, "drop") == ([], False)
    assert cuts(9.9, 2.5) == ([2.5, 5, 7.5], False)
    for d in (10.0, 31.7, 600.0, 3599.9):
        c = [0.0] + cuts(d, 5)[0] + [d]
        assert all(5 - 0.3 <= b - a < 10.3 for a, b in zip(c, c[1:]))
    assert J.clip_seconds({"seconds": 0.1}) == 1 and J.clip_seconds({"seconds": "x"}) == 5


@pytest.mark.parametrize("enc,cont", [("x264", "mp4"), ("x264", "ts"), ("x265", "mkv"), ("x265", "mp4"),
                                      ("svtav1", "mkv"), ("vp9", "webm"), ("mpeg4", "avi")])
def test_exact_with_every_encoder(film, tmp_path, enc, cont):
    out = str(tmp_path / f"a.{cont}")
    j = _job(film, {"seconds": 3, "tail": "keep"}, container=cont, video={"encoder": enc, "speed": 7})
    r = subprocess.run(J.build_args(j, "ffmpeg", out, AV, False), capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-800:]
    whole = _frames(out)
    cuts, _drop = J.clip_cuts(P.probe(out).duration, j.settings["split"])
    r = subprocess.run(J.split_args(j, "ffmpeg", out, cuts), capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-800:]
    n = [_frames(p) for p in J.split_parts(out)]
    assert len(n) == 5 and sum(n) == whole, n                        # not a frame lost or doubled
    assert all(abs(x - 3 * 24000 / 1001) <= 1.1 for x in n[:4]), n   # 3 s each, to the frame


@pytest.mark.parametrize("sp", [{"mode": "clips", "seconds": 3}, {"mode": "time", "minutes": 0.05}])
def test_x265_closes_the_gop_at_every_cut(film, tmp_path, sp):
    """An IDR frame, not a CRA: the frames shown before a CRA are lost at the start of a part."""
    out = str(tmp_path / "a.mkv")
    j = _job(film, sp, video={"encoder": "x265", "speed": 7})
    subprocess.run(J.build_args(j, "ffmpeg", out, AV, False), capture_output=True, check=True)
    r = subprocess.run(["ffmpeg", "-hide_banner", "-v", "verbose", "-i", out, "-map", "0:v", "-c", "copy", "-bsf:v",
                        "trace_headers", "-f", "null", "-"], capture_output=True, text=True)
    kinds = [ln.split()[-1] for ln in r.stderr.splitlines() if "nal_unit_type" in ln]
    assert "21" not in kinds and sum(k in ("19", "20") for k in kinds) == 5, kinds


def test_names_and_folder(film, tmp_path):
    j = _job(film, {"seconds": 5})
    cfg = {"out_mode": "folder", "out_dir": str(tmp_path), "out_suffix": ""}
    out = J.out_name(j, cfg)
    assert out == str(tmp_path / "Клип 100%_clips" / "Клип 100%.mkv")
    os.makedirs(os.path.dirname(out))
    open(J.split_pattern(out) % 1, "w").close()
    assert J.out_name(j, cfg).endswith("Клип 100% (2).mkv")          # an earlier run is not written over
    assert J.out_name(j, cfg | {"overwrite": True}) == out
    j.settings["split"]["folder"] = False
    assert os.path.dirname(J.out_name(j, cfg)) == str(tmp_path)
    # 100 clips and more: three digits; the order is by number
    assert J.split_args(j, "ffmpeg", "o.mkv", [float(i) for i in range(1, 100)])[-1] == "o_%03d.mkv"
    assert J.split_args(j, "ffmpeg", "o.mkv", [1.0])[-1] == "o_%02d.mkv"
    for n in (2, 10, 100, 11):
        (tmp_path / f"o_{n:02d}.mkv").write_text("x")
    assert [os.path.basename(p) for p in J.split_parts(str(tmp_path / "o.mkv"))] == \
        ["o_02.mkv", "o_10.mkv", "o_11.mkv", "o_100.mkv"]
    os.utime(tmp_path / "o_100.mkv", (1, 1))
    assert len(J.split_parts(str(tmp_path / "o.mkv"), since=1000)) == 3


def test_warning_chunks_describe(film):
    from convert.i18n import t
    j = _job(film, {"seconds": 7.5})
    assert CH.why_not(j, AV) == "chk_why_clips" and "7.5" in J.describe(j.settings, None, t)
    assert "w_clips_copy" not in J.plan(j)["warnings"]
    j.settings["video"]["mode"] = "copy"
    assert "w_clips_copy" in J.plan(j)["warnings"]
    old = J.merged({"split": {"mode": "time", "minutes": 20}})       # a preset of an older version
    assert old["split"]["seconds"] == 5 and old["split"]["mode"] == "time"


@pytest.mark.parametrize("tail,count,total", [("join", 2, 13), ("keep", 3, 13), ("drop", 2, 10)])
def test_queue(qapp, film, data_dir, tmp_path, tail, count, total):
    from test_14_ui import _add, _run_all, _win
    w = _win(qapp, metrics=[], parallel=1, cpu_limit=100, out_mode="folder", out_dir=str(tmp_path), out_suffix="",
             overwrite=True)
    j = _add(qapp, w, [film])[0]
    old = tmp_path / "Клип 100%_clips" / "Клип 100%_09.mkv"          # left by an earlier run with more clips
    old.parent.mkdir()
    old.write_text("old")
    os.utime(old, (1, 1))
    w.apply_clips([j], {"mode": "clips", "seconds": 5, "tail": tail, "folder": True}, True)
    _run_all(qapp, w)
    assert j.status == "done", j.error
    assert len(j.parts) == count and str(old) not in j.parts and old.read_text() == "old"
    d = [P.probe(p).duration for p in j.parts]
    assert abs(d[0] - 5) < 0.1 and abs(sum(d) - total) < 0.3, d
    left = sorted(f for f in os.listdir(old.parent) if f != old.name)
    assert left == [f"Клип 100%_{n:02d}.mkv" for n in range(1, count + 1)]
    w.close()


@pytest.mark.parametrize("broken", [False, True])
def test_old_clips_are_never_touched(qapp, film, data_dir, tmp_path, monkeypatch, broken):
    """Nothing to cut, or the cutting failed before it began: the clips of an earlier run stay, the file stays whole."""
    from test_14_ui import _add, _run_all, _win
    w = _win(qapp, metrics=[], parallel=1, cpu_limit=100, out_mode="folder", out_dir=str(tmp_path), out_suffix="",
             overwrite=True)
    j = _add(qapp, w, [film])[0]
    old = tmp_path / "Клип 100%_clips" / "Клип 100%_01.mkv"
    old.parent.mkdir()
    old.write_text("old")
    os.utime(old, (1, 1))
    w.apply_clips([j], {"mode": "clips", "seconds": 5 if broken else 60, "tail": "join", "folder": True}, True)
    if broken:
        monkeypatch.setattr(J, "clip_cuts", lambda *_a: 1 / 0)
    _run_all(qapp, w)
    assert j.status == "done" and not j.parts and old.read_text() == "old"
    assert os.path.basename(j.out) == "Клип 100%.mkv" and abs(P.probe(j.out).duration - 13) < 0.2
    w.close()


def test_menu_and_dialog(qapp, film, data_dir):
    from test_14_ui import _add, _select, _win
    from convert.dialogs import ClipsDialog
    w = _win(qapp)
    j = _add(qapp, w, [film], video={"mode": "copy"})[0]
    _select(qapp, w, [j])
    d = ClipsDialog([j], w)
    assert d.r_exact.isChecked() and d.values() == {"mode": "clips", "seconds": 5.0, "tail": "join", "folder": True}
    assert "2" in d.note.text() and "8.0" in d.note.text()
    d.tail.setCurrentIndex(d.tail.findData("keep"))
    assert "3" in d.note.text() and "3.0" in d.note.text()
    d.tail.setCurrentIndex(d.tail.findData("drop"))
    assert "2" in d.note.text() and "5.0" in d.note.text()
    w.apply_clips([j], d.values(), d.exact())
    assert j.settings["video"]["mode"] == "encode" and J.clips_on(j)
    w.apply_clips([j], d.values(), False)
    assert j.settings["video"]["mode"] == "copy" and ClipsDialog([j], w).r_fast.isChecked()
    d.on.setChecked(False)
    w.apply_clips([j], d.values(), d.exact())
    assert not J.split_on(j) and j.settings["video"]["mode"] == "copy"
    d.seconds.setValue(600)
    d.on.setChecked(True)
    assert d.note.text()
    d.reject()
    w.close()


@pytest.mark.parametrize("sp,cuts", [({"seconds": 10, "tail": "keep"}, [10, 20, 30, 40, 50, 60]),
                                           ({"mode": "time", "minutes": 1 / 6}, None)])
@pytest.mark.parametrize("cont", ["mp4", "mkv"])
def test_every_cut_is_made_with_30_fps(tmp_path, sp, cuts, cont):
    """2.8.1: at 30 fps the clips came out 10, 18.3, 10, 1.7 s … — the cuts at 20 s and 30 s were skipped."""
    src, out = str(tmp_path / "reel.mp4"), str(tmp_path / f"a.{cont}")
    mk("-f", "lavfi", "-i", "testsrc2=s=160x90:r=30:d=68.3", "-f", "lavfi", "-i", "sine=f=440:d=68.3:r=48000",
       "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", src)
    j = _job(src, sp, container=cont, video={"encoder": "x264", "speed": 3})
    subprocess.run(J.build_args(j, "ffmpeg", out, AV, False), capture_output=True, check=True)
    r = subprocess.run(J.split_args(j, "ffmpeg", out, cuts), capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-800:]
    n = [_frames(p) for p in J.split_parts(out)]
    assert n[:-1] == [300] * 6 and sum(n) == 2049, n
