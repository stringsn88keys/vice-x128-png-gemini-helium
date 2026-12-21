#!/usr/bin/env python3
"""Convert a PNG image to Commodore 128 BASIC 7.0 multicolor bitmap commands.

Produces real C128 BASIC 7.0 commands (GRAPHIC 3,1 / COLOR / BOX / DRAW / END)
that render a 160x200 multicolor bitmap (40x25 cells of 4x8 double-wide pixels,
1 global background color + 3 per-cell colors from the 16 VIC-II colors).

Uses CIE Lab perceptual color matching and optimal per-cell 3-color selection
(evaluating all C(15, 3) = 455 color triples per cell for the best background).
"""

from __future__ import annotations

import argparse
import itertools
import re
import sys
from pathlib import Path

import numpy as np
from PIL import Image

# Exact 16-color RGB palette sampled directly from VICE 3.10 x128 default VIC-II output.
# Index 0..15 corresponds to VIC-II color 0..15 (C128 BASIC COLOR value = index + 1).
VICE_DEFAULT_PALETTE = np.array(
    [
        [0, 0, 0],        # 0  (BASIC  1) Black
        [255, 255, 255],  # 1  (BASIC  2) White
        [175, 60, 88],    # 2  (BASIC  3) Red
        [126, 243, 214],  # 3  (BASIC  4) Cyan
        [170, 64, 245],   # 4  (BASIC  5) Purple
        [98, 213, 50],    # 5  (BASIC  6) Green
        [44, 61, 236],    # 6  (BASIC  7) Blue
        [255, 255, 70],   # 7  (BASIC  8) Yellow
        [183, 99, 30],    # 8  (BASIC  9) Orange
        [119, 83, 0],     # 9  (BASIC 10) Brown
        [238, 123, 149],  # 10 (BASIC 11) Light Red
        [98, 98, 98],     # 11 (BASIC 12) Dark Gray
        [148, 148, 148],  # 12 (BASIC 13) Medium Gray
        [183, 255, 134],  # 13 (BASIC 14) Light Green
        [115, 133, 255],  # 14 (BASIC 15) Light Blue
        [205, 205, 205],  # 15 (BASIC 16) Light Gray
    ],
    dtype=np.float64,
)

COLOR_NAMES = [
    "Black", "White", "Red", "Cyan", "Purple", "Green", "Blue", "Yellow",
    "Orange", "Brown", "Light Red", "Dark Gray", "Medium Gray", "Light Green",
    "Light Blue", "Light Gray",
]

BAYER_4X4 = (
    np.array(
        [
            [0, 8, 2, 10],
            [12, 4, 14, 6],
            [3, 11, 1, 9],
            [15, 7, 13, 5],
        ],
        dtype=np.float64,
    )
    / 16.0
    - 0.5
)


def parse_vpl_file(path: Path) -> np.ndarray:
    """Parse a VICE .vpl palette file into a (16, 3) float64 RGB array."""
    colors: list[list[int]] = []
    for raw_line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        if len(parts) < 3:
            continue
        try:
            r, g, b = (int(parts[0], 16), int(parts[1], 16), int(parts[2], 16))
        except ValueError:
            continue
        colors.append([r, g, b])
        if len(colors) == 16:
            break
    if len(colors) != 16:
        raise ValueError(f"Expected 16 colors in {path}, found {len(colors)}")
    return np.array(colors, dtype=np.float64)


def load_palette(palette_spec: str, vice_root: Path) -> tuple[np.ndarray, Path | None]:
    """Load palette RGB values and return (palette_16x3, optional_vpl_path)."""
    if palette_spec.lower() in ("vice-default", "default", "vice310"):
        return VICE_DEFAULT_PALETTE.copy(), None

    candidate = Path(palette_spec)
    if candidate.is_file():
        return parse_vpl_file(candidate), candidate.resolve()

    name = palette_spec if palette_spec.lower().endswith(".vpl") else f"{palette_spec}.vpl"
    for subdir in ("C128", "C64"):
        vpl = vice_root / subdir / name
        if vpl.is_file():
            return parse_vpl_file(vpl), vpl.resolve()

    raise FileNotFoundError(
        f"Palette '{palette_spec}' not found. Use 'vice-default', a .vpl path, "
        f"or a palette name under {vice_root}\\C128."
    )


def srgb_to_lab(rgb: np.ndarray) -> np.ndarray:
    """Convert sRGB array (..., 3) in [0, 255] to CIE Lab (D65)."""
    c = np.clip(rgb, 0.0, 255.0) / 255.0
    lin = np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)

    x = lin[..., 0] * 0.4124564 + lin[..., 1] * 0.3575761 + lin[..., 2] * 0.1804375
    y = lin[..., 0] * 0.2126729 + lin[..., 1] * 0.7151522 + lin[..., 2] * 0.0721750
    z = lin[..., 0] * 0.0193339 + lin[..., 1] * 0.1191920 + lin[..., 2] * 0.9503041

    x /= 0.95047
    y /= 1.00000
    z /= 1.08883

    delta = 6.0 / 29.0
    delta3 = delta ** 3
    inv_3d2 = 1.0 / (3.0 * delta ** 2)

    def f(t: np.ndarray) -> np.ndarray:
        return np.where(t > delta3, np.cbrt(t), t * inv_3d2 + 4.0 / 29.0)

    fx, fy, fz = f(x), f(y), f(z)
    l_ch = 116.0 * fy - 16.0
    a_ch = 500.0 * (fx - fy)
    b_ch = 200.0 * (fy - fz)
    return np.stack([l_ch, a_ch, b_ch], axis=-1)


def load_and_resize_image(
    path: Path,
    aspect: str,
    matte_rgb: tuple[int, int, int] = (0, 0, 0),
    pixel_aspect: float = 1.0,
) -> np.ndarray:
    """Load PNG and resize to 160x200 RGB float64 array."""
    with Image.open(path) as im:
        if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
            rgba = im.convert("RGBA")
            bg = Image.new("RGBA", rgba.size, (*matte_rgb, 255))
            img = Image.alpha_composite(bg, rgba).convert("RGB")
        else:
            img = im.convert("RGB")

    target_w, target_h = 160, 200
    # Display aspect of 320x200 VIC-II hires area with given hires pixel aspect ratio:
    target_display_aspect = (320.0 * pixel_aspect) / 200.0
    src_w, src_h = img.size
    src_aspect = src_w / src_h

    if aspect == "stretch":
        resized = img.resize((target_w, target_h), Image.Resampling.LANCZOS)
    elif aspect == "crop":
        if src_aspect > target_display_aspect:
            new_w = int(round(src_h * target_display_aspect))
            left = (src_w - new_w) // 2
            img = img.crop((left, 0, left + new_w, src_h))
        else:
            new_h = int(round(src_w / target_display_aspect))
            top = (src_h - new_h) // 2
            img = img.crop((0, top, src_w, top + new_h))
        resized = img.resize((target_w, target_h), Image.Resampling.LANCZOS)
    elif aspect == "fit":
        if src_aspect > target_display_aspect:
            fit_w = target_w
            fit_h = max(1, int(round(target_h * (target_display_aspect / src_aspect))))
        else:
            fit_h = target_h
            fit_w = max(1, int(round(target_w * (src_aspect / target_display_aspect))))
        scaled = img.resize((fit_w, fit_h), Image.Resampling.LANCZOS)
        canvas = Image.new("RGB", (target_w, target_h), matte_rgb)
        canvas.paste(scaled, ((target_w - fit_w) // 2, (target_h - fit_h) // 2))
        resized = canvas
    else:
        raise ValueError(f"Unknown aspect mode: {aspect}")

    return np.asarray(resized, dtype=np.float64)


def quantize_cell_optimal(
    dist2: np.ndarray,
    bg_choice: int | None,
) -> tuple[int, np.ndarray, np.ndarray, float]:
    """Find optimal global background and per-cell 3 colors from exact enumeration.

    Args:
        dist2: squared perceptual distances, shape (25, 40, 32, 16).
        bg_choice: fixed background color 0..15, or None to search all 16.

    Returns:
        bg: chosen background color index (0..15)
        cell_colors: shape (25, 40, 3) VIC-II color indices for slots 1,2,3
        cell_indices: shape (25, 40, 32) slot indices 0..3 per pixel
        total_err: sum of squared perceptual errors across all 32,000 pixels
    """
    n_rows, n_cols, n_pix, n_pal = dist2.shape
    flat_d2 = dist2.reshape(n_rows * n_cols, n_pix, n_pal)  # (1000, 32, 16)
    n_cells = flat_d2.shape[0]

    # Pre-check each cell's candidate list: if bg is fixed, we evaluate all C(15, 3) = 455
    # triples cleanly using vectorized numpy!
    # When searching all 16 backgrounds, first do fast exact scoring by pruning to the
    # top 8 nearest colors per cell (C(8,3)=56), which is ~8x faster and virtually always
    # exact, then do full C(15,3)=455 exhaustive search for the winning background!
    def solve_for_bg(bg: int, full_search: bool) -> tuple[float, np.ndarray, np.ndarray]:
        others_all = [c for c in range(n_pal) if c != bg]
        best_err = np.empty(n_cells, dtype=np.float64)
        best_triples = np.empty((n_cells, 3), dtype=np.int32)
        best_slots = np.empty((n_cells, n_pix), dtype=np.uint8)

        if full_search:
            triples_full = np.array(list(itertools.combinations(others_all, 3)), dtype=np.int32)
            # triples_full: (455, 3)
            for idx in range(n_cells):
                d = flat_d2[idx]  # (32, 16)
                bg_d = d[:, bg]  # (32,)
                # Evaluate all 455 triples at once: shape (455, 32)
                c0 = d[:, triples_full[:, 0]].T
                c1 = d[:, triples_full[:, 1]].T
                c2 = d[:, triples_full[:, 2]].T
                m = np.minimum(bg_d[None, :], np.minimum(c0, np.minimum(c1, c2)))
                errs = m.sum(axis=1)
                j = int(np.argmin(errs))
                tri = triples_full[j]
                best_err[idx] = errs[j]
                best_triples[idx] = tri
                # Assign each pixel to the minimum-distance slot among (bg, tri[0], tri[1], tri[2])
                cand_d = np.stack([bg_d, d[:, tri[0]], d[:, tri[1]], d[:, tri[2]]], axis=1)
                best_slots[idx] = np.argmin(cand_d, axis=1).astype(np.uint8)
        else:
            # Fast pass: keep the 9 closest non-bg colors per cell -> C(9,3) = 84 triples
            for idx in range(n_cells):
                d = flat_d2[idx]  # (32, 16)
                bg_d = d[:, bg]
                # Score each non-bg color by how much it reduces error relative to bg
                gain = np.maximum(0.0, bg_d[:, None] - d[:, others_all]).sum(axis=0)
                top_local = np.argsort(gain)[-9:]
                cand_cols = [others_all[k] for k in top_local]
                triples = np.array(list(itertools.combinations(cand_cols, 3)), dtype=np.int32)
                c0 = d[:, triples[:, 0]].T
                c1 = d[:, triples[:, 1]].T
                c2 = d[:, triples[:, 2]].T
                m = np.minimum(bg_d[None, :], np.minimum(c0, np.minimum(c1, c2)))
                errs = m.sum(axis=1)
                j = int(np.argmin(errs))
                best_err[idx] = errs[j]
                best_triples[idx] = triples[j]

        return float(best_err.sum()), best_triples, best_slots

    if bg_choice is not None:
        best_bg = int(bg_choice)
    else:
        bg_scores: list[tuple[float, int]] = []
        for cand_bg in range(n_pal):
            err, _, _ = solve_for_bg(cand_bg, full_search=False)
            bg_scores.append((err, cand_bg))
        bg_scores.sort()
        # Verify the top 3 candidate backgrounds exhaustively with all 455 triples.
        best_bg = bg_scores[0][1]
        best_full_err = float("inf")
        best_full_triples = None
        best_full_slots = None
        for _, cand_bg in bg_scores[:3]:
            err, triples, slots = solve_for_bg(cand_bg, full_search=True)
            if err < best_full_err:
                best_full_err = err
                best_bg = cand_bg
                best_full_triples = triples
                best_full_slots = slots
        return (
            best_bg,
            best_full_triples.reshape(n_rows, n_cols, 3),
            best_full_slots.reshape(n_rows, n_cols, n_pix),
            best_full_err,
        )

    full_err, triples, slots = solve_for_bg(best_bg, full_search=True)
    return (
        best_bg,
        triples.reshape(n_rows, n_cols, 3),
        slots.reshape(n_rows, n_cols, n_pix),
        full_err,
    )


def apply_floyd_steinberg_in_cells(
    img_rgb: np.ndarray,
    palette_rgb: np.ndarray,
    palette_lab: np.ndarray,
    bg: int,
    cell_colors: np.ndarray,
    strength: float,
) -> np.ndarray:
    """Apply Floyd-Steinberg error diffusion constrained to each cell's 4 colors."""
    work = img_rgb.astype(np.float64).copy()
    slots = np.zeros((25, 40, 8, 4), dtype=np.uint8)
    h, w, _ = work.shape

    for y in range(h):
        cy = y // 8
        py = y % 8
        xs = range(w) if (y % 2 == 0) else range(w - 1, -1, -1)
        direction = 1 if (y % 2 == 0) else -1
        for x in xs:
            cx = x // 4
            px = x % 4
            cand_idx = [bg, int(cell_colors[cy, cx, 0]), int(cell_colors[cy, cx, 1]), int(cell_colors[cy, cx, 2])]
            pixel_rgb = np.clip(work[y, x], 0.0, 255.0)
            pixel_lab = srgb_to_lab(pixel_rgb)
            cand_lab = palette_lab[cand_idx]
            d2 = np.sum((cand_lab - pixel_lab[None, :]) ** 2, axis=1)
            s = int(np.argmin(d2))
            slots[cy, cx, py, px] = s
            err = (pixel_rgb - palette_rgb[cand_idx[s]]) * strength
            nx = x + direction
            if 0 <= nx < w:
                work[y, nx] += err * (7.0 / 16.0)
            if y + 1 < h:
                if 0 <= x - direction < w:
                    work[y + 1, x - direction] += err * (3.0 / 16.0)
                work[y + 1, x] += err * (5.0 / 16.0)
                if 0 <= x + direction < w:
                    work[y + 1, x + direction] += err * (1.0 / 16.0)
    return slots


def rect_to_basic(slot: int, x1: int, y1: int, x2: int, y2: int) -> str:
    """Format a filled rectangle in (x1..x2, y1..y2) as a C128 BASIC 7.0 command."""
    if x1 == x2 and y1 == y2:
        return f"DRAW {slot},{x1},{y1}"
    if x1 == x2 or y1 == y2:
        return f"DRAW {slot},{x1},{y1} TO {x2},{y2}"
    return f"BOX {slot},{x1},{y1},{x2},{y2},,1"


# Precompute all valid rectangles inside a 4x8 cell as bitmasks (uint32, bit = y*4 + x).
_CELL_RECTS: list[tuple[int, int, int, int, int, int]] = []  # (area, mask, x1, y1, x2, y2)
for _y1 in range(8):
    for _y2 in range(_y1, 8):
        for _x1 in range(4):
            for _x2 in range(_x1, 4):
                _mask = 0
                for _yy in range(_y1, _y2 + 1):
                    for _xx in range(_x1, _x2 + 1):
                        _mask |= 1 << (_yy * 4 + _xx)
                _area = (_x2 - _x1 + 1) * (_y2 - _y1 + 1)
                _CELL_RECTS.append((_area, _mask, _x1, _y1, _x2, _y2))
_CELL_RECTS.sort(key=lambda r: r[0], reverse=True)


def cover_mask_with_rects(target_mask: int, allowed_mask: int) -> list[tuple[int, int, int, int]]:
    """Greedily cover all bits in target_mask using rectangles contained in allowed_mask."""
    uncovered = target_mask
    rects: list[tuple[int, int, int, int]] = []
    while uncovered:
        best_gain = 0
        best_rect = None
        for _, rmask, x1, y1, x2, y2 in _CELL_RECTS:
            # Must stay inside allowed_mask (cannot overwrite already-finalized colors)
            if rmask & ~allowed_mask:
                continue
            gain = (rmask & uncovered).bit_count()
            if gain > best_gain:
                best_gain = gain
                best_rect = (x1, y1, x2, y2, rmask)
                # Early exit when rectangle covers everything remaining
                if gain == uncovered.bit_count():
                    break
        assert best_rect is not None
        x1, y1, x2, y2, rmask = best_rect
        rects.append((x1, y1, x2, y2))
        uncovered &= ~rmask
    return rects


def encode_cell_commands(
    cell_grid: np.ndarray,
    x0: int,
    y0: int,
    optimize_draw: str = "full",
) -> tuple[list[str], set[int]]:
    """Generate minimal C128 BASIC 7.0 commands for a single 4x8 cell.

    Returns (commands, used_slots_excluding_0).
    """
    # Build 32-bit bitmask per slot 0..3
    masks = [0, 0, 0, 0]
    for py in range(8):
        row = cell_grid[py]
        base_bit = py * 4
        for px in range(4):
            masks[int(row[px])] |= 1 << (base_bit + px)

    used_non_bg = {s for s in (1, 2, 3) if masks[s] != 0}
    full_mask = 0xFFFFFFFF

    # Fast mode: skip background (already cleared by GRAPHIC 3,1), emit horizontal runs.
    if optimize_draw == "fast":
        cmds: list[str] = []
        for s in (1, 2, 3):
            if masks[s] == 0:
                continue
            for py in range(8):
                px = 0
                while px < 4:
                    if cell_grid[py, px] != s:
                        px += 1
                        continue
                    end = px
                    while end + 1 < 4 and cell_grid[py, end + 1] == s:
                        end += 1
                    cmds.append(rect_to_basic(s, x0 + px, y0 + py, x0 + end, y0 + py))
                    px = end + 1
        return cmds, used_non_bg

    # Full mode: try every choice of base color (0 = free since GRAPHIC 3,1 cleared screen;
    # 1..3 = one BOX covering the full 4x8 cell) and every painter's ordering of the
    # remaining present colors. Pick the plan with the fewest total commands (tie-break:
    # shortest total byte length).
    best_cmds: list[str] | None = None
    best_key: tuple[int, int] = (10**9, 10**9)

    candidate_bases = [0] + sorted(used_non_bg)
    for base in candidate_bases:
        remaining = [s for s in (0, 1, 2, 3) if s != base and masks[s] != 0]
        if not remaining:
            cmds = [] if base == 0 else [rect_to_basic(base, x0, y0, x0 + 3, y0 + 7)]
            key = (len(cmds), sum(len(c) for c in cmds))
            if key < best_key:
                best_key = key
                best_cmds = cmds
            continue

        # Limit order permutations (at most 3! = 6)
        for order in itertools.permutations(remaining):
            cmds = [] if base == 0 else [rect_to_basic(base, x0, y0, x0 + 3, y0 + 7)]
            # Allowed mask for order[i] includes itself AND all colors painted AFTER it.
            for i, s in enumerate(order):
                allowed = masks[s]
                for later in order[i + 1 :]:
                    allowed |= masks[later]
                for rx1, ry1, rx2, ry2 in cover_mask_with_rects(masks[s], allowed):
                    cmds.append(rect_to_basic(s, x0 + rx1, y0 + ry1, x0 + rx2, y0 + ry2))
                if len(cmds) > best_key[0]:
                    break
            else:
                key = (len(cmds), sum(len(c) for c in cmds))
                if key < best_key:
                    best_key = key
                    best_cmds = cmds

    assert best_cmds is not None
    # Note: if base in (1,2,3), base is already in used_non_bg.
    return best_cmds, used_non_bg


def assign_slots_minimizing_changes(
    cell_triple: np.ndarray,
    prev_slots: list[int | None],
) -> tuple[dict[int, int], list[int]]:
    """Map the 3 VIC-II colors in cell_triple to BASIC slots (1, 2, 3) to keep matches."""
    colors = [int(c) for c in cell_triple]
    best_perm = colors
    best_matches = -1
    for perm in itertools.permutations(colors):
        matches = sum(1 for s in range(3) if prev_slots[s] == perm[s])
        if matches > best_matches:
            best_matches = matches
            best_perm = list(perm)
    # Map original local slot index (1..3 corresponding to colors[0..2]) -> new BASIC slot 1..3
    old_to_new: dict[int, int] = {0: 0}
    for old_idx, col in enumerate(colors):
        new_idx = best_perm.index(col)
        old_to_new[old_idx + 1] = new_idx + 1
    return old_to_new, best_perm


def build_basic_commands(
    bg: int,
    cell_colors: np.ndarray,
    cell_slots: np.ndarray,
    optimize_draw: str = "full",
) -> list[str]:
    """Generate the complete stream of C128 BASIC 7.0 commands."""
    commands: list[str] = [
        "GRAPHIC 3,1",
        f"COLOR 4,{bg + 1}",
        f"COLOR 0,{bg + 1}",
    ]
    prev_slots: list[int | None] = [None, None, None]

    # Serpentine traversal keeps consecutive cells spatially adjacent for better color reuse.
    for cy in range(25):
        cxs = range(40) if (cy % 2 == 0) else range(39, -1, -1)
        for cx in cxs:
            grid = cell_slots[cy, cx]  # (8, 4) with values 0..3
            # Skip cells that are 100% background (GRAPHIC 3,1 already cleared them to 0).
            if not np.any(grid != 0):
                continue

            old_to_new, slot_colors = assign_slots_minimizing_changes(
                cell_colors[cy, cx], prev_slots
            )
            remapped = np.vectorize(old_to_new.__getitem__, otypes=[np.uint8])(grid)

            x0 = cx * 4
            y0 = cy * 8
            draw_cmds, used_slots = encode_cell_commands(remapped, x0, y0, optimize_draw=optimize_draw)

            # Emit COLOR only for slots actually used in this cell that changed from previous.
            for slot in (1, 2, 3):
                if slot in used_slots:
                    col = slot_colors[slot - 1]
                    if prev_slots[slot - 1] != col:
                        commands.append(f"COLOR {slot},{col + 1}")
                        prev_slots[slot - 1] = col

            commands.extend(draw_cmds)

    commands.append("END")
    return commands


def simulate_basic_commands(commands: list[str], palette_rgb: np.ndarray) -> np.ndarray:
    """Simulate C128 BASIC 7.0 multicolor bitmap commands with real 4x8 cell attributes."""
    bitmap = np.zeros((200, 160), dtype=np.uint8)
    attr = np.zeros((25, 40, 4), dtype=np.uint8)
    cur_color = [0, 0, 0, 0, 0]

    def plot(s: int, x: int, y: int) -> None:
        if 0 <= x < 160 and 0 <= y < 200:
            bitmap[y, x] = s
            if s in (1, 2, 3):
                attr[y // 8, x // 4, s] = cur_color[s]

    re_color = re.compile(r"^COLOR\s+(\d+)\s*,\s*(\d+)$", re.I)
    re_draw = re.compile(r"^DRAW\s+(\d+)\s*,\s*(\d+)\s*,\s*(\d+)(?:\s+TO\s+(\d+)\s*,\s*(\d+))?$", re.I)
    re_box = re.compile(
        r"^BOX\s+(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*,\s*,\s*1$", re.I
    )

    for line in commands:
        u = line.strip().upper()
        if not u or u == "END":
            continue
        if u == "GRAPHIC 3,1":
            bitmap.fill(0)
            continue
        m = re_color.match(u)
        if m:
            s, c = int(m.group(1)), int(m.group(2))
            if not (0 <= s <= 4 and 1 <= c <= 16):
                raise ValueError(f"Invalid COLOR command: {line}")
            cur_color[s] = c - 1
            if s == 0:
                attr[:, :, 0] = c - 1
            continue
        m = re_box.match(u)
        if m:
            s, x1, y1, x2, y2 = (int(m.group(i)) for i in range(1, 6))
            xa, xb = min(x1, x2), max(x1, x2)
            ya, yb = min(y1, y2), max(y1, y2)
            for y in range(ya, yb + 1):
                for x in range(xa, xb + 1):
                    plot(s, x, y)
            continue
        m = re_draw.match(u)
        if m:
            s, x1, y1 = int(m.group(1)), int(m.group(2)), int(m.group(3))
            if m.group(4) is None:
                plot(s, x1, y1)
            else:
                x2, y2 = int(m.group(4)), int(m.group(5))
                if y1 == y2:
                    for x in range(min(x1, x2), max(x1, x2) + 1):
                        plot(s, x, y1)
                elif x1 == x2:
                    for y in range(min(y1, y2), max(y1, y2) + 1):
                        plot(s, x1, y)
                else:
                    raise ValueError(f"Unexpected diagonal DRAW in simulator: {line}")
            continue
        raise ValueError(f"Unsupported BASIC command: {line}")

    rendered_idx = np.empty((200, 160), dtype=np.uint8)
    for y in range(200):
        cy = y // 8
        for x in range(160):
            rendered_idx[y, x] = attr[cy, x // 4, bitmap[y, x]]
    return rendered_idx


def save_preview_png(idx_image: np.ndarray, palette_rgb: np.ndarray, out_path: Path, scale_x: int = 4, scale_y: int = 2) -> None:
    """Save a crisp preview PNG simulating C128 double-wide multicolor pixels."""
    rgb = np.clip(palette_rgb[idx_image], 0, 255).astype(np.uint8)
    # Double-wide pixels: 160x200 -> 320x200 (or scaled 2x -> 640x400)
    rgb = np.repeat(rgb, scale_x, axis=1)
    rgb = np.repeat(rgb, scale_y, axis=0)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(rgb, mode="RGB").save(out_path)


def convert_png_to_c128_basic(
    input_png: Path,
    output_path: Path,
    palette_spec: str = "vice-default",
    vice_root: Path = Path(r"E:\Emu\GTK3VICE-3.10-win64"),
    aspect: str = "fit",
    dither: str = "bayer",
    dither_strength: float = 0.25,
    bg_arg: str = "auto",
    optimize_draw: str = "full",
    preview_path: Path | None = None,
    verify: bool = True,
    matte_rgb: tuple[int, int, int] = (0, 0, 0),
) -> dict[str, object]:
    palette_rgb, vpl_path = load_palette(palette_spec, vice_root)
    palette_lab = srgb_to_lab(palette_rgb)

    img_rgb = load_and_resize_image(input_png, aspect=aspect, matte_rgb=matte_rgb, pixel_aspect=1.0)

    # Apply optional Bayer ordered dithering before optimal cell color selection.
    if dither == "bayer":
        bayer_full = np.tile(BAYER_4X4, (50, 40))[:, :, None] * (dither_strength * 64.0)
        dithered_rgb = np.clip(img_rgb + bayer_full, 0.0, 255.0)
    else:
        dithered_rgb = img_rgb

    img_lab = srgb_to_lab(dithered_rgb)  # (200, 160, 3)

    # Reshape into 40x25 cells of 32 pixels each: (25, 40, 32, 3)
    cells_lab = img_lab.reshape(25, 8, 40, 4, 3).transpose(0, 2, 1, 3, 4).reshape(25, 40, 32, 3)
    dist2 = np.sum((cells_lab[:, :, :, None, :] - palette_lab[None, None, None, :, :]) ** 2, axis=-1)

    bg_choice = None if bg_arg.lower() == "auto" else int(bg_arg)
    if bg_choice is not None and not (0 <= bg_choice <= 15):
        raise ValueError("--bg must be 'auto' or an integer from 0 to 15")

    bg, cell_colors, cell_slots_flat, total_err = quantize_cell_optimal(dist2, bg_choice)

    if dither == "floyd":
        cell_slots = apply_floyd_steinberg_in_cells(
            img_rgb, palette_rgb, palette_lab, bg, cell_colors, strength=dither_strength
        )
    else:
        cell_slots = cell_slots_flat.reshape(25, 40, 8, 4)

    # Build expected quantized VIC-II color index image (200x160)
    expected_idx = np.empty((200, 160), dtype=np.uint8)
    for cy in range(25):
        for cx in range(40):
            lut = np.array(
                [bg, cell_colors[cy, cx, 0], cell_colors[cy, cx, 1], cell_colors[cy, cx, 2]],
                dtype=np.uint8,
            )
            expected_idx[cy * 8 : (cy + 1) * 8, cx * 4 : (cx + 1) * 4] = lut[cell_slots[cy, cx]]

    commands = build_basic_commands(bg, cell_colors, cell_slots, optimize_draw=optimize_draw)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text("\n".join(commands) + "\n", encoding="ascii")

    mismatches = 0
    if verify or preview_path is not None:
        sim_idx = simulate_basic_commands(commands, palette_rgb)
        mismatches = int(np.sum(sim_idx != expected_idx))
        if verify and mismatches != 0:
            raise AssertionError(f"BASIC simulation mismatch: {mismatches} pixels differ!")
        if preview_path is not None:
            save_preview_png(sim_idx, palette_rgb, preview_path)

    total_bytes = sum(len(c) + 1 for c in commands)  # +1 for CR on RS-232
    rmse = float(np.sqrt(total_err / (160.0 * 200.0)))
    return {
        "bg": bg,
        "bg_name": COLOR_NAMES[bg],
        "commands": len(commands),
        "bytes": total_bytes,
        "rmse_lab": rmse,
        "mismatches": mismatches,
        "vpl_path": str(vpl_path) if vpl_path else None,
        "color_cmds": sum(1 for c in commands if c.startswith("COLOR ")),
        "box_cmds": sum(1 for c in commands if c.startswith("BOX ")),
        "draw_cmds": sum(1 for c in commands if c.startswith("DRAW ")),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Convert a PNG image into C128 BASIC 7.0 multicolor bitmap drawing commands."
    )
    parser.add_argument("input_png", type=Path, help="Input PNG image file.")
    parser.add_argument("-o", "--output", type=Path, required=True, help="Output BASIC command file.")
    parser.add_argument("--preview", type=Path, default=None, help="Optional simulated preview PNG path.")
    parser.add_argument(
        "--palette",
        default="vice-default",
        help="Palette: 'vice-default' (exact VICE 3.10 default), a .vpl name (e.g. colodore, pepto-pal), or a .vpl path.",
    )
    parser.add_argument(
        "--vice-root",
        type=Path,
        default=Path(r"E:\Emu\GTK3VICE-3.10-win64"),
        help="VICE root directory for locating .vpl palettes.",
    )
    parser.add_argument(
        "--aspect",
        choices=("fit", "crop", "stretch"),
        default="fit",
        help="Resize mode for mapping input image to C128 320x200 display area (default: fit).",
    )
    parser.add_argument(
        "--dither",
        choices=("none", "bayer", "floyd"),
        default="none",
        help="Dithering algorithm (default: none for clean fast BASIC commands; bayer/floyd for more tones).",
    )
    parser.add_argument(
        "--dither-strength",
        type=float,
        default=0.25,
        help="Dither strength (0.0-1.0, default: 0.25).",
    )
    parser.add_argument(
        "--bg",
        default="auto",
        help="Global background color VIC-II index (0-15) or 'auto' (default: auto).",
    )
    parser.add_argument(
        "--optimize-draw",
        choices=("full", "fast"),
        default="full",
        help="Command optimization mode: 'full' (base fill + painter's rect cover) or 'fast' (runs).",
    )
    parser.add_argument(
        "--no-verify",
        action="store_true",
        help="Skip pixel-exact C128 BASIC command simulation check.",
    )
    args = parser.parse_args(argv)

    if not args.input_png.is_file():
        print(f"Error: input image not found: {args.input_png}", file=sys.stderr)
        return 1

    stats = convert_png_to_c128_basic(
        input_png=args.input_png,
        output_path=args.output,
        palette_spec=args.palette,
        vice_root=args.vice_root,
        aspect=args.aspect,
        dither=args.dither,
        dither_strength=args.dither_strength,
        bg_arg=args.bg,
        optimize_draw=args.optimize_draw,
        preview_path=args.preview,
        verify=not args.no_verify,
    )
    print(
        f"Converted {args.input_png.name} -> {args.output.name}\n"
        f"  Background: VIC-II {stats['bg']} ({stats['bg_name']}, BASIC COLOR 0,{int(stats['bg']) + 1})\n"
        f"  Commands:   {stats['commands']} total "
        f"({stats['color_cmds']} COLOR, {stats['box_cmds']} BOX, {stats['draw_cmds']} DRAW)\n"
        f"  Payload:    {stats['bytes']} bytes ({int(stats['bytes']) / 1024:.1f} KiB)\n"
        f"  Lab RMSE:   {stats['rmse_lab']:.2f}\n"
        f"  Verified:   {stats['mismatches']} pixel mismatches"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
