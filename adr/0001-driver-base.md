# ADR 0001: Base the AC-PHD6 driver on the vendor AHD driver

Date: 2026-12-13
Status: accepted

## Context

The ACASIS AC-PHD6 (PCI `8888:8582`, "HWS UHD X2") has no Linux driver from the vendor.
Four candidate code bases exist:

1. The vendor's AHD driver (`HwsAHDCapture`). It supports several inputs per card, and it
   already carried local fixes for kernel 7.x (32-bit DMA mask, vmalloc page walk,
   `vb2_ops` changes).
2. The vendor's UHD X1 driver (`HwsUHDX1Capture`). It is for the single-input sibling
   card (`8581`). It spreads one input over all four DMA engines and has no notion of a
   second input.
3. The in-kernel `hws` driver (kernel 7.3, `drivers/media/pci/hws`). It is maintained and
   clean, but it does not list `8582` and targets the AVMatrix cards' DMA layout.
4. A new driver written from the Windows driver's disassembly.

The Windows driver for this exact card (`dvrshwuhdx2.sys`) shows that the register map,
interrupt bits, enable bits and audio path are the same as in the AHD driver. Only the
video buffer layout differs: each input owns two DMA engines, one per half-frame, where
AHD cards write both halves into one buffer.

## Decision

Keep the AHD driver as the base and add the UHD X2 buffer layout for device `0x8582`
(`hws_is_uhdx2()`), mirroring the Windows driver. Install it out of tree through DKMS.

## Consequences

- The layout change is small and every part of it has a counterpart in the Windows
  driver to check against.
- The driver also had to fix faults in the vendor code that only show on this card or
  on current kernels (see FINDINGS.md). Those fixes stay local to this repository.
- The vendor code quality stays: long functions, no upstream review. Kernel updates
  can break the build and have to be fixed by hand.
- The module name `HwsAHDCapture` is misleading and was kept to limit the change.
- Porting to the in-kernel `hws` driver would be the better long-term home. It was not
  done because that driver would need the same reverse-engineered layout plus
  everything this driver already does for the card. FINDINGS.md has what such a port
  needs.
