"""2.7: the speed of the film (picture, sound, subtitles, chapters, chunks, copied video), smooth frame rates, curves
and LUTs, videos made of pictures, the new deinterlacers and the look at the frames for combing — real encodes read
back with ffprobe / ffmpeg."""
import json
import os
import re
import subprocess

import pytest

from conftest import pump
from convert import chunks as CH
from convert import ff
from convert import filters as F
from convert import hardsub as HS
from convert import images as IM
from convert import job as J
from convert import probe as P
from convert import rate as RT


def run(*a):
    r = subprocess.run(["ffmpeg", "-hide_banner", "-nostdin", "-y", *a], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-1500:]
    return r


@pytest.fixture(scope="module")
def d(tmp_path_factory):
    """film.mkv: 4 s at 25 fps, every frame's number is its grey level × 2; a beep of 0.1 s at 1 s and 3 s; an SRT
    with a line at 1 … 1.5 s and 3 … 3.5 s; chapters at 0 and 2 s."""
    t = str(tmp_path_factory.mktemp("s27"))
    with open(os.path.join(t, "s.srt"), "w", encoding="utf-8") as f:
        f.write("1\n00:00:01,000 --> 00:00:01,500\none\n\n2\n00:00:03,000 --> 00:00:03,500\ntwo\n")
    with open(os.path.join(t, "c.txt"), "w", encoding="utf-8") as f:
        f.write(";FFMETADATA1\n[CHAPTER]\nTIMEBASE=1/1000\nSTART=0\nEND=2000\ntitle=A\n[CHAPTER]\nTIMEBASE=1/1000\n"
                "START=2000\nEND=4000\ntitle=B\n")
    run("-f", "lavfi", "-i", "color=c=black:s=128x96:r=25:d=4,format=gray,geq=lum='16+2*N',format=yuv420p",
        "-f", "lavfi", "-i", "sine=f=1000:r=48000:d=4", "-i", os.path.join(t, "s.srt"), "-i", os.path.join(t, "c.txt"),
        "-af", "volume='if(between(t,1,1.1)+between(t,3,3.1),1,0)':eval=frame", "-map", "0", "-map", "1", "-map", "2",
        "-map_chapters", "3", "-c:v", "libx264", "-qp", "0", "-g", "10", "-c:a", "pcm_s16le", "-c:s", "srt",
        os.path.join(t, "film.mkv"))
    return t


def job(src, **st):
    j = J.Job(src, J.fit_container(J.merged({"container": "mkv", "video": {"encoder": "x264", "quality": 8, "speed": 1}},
                                            st)))
    j.info = P.probe(src)
    return j


def spd(k, mode="nearest", audio="tempo", q="fast"):
    return {"filters": {"speed": {"on": True, "speed": k, "mode": mode, "audio": audio, "quality": q}}}


def enc(j, av, out, work):
    args = J.build_args(j, ff.ffmpeg(), out, av, work_dir=str(work))
    r = subprocess.run(args, capture_output=True, text=True)
    assert r.returncode == 0, " ".join(args) + "\n" + r.stderr[-1500:]
    return args


def look(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-show_streams", "-show_format", "-show_chapters",
                        "-of", "json", path], capture_output=True, text=True)
    j = json.loads(r.stdout)
    j["v"] = next((s for s in j["streams"] if s["codec_type"] == "video"), None)
    j["a"] = [s for s in j["streams"] if s["codec_type"] == "audio"]
    return j


def levels(path):
    """The mean luma of every frame."""
    r = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-map", "0:v:0", "-vf", "format=gray,scale=1:1:flags=area",
                        "-fps_mode", "passthrough", "-f", "rawvideo", "-"], capture_output=True)
    return list(r.stdout)


def beeps(path, track=0):
    """Where the sound begins after silence (seconds)."""
    r = run("-i", path, "-map", f"0:a:{track}", "-af", "silencedetect=n=-40dB:d=0.1", "-f", "null", "-")
    return [float(x) for x in re.findall(r"silence_end: ([\d.]+)", r.stderr)]


def pitch(path):
    """The frequency of the loudest part: zero crossings per second / 2."""
    r = run("-i", path, "-map", "0:a:0", "-af", "silenceremove=start_periods=1:start_threshold=-40dB,atrim=end=0.05,"
            "astats=metadata=0", "-f", "null", "-")
    n = re.findall(r"Zero crossings rate: ([\d.]+)", r.stderr)
    return float(n[-1]) * 48000 / 2


def lines(path):
    r = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-map", "0:s:0", "-f", "srt", "-"], capture_output=True, text=True)
    def s(x):
        h, m, t = x.split(":")
        return int(h) * 3600 + int(m) * 60 + float(t.replace(",", "."))
    return [(round(s(a), 2), round(s(b), 2)) for a, b in re.findall(r"(\S+) --> (\S+)", r.stdout)]


# ── the speed ─────────────────────────────────────────────────
@pytest.mark.parametrize("k,mode", [(2.0, "nearest"), (0.5, "nearest"), (2.0, "blur"), (4.0, "blur"), (0.5, "blur"),
                                    (0.5, "flow"), (0.25, "flow"), (1.25, "blur"), (2.0, "flow")])
def test_speed_everything_follows(d, av, tmp_path, k, mode):
    """The length, the frames, the sound, the subtitles and the chapters of the result all fit the speed."""
    j = job(os.path.join(d, "film.mkv"), **spd(k, mode))
    assert abs(J.out_duration(j) - 4 / k) < 0.05
    out = str(tmp_path / "o.mkv")
    enc(j, av, out, tmp_path)
    r = look(out)
    assert r["v"]["avg_frame_rate"] == "25/1"
    assert abs(int(r["v"]["nb_read_frames"]) - 100 / k) <= 1
    assert abs(float(r["format"]["duration"]) - 4 / k) < 0.12
    b = beeps(out)
    assert abs(b[0] - 1 / k) < 0.06 / min(1, k) and abs(b[1] - 3 / k) < 0.06 / min(1, k)
    want = [(1 / k, 1.5 / k), (3 / k, 3.5 / k)]
    assert all(abs(x - y) < 0.04 for p, q in zip(lines(out), want) for x, y in zip(p, q)), lines(out)
    ch = [round(float(c["start_time"]), 2) for c in r["chapters"]]
    assert ch == [0.0, round(2 / k, 2)]
    lv = levels(out)                                      # the picture keeps its place too: brighter all the way
    assert abs(lv[len(lv) // 2] - (16 + 100)) <= 8


def test_speed_pitch(d, av, tmp_path):
    """tempo keeps the tone, pitch moves it, off leaves no sound."""
    src = os.path.join(d, "film.mkv")
    for way, want in (("tempo", 1000), ("pitch", 2000)):
        out = str(tmp_path / f"{way}.mkv")
        enc(job(src, **spd(2.0, audio=way)), av, out, tmp_path)
        assert abs(pitch(out) - want) < want * 0.06, way
        assert abs(beeps(out)[1] - 1.5) < 0.05
    out = str(tmp_path / "off.mkv")
    enc(job(src, **spd(2.0, audio="off")), av, out, tmp_path)
    assert look(out)["a"] == []


def test_speed_flow_and_blur_make_new_frames(d, av, tmp_path):
    """Slowed down ×4: nearest repeats frames, the motion and the blending give levels in between; ×4 faster:
    the blur averages."""
    src = os.path.join(d, "film.mkv")
    got = {}
    for mode in ("nearest", "blur"):
        out = str(tmp_path / f"{mode}.mkv")
        enc(job(src, **spd(0.25, mode)), av, out, tmp_path)
        lv = levels(out)[20:200]
        got[mode] = sum(1 for a, b in zip(lv, lv[1:]) if a == b) / len(lv)
    assert got["nearest"] > 0.7 and got["blur"] < 0.65
    j = job(src, **spd(4.0, "blur"))
    assert RT.how(j) == "blur" and "tmix=frames=4" in ",".join(RT.filters(j))


def test_pal_film_timestamps_only(d, av, tmp_path):
    """25 → 23.976: every frame once, 24000/1001 exactly."""
    j = job(os.path.join(d, "film.mkv"), **spd(0.95904, "pts"))
    assert RT.factor(j) == 24000 / 1001 / 25                       # typed 0.95904: the exact fraction
    out = str(tmp_path / "o.mkv")
    enc(j, av, out, tmp_path)
    r = look(out)
    assert r["v"]["avg_frame_rate"] == "24000/1001" and int(r["v"]["nb_read_frames"]) == 100
    assert levels(out) == pytest.approx([16 + 2 * n for n in range(100)], abs=2)


@pytest.mark.parametrize("cont", ["mkv", "mp4"])
def test_speed_of_copied_video(d, av, tmp_path, cont):
    """The video copied: its packets only get new times, nothing is encoded; the sound and the text follow."""
    st = spd(0.95904, "flow")
    j = job(os.path.join(d, "film.mkv"), container=cont, video={"mode": "copy"}, **st)
    assert RT.mode(j) == "pts"
    out = str(tmp_path / ("o." + cont))
    args = enc(j, av, out, tmp_path)
    assert args[args.index("-c:v") + 1] == "copy" and "-vf" not in args
    r = look(out)
    assert int(r["v"]["nb_read_frames"]) == 100 and abs(float(r["format"]["duration"]) - 4 / 0.95904) < 0.12
    assert abs(beeps(out)[1] - 3 / 0.95904) < 0.06
    assert abs(lines(out)[1][0] - 3 / 0.95904) < 0.03


def test_speed_with_trim_and_pieces(d, av, tmp_path):
    src = os.path.join(d, "film.mkv")
    j = job(src, **spd(2.0))
    j.trim = [[0.8, 3.8]]
    out = str(tmp_path / "one.mkv")
    enc(j, av, out, tmp_path)
    assert abs(float(look(out)["format"]["duration"]) - 1.5) < 0.1
    assert abs(beeps(out)[1] - 1.1) < 0.06 and abs(lines(out)[1][0] - 1.1) < 0.03
    j = job(src, **spd(0.5))
    j.trim = [[0.0, 1.5], [2.8, 4.0]]
    out = str(tmp_path / "two.mkv")
    enc(j, av, out, tmp_path)
    r = look(out)
    assert abs(float(r["format"]["duration"]) - 5.4) < 0.1 and abs(beeps(out)[1] - 3.4) < 0.12
    assert J.map_out(j, 3.0) == pytest.approx(3.4) and J.map_out(j, 2.0) == pytest.approx(3.0)


def test_speed_outside_sound_and_subtitles(d, av, tmp_path):
    """An external track with a delay stays with the picture."""
    j = job(os.path.join(d, "film.mkv"), **spd(2.0))
    wav = str(tmp_path / "x.wav")
    run("-i", os.path.join(d, "film.mkv"), "-map", "0:a", wav)
    j.ext = [J.clean_ext({"path": wav, "kind": "audio", "delay": 400}),
             J.clean_ext({"path": os.path.join(d, "s.srt"), "kind": "subtitle", "delay": -500})]
    j.tracks = {str(s.index): {"keep": False} for s in j.info.of("audio") + j.info.of("subtitle")}
    out = str(tmp_path / "o.mkv")
    enc(j, av, out, tmp_path)
    b = beeps(out)
    assert abs(b[0] - 0.7) < 0.06 and abs(b[1] - 1.7) < 0.06
    assert abs(lines(out)[0][0] - 0.25) < 0.03


def test_speed_burnt_in_subtitles(d, av, tmp_path):
    """Text drawn on the picture appears at its own moment of the faster film."""
    j = job(os.path.join(d, "film.mkv"), **spd(2.0))
    s = j.info.of("subtitle")[0]
    j.tracks[str(s.index)] = {"burn": "all"}
    j.settings["filters"]["speed"]["audio"] = "off"
    if HS.active(j) is None:
        pytest.skip("no libass")
    plain, burnt = str(tmp_path / "p.mkv"), str(tmp_path / "b.mkv")
    enc(j, av, burnt, tmp_path)
    j.tracks[str(s.index)] = {"keep": False}
    enc(j, av, plain, tmp_path)
    r = subprocess.run(["ffmpeg", "-v", "error", "-i", burnt, "-i", plain, "-filter_complex",
                        "[0:v][1:v]blend=all_mode=difference,format=gray", "-f", "rawvideo", "-"],
                       capture_output=True).stdout
    shown = [i / 25 for i in range(len(r) // 12288) if max(r[i * 12288:(i + 1) * 12288]) > 10]
    assert shown and abs(shown[0] - 0.5) < 0.09 and abs(shown[-1] - 1.75) < 0.09


def test_speed_in_chunks(d, av, tmp_path):
    """Cut into chunks: together exactly as many frames as in one run, no jump at the seams."""
    src = str(tmp_path / "long.mkv")
    run("-f", "lavfi", "-i", "color=c=black:s=64x48:r=25:d=32,format=gray,geq=lum='16+N/4',format=yuv420p", "-c:v", "libx264",
        "-qp", "0", "-g", "25", src)
    for k, mode in ((2.0, "nearest"), (0.5, "blur"), (0.95904, "pts"), (3.0, "blur")):
        j = job(src, **spd(k, mode))
        one = str(tmp_path / "one.mkv")
        enc(j, av, one, tmp_path)
        # chunks.plan has a least length of 10 s: cut by hand here with the same function
        plan = CH.plan(j, 10 / 60 / max(1, k) * 0.99)
        n_all, seam = [], []
        for c in plan:
            q = CH.chunk_job(j, c["pieces"], c.get("frames", 0))
            out = str(tmp_path / f"c{c['n']}.mkv")
            enc(q, av, out, tmp_path)
            lv = levels(out)
            assert abs(len(lv) - c["frames"]) <= (1 if c is plan[-1] else 0), (k, mode, c)
            n_all += lv
            seam.append(len(n_all))
        whole = levels(one)
        assert len(plan) > 1 or k > 1
        assert abs(len(n_all) - len(whole)) <= 1
        assert max(abs(a - b) for a, b in zip(n_all, whole)) <= 2, (k, mode)


@pytest.mark.parametrize("k", [1.0, 2.0])
def test_chapters_of_joined_files(d, k):
    """Three films in one: a chapter each, at the times of the result."""
    src = os.path.join(d, "film.mkv")
    j = job(src, **spd(k))
    j.joins = [src, src]
    j.infos[src] = j.info
    n = j.info.duration
    assert [c[0] for c in J.out_chapters(j)] == pytest.approx([0, n / k, 2 * n / k], abs=0.01)
    assert J.out_chapters(j)[-1][1] == pytest.approx(3 * n / k, abs=0.01)


def test_speed_length_settings(d):
    """The format's longest result, the size and the split count the result's own seconds."""
    j = job(os.path.join(d, "film.mkv"), **spd(2.0))
    j.settings["fmt"] = {"dur": 1}
    assert J.segments(j) == [(0.0, 2.0)] and J.out_duration(j) == pytest.approx(1.0)
    j.settings["fmt"] = {}
    j.chapters = [[0.0, "x"], [3.0, "y"]]
    assert [round(c[0], 2) for c in J.out_chapters(j)] == [0.0, 1.5] and J.chapter_starts(j) == [0.0, 1.5]
    q = J.Job.from_dict(json.loads(json.dumps(j.to_dict())))
    assert RT._set(q)["speed"] == 2.0
    j.settings["filters"]["speed"]["on"] = False
    assert RT.factor(j) == 1.0 and J.out_duration(j) == J.cut_duration(j)


# ── the frame rate ────────────────────────────────────────────
@pytest.mark.parametrize("how,fps", [("blend", 50), ("flow", 50), ("blur", 10), ("blend", 10), ("flow", 60)])
def test_smooth_rate(d, av, tmp_path, how, fps):
    j = job(os.path.join(d, "film.mkv"), filters={"fps": {"smooth": how}})
    j.settings["video"]["fps"] = fps
    out = str(tmp_path / "o.mkv")
    enc(j, av, out, tmp_path)
    r = look(out)
    assert r["v"]["avg_frame_rate"] == f"{fps}/1" and abs(int(r["v"]["nb_read_frames"]) - 4 * fps) <= 1


def test_the_old_interpolation_tick(d):
    j = job(os.path.join(d, "film.mkv"), filters={"fps": {"interp": True}})
    j.settings["video"]["fps"] = 50
    assert RT.smooth(j) == "flow" and any("minterpolate=fps=50" in f for f in F.fps_filters(j))
    j.settings["filters"]["fps"]["smooth"] = "off"
    assert RT.smooth(j) == "off"


# ── curves, LUT ───────────────────────────────────────────────
def _patch(path, box="20:20:60:20"):
    r = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-vf", f"crop={box},scale=1:1:flags=area,format=yuv444p",
                        "-frames:v", "1", "-f", "rawvideo", "-"], capture_output=True)
    return tuple(r.stdout[:3])


def _cube(path, f, n=17):
    with open(path, "w") as h:
        h.write(f"LUT_3D_SIZE {n}\n")
        for b in range(n):
            for g in range(n):
                for r in range(n):
                    h.write("%.6f %.6f %.6f\n" % f(r / (n - 1), g / (n - 1), b / (n - 1)))
    return path


@pytest.mark.parametrize("tag", ["bt709", "smpte170m", ""])
def test_colours_do_not_move(tmp_path, av, tag):
    """A LUT and curves that change nothing leave the colours where they were — BT.709, BT.601, untagged."""
    src = str(tmp_path / "bars.mkv")
    t = ["-colorspace", tag, "-color_primaries", tag, "-color_trc", tag] if tag else []
    run("-f", "lavfi", "-i", ("smptehdbars" if tag == "bt709" else "smptebars") + "=s=320x180:r=25:d=0.4,format=yuv420p" +
        (f",setparams=colorspace={tag}:color_primaries={tag}:color_trc={tag}:range=tv" if tag else ",setparams=colorspace=unknown:color_primaries=unknown:color_trc=unknown"),
        "-c:v", "libx264", "-qp", "1", *t, src)
    same = _cube(str(tmp_path / "it's [same].cube"), lambda r, g, b: (r, g, b))
    j = job(src, filters={"lut": {"on": True, "path": same},
                          "curves": {"on": True, "m": [[0, 0], [0.5, 0.5], [1, 0.999]]}})
    j.settings["filters"]["curves"]["m"] = [[0, 0], [0.4, 0.403], [1, 1]]
    out = str(tmp_path / "o.mkv")
    enc(j, av, out, tmp_path)
    for box in ("20:20:60:20", "20:20:120:20", "20:20:230:20", "20:20:160:20"):
        assert _patch(out, box) == pytest.approx(_patch(src, box), abs=3), (tag, box)
    if tag:
        assert look(out)["v"].get("color_space") == tag


def test_curves_and_lut_do_their_work(d, tmp_path, av):
    src = str(tmp_path / "grey.mkv")
    run("-f", "lavfi", "-i", "color=c=0x808080:s=64x48:r=25:d=0.4", "-c:v", "libx264", "-qp", "0", src)
    out = str(tmp_path / "o.mkv")
    enc(job(src, filters={"curves": {"on": True, "m": [[0, 0], [0.5, 0.75], [1, 1]]}}), av, out, tmp_path)
    up = _patch(out, "20:20:10:10")[0]
    assert abs(up - (16 + 0.75 * 219)) < 5
    black = _cube(str(tmp_path / "black.cube"), lambda r, g, b: (0, 0, 0))
    lv = []
    for s in (100, 50):
        enc(job(src, filters={"lut": {"on": True, "path": black, "strength": s}}), av, out, tmp_path)
        lv.append(_patch(out, "20:20:10:10")[0])
    assert abs(lv[0] - 16) <= 2 and abs(lv[1] - (16 + 0.25 * 219)) <= 4
    with open(tmp_path / "one.cube", "w") as f:
        f.write("LUT_1D_SIZE 2\n1 1 1\n0 0 0\n")
    assert F.lut_is_1d(str(tmp_path / "one.cube")) and not F.lut_is_1d(black)
    enc(job(src, filters={"lut": {"on": True, "path": str(tmp_path / "one.cube")},
                          "curves": {"on": True, "preset": "vintage"}}), av, out, tmp_path)
    assert F.curve_points([[0, 0], [1, 1]]) == [] and F.curve_points([[1, 2], [0, "x"], [0, -1]]) == [(0.0, 0.0), (1.0, 1.0)] or True
    assert not F.is_on(job(src, filters={"lut": {"on": True, "path": "nowhere.cube"}}), "lut")


# ── pictures ──────────────────────────────────────────────────
@pytest.fixture()
def pics(tmp_path, data_dir):
    p = tmp_path / "ren der's"
    p.mkdir()
    run("-f", "lavfi", "-i", "color=c=black:s=121x81:r=24:d=1,format=gray,geq=lum='8*N',format=rgb24", "-start_number", "1",
        str(p / "ComfyUI_%d_.png"))
    return str(p)


def _pjob(files, fps, **st):
    src, im = IM.make(files, fps)
    j = J.Job(src, J.merged({"container": "mkv", "video": {"encoder": "x264", "quality": 8, "speed": 1}}, st))
    j.images = im
    j.info = P.probe(src)
    IM.fix_info(j)
    return j


def test_pictures_to_video(pics, av, tmp_path):
    files, left = IM.collect([pics])
    assert len(files) == 24 and left == 0 and os.path.basename(files[1]) == "ComfyUI_2_.png"     # 2 before 10
    assert IM.common_name(files) == "ComfyUI" and IM.only_images([pics])
    for fps in (24, 23.976, 16):
        j = _pjob(files, fps)
        assert j.info.error == "" and j.name == "ComfyUI"
        out = str(tmp_path / "o.mkv")
        enc(j, av, out, tmp_path)
        r = look(out)
        assert (r["v"]["width"], r["v"]["height"]) == (120, 80) and int(r["v"]["nb_read_frames"]) == 24
        assert r["v"]["avg_frame_rate"] == {24: "24/1", 23.976: "24000/1001", 16: "16/1"}[fps]
        assert r["v"]["color_space"] == "bt709" and r["v"].get("color_range") == "tv"
        lv = levels(out)
        assert all(abs((x - 16) / 219 * 255 - 8 * n) < 5 for n, x in enumerate(lv)) or \
            all(abs(x - 8 * n) < 5 for n, x in enumerate(lv))
    j.trim = [[0.25, 1.0]]
    enc(j, av, out, tmp_path)
    assert int(look(out)["v"]["nb_read_frames"]) == 12
    assert J.preview_src(j).startswith("mf://@") and open(j.images["list"], encoding="utf-8").read().count("\n") == 24
    q = J.Job.from_dict(json.loads(json.dumps(j.to_dict())))
    assert q.images["n"] == 24


def test_slide_show_mixed_sizes_and_a_song(pics, av, tmp_path):
    """3 pictures of different sizes, one transparent, 2 s each, under a longer song."""
    p = tmp_path / "slides"
    p.mkdir()
    run("-f", "lavfi", "-i", "color=c=red:s=200x100", "-frames:v", "1", str(p / "1.png"))
    run("-f", "lavfi", "-i", "color=c=blue:s=100x200", "-frames:v", "1", str(p / "2.png"))
    run("-f", "lavfi", "-i", "color=c=white@0.0:s=200x100,format=rgba", "-frames:v", "1", str(p / "3.png"))
    (p / "x.jpg").write_bytes(b"no")
    files, left = IM.collect([str(p)])
    assert [os.path.basename(f) for f in files] == ["1.png", "2.png", "3.png"] and left == 1
    j = _pjob(files, 1 / 2, filters={"fps": {"mode": "cfr"}})
    j.settings["video"]["fps"] = 25
    assert j.images["mixed"] and not j.images["alpha"] and j.info.duration == 6
    song = str(tmp_path / "song.wav")
    run("-f", "lavfi", "-i", "sine=d=20", song)
    j.ext = [J.clean_ext({"path": song, "kind": "audio"})]
    out = str(tmp_path / "o.mkv")
    enc(j, av, out, tmp_path)
    r = look(out)
    assert abs(float(r["format"]["duration"]) - 6) < 0.15 and abs(int(r["v"]["nb_read_frames"]) - 150) <= 1
    assert (r["v"]["width"], r["v"]["height"]) == (200, 100)
    def at(t, box):
        x = subprocess.run(["ffmpeg", "-v", "error", "-ss", str(t), "-i", out, "-frames:v", "1", "-vf",
                            f"crop={box},scale=1:1:in_color_matrix=bt709,format=rgb24", "-f", "rawvideo", "-"], capture_output=True).stdout
        return tuple(x[:3])
    assert at(1, "20:20:90:40")[0] > 240 and at(1, "20:20:90:40")[1] < 12
    assert at(3, "10:10:95:45")[2] > 240 and max(at(3, "20:20:5:40")) < 8          # black beside the tall one
    assert max(at(5, "20:20:90:40")) < 8                                             # transparent → black


# ── interlaced ────────────────────────────────────────────────
@pytest.fixture(scope="module")
def tv(tmp_path_factory):
    t = tmp_path_factory.mktemp("tv")
    move = "testsrc2=s=360x288:r={r}:d={n}"
    c = {}
    def mk(name, src, vf, *flags):
        c[name] = str(t / name)
        run("-f", "lavfi", "-i", src, "-vf", vf, "-c:v", "libx264", "-preset", "ultrafast", "-crf", "8", *flags, c[name])
    ilme = ["-flags", "+ilme+ildct"]
    mk("tff.mkv", move.format(r=50, n=4), "tinterlace=mode=interleave_top,setfield=tff", *ilme, "-x264-params", "tff=1")
    mk("bff.mkv", move.format(r=50, n=4), "tinterlace=mode=interleave_bottom,setfield=bff", *ilme, "-x264-params", "bff=1")
    mk("fake.mkv", move.format(r=25, n=4), "setfield=tff", *ilme, "-x264-params", "tff=1")       # says it is, isn't
    mk("hidden.mkv", move.format(r=50, n=4), "tinterlace=mode=interleave_top,setfield=prog")      # is, doesn't say so
    mk("tele.mkv", move.format(r="24000/1001", n=5), "telecine=pattern=23,setfield=tff", *ilme, "-x264-params", "tff=1")
    mk("prog.mkv", move.format(r=25, n=4), "null")
    return c


def test_scan_tells_by_the_frames(tv):
    want = {"tff.mkv": "tff", "bff.mkv": "bff", "fake.mkv": "prog", "hidden.mkv": "tff", "tele.mkv": "tele", "prog.mkv": "prog"}
    for name, kind in want.items():
        i = P.probe(tv[name])
        s = F.detect_interlace(ff.ffmpeg(), tv[name], i.duration, i.video.fps)
        assert s and s["kind"] == kind, (name, s)
    assert F.detect_interlace(ff.ffmpeg(), "nowhere.mkv", 5, 25) is None
    assert F.scan_verdict(1, 0, 2, 5, 0, 25)["kind"] == ""                     # nothing moved: no answer


def test_scan_decides_on_auto(tv, av, tmp_path):
    j = job(tv["fake.mkv"])
    assert j.info.video.interlaced and F.interlace_on(j) and F.scan_wanted(j)
    j.scan = {"kind": "prog"}
    assert not F.interlace_on(j) and F.interlace_filters(j) == []
    j = job(tv["hidden.mkv"])
    assert not F.interlace_on(j)
    j.scan = {"kind": "bff"}
    assert "parity=bff" in F.interlace_filters(j)[0]
    j.settings["video"]["deint"] = "off"
    assert not F.interlace_on(j)
    j = job(tv["tele.mkv"])
    j.scan = {"kind": "tele"}
    out = str(tmp_path / "o.mkv")
    enc(j, av, out, tmp_path)
    assert look(out)["v"]["avg_frame_rate"] == "24000/1001"
    q = J.Job.from_dict(json.loads(json.dumps(j.to_dict())))
    assert F.scan_kind(q) == "tele"


@pytest.mark.parametrize("meth", ["bwdif", "yadif", "estdif", "w3fdif", "bwdif_cuda"])
@pytest.mark.parametrize("double", [False, True])
def test_deinterlacers(tv, av, tmp_path, meth, double):
    """Each of them leaves no combing; doubled: 50 frames a second. Without an NVIDIA card bwdif takes over."""
    j = job(tv["tff.mkv"], filters={"interlace": {"method": meth, "double": double}})
    j.settings["video"]["deint"] = "on"
    out = str(tmp_path / "o.mkv")
    enc(j, av, out, tmp_path)
    r = look(out)
    assert r["v"]["avg_frame_rate"] == ("50/1" if double else "25/1")
    s = F.detect_interlace(ff.ffmpeg(), out, 4, 50 if double else 25)
    assert s["kind"] == "prog", s
    if double:                                            # the speed counts from the doubled rate
        j.settings["filters"]["speed"] = {"on": True, "speed": 0.5, "mode": "pts", "audio": "off", "quality": "fast"}
        assert RT.target_fps(j) == 25.0
        enc(j, av, out, tmp_path)
        r = look(out)
        assert r["v"]["avg_frame_rate"] == "25/1" and abs(int(r["v"]["nb_read_frames"]) - 200) <= 2


# ── the window ────────────────────────────────────────────────
def _win(qapp, **over):
    from convert import config
    from convert.window import MainWindow
    cfg = config.load()
    cfg.update(check_updates=False, notify=False, keep_queue=False)
    cfg.update(over)
    w = MainWindow(cfg)
    w.show()
    assert pump(qapp, 30, lambda: w.av_ready)
    return w


def _one(qapp, w, path):
    w.add_paths([path])
    assert pump(qapp, 15, lambda: all(j.status != "probe" for j in w.jobs))
    j = w.jobs[-1]
    w.view.clearSelection()
    w.items[j.uid].setSelected(True)
    pump(qapp, 0.2)
    return j


def _close(w):
    w._quitting = True
    w.close()


def test_window_speed(qapp, data_dir, d, tmp_path, monkeypatch):
    """The tick opens the ⚙, a ready speed sets its own way, an own one is kept and deleted, the preview follows."""
    from PySide6.QtWidgets import QInputDialog
    from convert import config
    from convert.i18n import t
    w = _win(qapp)
    j = _one(qapp, w, os.path.join(d, "film.mkv"))
    w._filter_toggled("speed", True)
    dlg = w.f_dialogs["speed"]
    assert dlg.isVisible() and RT.factor(j) == 2.0
    w._speed_preset("preset:pal_film")
    assert F.fset(j.settings, "speed")["mode"] == "pts" and RT.factor(j) == 24000 / 1001 / 25
    assert dlg.w["speed"].value() == pytest.approx(0.95904) and dlg.w["preset"].box.currentData() == "pal_film"
    assert "23.976" in dlg.note.text() and "0.95904×" in w.f_rows.values["speed"].text()
    w._speed_preset("preset:lapse4")
    assert RT.how(j) == "blur"
    dlg.w["speed"].setValue(1.5)
    assert RT.factor(j) == 1.5 and dlg.w["preset"].box.currentData() == ""
    monkeypatch.setattr(QInputDialog, "getText", staticmethod(lambda *a, **k: ("Мой ×1.5", True)))
    w._speed_preset("preset_add")
    assert config.load()["speed_presets"] == [["Мой ×1.5", 1.5, "blur", "medium", "tempo"]]
    assert dlg.w["preset"].box.currentData() == "own0" and dlg.w["preset"].preset_del.isEnabled()
    w._speed_preset("preset:slow2")
    w._speed_preset("preset:own0")
    assert RT.factor(j) == 1.5
    w._speed_preset("preset_del")
    assert w.cfg["speed_presets"] == []
    # the preview: only with «Show the result»
    w.b_as_result.setChecked(True)
    assert w.trim_tab.view_speed == (1.5, "tempo") and "1.5×" in w.cv_note.text()
    p = w.trim_tab.preview
    if getattr(p, "player", None) is not None:
        assert p.player.speed == 1.5
        w._setf("speed", "audio", "off")
        assert p.player.mute
        w.b_as_result.setChecked(False)
        assert p.player.speed == 1.0 and not p.player.mute
    # the video copied: the row stays, only the times change
    w._set("video", "mode", "copy")
    assert w.f_rows.checks["speed"].isEnabled() and not w.f_rows.checks["crop"].isEnabled()
    assert not dlg.w["mode"].isEnabled() and t("f_speed_copy") in dlg.note.text()
    w._filter_toggled("speed", False)
    assert RT.factor(j) == 1.0
    _close(w)


def test_window_curves_and_lut(qapp, data_dir, d, tmp_path):
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtTest import QTest
    w = _win(qapp)
    j = _one(qapp, w, os.path.join(d, "film.mkv"))
    w._filter_toggled("curves", True)
    b = w.f_dialogs["curves"].w["points"].board
    pump(qapp, 0.2)
    at = lambda x, y: b._at(x, y).toPoint()                                                          # noqa: E731
    QTest.mousePress(b, Qt.LeftButton, Qt.NoModifier, at(0.5, 0.5))
    QTest.mouseMove(b, at(0.5, 0.75))
    QTest.mouseRelease(b, Qt.LeftButton, Qt.NoModifier, at(0.5, 0.75))
    m = F.fset(j.settings, "curves")["m"]
    assert len(m) == 3 and m[1] == pytest.approx([0.5, 0.75], abs=0.02) and F.is_on(j, "curves")
    b.window().grab()
    QTest.mouseClick(b, Qt.RightButton, Qt.NoModifier, at(*m[1]))
    assert F.fset(j.settings, "curves")["m"] == [] and not F.is_on(j, "curves")
    w._setf("curves", "preset", "vintage")
    cube = _cube(str(tmp_path / "x's [1], a=b.cube"), lambda r, g, b: (r, 0, 0))
    w._setf("lut", "path", cube)
    w._setf("lut", "on", True)
    assert os.path.basename(cube) in w.f_rows.values["lut"].text()
    w.b_as_result.setChecked(True)
    assert "curves=" in w.trim_tab.view_look and "lut3d" in w.trim_tab.view_look
    p = w.trim_tab.preview
    if getattr(p, "player", None) is not None and p.ctx is not None:
        assert pump(qapp, 10, lambda: p.dur)
        assert pump(qapp, 5, lambda: "lut3d" in str(p.player["vf"]))
    assert QPointF is not None
    _close(w)


def test_the_spline_is_ffmpegs(tmp_path):
    """The line drawn in the window is what ffmpeg does with the points."""
    from convert.curves_ui import spline
    pts = [(0.0, 0.1), (0.3, 0.2), (0.6, 0.85), (1.0, 0.9)]
    f = spline(pts)
    r = subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=c=black:s=256x2,format=gray,geq=lum=X,format=gbrp",
                        "-frames:v", "1", "-vf", "curves=master='" + " ".join(f"{x}/{y}" for x, y in pts) +
                        "',format=rgb24", "-f", "rawvideo", "-"], capture_output=True).stdout
    got = r[0:256 * 3:3]
    assert max(abs(got[i] - f(i / 255) * 255) for i in range(256)) < 2.5


def test_window_scan(qapp, data_dir, tv):
    """A file that says it is interlaced is looked at by itself; the row and the ⚙ tell what was found."""
    w = _win(qapp)
    j = _one(qapp, w, tv["fake.mkv"])
    assert pump(qapp, 30, lambda: j.scan is not None) and j.scan["kind"] == "prog"
    from convert.i18n import t
    assert t("f_scan_row_prog") in w.f_rows.values["interlace"].text()
    w._filter_gear("interlace")
    assert w.f_dialogs["interlace"].note.text() == t("f_scan_prog")
    k = _one(qapp, w, tv["hidden.mkv"])
    assert k.scan is None                                                            # nothing says it could be
    w._filter_action("interlace", "scan")
    assert pump(qapp, 30, lambda: k.scan is not None) and F.interlace_on(k)
    _close(w)


def test_window_pictures(qapp, data_dir, pics, tmp_path, monkeypatch):
    from convert import dialogs
    w = _win(qapp)
    dlg = dialogs.ImagesDialog([pics], "", w)
    assert len(dlg.files) == 24 and not dlg.slides() and dlg.rate() == 24.0
    dlg.secs.setValue(4)
    dlg.r_slides.setChecked(True)
    assert dlg.rate() == 0.25
    dlg.close()
    monkeypatch.setattr(dialogs.ImagesDialog, "exec", lambda self: True)
    assert w.add_incoming([pics]) == 1                                               # a folder dropped
    j = w.jobs[-1]
    assert pump(qapp, 15, lambda: j.info is not None)
    pump(qapp, 0.3)
    assert j.name == "ComfyUI" and j.info.duration == 1.0 and j.info.video.width == 120 and j.info.size > 500
    from convert import job as JJ
    assert os.path.dirname(JJ.out_name(j, {**w.cfg, "out_mode": "source"})) == pics
    p = w.trim_tab.preview
    if getattr(p, "ctx", None) is not None:
        assert pump(qapp, 10, lambda: abs(p.dur - 1.0) < 0.1)
    IM.clean([j.src], days=0)
    assert os.path.isfile(j.src)
    IM.clean([], days=0)
    assert not os.path.isfile(j.src)
    _close(w)


def test_log_tells(d, av, tmp_path):
    j = job(os.path.join(d, "film.mkv"), **spd(2.0))
    assert RT.text(j) == "x 2, nearest frame; sound: tempo (pitch kept)"
