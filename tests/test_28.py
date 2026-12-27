"""2.8: the order of the tracks, the flags beside default / forced (hearing impaired, visually impaired, original,
commentary) — kept from the source, set, written by mkvpropedit; the edits of an external track on Metadata."""
import json
import os
import shutil
import subprocess

import pytest

from conftest import ff as mk, pump
from convert import encoders as E
from convert import job as J
from convert import probe as P
from convert import propedit as PE

AV = E.Available({"x264": True})


@pytest.fixture(scope="module")
def film(tmp_path_factory):
    """0 video, 1 rus (default), 2 eng (original), 3 eng commentary, 4 rus forced, 5 rus SDH, 6 eng; + rus.ac3, x.srt."""
    d = str(tmp_path_factory.mktemp("film28"))
    srt = os.path.join(d, "x.srt")
    with open(srt, "w", encoding="utf-8") as f:
        f.write("1\n00:00:00,500 --> 00:00:01,500\nПривет\n")
    src = os.path.join(d, "Film.mkv")
    mk("-f", "lavfi", "-i", "testsrc2=s=320x240:r=25:d=3", "-f", "lavfi", "-i", "sine=f=400:d=3", "-i", srt,
       "-map", "0", "-map", "1", "-map", "1", "-map", "1", "-map", "2", "-map", "2", "-map", "2",
       "-c:v", "libx264", "-g", "25", "-preset", "ultrafast", "-c:a", "aac", "-c:s", "srt",
       *sum((["-metadata:s:" + k, "language=" + v] for k, v in (("a:0", "rus"), ("a:1", "eng"), ("a:2", "eng"),
                                                              ("s:0", "rus"), ("s:1", "rus"), ("s:2", "eng"))), []),
       "-disposition:a:0", "default", "-disposition:a:1", "original", "-disposition:a:2", "comment",
       "-disposition:s:0", "forced", "-disposition:s:1", "hearing_impaired", "-disposition:s:2", "0", src)
    ac3 = os.path.join(d, "ext.ac3")
    mk("-f", "lavfi", "-i", "sine=f=700:d=3", "-c:a", "ac3", ac3)
    return {"dir": d, "src": src, "srt": srt, "ac3": ac3}


def _job(film, ext=(), **st):
    j = J.Job(src=film["src"], settings=J.merged({"container": "mkv", "video": {"mode": "copy"},
                                                  "audio": {"codec": "copy"}} | st))
    j.info = P.probe(film["src"])
    j.ext = [J.clean_ext(e) for e in ext]
    J.load_files(j)
    return j


def _run(j, out):
    r = subprocess.run(J.build_args(j, "ffmpeg", out, AV, False), capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-900:]
    i = P.probe(out)
    assert not i.error
    return i


def _row(s):
    return (s.kind[0], s.lang, "".join(c for c, on in (("d", s.default), ("f", s.forced)) if on), *s.flags)


SOURCE = [("v", ""), ("a", "rus", "d"), ("a", "eng", "", "original"), ("a", "eng", "", "comment"),
          ("s", "rus", "f"), ("s", "rus", "", "hearing_impaired"), ("s", "eng", "")]


def test_the_untouched_flags_stay(film, tmp_path):
    j = _job(film)
    assert [_row(s) for s in j.info.streams][1:] == SOURCE[1:]
    j.meta["streams"] = {"2": {"default": True}, "1": {"default": False}, "4": {"forced": False}}
    got = [_row(s) for s in _run(j, str(tmp_path / "o.mkv")).streams][1:]
    assert got == [("a", "rus", ""), ("a", "eng", "d", "original"), ("a", "eng", "", "comment"),
                   ("s", "rus", ""), ("s", "rus", "", "hearing_impaired"), ("s", "eng", "")]


def test_the_flags_are_set(film, tmp_path):
    j = _job(film, [{"path": film["srt"], "kind": "subtitle", "lang": "bul", "flags": {"hearing": True, "forced": True}}])
    j.meta["streams"] = {"1": {"visual": True}, "3": {"comment": False}, "5": {"hearing": False}, "6": {"original": True}}
    out = str(tmp_path / "o.mkv")
    got = [_row(s) for s in _run(j, out).streams][1:]
    assert got == [("a", "rus", "d", "visual_impaired"), ("a", "eng", "", "original"), ("a", "eng", ""),
                   ("s", "rus", "f"), ("s", "rus", ""), ("s", "eng", "", "original"), ("s", "bul", "f", "hearing_impaired")]
    if shutil.which("mkvmerge"):                         # MKVToolNix reads the same
        tr = json.loads(subprocess.run(["mkvmerge", "-J", out], capture_output=True, text=True).stdout)["tracks"]
        assert tr[1]["properties"]["flag_visual_impaired"] and tr[7]["properties"]["flag_hearing_impaired"]


def test_the_order(film, tmp_path):
    ext = [{"path": film["ac3"], "kind": "audio", "lang": "bul"}, {"path": film["srt"], "kind": "subtitle", "lang": "ger"}]
    j = _job(film, ext)
    J.set_order(j, "audio", ["x0", "2", "1", "3"])
    J.set_order(j, "subtitle", ["6", "x1", "4", "5"])
    j = J.Job.from_dict(json.loads(json.dumps(j.to_dict())))                     # the saved queue
    j.info = P.probe(film["src"])
    J.load_files(j)
    i = _run(j, str(tmp_path / "o.mkv"))
    assert [(s.lang, s.codec) for s in i.of("audio")] == [("bul", "ac3"), ("eng", "aac"), ("rus", "aac"), ("eng", "aac")]
    assert [s.lang for s in i.of("subtitle")] == ["eng", "ger", "rus", "rus"]
    assert i.of("audio")[2].default and i.of("audio")[1].flags == ["original"]   # what belongs to a track goes with it
    j.tracks = {"1": {"keep": False}}                                            # one is left out: the others keep the order
    assert [J.track_key(s) for s, _c in J.plan(j)["audio"]] == ["x0", "2", "3"]
    J.drop_ext(j, 0)
    assert j.meta["order"] == {"audio": ["2", "1", "3"], "subtitle": ["6", "x0", "4", "5"]}
    J.set_order(j, "audio", ["1", "2", "3"])
    J.set_order(j, "subtitle", ["4", "5", "6", "x0"])
    assert "order" not in j.meta and not j.edited                                # as in the source: nothing kept


def test_the_flags_of_joined_files(film, tmp_path):
    """ffmpeg's concat demuxer drops all the flags: they are named."""
    j = _job(film, [{"path": film["ac3"], "kind": "audio", "lang": "bul"}])
    j.joins = [film["src"]]
    J.load_files(j)
    J.set_order(j, "audio", ["3", "x0", "2", "1"])
    i = _run(j, str(tmp_path / "o.mkv"))
    assert [(s.lang, s.default, *s.flags) for s in i.of("audio")] == \
        [("eng", False, "comment"), ("bul", False), ("eng", False, "original"), ("rus", True)]
    assert [(s.forced, *s.flags) for s in i.of("subtitle")] == [(True,), (False, "hearing_impaired"), (False,)]


def test_the_order_joined_in_the_graph(film, tmp_path):
    """Files of different sizes go through the concat filter: it has the source's own tracks only, so an external
    one before them must not shift the sound."""
    other = str(tmp_path / "other.mkv")
    mk("-i", film["src"], "-map", "0", "-vf", "scale=400:300", "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "copy",
       "-c:s", "copy", other)
    j = _job(film, [{"path": film["ac3"], "kind": "audio", "lang": "bul"}], video={"mode": "encode", "encoder": "x264"},
             audio={"codec": "aac"})
    j.joins = [other]
    J.load_files(j)
    J.set_order(j, "audio", ["3", "x0", "2", "1"])
    args = J.build_args(j, "ffmpeg", "o.mkv", AV, False)
    assert "concat=n=2:v=1:a=3" in args[args.index("-filter_complex") + 1]
    i = _run(j, str(tmp_path / "o.mkv"))
    assert [(s.lang, s.default, *s.flags) for s in i.of("audio")] == \
        [("eng", False, "comment"), ("bul", False), ("eng", False, "original"), ("rus", True)]


def test_one_sound_track(film):
    j = _job(film, container="mp3", audio={"codec": "auto"})
    assert [s.index for s, _c in J.plan(j)["audio"]] == [1]
    J.set_order(j, "audio", ["2", "1", "3"])
    p = J.plan(j)
    assert [s.index for s, _c in p["audio"]] == [2] and p["warnings"].count("w_one_audio") == 1


def test_applied_to_another_task(film):
    a, b = _job(film), _job(film)
    J.set_order(a, "audio", ["3", "1", "2"])
    a.meta["streams"] = {"3": {"visual": True}}
    assert J.apply_from(a, b, ("tracks",)) == ["tracks"]
    assert b.meta["order"] == {"audio": ["3", "1", "2"]} and b.meta["streams"] == {"3": {"visual": True}}
    a.meta = {}
    assert J.apply_from(a, b, ("tracks",)) == ["tracks"] and not b.meta


def test_mkvpropedit(film, tmp_path):
    f = str(tmp_path / "Film.mkv")
    shutil.copy(film["src"], f)
    j = _job(dict(film, src=f))
    j.meta["streams"] = {"1": {"visual": True, "original": False}, "2": {"original": False}, "6": {"hearing": True}}
    assert PE.changes(j) == ["--edit", "track:a1", "--set", "flag-visual-impaired=1", "--edit", "track:a2", "--set",
                             "flag-original=0", "--edit", "track:s3", "--set", "flag-hearing-impaired=1"]
    exe = PE.find(True)
    if not exe:
        pytest.skip("mkvpropedit is needed")
    ok, msg = PE.run(j, exe)
    assert ok, msg
    s = P.probe(f).streams
    assert "visual_impaired" in s[1].flags and "original" not in s[2].flags and s[6].flags == ["hearing_impaired"]
    assert s[3].flags == ["comment"]


def test_the_tab(film, qapp):
    from PySide6.QtCore import QMimeData, QPointF, Qt
    from PySide6.QtGui import QDropEvent
    from convert.edit_tabs import MetaTab
    j = _job(film, [{"path": film["ac3"], "kind": "audio", "lang": "bul"}])
    tab = MetaTab()
    tab.resize(560, 700)
    tab.show()
    tab.set_job(j, True)
    tr = tab.streams

    def rows():
        return [str(tr.topLevelItem(i).data(0, Qt.UserRole)) for i in range(tr.topLevelItemCount())]

    def drop(row, on, below):
        tr.setCurrentItem(tr.topLevelItem(row))
        r = tr.visualItemRect(tr.topLevelItem(on))
        y = r.bottom() - 2 if below else r.top() + 2
        tr.dropEvent(QDropEvent(QPointF(60, y), Qt.MoveAction, QMimeData(), Qt.LeftButton, Qt.NoModifier))
        pump(qapp, 0.1)
    assert rows() == ["0", "1", "2", "3", "x0", "4", "5", "6"]
    drop(3, 1, False)
    assert rows() == ["0", "3", "1", "2", "x0", "4", "5", "6"] and j.meta["order"]["audio"][0] == "3"
    drop(5, 0, False)                                    # subtitles stay among subtitles
    assert rows()[5:] == ["4", "5", "6"]
    drop(5, 7, True)
    assert rows()[5:] == ["5", "6", "4"]
    drop(0, 7, True)                                     # the picture does not move
    assert rows()[0] == "0"
    tr.setCurrentItem(tr.topLevelItem(4))
    assert not tab.b_down.isEnabled() and tab.b_up.isEnabled()
    for _ in range(3):
        tab.b_up.click()
    assert rows()[:5] == ["0", "x0", "3", "1", "2"] and not tab.b_up.isEnabled()
    # the external track's own edits, not those of the source's stream with the same number
    tr.topLevelItem(1).setText(3, "Студия")
    tr.topLevelItem(1).setCheckState(4, Qt.Checked)
    assert j.ext[0]["title"] == "Студия" and j.ext[0]["default"] and "0" not in j.meta["streams"]
    assert j.meta["streams"]["1"] == {"default": False}
    b = tr.itemWidget(tr.topLevelItem(3), 6)             # stream 1
    b.menu().actions()[1].setChecked(True)
    assert j.meta["streams"]["1"] == {"default": False, "visual": True} and b.text() != "—"
    b.menu().actions()[1].setChecked(False)
    b = tr.itemWidget(tr.topLevelItem(1), 6)
    b.menu().actions()[3].setChecked(True)
    assert j.ext[0]["flags"] == {"comment": True}
    tab.b_order.click()
    assert rows() == ["0", "1", "2", "3", "x0", "4", "5", "6"] and "order" not in j.meta and not tab.b_order.isEnabled()
    tab.close()
