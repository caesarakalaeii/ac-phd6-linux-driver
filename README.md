# ACASIS AC-PHD6 capture card: Linux driver

A working Linux kernel driver for the **ACASIS AC-PHD6** PCIe capture card (2x HDMI
in, sold as "4K60"). The card identifies itself as PCI `8888:8582`; the vendor's name
for the design is "HWS UHD X2".

The vendor does not ship a Linux driver for this card. Their drivers for sibling cards
either do not recognise it or load and then deliver no usable picture. This repository
is the vendor's AHD driver (`HwsAHDCapture`, GPL) ported to this card's buffer layout
and to current kernels. The layout was read out of the vendor's Windows driver.

This is not an official driver and has no connection to ACASIS or the chip vendor.

```
$ lspci -nn | grep 8888
21:00.0 Multimedia video controller [0400]: Silicon Magic Device [8888:8582]
```

## What works

Tested on one card (firmware version 122) with Arch Linux, kernels 7.3.4 and
7.3.4-zen, on an AMD EPYC system with the IOMMU enabled.

| Feature | State |
|---------|-------|
| Video, HDMI IN 1 and IN 2 | Works. Both inputs captured at the same time were not tried. |
| 1920x1080 at 60 Hz | 3600 of 3600 frames in a 60 s run, no error frames. |
| 2560x1440 at 59.95 Hz | All frames delivered at the source rate. About once every two seconds the card skips an interrupt; the driver recovers that frame and delivers it about 8 ms late. |
| HDMI audio (48 kHz, 16 bit, stereo) | Works on IN 2: test tones came back with exact frequency, channel order and level, with no gaps, also while video was being captured. IN 1 uses the same code but only had a silent source. |
| Format follows the signal | With no application capturing, the device's default format becomes the input's resolution. |
| 3840x2160 and 4096x2160 | Accepted by the driver, never tested. See Known limits. |
| HDMI loop-out | Not tested. |
| No signal | The driver sends a solid blue frame once a second. |

The card shows up as two V4L2 capture devices, `HWS HDMI 1` and `HWS HDMI 2` (YUYV),
and two ALSA capture cards, `HWSHDMI1` and `HWSHDMI2`.

## Install

You need the headers for your running kernel, `dkms`, `make` and a C compiler. On Arch:
`pacman -S --needed dkms base-devel linux-headers` (or the headers package of your
kernel flavour).

```
git clone https://github.com/caesarakalaeii/ac-phd6-linux-driver.git
cd ac-phd6-linux-driver
sudo ./install.sh
```

The script registers the driver with DKMS as `hws-8582`, builds it for every installed
kernel, and loads it. After that the module loads at boot by its PCI ID, and DKMS
rebuilds it on kernel updates. It also removes what the vendor's own Linux installer
leaves behind (`/usr/local/share/HWS`, its DKMS entries, `hws-repair.sh`), because
those are for other card models and no longer build. Programs that have the card open,
such as OBS, can stay open: the script waits for them to let go of it.

Check the result:

```
dkms status hws-8582          # every kernel should say "installed"
v4l2-ctl --list-devices       # lists HWS HDMI 1 and HWS HDMI 2
```

If loading fails with `DMA buffer allocation FAILED` in `dmesg`: the driver needs four
contiguous 9 MB buffers. On systems without an active IOMMU those come from CMA, so
boot with `cma=128M`. This case was not tested.

With Secure Boot, DKMS signs the module with its own key
(`/var/lib/dkms/mok.pub`), which you have to enrol once with `mokutil --import`.

## Use

Any V4L2 application works. In OBS add a "Video Capture Device (V4L2)" source, pick
`HWS HDMI 1` or `HWS HDMI 2`, and either leave the resolution unchanged or select the
source's real resolution. Do not select a different one: the vendor code crops or pads
instead of scaling, apart from a few fixed pairs such as 1080p to 720p.

For sound, add the matching ALSA or PipeWire capture device. An application that
opens the audio device blocks until the HDMI source actually sends audio.

Quick check without OBS:

```
ffplay -f v4l2 -i /dev/video0            # use the node v4l2-ctl listed
```

## Test

`test_capture.py` captures real frames and audio and checks them. It needs a live
source on the input, plus `v4l-utils` and `ffmpeg`. No root.

```
./test_capture.py              # input 1, video and audio
./test_capture.py --no-audio   # when the source sends no sound
./test_capture.py --input 2
```

It fails if frames are missing or late (no signal), flagged as errors, slower than
55 fps, flat, or if the bottom half of the picture is empty. That last one is what the
unpatched drivers do on this card.

## After a kernel update

The driver uses kernel-internal APIs, so a new kernel can break the build. After a
kernel update, before rebooting:

```
dkms status hws-8582
```

If a kernel does not say `installed`, the build log is in
`/var/lib/dkms/hws-8582/<version>/build/make.log`. Fix the source in `driver/` and run
`sudo ./install.sh` again. Fixes are welcome as pull requests.

## Debugging

The driver can log capture counters once a second:

```
echo 1 | sudo tee /sys/module/HwsAHDCapture/parameters/debug
journalctl -kf | grep "HwsAHDCapture dbg"
```

```
dbg ch1: signal=1 interlace=0 hw=2560x1440 drv=2560x1440 out=2560x1440 video=1 audio=0 yv12=2
  | irq=122 half1=61 half2=61 rej_mark=0 rej_order=0 done=61 novb=0 audio_pkts=0
  | skip_busy=0 skip_same0=0 missed2nd=0 recovered=0 dropped=0
```

| Field | Meaning |
|-------|---------|
| `signal`, `hw` | whether the card sees a signal, and the resolution it detects |
| `drv`, `out` | the input size the driver uses, and the format the application gets |
| `irq`, `half1`, `half2`, `done` | interrupts, copied half-frames, frames delivered (about 120/60/60/60 per second at 60 Hz) |
| `rej_mark`, `rej_order` | half-frames rejected as not written or out of order (should be 0) |
| `novb` | frames dropped because the application had no buffer queued |
| `missed2nd`, `recovered`, `dropped` | second-half interrupts the card skipped, and how many of those frames were recovered or lost |
| `audio_pkts` | audio packets copied (about 47 per second) |

`signal=0` while the source is switched on means the card receives nothing. That
happened here after the source computer (NVIDIA GPU) woke from suspend: it listed its
HDMI output as active but sent no picture until the output was switched off and on
again. The driver needs no reload in that case.

To try a code change without installing it: `make -C driver`, then
`sudo ./reload.sh debug=1`.

## How the card works

The card has four DMA engines. Each HDMI input owns two of them, one per half-frame:
input 1 uses engines 0 and 1, input 2 uses engines 2 and 3. Each engine writes its
half to the start of its own 9 MB buffer, and the card raises an interrupt per half.
The driver copies both halves into one frame, converts the card's compact chroma
format to YUYV, and hands the frame to V4L2.

The vendor's AHD driver expects both halves back to back in a single buffer. On this
card it therefore finds the first half, never sees the second, and stalls. Details,
the register map and the measurements are in [FINDINGS.md](FINDINGS.md). Why this code
base was chosen: [adr/0001-driver-base.md](adr/0001-driver-base.md).

## Known limits

- **4K is untested and probably not 60 fps.** The vendor's pixel conversion runs on
  one CPU core and used about half of a 2017 EPYC core at 1440p60. By that measure
  4K60 needs more than one core.
- **No real scaling.** See Use.
- **Picture controls** (brightness, contrast, hue, saturation) are not available.
- **Card firmware newer than 122** enables extra registers in the Windows driver
  (frame rate, output size, HDCP flag). That path is not ported.
- **Audio starts about 85 ms late.** The driver discards the first four packets of a
  capture because the card delivers leftovers from the previous one.
- The module keeps the vendor's name `HwsAHDCapture`, although this is not an AHD card.
- It is out-of-tree vendor code: it taints the kernel and has had no upstream review.

## Files

| Path | Purpose |
|------|---------|
| `driver/` | Driver source and DKMS configuration |
| `install.sh` | Installs through DKMS and loads the module (sudo) |
| `reload.sh` | Loads the module built in `driver/` without installing it (sudo) |
| `test_capture.py` | End-to-end test |
| `FINDINGS.md` | Reverse-engineering notes and measurements |
| `adr/` | Design decisions |

## Origin and license

`driver/` is based on the vendor's "2CH/4CH AHD capture card drivers for Linux"
package (`ahd_20230603.zip`, module author Alex Liu, Longtimetech), whose source
declares `MODULE_LICENSE("GPL")`. The changes in this repository are released under
the same terms, GPL-2.0-or-later; see [LICENSE](LICENSE). The Windows driver was only
read to learn the buffer layout; none of it is included.

The first commit is the unmodified vendor source, so
`git diff $(git rev-list --max-parents=0 HEAD) HEAD -- driver/` shows every change.
