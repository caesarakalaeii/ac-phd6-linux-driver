# AC-PHD6 (PCI 8888:8582): reverse-engineering notes

What was learned about the card while making it work on Linux, for anyone who wants to
check the driver, port it elsewhere (for example to the in-kernel `hws` driver), or
debug a different firmware. Usage is in [README.md](README.md).

## Sources

- The vendor's Linux AHD driver source (`ahd_20230603.zip`), the base of `driver/`.
- The vendor's Linux "UHD X1" driver source for the single-input sibling card (`8581`).
  It shows the per-engine buffer idea, in a four-engines-per-input form.
- The vendor's Windows driver for this exact card,
  `2CH_UHD_WIN10_20241209/driver/amd64/dvrshwuhdx2.sys` (version 6.0.0.4), disassembled
  with `objdump -d -M intel`. Addresses below are from that file.
- Measurements on one card, firmware version 122.

## Register map (BAR0)

All offsets are the same as in the vendor's Linux headers (`CVBS_IN_BASE` = `0x4000`).

| Offset | Meaning |
|--------|---------|
| `0x134` | interrupt enable, written `0x3FFFF` |
| `0x208 + i*8`, `0x20C + i*8` | address table entry for DMA engine `i`: high word, then the 512 MB window (`addr & 0xE0000000`) |
| `0x4000` | control and status; bit 2 set means an interrupt is pending |
| `0x4004` | interrupt status, write the handled bits back to acknowledge. Video input 0/1 = bits 0/1, audio input 0/1 = bits 8/9 |
| `0x4008` | video capture enable, one bit per input |
| `0x400C` | audio capture enable, one bit per input |
| `0x4014` | signal present (bits 0..7, one per input) and interlaced (bits 8..15) |
| `0x4040 + i*4` | buffer address of DMA engine `i`: `(i+1)*0x20000000 + (addr & 0x1FFFFFFF)` |
| `0x4060 + i*4` | audio buffer address of engine `i`, same encoding |
| `0x4080 + ch*4` | half toggle of video input `ch`: reads 1 after the first half, 0 after the second |
| `0x40A0 + ch*4` | packet toggle of audio input `ch` |
| `0x40C8 + i*4` | length of DMA engine `i` in 16-byte units |
| `0x4160` | chip ID: firmware version in bits 8..15, pixel mode in bits 28..31 |
| `0x4168 + ch*8` | detected input size: width in bits 0..15, height in bits 16..31. Valid without capture running. |

The card only takes 32-bit buffer addresses (a 3-bit window plus a 29-bit offset), so
the driver sets a 32-bit DMA mask.

## Buffer layout: the reason the vendor Linux drivers fail

The card has four DMA engines and two inputs. Each input owns two engines, one per
half-frame, and each engine writes its half at offset 0 of its own buffer:

| Input | First half | Second half | Length registers |
|-------|------------|-------------|------------------|
| 1 (`ch` 0) | engine 0 | engine 1 | `0x40C8`, `0x40CC` |
| 2 (`ch` 1) | engine 2 | engine 3 | `0x40D0`, `0x40D4` |

The Windows driver allocates 9 MB (`0x900000`) per engine. The audio packets of
engine `i` live in the last bytes of that engine's buffer (two packets of 4096 bytes).

The vendor's AHD driver assumes one buffer per input with both halves back to back.
On this card it copies the first half, finds only zeros where it expects the second,
plants its "not yet written" marker (`0x55AAAA55`) in memory the card never writes,
and then rejects every following frame. The symptom is one frame with an empty bottom
half and then nothing, although the card keeps raising about 120 interrupts a second.

Where this shows in the Windows driver:

| Function (address) | What it shows |
|--------------------|---------------|
| frame copy (`0x140003c20`) | input 0 reads the first half from buffer 0 and the second from buffer 1; input 1 uses buffers 2 and 3 |
| size setup (`0x140004fa8`) | half sizes per input, stored per engine |
| size change (`0x140002048`) | writes the two length registers of the input |
| DMA setup (`0x140004c54`) | programs four engines: address table, buffer address, length, audio address |
| hardware info (`0x140004ee4`) | two inputs, 9 MB per engine, firmware above 122 enables extra registers and writes `0x113000` to `0x4024` |
| interrupt handler (`0x140003fe0`) | status bits and toggle registers as in the table above |
| capture enable (`0x140003234`, `0x1400031c0`) | one bit per input in `0x4008` and `0x400C` |

Half sizes are computed as in the vendor code: the first half is the frame size
divided by two and rounded down to a multiple of 2048 bytes, the second half is the
rest.

## Pixel format

The chip ID reports pixel mode 2 on this card. In that mode a frame takes
`width * height * 5 / 4` bytes and the vendor's `FillNV12ToYUY2()` expands it to YUYV.
The loop needs the width to be a multiple of 16.

## Other faults found on the way

- **Kernel 7.x refuses to open the device.** `v4l2_open()` requires every driver to
  use `struct v4l2_fh`. The vendor `open()` did not. Symptom: `WARNING ... v4l2_open`
  in `dmesg` and `No such device` for every open.
- **"Dequeued v4l2 buffer contains corrupted data".** The vendor `start_streaming()`
  returned every queued buffer flagged as an error. ffmpeg prints that message for
  each of them. It was never a sign of bad data.
- **Probe oops.** The vendor code called `SetPageReserved(virt_to_page())` on buffers
  that are `vmalloc` memory once they exceed the `kmalloc` limit.
- **Frame conversion with interrupts off.** The vendor code converted each frame under
  a spinlock with interrupts disabled. Above 1080p this takes long enough to lose
  half-frame interrupts (about 1% of frames at 1440p on the test machine).
- **The card skips second-half interrupts.** With a 2560x1440 at 59.95 Hz source, about
  once every two seconds the second-half interrupt of a frame does not arrive. The
  interval to the next interrupt is then exactly one frame period, so the handler is
  not late. The half is completely written in its buffer in every case seen (12 of 12
  and 11 of 11 in two 30 s runs). The vendor logic then paired the waiting first half
  with the next frame's second half, a torn frame. The driver now finishes the frame
  from the buffer when the next first half arrives. A 1920x1080 at 60 Hz source on the
  other input never showed this in 3600 frames. Whether it depends on the resolution,
  the input or the source is not known.
- **Old audio at the start of a capture.** The first 2.5 packets (53 ms) of a new
  audio capture contain samples from the previous one. The driver discards the first
  four packets.
- **Audio was compiled out.** The vendor source only builds the ALSA part with
  `SUPPORT_AUDIO` defined, and nothing defines it.

## A dead end

An earlier analysis blamed the missing picture on DMA addresses above 4 GB being
truncated. The address handling is indeed 32-bit only, and the DMA mask that came out
of that analysis is correct and still in the driver. It was not the cause: on the test
machine the IOMMU hands out bus addresses below 4 GB anyway, and the picture stayed
broken until the buffer layout was fixed.

## Measurements (firmware 122, Gen2 x4 link)

| Source | Result |
|--------|--------|
| 1920x1080 at 60 Hz, input 1 | 3600 of 3600 frames in 59.985 s, 7200 interrupts |
| 2560x1440 at 59.951 Hz, input 2 | 1800 frames in 30.008 s (59.950 fps), 11 skipped interrupts, 11 frames recovered, 0 lost |
| Conversion cost | about 26% of one core at 1080p60 and 48% at 1440p60 (AMD EPYC 7601) |
| Audio, input 2 | 1000 Hz and 500 Hz test tones returned exact, peak level equal to the sender's, no discontinuities in 370,000 samples |
