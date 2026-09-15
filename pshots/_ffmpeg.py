"""_ffmpeg.py — argv for conforming a shot and composing the video. PRIVATE to pshots.

Pure functions: plan values in, argument lists out. Nothing here runs a process.

TIMING
------
* A shot's picture is resampled to the plan's rate by TIMESTAMP (`fps`) before
  anything else, so a 60 fps clip plays at real speed. (The legacy renderer
  feeds source frames straight into zoompan, which re-times them: a 60 fps
  clip there plays at half speed. conform_version 1 fixes that on purpose.)
* Each shot is exactly `frames[1] - frames[0]` frames: the plan's length, never
  a length recomputed from seconds.
* Composition renumbers every frame from its index (`setpts`), so a segment's
  container timestamps - which an encoder's edit list can skew - never decide
  where a cut lands.
"""

from . import _profile


def conform(shot, canvas, rate, source_path: str, out_name: str, ffmpeg: str) -> list:
    picture = shot["picture"]
    source, motion = picture["source"], picture["motion"]
    frames = shot["frames"][1] - shot["frames"][0]
    width, height = canvas["width"], canvas["height"]
    wide = 2 * -(-(width * _profile.OVERSCAN) // 2)        # overscan, rounded up to even
    tall = 2 * -(-(height * _profile.OVERSCAN) // 2)
    fps = f"{rate.num}/{rate.den}"
    speed = _profile.decimal_ppm(motion["zoom_per_frame_ppm"])
    limit = _profile.decimal_ppm(motion["zoom_limit_ppm"])
    zoom = (f"min(1+{speed}*on,{limit})" if motion["direction"] == "push_in"
            else f"if(lte(on,1),{limit},max({limit}-{speed}*on,1))")

    if source["kind"] == "image":
        head = ["-protocol_whitelist", "file", "-loop", "1", "-framerate", fps,
                "-i", "file:" + source_path]
    else:
        head = ["-protocol_whitelist", "file"]
        if source["fill"] == "loop":
            head += ["-stream_loop", "-1"]
        if source["in_us"]:
            head += ["-ss", _profile.seconds_from_us(source["in_us"])]
        head += ["-i", "file:" + source_path]

    graph = (f"fps=fps={fps},"
             f"scale={wide}:{tall}:force_original_aspect_ratio=increase:flags=bicubic,"
             f"crop={wide}:{tall},"
             f"zoompan=z='{zoom}':d=1:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
             f":s={width}x{height}:fps={fps},"
             f"setsar={canvas['sar']['num']}/{canvas['sar']['den']},format={canvas['pix_fmt']}")
    return [ffmpeg, *_profile.GLOBAL, *head, "-map", "0:v:0", "-vf", graph,
            "-frames:v", str(frames), "-an", "-sn", "-dn",
            *_profile.CONFORM_VIDEO, "-fps_mode", "passthrough",
            "-enc_time_base:v", f"{rate.den}/{rate.num}",
            "-video_track_timescale", str(_profile.timescale(rate)),
            *_profile.BITEXACT, "-f", "mp4", out_name]


def compose(media, rate, mix_path: str, captions: bool, ffmpeg: str,
            concat_name: str, out_name: str) -> list:
    canvas, audio = media["canvas"], media["audio"]
    frames = media["clock"]["frame_count"]
    scale = _profile.timescale(rate)
    video = f"[0:v]settb=1/{scale},setpts=N*{_profile.ticks_per_frame(rate)}"
    if captions:
        video += ",ass=filename=captions.ass:fontsdir=fonts"
    video += f",setsar={canvas['sar']['num']}/{canvas['sar']['den']},format={canvas['pix_fmt']}[v]"
    layout = "mono" if audio["channels"] == 1 else "stereo"
    samples, sample_rate = audio["samples"], audio["sample_rate"]
    sound = (f"[1:a]aformat=sample_fmts=fltp:sample_rates={sample_rate}:channel_layouts={layout},"
             f"apad=whole_len={samples},{_profile.LOUDNORM},aresample={sample_rate},"
             f"aformat=sample_fmts=fltp:sample_rates={sample_rate}:channel_layouts={layout},"
             f"apad=whole_len={samples},atrim=end_sample={samples},asetpts=N/SR/TB[a]")
    return [ffmpeg, *_profile.GLOBAL,
            "-protocol_whitelist", "file", "-f", "concat", "-safe", "1", "-i", concat_name,
            "-protocol_whitelist", "file", "-i", "file:" + mix_path,
            "-filter_complex", f"{video};{sound}",
            "-map", "[v]", "-map", "[a]", "-frames:v", str(frames),
            *_profile.COMPOSE_VIDEO, *_profile.AUDIO_CODEC,
            "-ar", str(sample_rate), "-ac", str(audio["channels"]),
            "-fps_mode", "passthrough", "-enc_time_base:v", f"1/{scale}",
            "-video_track_timescale", str(scale),
            *_profile.BITEXACT, "-movflags", "+faststart", "-f", "mp4", out_name]
