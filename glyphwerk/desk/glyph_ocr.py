"""Exact pixel matching for native GBA dialogue and integer-scaled screenshots."""

import re
from collections import Counter, defaultdict

from glyphwerk.codec.pcs import PCS_BYTE_TO_CHAR
from glyphwerk.desk import content, textedit


def font_data(rom):
    for glyph, width in ((0x1FF300, 0x207300), (0x1FF370, 0x207370)):
        widths = rom[width:width + 256]
        tiles = rom[glyph:glyph + 256 * 64]
        if len(tiles) == 256 * 64 and len(widths) == 256 and sum(2 <= v <= 10 for v in widths) > 150:
            return tiles, widths
    raise ValueError("Keine erkannte FireRed-Dialogschrift in der geladenen ROM.")


def glyph_pixel(tiles, code, x, y):
    offset = code * 64 + ((y >> 3) * 2 + (x >> 3)) * 16 + (y & 7) * 2
    byte = tiles[offset + (1 if (x & 7) < 4 else 0)]
    return (byte >> (6 - 2 * (x & 3))) & 3


def templates(tiles, widths, metals):
    patterns = defaultdict(set)
    for code, char in PCS_BYTE_TO_CHAR.items():
        width = widths[code]
        if char.isspace() or not 1 <= width <= 16:
            continue
        columns = tuple(sum(1 << y for y in range(16) if glyph_pixel(tiles, code, x, y) in metals)
                        for x in range(width))
        if any(columns):
            patterns[columns].add(char)
    by_head = defaultdict(dict)
    for pattern, chars in patterns.items():
        by_head[pattern[0]][pattern] = next(iter(chars)) if len(chars) == 1 else "�"
    return by_head


def native_pixels(width, height, rgba):
    scale = width // 240
    if not 1 <= scale <= 4 or (width, height) != (240 * scale, 160 * scale) or len(rgba) != width * height * 4:
        raise ValueError("PNG muss 240 × 160 Pixel oder eine ganzzahlige 2×–4×-Skalierung haben.")
    rows = []
    for y in range(160):
        row = []
        for x in range(240):
            offset = (y * scale * width + x * scale) * 4
            color = rgba[offset:offset + 3]
            for sy in range(scale):
                for sx in range(scale):
                    start = offset + (sy * width + sx) * 4
                    if rgba[start:start + 3] != color:
                        raise ValueError("Bildskalierung ist geglättet. Bitte ein natives oder pixelgenau skaliertes PNG verwenden.")
            row.append(color)
        rows.append(row)
    return scale, rows


def band_text(columns, patterns, space):
    size = len(columns)
    best = [(0, "", size)] * (size + 1)
    for x in range(size - 1, -1, -1):
        matches = [(0, "", x)]
        for glyph, char in patterns.get(columns[x], {}).items():
            end = x + len(glyph)
            if tuple(columns[x:end]) == glyph:
                score, rest, stop = best[end]
                matches.append((score + sum(c.bit_count() for c in glyph), char + rest, max(end, stop)))
        end = x + space
        if end <= size and not any(columns[x:end]) and best[end][0]:
            score, rest, stop = best[end]
            matches.append((score, " " + rest, stop))
        best[x] = max(matches, key=lambda match: (match[0], -match[1].count("�"), -len(match[1])))
    start = max(range(size), key=lambda x: (best[x][0], -best[x][1].count("�"), -len(best[x][1])))
    score, text, end = best[start]
    return score, text.strip(), start, end


def find_texts(rom, entries, lines):
    def normalized(text):
        return " ".join(re.sub(r"\[#(?:FC|FD|F7|F8|F9)[A-Fa-f0-9]+\]", "",
                               textedit.to_plain(text)).casefold().split())

    needle = normalized(" ".join(lines))
    if len(needle) < 4 or "�" in needle:
        return []
    matches = []
    for entry in entries:
        text = content.text_of(rom, entry["adr"], entry["ende"])[0]
        if needle in normalized(text):
            matches.append(f"{entry['adr']:07X}")
    return matches[:30]


def read_dialog(rom, entries, rgba, width, height, region=(6, 112, 234, 158)):
    scale, rows = native_pixels(width, height, rgba)
    tiles, widths = font_data(rom)
    left, top, right, bottom = region
    if not (0 <= left < right <= 240 and 0 <= top <= bottom - 16 < 145):
        raise ValueError("Ungültiger Suchbereich.")
    histogram = Counter(color for row in rows[top:bottom] for color in row[left:right])
    colors = [color for color, count in histogram.most_common(9) if count >= 5]
    candidates = []
    for metals in ({1}, {2}):
        patterns = templates(tiles, widths, metals)
        for color in colors:
            for y in range(top, bottom - 15):
                columns = [sum(1 << dy for dy in range(16) if rows[y + dy][x] == color)
                           for x in range(left, right)]
                score, text, start, end = band_text(columns, patterns, max(1, widths[0]))
                if len(text) >= 3 and sum(ch.isalnum() for ch in text) >= 3:
                    candidates.append((score, text, left + start, y, left + end))
    chosen = []
    for score, text, x, y, end in sorted(candidates, reverse=True):
        if all(abs(y - previous["y"]) >= 11 for previous in chosen):
            chosen.append({"text": text, "x": x, "y": y, "end": end, "ink": score})
    chosen.sort(key=lambda hit: hit["y"])
    lines = [hit["text"] for hit in chosen]
    addresses = find_texts(rom, entries, lines)
    match = "dialogue" if addresses else "line"
    if not addresses:
        addresses = sorted({addr for line in lines for addr in find_texts(rom, entries, [line])})
    return {"scale": scale, "text": "\n".join(lines), "lines": chosen, "addresses": addresses[:30],
            "match": match if addresses else None}
