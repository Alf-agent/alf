"""Background music for videos."""
import os
import shutil
import subprocess
from pathlib import Path
from .core import ROOT, safe, tool
from .deps import need
from .media import _audio_secs, _flag

def _apply_music(video, music, volume=0.4, mode="mix", fade=2, start=0, loop=True, dest=None):
    from .scene import _f
    if not (shutil.which("ffmpeg") and shutil.which("ffprobe")): return "ERROR: ffmpeg/ffprobe not found. Ask the user to run: brew install ffmpeg"
    mp = safe(music)
    if not mp.is_file(): return f"ERROR: music file not found: {music}"
    V = min(max(_f({"v": volume}, "v", 0.4), 0.0), 2.0); F = max(_f({"v": fade}, "v", 2), 0.0); T0 = max(_f({"v": start}, "v", 0), 0.0)
    try: vd = _audio_secs(video)
    except Exception as e: return f"ERROR: cannot read the video duration: {e}"
    L = max(vd - T0, 0.5); D = int(T0 * 1000)
    has_a = bool(subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=index", "-of", "csv=p=0", str(video)], capture_output=True, text=True).stdout.strip())
    A0, A1 = chr(91) + "0:a" + chr(93), chr(91) + "1:a" + chr(93)
    chain = A1 + f"volume={V},atrim=duration={L:.3f},asetpts=PTS-STARTPTS"
    if F > 0: chain += f",afade=t=out:st={max(L - F, 0):.3f}:d={F}"
    if D: chain += f",adelay={D}|{D}"
    if has_a and str(mode).lower() != "replace": fc = chain + "[m];" + A0 + "[m]amix=inputs=2:duration=first:dropout_transition=0,volume=2[a]"
    else: fc = chain + "[a]"
    dest = Path(dest or video); tmp = dest.with_name(dest.stem + "._music_tmp.mp4")
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-i", str(video)] + (["-stream_loop", "-1"] if _flag(loop, True) else []) + \
          ["-i", str(mp), "-filter_complex", fc, "-map", "0:v:0", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-t", f"{vd:.3f}", str(tmp)]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        tmp.unlink(missing_ok=True); return f"ERROR: ffmpeg failed: {r.stderr[-500:]}"
    os.replace(tmp, dest)
    return f"added music {music} ({'mixed with the original sound' if has_a and str(mode).lower() != 'replace' else 'as the only sound'}, volume {V:g}, fade-out {F:g}s)"


def _music_tail(msg, out, ext, S):
    mu = S.get("music")
    if not mu or ext != ".mp4": return msg
    return msg + " | music: " + _apply_music(out, mu, S.get("music_volume", 0.4), S.get("music_mode", "mix"), S.get("music_fade", 2), S.get("music_start", 0), True)


@tool("Put background music (a soundtrack) on an existing video. The music file must already exist (the user's file or one fetched with download_file); the music is looped or trimmed to the video length, "
      "faded out at the end, and mixed with the video's own sound unless mode is replace. The video picture is not re-encoded. Output is an .mp4. GIFs cannot contain sound.",
      video=("string", "Existing .mp4 video path"), music=("string", "Music/audio file path (mp3, wav, m4a, ...)"),
      path=("string", "Output .mp4 path (default: the video name + _music.mp4)", "opt"), volume=("string", "music volume 0-1, default 0.4", "opt"),
      mode=("string", "mix (keep original sound) or replace", "opt"), fade_out=("string", "fade-out seconds, default 2", "opt"),
      start=("string", "seconds after which the music starts, default 0", "opt"), loop=("string", "true/false: repeat short music, default true", "opt"))
def add_music(video, music, path="", volume="0.4", mode="mix", fade_out="2", start="0", loop="true", **_ignored):
    path = path or str(_ignored.get("output") or "")
    need("ffmpeg")
    vp = safe(video)
    if not vp.is_file(): return f"ERROR: video not found: {video}"
    if vp.suffix.lower() != ".mp4": return "ERROR: add_music needs an .mp4 video (GIFs cannot contain sound; render the scene as .mp4)"
    dest = safe(path) if path else vp.with_name(vp.stem + "_music.mp4")
    if dest.suffix.lower() != ".mp4": return "ERROR: the output path must end in .mp4"
    dest.parent.mkdir(parents=True, exist_ok=True)
    r = _apply_music(vp, music, volume, mode, fade_out, start, loop, dest=dest)
    if r.startswith("ERROR"): return r
    return f"created {dest.relative_to(ROOT)}: {r}; {dest.stat().st_size // 1024} KB"
