# vice-x128-png-gemini-helium

Convert a PNG image into optimized **Commodore 128 BASIC 7.0** multicolor bitmap drawing commands (`GRAPHIC 3,1`, `COLOR`, `BOX`, `DRAW`), stream them over the emulated RS-232/COM port of **VICE `x128`**, and render the image live inside the emulator.

## Comparison

| Original PNG | VICE x128 output |
|---|---|
| <img src="baboon.png" width="384"> | <img src="x128_baboon_output.png" width="384"> |

## Files

- `send_png_to_x128.ps1` — PowerShell launcher and RS-232/COM sender script (configurable `-ViceRoot`, defaults to `E:\Emu\GTK3VICE-3.10-win64`).
- `png_to_c128_basic.py` — Python/NumPy/Pillow PNG-to-C128 BASIC 7.0 multicolor bitmap converter, optimizer, and pixel-exact command simulator.
- `receiver.bas` — Pure Commodore 128 BASIC 7.0 RS-232 command receiver (auto-tokenized with VICE's `petcat -w70` and autostarted in `x128`).
- `baboon.png` — Standard 512×512 mandrill/baboon test image.
- `x128_baboon_output.png` — Actual 40-column VIC-II screenshot captured from VICE 3.10 `x128.exe` after rendering `baboon.png`.

## Requirements

- Windows PowerShell (PowerShell 7+ or Windows PowerShell 5.1)
- [VICE](https://vice-emu.sourceforge.io/) (tested with `GTK3VICE-3.10-win64`) containing `bin\x128.exe` and `bin\petcat.exe`
- Python 3 with `pillow` and `numpy` (`pip install pillow numpy`)
- *Optional*: A virtual COM port pair (e.g., `com0com`) if using `-ComPort` / `-ViceComPort` instead of VICE's built-in TCP RS-232 loopback socket.

## How to Run

### Quick Start (no virtual COM driver required)

Uses VICE's built-in raw TCP RS-232 socket (`127.0.0.1:25232`, `+rsdev1ip232`):

```powershell
.\send_png_to_x128.ps1 .\baboon.png
```

### Common Options

```powershell
# Custom VICE installation path, palette, dithering, and fixed black background
.\send_png_to_x128.ps1 .\baboon.png `
    -ViceRoot "C:\VICE\GTK3VICE-3.10-win64" `
    -Palette pepto-pal `
    -Dither bayer `
    -DitherStrength 0.25 `
    -Background 0

# Use a paired physical or virtual COM port (e.g. com0com COM3 <-> COM4)
.\send_png_to_x128.ps1 .\baboon.png -ComPort COM3 -ViceComPort COM4 -BaudRate 1200

# Save the simulated preview, generated BASIC command stream, and VICE exit screenshot
.\send_png_to_x128.ps1 .\baboon.png `
    -Background 0 `
    -PreviewPath .\preview.png `
    -OutputCommandsPath .\baboon_cmds.bas `
    -ExitScreenshotPath .\x128_shot.png
```

### Key Parameters (`send_png_to_x128.ps1`)

| Parameter | Default | Description |
| --- | --- | --- |
| `-PngPath` (pos 0) | `.\baboon.png` | Input PNG file to convert and render. |
| `-ViceRoot` | `E:\Emu\GTK3VICE-3.10-win64` | Root directory containing `bin\x128.exe` and `bin\petcat.exe`. |
| `-ComPort` | *(empty)* | Host COM port (e.g. `COM3`). When omitted, uses VICE TCP RS-232 loopback. |
| `-ViceComPort` | *(same as `-ComPort`)* | COM port passed to VICE's `-rsdev1` when using `-ComPort`. |
| `-TcpPort` | `25232` | Loopback TCP port when `-ComPort` is omitted. |
| `-BaudRate` | `1200` | RS-232 baud rate (`300`, `1200`, or `2400`). `1200` is the most reliable rate for stock C128 KERNAL bit-bang RS-232. |
| `-Palette` | `pepto-pal` | `vice-default` (exact VICE 3.10 default RGBs), a `.vpl` name under `<ViceRoot>\C128` (e.g. `pepto-pal`, `colodore`), or a `.vpl` file path. |
| `-Aspect` | `fit` | Resize mode: `fit`, `crop`, or `stretch`. |
| `-Dither` | `none` | Dithering mode: `none` (cleanest, fewest BASIC commands), `bayer`, or `floyd`. |
| `-DitherStrength` | `0.25` | Dither intensity (`0.0`–`1.0`). |
| `-Background` | `auto` | Global multicolor background VIC-II color (`0`–`15`) or `auto`. |
| `-OptimizeDraw` | `full` | `full` (cell base fill + painter's rectangle cover) or `fast` (horizontal runs). |
| `-NoWarp` | *(off)* | Disable VICE warp mode during transfer/rendering. |
| `-PreviewPath` | *(empty)* | Save a PNG preview rendered by simulating the emitted BASIC commands. |
| `-OutputCommandsPath` | *(empty)* | Keep the generated C128 BASIC 7.0 command stream text file. |
| `-ExitScreenshotPath` | *(empty)* | Save a VIC-II screenshot on clean exit (`+confirmonexit -exitscreenshotvicii`). |
| `-HoldAfterRenderSeconds` | `0` | Wait N seconds after rendering and close VICE (`0` leaves it open). |
| `-PythonPath` | `python` | Python executable path. |

### Standalone Converter

You can also run the Python converter directly without launching VICE:

```powershell
python .\png_to_c128_basic.py .\baboon.png -o .\baboon_cmds.bas --preview .\preview.png --palette pepto-pal --bg 0 --dither none
```

## General Approach

1. **Image Preprocessing & Palette Loading**
   - Loads any PNG (compositing transparency onto a black matte) and resizes it to the C128 multicolor bitmap resolution of **160 × 200** double-wide pixels (`40 × 25` attribute cells of `4 × 8` pixels).
   - Reads the target 16-color VIC-II palette directly from VICE's `.vpl` files (e.g. `pepto-pal.vpl`), and passes `-VICIIextpal -VICIIpalette <file>` to `x128.exe` so the emulator renders with the matching palette.

2. **Perceptual Multicolor Cell Optimization**
   - Converts both the resized image (with optional Bayer or cell-constrained Floyd-Steinberg dithering) and the 16 VIC-II colors to **CIE Lab (D65)** color space.
   - Chooses the optimal global background color (`COLOR 0`) and exhaustively evaluates all $\binom{15}{3} = 455$ candidate 3-color triples per cell using vectorized NumPy to find the lowest-error 4-color combination for every `4 × 8` cell.

3. **Minimal C128 BASIC 7.0 Command Generation**
   - Traverses cells in **serpentine order** (alternating left-to-right / right-to-left) and permutes each cell's 3 colors across BASIC slots `1..3` to maximize reuse from the previous cell, minimizing `COLOR` changes (1-indexed `1..16` in BASIC 7.0).
   - For each non-empty cell, evaluates all base-fill choices (`0` background vs. full-cell `BOX`) and painter's-algorithm draw orders, greedily covering each color's 32-bit `4 × 8` bitmask with the fewest `BOX s,x1,y1,x2,y2,,1` / `DRAW s,x1,y1 [TO x2,y2]` commands.
   - Simulates every emitted command against real VIC-II `4 × 8` cell attribute rules before sending to verify **0 pixel mismatches**.

4. **RS-232 Streaming into VICE `x128`**
   - Patches `receiver.bas` for the chosen baud rate (`300`/`1200`/`2400`), tokenizes it into a C128 BASIC 7.0 `.prg` via `petcat -w70`, and launches `x128.exe` in 40-column mode (`-40col -autostartprgmode 1 -userportdevice modem -rsuserdev 0`).
   - Uses a strict **half-duplex per-line ACK handshake** (`"R"` ready, one `"Z\r"` warmup line to absorb VICE `rsuser`'s first-byte 1-bit shift after `OPEN`, then one BASIC command + `CR` per `"K"` ACK) so the C128 KERNAL soft-UART never drops bytes or collides between RX and TX.
   - With `receiver.bas`, lowercase string literals are used so `petcat -w70` emits unshifted ASCII-compatible PETSCII bytes (`0x41`–`0x5A`).

### Verified `baboon.png` Benchmark

With `-Palette pepto-pal -Background 0 -Aspect fit -Dither none`:
- **Commands**: `3,807` total (`386 COLOR`, `1,169 BOX`, `2,250 DRAW`)
- **Payload**: `73,935` bytes (`72.2 KiB`)
- **Color error**: `18.39` CIE Lab RMSE
- **Verification**: `0` pixel mismatches against the C128 attribute simulator
- **VICE `x128` render time** (`1200` baud with `-warp`): `81.9s` (`~47 cmd/s`)
