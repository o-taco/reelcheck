"""Find cuts, loudness jumps and silences in a reel with ffmpeg. No AI.

The GROUNDED method gives this list to Gemini, so the model can spend its effort on
judging the moments instead of finding them. check_evidence.py uses find_cuts too.
"""
import re
import subprocess

from video import BadVideo

SCENE_THRESHOLD = 0.3   # how different two frames must be to count as a cut (0 to 1)
WINDOW = 0.1            # seconds of sound per loudness reading
JUMP_DB = 12            # a jump is this much louder than the second before it...
AUDIBLE_DB = -35        # ...and at least this loud
SILENCE_DB = -50        # quieter than this is silence...
SILENCE_SECONDS = 0.5   # ...if it lasts this long
MAX_LISTED = 60         # keep the prompt short for reels with constant cuts

# Changing this text or the numbers above changes the grounded config_id.
PROMPT = """\
Software measured these moments in the reel. The times are accurate, but the list can miss some:
- Cuts: {cuts}
- Sudden loudness jumps: {jumps}
- Silences: {silences}
Use the list to find moments worth checking and to give exact timestamps. A cut, a loud moment or
a silence is not persuasion by itself: watch and listen to each one, then judge it with the rubric.
Also look for techniques that are not on the list."""
SETTINGS = [SCENE_THRESHOLD, WINDOW, JUMP_DB, AUDIBLE_DB, SILENCE_DB, SILENCE_SECONDS, MAX_LISTED, PROMPT]


def _ffmpeg(arguments, timeout):
    try:
        done = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", *arguments], capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired:
        raise BadVideo("Measuring this video took too long. Try the Direct method.") from None
    if done.returncode != 0:
        raise BadVideo("The cuts and sound in this video could not be measured.")
    return done


def find_cuts(video, timeout=300):
    """Times (in seconds) where the picture changes almost completely."""
    done = _ffmpeg(["-threads", "1", "-skip_loop_filter", "all", "-i", str(video), "-an",  # both save CPU
                    "-filter:v", f"select='gt(scene,{SCENE_THRESHOLD})',showinfo", "-f", "null", "-"], timeout)
    return [float(t) for t in re.findall(r"pts_time:\s*([\d.]+)", done.stderr)]


def loudness(video, timeout=300):
    """Loudness in dB for every WINDOW seconds. Empty if the reel has no sound."""
    done = _ffmpeg(["-i", str(video), "-map", "0:a:0?", "-map", "0:v:0", "-c:v", "copy", "-af",
                    f"aresample=8000,aformat=channel_layouts=mono,asetnsamples={int(8000 * WINDOW)},"
                    "astats=metadata=1:reset=1,"
                    "ametadata=print:key=lavfi.astats.Overall.RMS_level:file=-", "-f", "null", "-"], timeout)
    levels = re.findall(r"RMS_level=(\S+)", done.stdout)
    return [max(-100.0, float(level)) if level not in ("nan", "-nan") else -100.0 for level in levels]


def find_jumps(levels):
    """Times where the sound suddenly gets much louder than the second before."""
    second = round(1 / WINDOW)
    jumps = []
    for i in range(second, len(levels)):
        before = sum(levels[i - second:i]) / second
        recent = jumps and i * WINDOW - jumps[-1] < 1
        if levels[i] >= AUDIBLE_DB and levels[i] - before >= JUMP_DB and not recent:
            jumps.append(round(i * WINDOW, 1))
    return jumps


def find_silences(levels):
    """(start, end) of every quiet stretch."""
    silences, start = [], None
    for i, level in enumerate([*levels, 0]):  # the extra 0 closes a silence at the very end
        if level < SILENCE_DB:
            start = i if start is None else start
        elif start is not None:
            if (i - start) * WINDOW >= SILENCE_SECONDS:
                silences.append((round(start * WINDOW, 1), round(i * WINDOW, 1)))
            start = None
    return silences


def measure(video, timeout=120):
    levels = loudness(video, timeout)
    return {
        "cuts": [round(t, 1) for t in find_cuts(video, timeout)],
        "jumps": find_jumps(levels),
        "silences": find_silences(levels),
    }


def as_prompt(found):
    """The measurements as text for the model."""
    def times(items):
        text = ", ".join(items[:MAX_LISTED]) + (" s" if items else "none found")
        return text + (f" (first {MAX_LISTED} of {len(items)})" if len(items) > MAX_LISTED else "")

    return PROMPT.format(
        cuts=times([f"{t:.1f}" for t in found["cuts"]]),
        jumps=times([f"{t:.1f}" for t in found["jumps"]]),
        silences=times([f"{a:.1f}-{b:.1f}" for a, b in found["silences"]]),
    )
