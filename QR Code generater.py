"""
Personal Details QR Code & Profile Web Project (Zero External QR/Web Dependencies)
==================================================================================
A complete, realistic Python project that asks for:
  - Full Name
  - Age
  - Photo (upload via Web UI or file path in CLI)
  - Personal Details (Phone, Email, Address, Blood Group, Bio/Notes)

Features:
  1. Built-in ISO/IEC 18004 QR Code Generator (pure Python — works WITHOUT `pip install qrcode`).
  2. Built-in Web App (`http.server` — works WITHOUT `pip install flask`).
  3. Three real, scannable QR modes:
       - Live Profile Link (scanning on the same Wi-Fi opens a realistic profile page WITH the photo)
       - vCard Contact (scanning lets phones save the contact directly)
       - Readable Text (scanning displays all personal details offline)
  4. Embeds the uploaded photo cleanly in the center of the QR code (with high error correction).
  5. Generates both a downloadable QR Code PNG and a Digital ID Card PNG.
  6. Works on Desktop (Windows/macOS/Linux) and Android (Pydroid 3).

Run Web App (default):
    python personal_qr_project.py

Run Terminal / CLI Mode:
    python personal_qr_project.py --cli
"""

from __future__ import annotations

import base64
from email import policy
from email.parser import BytesParser
import html
import io
import json
import os
import re
import socket
import sys
import tempfile
import uuid
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from urllib.parse import urlparse

try:
    from PIL import Image, ImageDraw, ImageFont, ImageOps
except ImportError:
    print("Pillow is required to render PNG images. Install it with: pip install pillow")
    sys.exit(1)


# =============================================================================
# 1. PURE-PYTHON ISO/IEC 18004 QR CODE ENCODER (Versions 1-14, Byte Mode)
# =============================================================================

_GF_EXP = [0] * 512
_GF_LOG = [0] * 256
_x = 1
for _i in range(255):
    _GF_EXP[_i] = _x
    _GF_LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _GF_EXP[_i] = _GF_EXP[_i - 255]


def _gf_mul(a: int, b: int) -> int:
    if a == 0 or b == 0:
        return 0
    return _GF_EXP[_GF_LOG[a] + _GF_LOG[b]]


def _rs_generator_poly(degree: int) -> List[int]:
    poly = [1]
    for i in range(degree):
        next_poly = [0] * (len(poly) + 1)
        factor = _GF_EXP[i]
        for j, coeff in enumerate(poly):
            next_poly[j] ^= coeff
            next_poly[j + 1] ^= _gf_mul(coeff, factor)
        poly = next_poly
    return poly


def _rs_remainder(data: List[int], ec_len: int) -> List[int]:
    gen = _rs_generator_poly(ec_len)
    rem = [0] * ec_len
    for byte in data:
        factor = byte ^ rem[0]
        rem = rem[1:] + [0]
        if factor != 0:
            for i in range(ec_len):
                rem[i] ^= _gf_mul(gen[i + 1], factor)
    return rem


# (ec_codewords_per_block, group1_blocks, group1_data_cw, group2_blocks, group2_data_cw)
_EC_TABLE: Dict[str, Dict[int, Tuple[int, int, int, int, int]]] = {
    "M": {
        1: (10, 1, 16, 0, 0),
        2: (16, 1, 28, 0, 0),
        3: (26, 1, 44, 0, 0),
        4: (18, 2, 32, 0, 0),
        5: (24, 2, 43, 0, 0),
        6: (16, 4, 27, 0, 0),
        7: (18, 4, 31, 0, 0),
        8: (22, 2, 38, 2, 39),
        9: (22, 3, 36, 2, 37),
        10: (26, 4, 43, 1, 44),
        11: (30, 1, 50, 4, 51),
        12: (22, 6, 36, 2, 37),
        13: (22, 8, 37, 1, 38),
        14: (24, 4, 40, 5, 41),
    },
    "H": {
        1: (17, 1, 9, 0, 0),
        2: (28, 1, 16, 0, 0),
        3: (22, 2, 13, 0, 0),
        4: (16, 4, 9, 0, 0),
        5: (22, 2, 11, 2, 12),
        6: (28, 4, 15, 0, 0),
        7: (26, 4, 13, 1, 14),
        8: (26, 4, 14, 2, 15),
        9: (24, 4, 12, 4, 13),
        10: (28, 6, 15, 2, 16),
        11: (24, 3, 12, 8, 13),
        12: (28, 7, 14, 4, 15),
        13: (22, 12, 11, 4, 12),
        14: (24, 11, 12, 5, 13),
    },
}

_ALIGNMENT_CENTERS: Dict[int, List[int]] = {
    1: [],
    2: [6, 18],
    3: [6, 22],
    4: [6, 26],
    5: [6, 30],
    6: [6, 34],
    7: [6, 22, 38],
    8: [6, 24, 42],
    9: [6, 26, 46],
    10: [6, 28, 50],
    11: [6, 30, 54],
    12: [6, 32, 58],
    13: [6, 34, 62],
    14: [6, 26, 46, 66],
}

_FORMAT_EC_BITS = {"L": 1, "M": 0, "Q": 3, "H": 2}


def _total_data_codewords(version: int, level: str) -> int:
    _, g1_b, g1_d, g2_b, g2_d = _EC_TABLE[level][version]
    return g1_b * g1_d + g2_b * g2_d


def _choose_version(data_bytes: bytes, level: str) -> Tuple[int, str]:
    """Select the smallest QR version (1-14) that fits data_bytes at the chosen EC level."""
    n = len(data_bytes)
    for try_level in ([level, "M"] if level == "H" else [level]):
        for ver in range(1, 15):
            count_bits = 8 if ver <= 9 else 16
            needed_bits = 4 + count_bits + n * 8
            cap_bits = _total_data_codewords(ver, try_level) * 8
            if needed_bits <= cap_bits:
                return ver, try_level
    raise ValueError("Input details are too long for a single QR code (max ~450 characters).")


def _encode_data_codewords(data_bytes: bytes, version: int, level: str) -> List[int]:
    bits: List[int] = []

    def append_bits(val: int, length: int) -> None:
        for i in range(length - 1, -1, -1):
            bits.append((val >> i) & 1)

    # Byte mode indicator (0100)
    append_bits(0b0100, 4)
    append_bits(len(data_bytes), 8 if version <= 9 else 16)
    for b in data_bytes:
        append_bits(b, 8)

    cap_bits = _total_data_codewords(version, level) * 8
    terminator = min(4, cap_bits - len(bits))
    append_bits(0, terminator)

    while len(bits) % 8 != 0:
        bits.append(0)

    codewords = []
    for i in range(0, len(bits), 8):
        byte_val = 0
        for bit in bits[i : i + 8]:
            byte_val = (byte_val << 1) | bit
        codewords.append(byte_val)

    pad_bytes = [0xEC, 0x11]
    pad_idx = 0
    total_cw = cap_bits // 8
    while len(codewords) < total_cw:
        codewords.append(pad_bytes[pad_idx % 2])
        pad_idx += 1

    return codewords


def _interleave_blocks(data_cw: List[int], version: int, level: str) -> List[int]:
    ec_per_block, g1_b, g1_d, g2_b, g2_d = _EC_TABLE[level][version]
    data_blocks: List[List[int]] = []
    ec_blocks: List[List[int]] = []
    offset = 0

    for _ in range(g1_b):
        blk = data_cw[offset : offset + g1_d]
        offset += g1_d
        data_blocks.append(blk)
        ec_blocks.append(_rs_remainder(blk, ec_per_block))

    for _ in range(g2_b):
        blk = data_cw[offset : offset + g2_d]
        offset += g2_d
        data_blocks.append(blk)
        ec_blocks.append(_rs_remainder(blk, ec_per_block))

    result: List[int] = []
    max_data_len = max(len(b) for b in data_blocks)
    for i in range(max_data_len):
        for blk in data_blocks:
            if i < len(blk):
                result.append(blk[i])
    for i in range(ec_per_block):
        for ec in ec_blocks:
            result.append(ec[i])

    return result


def _format_bits(level: str, mask: int) -> int:
    data = (_FORMAT_EC_BITS[level] << 3) | mask
    rem = data
    for _ in range(10):
        rem = (rem << 1) ^ ((rem >> 9) * 0x537)
    bits = ((data << 10) | rem) ^ 0x5412
    return bits


def _version_bits(version: int) -> int:
    rem = version
    for _ in range(12):
        rem = (rem << 1) ^ ((rem >> 11) * 0x1F25)
    return (version << 12) | rem


def _mask_condition(mask: int, r: int, c: int) -> bool:
    if mask == 0:
        return (r + c) % 2 == 0
    if mask == 1:
        return r % 2 == 0
    if mask == 2:
        return c % 3 == 0
    if mask == 3:
        return (r + c) % 3 == 0
    if mask == 4:
        return ((r // 2) + (c // 3)) % 2 == 0
    if mask == 5:
        return ((r * c) % 2) + ((r * c) % 3) == 0
    if mask == 6:
        return (((r * c) % 2) + ((r * c) % 3)) % 2 == 0
    return (((r + c) % 2) + ((r * c) % 3)) % 2 == 0


def _penalty_score(grid: List[List[int]]) -> int:
    size = len(grid)
    score = 0

    # Rule 1: Adjacent modules in row/col in same color
    for r in range(size):
        run_len = 1
        for c in range(1, size):
            if grid[r][c] == grid[r][c - 1]:
                run_len += 1
            else:
                if run_len >= 5:
                    score += 3 + (run_len - 5)
                run_len = 1
        if run_len >= 5:
            score += 3 + (run_len - 5)

    for c in range(size):
        run_len = 1
        for r in range(1, size):
            if grid[r][c] == grid[r - 1][c]:
                run_len += 1
            else:
                if run_len >= 5:
                    score += 3 + (run_len - 5)
                run_len = 1
        if run_len >= 5:
            score += 3 + (run_len - 5)

    # Rule 2: 2x2 blocks of same color
    for r in range(size - 1):
        for c in range(size - 1):
            v = grid[r][c]
            if v == grid[r][c + 1] == grid[r + 1][c] == grid[r + 1][c + 1]:
                score += 3

    # Rule 3: Finder-like pattern 1011101 with 4 light modules on either side
    p1 = [1, 0, 1, 1, 1, 0, 1, 0, 0, 0, 0]
    p2 = [0, 0, 0, 0, 1, 0, 1, 1, 1, 0, 1]
    for r in range(size):
        row = grid[r]
        for c in range(size - 10):
            seg = row[c : c + 11]
            if seg == p1 or seg == p2:
                score += 40
    for c in range(size):
        col = [grid[r][c] for r in range(size)]
        for r in range(size - 10):
            seg = col[r : r + 11]
            if seg == p1 or seg == p2:
                score += 40

    # Rule 4: Dark/light balance
    dark = sum(sum(row) for row in grid)
    total = size * size
    k = abs((dark * 100 // total) - 50) // 5
    score += k * 10
    return score


def encode_qr_matrix(text: str, ec_level: str = "H") -> Tuple[List[List[int]], str]:
    """
    Encode text into a standards-compliant QR code boolean matrix (1=dark, 0=light).
    Returns (matrix, actual_ec_level).
    """
    data_bytes = text.encode("utf-8")
    version, actual_level = _choose_version(data_bytes, ec_level)
    size = 17 + 4 * version

    data_cw = _encode_data_codewords(data_bytes, version, actual_level)
    all_cw = _interleave_blocks(data_cw, version, actual_level)

    base = [[0] * size for _ in range(size)]
    is_func = [[False] * size for _ in range(size)]

    def set_func(r: int, c: int, val: int) -> None:
        if 0 <= r < size and 0 <= c < size:
            base[r][c] = val
            is_func[r][c] = True

    # Finder patterns + separators
    def draw_finder(top: int, left: int) -> None:
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                r, c = top + dr, left + dc
                if 0 <= r < size and 0 <= c < size:
                    in_outer = 0 <= dr <= 6 and 0 <= dc <= 6
                    on_border = dr in (0, 6) or dc in (0, 6)
                    in_center = 2 <= dr <= 4 and 2 <= dc <= 4
                    set_func(r, c, 1 if (in_outer and (on_border or in_center)) else 0)

    draw_finder(0, 0)
    draw_finder(0, size - 7)
    draw_finder(size - 7, 0)

    # Alignment patterns
    centers = _ALIGNMENT_CENTERS[version]
    for r_c in centers:
        for c_c in centers:
            if (r_c == 6 and c_c == 6) or (r_c == 6 and c_c == size - 7) or (r_c == size - 7 and c_c == 6):
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    val = 1 if (max(abs(dr), abs(dc)) != 1) else 0
                    set_func(r_c + dr, c_c + dc, val)

    # Timing patterns
    for i in range(8, size - 8):
        val = 1 if i % 2 == 0 else 0
        if not is_func[6][i]:
            set_func(6, i, val)
        if not is_func[i][6]:
            set_func(i, 6, val)

    # Dark module
    set_func(size - 8, 8, 1)

    # Reserve format info modules
    for i in range(9):
        if i != 6:
            is_func[8][i] = True
            is_func[i][8] = True
    for i in range(8):
        is_func[8][size - 1 - i] = True
        is_func[size - 1 - i][8] = True

    # Version info modules (version >= 7)
    if version >= 7:
        v_bits = _version_bits(version)
        for i in range(18):
            bit = (v_bits >> i) & 1
            a = size - 11 + (i % 3)
            b = i // 3
            set_func(a, b, bit)
            set_func(b, a, bit)

    # Place data bits in upward/downward zigzag
    bit_stream: List[int] = []
    for cw in all_cw:
        for b in range(7, -1, -1):
            bit_stream.append((cw >> b) & 1)

    bit_idx = 0
    col = size - 1
    upward = True
    while col > 0:
        if col == 6:
            col -= 1
        rows = range(size - 1, -1, -1) if upward else range(size)
        for r in rows:
            for dc in (0, -1):
                c = col + dc
                if not is_func[r][c]:
                    base[r][c] = bit_stream[bit_idx] if bit_idx < len(bit_stream) else 0
                    bit_idx += 1
        upward = not upward
        col -= 2

    # Evaluate all 8 masks and pick the lowest penalty
    best_grid: Optional[List[List[int]]] = None
    best_score = 10**9

    for mask in range(8):
        grid = [row[:] for row in base]
        for r in range(size):
            for c in range(size):
                if not is_func[r][c] and _mask_condition(mask, r, c):
                    grid[r][c] ^= 1

        # Write format bits
        f_bits = _format_bits(actual_level, mask)
        for i in range(6):
            grid[8][i] = (f_bits >> (14 - i)) & 1
        grid[8][7] = (f_bits >> 8) & 1
        grid[8][8] = (f_bits >> 7) & 1
        grid[7][8] = (f_bits >> 6) & 1
        for i in range(6):
            grid[5 - i][8] = (f_bits >> (5 - i)) & 1

        for i in range(8):
            grid[8][size - 1 - i] = (f_bits >> i) & 1
        for i in range(7):
            grid[size - 1 - i][8] = (f_bits >> (14 - i)) & 1

        score = _penalty_score(grid)
        if score < best_score:
            best_score = score
            best_grid = grid

    assert best_grid is not None
    return best_grid, actual_level


# =============================================================================
# 2. IMAGE RENDERING: QR CODE + CENTER PHOTO + DIGITAL ID CARD
# =============================================================================

def get_output_dir(folder_name: str = "qr_output") -> Path:
    """Return a writable directory compatible with Desktop and Android (Pydroid 3)."""
    candidates = [
        Path.cwd() / folder_name,
        Path("/storage/emulated/0/Download") / folder_name,
        Path.home() / folder_name,
        Path(tempfile.gettempdir()) / folder_name,
    ]
    for path in candidates:
        try:
            path.mkdir(parents=True, exist_ok=True)
            probe = path / ".write_probe"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink()
            return path
        except OSError:
            continue
    raise RuntimeError("Could not find a writable folder to save output images.")


def sanitize_filename(text: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_-]+", "_", text.strip()).strip("_")
    return cleaned.lower() or "personal_profile"


def load_font(size: int, bold: bool = False) -> ImageFont.ImageFont:
    candidates = (
        [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/system/fonts/Roboto-Bold.ttf",
            "C:/Windows/Fonts/arialbd.ttf",
            "/Library/Fonts/Arial Bold.ttf",
        ]
        if bold
        else [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/system/fonts/Roboto-Regular.ttf",
            "C:/Windows/Fonts/arial.ttf",
            "/Library/Fonts/Arial.ttf",
        ]
    )
    for path in candidates:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size)
            except OSError:
                continue
    return ImageFont.load_default()


def crop_circle_photo(photo_bytes: bytes, size: int, border: int = 8) -> Image.Image:
    """Crop an image to a circle with a crisp white border."""
    with Image.open(io.BytesIO(photo_bytes)) as img:
        img = ImageOps.exif_transpose(img).convert("RGBA")
        inner = max(size - 2 * border, 16)
        cropped = ImageOps.fit(img, (inner, inner), method=Image.Resampling.LANCZOS)

    mask = Image.new("L", (inner, inner), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, inner - 1, inner - 1), fill=255)

    canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    ImageDraw.Draw(canvas).ellipse((0, 0, size - 1, size - 1), fill=(255, 255, 255, 255))
    canvas.paste(cropped, (border, border), mask)
    return canvas


def render_qr_png(
    payload: str,
    photo_bytes: Optional[bytes] = None,
    box_size: int = 12,
    border_modules: int = 4,
    fill_color: str = "#0F172A",
) -> Image.Image:
    """Render a real, scannable QR code PNG with an optional center circular photo."""
    matrix, actual_level = encode_qr_matrix(payload, ec_level="H")
    n = len(matrix)
    img_size = (n + 2 * border_modules) * box_size

    qr_img = Image.new("RGBA", (img_size, img_size), (255, 255, 255, 255))
    draw = ImageDraw.Draw(qr_img)

    for r in range(n):
        for c in range(n):
            if matrix[r][c]:
                x0 = (c + border_modules) * box_size
                y0 = (r + border_modules) * box_size
                draw.rectangle((x0, y0, x0 + box_size - 1, y0 + box_size - 1), fill=fill_color)

    # Embed circular photo safely in the center (20% width for Level H, 14% for Level M)
    if photo_bytes:
        ratio = 0.20 if actual_level == "H" else 0.14
        logo_size = int(img_size * ratio)
        border_px = max(6, logo_size // 16)
        badge = crop_circle_photo(photo_bytes, logo_size, border=border_px)
        pos = ((img_size - logo_size) // 2, (img_size - logo_size) // 2)
        qr_img.alpha_composite(badge, dest=pos)

    return qr_img.convert("RGB")


def wrap_text(text: str, font: ImageFont.ImageFont, max_width: int, draw: ImageDraw.ImageDraw) -> List[str]:
    words = text.split()
    if not words:
        return []
    lines: List[str] = []
    cur = words[0]
    for w in words[1:]:
        cand = f"{cur} {w}"
        bbox = draw.textbbox((0, 0), cand, font=font)
        if bbox[2] - bbox[0] <= max_width:
            cur = cand
        else:
            lines.append(cur)
            cur = w
    lines.append(cur)
    return lines


def render_profile_card_png(
    details: Dict[str, str],
    qr_img: Image.Image,
    photo_bytes: Optional[bytes] = None,
) -> Image.Image:
    """Create a realistic Digital Profile ID Card PNG with photo, personal details, and QR code."""
    card_w, card_h = 980, 560
    card = Image.new("RGB", (card_w, card_h), "#F8FAFC")
    draw = ImageDraw.Draw(card)

    # Header band
    draw.rectangle((0, 0, card_w, 108), fill="#0F172A")
    draw.rectangle((0, 104, card_w, 110), fill="#2563EB")

    title_font = load_font(30, bold=True)
    sub_font = load_font(16, bold=False)
    name_font = load_font(28, bold=True)
    label_font = load_font(18, bold=True)
    value_font = load_font(18, bold=False)

    draw.text((36, 24), "DIGITAL PERSONAL ID CARD", fill="#FFFFFF", font=title_font)
    draw.text((36, 66), "Scan the QR code to view or save verified personal details", fill="#94A3B8", font=sub_font)

    # Photo or initials avatar
    avatar_size = 136
    ax, ay = 36, 136
    if photo_bytes:
        avatar = crop_circle_photo(photo_bytes, avatar_size, border=4)
        card.paste(avatar, (ax, ay), avatar)
    else:
        draw.ellipse((ax, ay, ax + avatar_size, ay + avatar_size), fill="#1E293B")
        initials = "".join(p[0].upper() for p in details["name"].split()[:2]) or "ID"
        init_font = load_font(44, bold=True)
        bbox = draw.textbbox((0, 0), initials, font=init_font)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        draw.text((ax + (avatar_size - tw) // 2, ay + (avatar_size - th) // 2 - 4), initials, fill="#FFFFFF", font=init_font)

    draw.text((196, 158), details["name"], fill="#0F172A", font=name_font)
    meta = [f"Age: {details['age']}"]
    if details.get("blood_group"):
        meta.append(f"Blood Group: {details['blood_group']}")
    draw.text((196, 202), "   |   ".join(meta), fill="#475569", font=value_font)

    draw.line((36, 294, 570, 294), fill="#CBD5E1", width=2)

    rows = [
        ("Phone", details.get("phone", "")),
        ("Email", details.get("email", "")),
        ("Address", details.get("address", "")),
        ("Details", details.get("notes", "")),
    ]
    y = 314
    for label, val in rows:
        if not val:
            continue
        draw.text((36, y), f"{label}:", fill="#0F172A", font=label_font)
        for line in wrap_text(val, value_font, 405, draw)[:2]:
            draw.text((138, y), line, fill="#334155", font=value_font)
            y += 26
        y += 8
        if y > card_h - 44:
            break

    # QR panel
    qr_size = 336
    qx, qy = 604, 144
    draw.rounded_rectangle(
        (qx - 14, qy - 14, qx + qr_size + 14, qy + qr_size + 46),
        radius=16,
        fill="#FFFFFF",
        outline="#CBD5E1",
        width=2,
    )
    qr_resized = qr_img.resize((qr_size, qr_size), Image.Resampling.NEAREST)
    card.paste(qr_resized, (qx, qy))
    draw.text((qx + 114, qy + qr_size + 12), "SCAN ME", fill="#0F172A", font=label_font)
    return card


def build_qr_payload(details: Dict[str, str], mode: str, profile_url: str = "") -> str:
    if mode == "profile_url" and profile_url:
        return profile_url

    if mode == "vcard":
        note_parts = [f"Age: {details['age']}"]
        if details.get("blood_group"):
            note_parts.append(f"Blood Group: {details['blood_group']}")
        if details.get("notes"):
            note_parts.append(details["notes"])
        lines = [
            "BEGIN:VCARD",
            "VERSION:3.0",
            f"FN:{details['name']}",
            f"N:;{details['name']};;;",
        ]
        if details.get("phone"):
            lines.append(f"TEL;TYPE=CELL:{details['phone']}")
        if details.get("email"):
            lines.append(f"EMAIL:{details['email']}")
        if details.get("address"):
            lines.append(f"ADR:;;{details['address']};;;;")
        lines.append(f"NOTE:{' | '.join(note_parts)}")
        lines.append("END:VCARD")
        return "\n".join(lines)

    lines = [f"Name: {details['name']}", f"Age: {details['age']}"]
    for label, key in [
        ("Phone", "phone"),
        ("Email", "email"),
        ("Address", "address"),
        ("Blood Group", "blood_group"),
        ("Details", "notes"),
    ]:
        if details.get(key):
            lines.append(f"{label}: {details[key]}")
    return "\n".join(lines)


# =============================================================================
# 3. BUILT-IN WEB APPLICATION (Zero Flask Dependency — Uses stdlib http.server)
# =============================================================================

PROFILES: Dict[str, Dict[str, object]] = {}


def get_lan_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"


def pil_to_base64_png(img: Image.Image) -> str:
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode("ascii")


INDEX_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Personal QR Code Generator</title>
  <style>
    * { box-sizing: border-box; font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif; }
    body { margin: 0; background: #0f172a; color: #0f172a; padding: 24px 16px; }
    .container { max-width: 980px; margin: 0 auto; background: #f8fafc; border-radius: 18px; overflow: hidden; box-shadow: 0 20px 50px rgba(0,0,0,0.35); }
    .header { background: linear-gradient(135deg, #0f172a, #1e3a8a); color: #fff; padding: 28px 32px; }
    .header h1 { margin: 0 0 6px; font-size: 1.7rem; }
    .header p { margin: 0; color: #cbd5e1; font-size: 0.95rem; }
    .grid { display: grid; grid-template-columns: 1fr 1fr; gap: 28px; padding: 28px 32px; }
    @media (max-width: 780px) { .grid { grid-template-columns: 1fr; padding: 20px; } }
    label { display: block; font-weight: 600; font-size: 0.9rem; margin: 12px 0 6px; color: #1e293b; }
    input, textarea, select {
      width: 100%; padding: 10px 12px; border: 1px solid #cbd5e1; border-radius: 10px;
      font-size: 0.95rem; background: #fff;
    }
    textarea { min-height: 76px; resize: vertical; }
    .row2 { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }
    button {
      margin-top: 18px; width: 100%; padding: 13px; border: none; border-radius: 10px;
      background: #2563eb; color: #fff; font-size: 1rem; font-weight: 700; cursor: pointer;
    }
    button:hover { background: #1d4ed8; }
    .preview-box {
      background: #fff; border: 1px solid #e2e8f0; border-radius: 14px; padding: 22px;
      display: flex; flex-direction: column; align-items: center; justify-content: center; text-align: center;
    }
    .preview-box img { max-width: 100%; border-radius: 10px; margin: 10px 0; border: 1px solid #e2e8f0; }
    .actions { display: flex; gap: 10px; flex-wrap: wrap; justify-content: center; margin-top: 12px; }
    .btn-link {
      text-decoration: none; padding: 10px 14px; border-radius: 8px; font-weight: 600; font-size: 0.9rem;
      background: #0f172a; color: #fff;
    }
    .btn-link.secondary { background: #e2e8f0; color: #0f172a; }
    .hint { font-size: 0.85rem; color: #64748b; margin-top: 8px; }
  </style>
</head>
<body>
  <div class="container">
    <div class="header">
      <h1>Personal Details QR Code Generator</h1>
      <p>Enter your name, age, photo, and personal details to generate a real, scannable QR code and Digital ID card.</p>
    </div>
    <div class="grid">
      <form method="POST" action="/generate" enctype="multipart/form-data">
        <div class="row2">
          <div>
            <label for="name">Full Name *</label>
            <input id="name" name="name" required placeholder="e.g. Nithish Kumar" />
          </div>
          <div>
            <label for="age">Age *</label>
            <input id="age" name="age" type="number" min="1" max="130" required placeholder="e.g. 22" />
          </div>
        </div>
        <div class="row2">
          <div>
            <label for="phone">Phone Number</label>
            <input id="phone" name="phone" placeholder="+91 98765 43210" />
          </div>
          <div>
            <label for="blood_group">Blood Group</label>
            <input id="blood_group" name="blood_group" placeholder="e.g. O+" />
          </div>
        </div>
        <label for="email">Email Address</label>
        <input id="email" name="email" type="email" placeholder="name@example.com" />

        <label for="address">Address / City</label>
        <input id="address" name="address" placeholder="City, State" />

        <label for="notes">Other Personal Details / Bio</label>
        <textarea id="notes" name="notes" placeholder="Role, emergency contact, hobbies, or short bio..."></textarea>

        <label for="photo">Upload Photo (optional — embedded in QR &amp; ID Card)</label>
        <input id="photo" name="photo" type="file" accept="image/*" />

        <label for="mode">QR Code Scan Behavior</label>
        <select id="mode" name="mode">
          <option value="text">Readable Personal Details (works offline anywhere)</option>
          <option value="vcard">vCard Contact (save directly to phone contacts)</option>
          <option value="profile_url">Live Profile Page Link (shows photo + details on same Wi-Fi)</option>
        </select>

        <button type="submit">Generate Real QR Code</button>
      </form>

      <div class="preview-box">
        __RESULT_HTML__
      </div>
    </div>
  </div>
</body>
</html>
"""


def render_profile_page(record: Dict[str, object]) -> str:
    details: Dict[str, str] = record["details"]  # type: ignore[assignment]
    photo_b64: Optional[str] = record.get("photo_b64")  # type: ignore[assignment]
    avatar_html = (
        f'<img class="avatar" src="data:image/png;base64,{photo_b64}" alt="Profile Photo" />'
        if photo_b64
        else '<div class="avatar placeholder">ID</div>'
    )
    fields_html = ""
    for label, key in [
        ("Age", "age"),
        ("Blood Group", "blood_group"),
        ("Phone", "phone"),
        ("Email", "email"),
        ("Address", "address"),
        ("Personal Details", "notes"),
    ]:
        val = details.get(key, "")
        if val:
            fields_html += f'<div class="field"><span>{label}</span><strong>{html.escape(val)}</strong></div>'

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{html.escape(details['name'])} - Personal Profile</title>
  <style>
    body {{ margin:0; background:#0f172a; font-family:system-ui,-apple-system,sans-serif; padding:24px 16px; }}
    .card {{ max-width:440px; margin:0 auto; background:#fff; border-radius:20px; overflow:hidden; box-shadow:0 20px 50px rgba(0,0,0,0.4); }}
    .top {{ background:linear-gradient(135deg,#0f172a,#2563eb); padding:32px 20px 24px; text-align:center; color:#fff; }}
    .avatar {{ width:124px; height:124px; border-radius:50%; object-fit:cover; border:4px solid #fff; margin:0 auto 12px; display:block; }}
    .avatar.placeholder {{ display:flex; align-items:center; justify-content:center; background:#1e293b; font-size:2rem; font-weight:700; }}
    h1 {{ margin:0; font-size:1.5rem; }}
    .body {{ padding:20px 24px 28px; }}
    .field {{ display:flex; justify-content:space-between; gap:12px; padding:11px 0; border-bottom:1px solid #e2e8f0; }}
    .field span {{ color:#64748b; font-size:0.9rem; }}
    .field strong {{ color:#0f172a; text-align:right; font-size:0.95rem; }}
  </style>
</head>
<body>
  <div class="card">
    <div class="top">
      {avatar_html}
      <h1>{html.escape(details['name'])}</h1>
    </div>
    <div class="body">{fields_html}</div>
  </div>
</body>
</html>"""


class QRAppHandler(BaseHTTPRequestHandler):
    output_dir: Path = Path(".")
    server_host: str = "127.0.0.1"
    server_port: int = 8000

    def log_message(self, format: str, *args: object) -> None:
        return  # Keep terminal output clean

    def _send_html(self, content: str, status: int = HTTPStatus.OK) -> None:
        encoded = content.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def _send_png(self, data: bytes, filename: str) -> None:
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "image/png")
        self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/":
            placeholder = (
                "<h3>Your QR Code Will Appear Here</h3>"
                "<p class='hint'>Fill out the form on the left and click <b>Generate Real QR Code</b>.</p>"
            )
            self._send_html(INDEX_HTML.replace("__RESULT_HTML__", placeholder))
            return

        if parsed.path.startswith("/profile/"):
            pid = parsed.path.split("/profile/", 1)[1].strip("/")
            record = PROFILES.get(pid)
            if not record:
                self._send_html("<h2>Profile not found</h2>", status=HTTPStatus.NOT_FOUND)
                return
            self._send_html(render_profile_page(record))
            return

        if parsed.path.startswith("/download/qr/"):
            pid = parsed.path.split("/download/qr/", 1)[1].strip("/")
            record = PROFILES.get(pid)
            if record:
                self._send_png(record["qr_bytes"], f"{record['slug']}_qr.png")  # type: ignore[arg-type]
                return

        if parsed.path.startswith("/download/card/"):
            pid = parsed.path.split("/download/card/", 1)[1].strip("/")
            record = PROFILES.get(pid)
            if record:
                self._send_png(record["card_bytes"], f"{record['slug']}_id_card.png")  # type: ignore[arg-type]
                return

        self._send_html("<h2>404 Not Found</h2>", status=HTTPStatus.NOT_FOUND)

    def do_POST(self) -> None:
        if self.path != "/generate":
            self._send_html("<h2>404 Not Found</h2>", status=HTTPStatus.NOT_FOUND)
            return

        content_length = int(self.headers.get("Content-Length", "0") or "0")
        content_type = self.headers.get("Content-Type", "")
        raw_body = self.rfile.read(content_length)

        fields: Dict[str, str] = {}
        photo_bytes: Optional[bytes] = None
        header_bytes = f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode("utf-8")
        msg = BytesParser(policy=policy.default).parsebytes(header_bytes + raw_body)
        if msg.is_multipart():
            for part in msg.iter_parts():
                field_name = part.get_param("name", header="content-disposition")
                if not field_name:
                    continue
                filename = part.get_filename()
                payload_data = part.get_payload(decode=True) or b""
                if field_name == "photo" and filename and payload_data:
                    photo_bytes = payload_data
                else:
                    fields[field_name] = payload_data.decode("utf-8", errors="replace").strip()

        details = {
            "name": fields.get("name", ""),
            "age": fields.get("age", ""),
            "phone": fields.get("phone", ""),
            "email": fields.get("email", ""),
            "address": fields.get("address", ""),
            "blood_group": fields.get("blood_group", ""),
            "notes": fields.get("notes", ""),
        }
        mode = fields.get("mode", "text") or "text"

        pid = uuid.uuid4().hex[:10]
        slug = sanitize_filename(details["name"])
        profile_url = f"http://{self.server_host}:{self.server_port}/profile/{pid}"
        payload = build_qr_payload(details, mode=mode, profile_url=profile_url)

        try:
            qr_img = render_qr_png(payload, photo_bytes=photo_bytes)
            card_img = render_profile_card_png(details, qr_img, photo_bytes=photo_bytes)
        except Exception as exc:
            err_html = f"<h3 style='color:#dc2626'>Error: {html.escape(str(exc))}</h3>"
            self._send_html(INDEX_HTML.replace("__RESULT_HTML__", err_html), status=HTTPStatus.BAD_REQUEST)
            return

        # Save PNG files to disk as well
        qr_path = self.output_dir / f"{slug}_qr.png"
        card_path = self.output_dir / f"{slug}_id_card.png"
        qr_img.save(qr_path)
        card_img.save(card_path)

        qr_buf, card_buf = io.BytesIO(), io.BytesIO()
        qr_img.save(qr_buf, format="PNG")
        card_img.save(card_buf, format="PNG")

        photo_b64 = None
        if photo_bytes:
            with Image.open(io.BytesIO(photo_bytes)) as im:
                im = ImageOps.exif_transpose(im).convert("RGB")
                im.thumbnail((400, 400))
                photo_b64 = pil_to_base64_png(im)

        PROFILES[pid] = {
            "slug": slug,
            "details": details,
            "photo_b64": photo_b64,
            "qr_bytes": qr_buf.getvalue(),
            "card_bytes": card_buf.getvalue(),
        }

        qr_b64 = base64.b64encode(qr_buf.getvalue()).decode("ascii")
        card_b64 = base64.b64encode(card_buf.getvalue()).decode("ascii")

        result_html = f"""
            <h3 style="margin:0 0 6px;">Generated QR Code</h3>
            <img src="data:image/png;base64,{qr_b64}" alt="Generated QR Code" style="max-width:260px;" />
            <div class="actions">
              <a class="btn-link" href="/download/qr/{pid}">Download QR PNG</a>
              <a class="btn-link secondary" href="/download/card/{pid}">Download ID Card</a>
              <a class="btn-link secondary" href="/profile/{pid}" target="_blank">Open Profile Page</a>
            </div>
            <h4 style="margin:18px 0 6px;">Digital ID Card Preview</h4>
            <img src="data:image/png;base64,{card_b64}" alt="Digital ID Card" />
            <p class="hint">Saved to: <code>{html.escape(str(self.output_dir))}</code></p>
        """
        self._send_html(INDEX_HTML.replace("__RESULT_HTML__", result_html))


# =============================================================================
# 4. TERMINAL / CLI MODE + ENTRYPOINT
# =============================================================================

def run_cli() -> None:
    print("\n=== Personal Details QR Code Generator (CLI Mode) ===\n")
    name = ""
    while not name:
        name = input("Full Name: ").strip()
    age = ""
    while not (age.isdigit() and 1 <= int(age) <= 130):
        age = input("Age: ").strip()

    details = {
        "name": name,
        "age": age,
        "phone": input("Phone Number (optional): ").strip(),
        "email": input("Email Address (optional): ").strip(),
        "address": input("Address / City (optional): ").strip(),
        "blood_group": input("Blood Group (optional): ").strip(),
        "notes": input("Other Personal Details / Bio (optional): ").strip(),
    }

    photo_bytes: Optional[bytes] = None
    raw_photo = input("Photo file path (press Enter to skip): ").strip().strip('"').strip("'")
    if raw_photo:
        p = Path(raw_photo).expanduser()
        if p.is_file():
            photo_bytes = p.read_bytes()
        else:
            print(f"  Photo not found at {p}; continuing without photo.")

    mode_choice = input("Format — [1] Readable Text  [2] vCard Contact (default 1): ").strip()
    mode = "vcard" if mode_choice == "2" else "text"

    payload = build_qr_payload(details, mode=mode)
    out_dir = get_output_dir()
    slug = sanitize_filename(details["name"])

    qr_img = render_qr_png(payload, photo_bytes=photo_bytes)
    card_img = render_profile_card_png(details, qr_img, photo_bytes=photo_bytes)

    qr_file = out_dir / f"{slug}_qr.png"
    card_file = out_dir / f"{slug}_id_card.png"
    qr_img.save(qr_file)
    card_img.save(card_file)

    print("\nReal QR code generated successfully!")
    print(f"  QR Code     : {qr_file}")
    print(f"  ID Card PNG : {card_file}")


def run_web_app(port: int = 8000) -> None:
    out_dir = get_output_dir()
    lan_ip = get_lan_ip()
    QRAppHandler.output_dir = out_dir
    QRAppHandler.server_host = lan_ip
    QRAppHandler.server_port = port

    server = ThreadingHTTPServer(("0.0.0.0", port), QRAppHandler)
    local_url = f"http://127.0.0.1:{port}"
    lan_url = f"http://{lan_ip}:{port}"
    print("\n=== Personal QR Code Generator Web App ===")
    print(f"  Open on this device : {local_url}")
    print(f"  Same Wi-Fi devices  : {lan_url}")
    print(f"  Output folder       : {out_dir}")
    print("  Press Ctrl+C to stop.\n")

    try:
        webbrowser.open(local_url)
    except Exception:
        pass

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nServer stopped.")
    finally:
        server.server_close()


if __name__ == "__main__":
    if "--cli" in sys.argv:
        run_cli()
    else:
        run_web_app()
