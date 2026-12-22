"""2.7: the speed of the film and its frame rate — one stage of the video chain (filters.fps_filters asks it).

Speed (filters.speed {on, speed 0.1 … 16, mode, quality, audio}): the result plays <speed> times faster. Its frames:
  pts      every frame of the source once, only the times change (25 fps × 0.95904 → 23.976 fps); with the video
           copied nothing is encoded: the packets get new times (setts)
  nearest  the frame rate stays: frames are left out or repeated
  blur     faster: the frames falling together are averaged (motion blur); slower: neighbours are blended
  flow     slower: the frames in between are computed from the motion (minterpolate); faster: as blur
The sound: tempo (atempo: the pitch stays), pitch (as a tape: asetrate), off. Subtitles, chapters and the length follow.

The same ways (filters.fps.smooth = off | blend | blur | flow) serve a plain change of the frame rate.

All times of a task up to here are «cut» times (the pieces of the trim put together); a moment t of them is t / speed
in the result."""
from __future__ import annotations

SPEED_MIN, SPEED_MAX = 0.1, 16.0
MODES = ("nearest", "pts", "blur", "flow")
SMOOTH = ("off", "blend", "blur", "flow")
AUDIO = ("tempo", "pitch", "off")
QUALITY = ("fast", "medium", "slow")
BLUR_MOST = 128                                 # tmix: more frames than that add nothing to see
CHUNK_PAD = 1.0                                 # seconds of the result a chunk reads past its end (then cut off)
# the ready speeds of the ⚙ window: (id, value)
PRESETS = (("slow4", 0.25), ("slow2", 0.5), ("pal_film", 24000 / 1001 / 25), ("film_pal", 25 * 1001 / 24000),
           ("pal_24", 24 / 25), ("p24_pal", 25 / 24), ("fast2", 2.0), ("lapse4", 4.0), ("lapse16", 16.0))
FLOW = {"fast": "mi_mode=mci:mc_mode=obmc:me_mode=bidir:me=ds", "medium": "mi_mode=mci:mc_mode=aobmc:me_mode=bidir",
        "slow": "mi_mode=mci:mc_mode=aobmc:me_mode=bidir:vsbmc=1"}


def _num(v, default=0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def exact(k: float) -> float:
    """0.959 / 0.95904 typed or read from a preset → 24000/1001/25 itself: no drift over a whole film."""
    for _id, v in PRESETS:
        if abs(v - k) < 5e-5:
            return v
    return k


def _set(job) -> dict:
    from . import filters as F
    return F.fset(job.settings, "speed")


def factor(job) -> float:
    """How many times faster the result plays (1.0: the speed is not changed)."""
    f = _set(job)
    if not f.get("on"):
        return 1.0
    k = exact(max(SPEED_MIN, min(SPEED_MAX, _num(f.get("speed"), 1.0) or 1.0)))
    return 1.0 if abs(k - 1) < 1e-6 else k


def on(job) -> bool:
    return factor(job) != 1.0


def copied(job) -> bool:
    return job.settings.get("video", {}).get("mode", "encode") == "copy"


def mode(job) -> str:
    if copied(job):
        return "pts"                                      # copied frames can only get other times
    m = _set(job).get("mode", "nearest")
    return m if m in MODES else "nearest"


def sound(job) -> str:
    """tempo | pitch | off — what happens to the sound ("" when the speed is not changed)."""
    if not on(job):
        return ""
    a = _set(job).get("audio", "tempo")
    return a if a in AUDIO else "tempo"


def smooth(job) -> str:
    from . import filters as F
    f = F.fset(job.settings, "fps")
    s = f.get("smooth") or ""
    return s if s in SMOOTH else "flow" if f.get("interp") else "off"      # «interp»: the tick of 1.3 … 2.6


def quality(job) -> str:
    q = _set(job).get("quality", "medium") if on(job) else "slow"
    return q if q in QUALITY else "medium"


def chain_fps(job) -> float:
    """The frame rate that comes into this stage: the source's, doubled by a field deinterlacer, 4/5 after the
    inverse telecine."""
    from . import filters as F
    src = job.info.video if job.info is not None else None
    r = float(src.fps) if src is not None and src.fps else 25.0
    if F.interlace_on(job):
        if F.ivtc_on(job):
            r *= 0.8
        elif F.fset(job.settings, "interlace").get("double"):
            r *= 2
    return r


def target_fps(job, enc=None) -> float:
    """The frame rate of the result."""
    want = _num(job.settings.get("video", {}).get("fps", 0))
    if not want and enc is not None and enc.id == "gif":
        want = 15.0
    r = chain_fps(job)
    if want and not copied(job):
        return want
    return r * factor(job) if on(job) and mode(job) == "pts" else r


def special(job) -> bool:
    """This stage does more than ffmpeg's plain fps filter: a changed speed or a smooth change of the rate."""
    return on(job) or (smooth(job) != "off" and _num(job.settings.get("video", {}).get("fps", 0)) > 0)


def how(job, enc=None) -> str:
    """The way that really runs: pts | nearest | blend | blur | flow (blur and flow depend on the rates)."""
    k, src, dst = factor(job), chain_fps(job), target_fps(job, enc)
    m = mode(job) if k != 1.0 else smooth(job)
    now = src * k                                         # frames per second once the speed is changed
    if m in ("pts", "nearest", "off"):
        return "pts" if m == "pts" and abs(now - dst) < 0.02 else "nearest"
    if abs(now - dst) < 0.02:
        return "nearest"                                  # one frame for one: nothing to make up
    if now > dst:                                         # fewer frames: average what falls together
        return "blur" if m != "blend" and round(now / dst) >= 2 else "blend"
    return "flow" if m == "flow" else "blend"


def frames(job, enc=None) -> int:
    """How many frames the stage gives: of a chunk (chunks.py says), else of the whole result."""
    n = getattr(job, "chunk_frames", 0)
    if n:
        return int(n)
    from . import job as J
    return max(1, round(J.out_duration(job) * target_fps(job, enc)))


def filters(job, enc=None) -> list[str]:
    from .filters import ntsc
    k, src, dst, w = factor(job), chain_fps(job), target_fps(job, enc), how(job, enc)
    out = []
    now = src * k
    if w == "blur":
        out.append(f"tmix=frames={min(BLUR_MOST, round(now / dst))}")
    if k != 1.0:
        out.append(f"setpts=PTS/{k:.12g}")
    if w == "flow":
        # it keeps the last frames to itself: a few repeated ones let them out, the exact length is cut after
        out += ["tpad=stop_mode=clone:stop=3", f"minterpolate=fps={ntsc(dst)}:{FLOW[quality(job)]}"]
    elif w == "blend":
        out += ["tpad=stop_mode=clone:stop=2", f"framerate=fps={ntsc(dst)}:interp_start=0:interp_end=255"]
    else:
        out.append(f"fps={ntsc(dst)}")
    if w in ("flow", "blend") or getattr(job, "chunk_frames", 0):
        out.append(f"trim=end_frame={frames(job, enc)}")
    return out


def sound_filters(k: float, way: str, rate: int) -> list[str]:
    """The sound <k> times faster. First from time 0 on (silence where it starts later), so that it stays with the
    picture; atempo in steps of at most ×2 (beyond that it leaves samples out)."""
    if way not in ("tempo", "pitch") or k == 1.0:
        return []
    r = int(rate or 0) or 48000
    out = ["aresample=async=1:first_pts=0" if rate else f"aresample={r}:async=1:first_pts=0"]
    if way == "pitch":
        return out + [f"asetrate={round(r * k)}", f"aresample={r}"]
    x = k
    while x > 2.0 + 1e-9:
        out.append("atempo=2")
        x /= 2.0
    while x < 0.5 - 1e-9:
        out.append("atempo=0.5")
        x /= 0.5
    if abs(x - 1) > 1e-9:
        out.append(f"atempo={x:.9g}")
    return out


def copy_args(job, fps: float) -> list[str]:
    """The copied video at the new speed: new times on its packets, the new frame rate in the container."""
    from .filters import ntsc
    k = f"{factor(job):.12g}"
    return ["-bsf:v", f"setts=pts=PTS/{k}:dts=DTS/{k}:duration=DURATION/{k}", "-r:v", ntsc(fps * factor(job))]


def text(job, enc=None) -> str:
    """For the log: «x 2, nearest frame, 25 fps; sound: tempo»."""
    names = {"pts": "timestamps only", "nearest": "nearest frame", "blend": "frames blended", "blur": "motion blur",
             "flow": f"motion interpolation ({quality(job)})"}
    a = {"tempo": "tempo (pitch kept)", "pitch": "with the pitch", "off": "none"}[sound(job) or "tempo"]
    return f"x {factor(job):.6g}, {names[how(job, enc)]}; sound: {a}"
