#!/usr/bin/env python3
"""End-to-end check for the HWS capture card (ACASIS AC-PHD6, PCI 8888:8582).

Captures real frames and audio from the loaded HwsAHDCapture driver and fails
(exit 1) if the card does not deliver them. Needs a live HDMI source on the
input under test, with sound unless --no-audio is given. No root needed.
Uses v4l2-ctl and ffmpeg.

    ./test_capture.py            # input 1, video + audio
    ./test_capture.py --input 2
    ./test_capture.py --no-audio
"""
import argparse
import hashlib
import pathlib
import re
import struct
import subprocess
import sys

DRIVER = "HwsAHDCapture"
FRAMES = 180
MIN_FPS = 55.0


def video_nodes():
    """Capture nodes of the card, in input order."""
    nodes = []
    for dev in sorted(pathlib.Path("/sys/class/video4linux").glob("video*"),
                      key=lambda p: int(p.name[5:])):
        driver = (dev / "device" / "driver").resolve().name
        if driver == DRIVER:
            nodes.append(f"/dev/{dev.name}")
    return nodes


def check_video(node):
    out = f"/tmp/hws_test_{pathlib.Path(node).name}.yuv"
    try:
        proc = subprocess.run(
            ["v4l2-ctl", "-d", node, "--stream-mmap=4", f"--stream-count={FRAMES}",
             f"--stream-to={out}", "--verbose"],
            capture_output=True, text=True, timeout=30)
    except subprocess.TimeoutExpired:
        # Without a signal the driver sends its "no signal" picture once a second.
        pathlib.Path(out).unlink(missing_ok=True)
        raise AssertionError(f"{node}: fewer than {FRAMES} frames in 30 s, no signal on this input?")
    lines = [l for l in (proc.stdout + proc.stderr).splitlines() if "cap dqbuf" in l]
    errors = [l for l in lines if "error" in l]
    stamps = [float(m.group(1)) for l in lines if (m := re.search(r"ts: ([\d.]+)", l))]
    size = int(re.search(r"bytesused: (\d+)", lines[0]).group(1)) if lines else 0

    assert len(lines) == FRAMES, f"{node}: got {len(lines)} of {FRAMES} frames"
    assert not errors, f"{node}: {len(errors)} buffers flagged as error"
    fps = (len(stamps) - 1) / (stamps[-1] - stamps[0])
    assert fps >= MIN_FPS, f"{node}: {fps:.1f} fps, expected >= {MIN_FPS}"

    data = pathlib.Path(out).read_bytes()
    frames = [data[i:i + size] for i in range(0, len(data), size)]
    last = frames[-1]
    # The driver's own "no signal" picture is a single solid colour.
    assert len(set(last[::997])) > 8, f"{node}: flat frame, no signal on this input?"
    # The second half of the frame comes from a different DMA engine than the
    # first. If that engine's buffer is not read, the half stays all zero,
    # which no real video contains (black is Y=16, U=V=128).
    assert any(last[size // 2::997]), f"{node}: bottom half of the frame is all zero"
    distinct = len({hashlib.md5(f).digest() for f in frames})
    pathlib.Path(out).unlink()
    fmt = subprocess.run(["v4l2-ctl", "-d", node, "--get-fmt-video"],
                         capture_output=True, text=True).stdout
    res = re.search(r"Width/Height\s*:\s*(\d+)/(\d+)", fmt)
    print(f"ok   video {node}: {res.group(1)}x{res.group(2)}, {len(lines)} frames, {fps:.2f} fps, "
          f"{distinct} distinct (source content decides this)")


def audio_card(index):
    """ALSA card id for the given input (1-based), or None."""
    cards = pathlib.Path("/proc/asound/cards").read_text()
    ids = re.findall(r"^\s*\d+ \[(\S+)\s*\]: " + DRIVER, cards, re.M)
    return ids[index - 1] if len(ids) >= index else None


def check_audio(index, seconds=3):
    card = audio_card(index)
    assert card, f"no ALSA card from {DRIVER} for input {index}"
    try:
        proc = subprocess.run(
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "alsa", "-ar", "48000",
             "-ac", "2", "-i", f"hw:CARD={card}", "-t", str(seconds), "-f", "s16le", "-"],
            capture_output=True, timeout=seconds + 5)
    except subprocess.TimeoutExpired:
        # The card sends no audio packets at all when the HDMI source carries none.
        raise AssertionError(f"audio hw:CARD={card}: no data, is the source sending audio?")
    assert proc.returncode == 0, f"ffmpeg failed: {proc.stderr.decode()[-200:]}"
    want = seconds * 48000 * 4
    got = len(proc.stdout)
    assert abs(got - want) <= want * 0.1, f"audio: {got} bytes, expected about {want}"
    samples = struct.unpack(f"<{got // 2}h", proc.stdout[:got // 2 * 2])
    peak = max(abs(s) for s in samples)
    note = "" if peak > 64 else "  (silent: is the source playing audio?)"
    print(f"ok   audio hw:CARD={card}: {got} bytes in {seconds}s, peak {peak}{note}")


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--input", type=int, default=1, choices=(1, 2))
    ap.add_argument("--no-audio", action="store_true")
    args = ap.parse_args()

    nodes = video_nodes()
    if len(nodes) < args.input:
        sys.exit(f"FAIL: driver {DRIVER} not loaded or input {args.input} missing ({nodes})")
    try:
        check_video(nodes[args.input - 1])
        if not args.no_audio:
            check_audio(args.input)
    except (AssertionError, subprocess.TimeoutExpired) as exc:
        sys.exit(f"FAIL: {exc}")
    print("PASS")


if __name__ == "__main__":
    main()
