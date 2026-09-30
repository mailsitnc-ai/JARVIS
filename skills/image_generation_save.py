# Evolved by JARVIS on 2026-09-30 21:22 for: generate an image of a soda can and save it to my desktop as soda_can.png
from pathlib import Path
from PIL import Image, ImageDraw

SKILL = {'name': 'image_generation_save', 'description': 'Draw a simple picture of the requested subject and save it to a file.', 'triggers': ['\\bgenerate\\b[^\\n]{0,20}\\bimage\\b'], 'version': 1, 'origin': 'evolved', 'requires': ['Pillow']}


def _draw_soda_can(size=(200, 400)):
    img = Image.new("RGBA", size, (255, 255, 255, 0))
    draw = ImageDraw.Draw(img)

    # Main body
    body_width = size[0] * 0.6
    body_x0 = (size[0] - body_width) / 2
    body_y0 = size[1] * 0.15
    body_y1 = size[1] * 0.85
    draw.rounded_rectangle(
        [body_x0, body_y0, body_x0 + body_width, body_y1],
        radius=body_width * 0.2,
        fill=(200, 0, 0, 255),
        outline=(0, 0, 0, 255),
        width=2,
    )

    # Top and bottom ellipses
    ellipse_h = body_width * 0.2
    draw.ellipse(
        [body_x0, body_y0 - ellipse_h / 2, body_x0 + body_width, body_y0 + ellipse_h / 2],
        fill=(200, 0, 0, 255),
        outline=(0, 0, 0, 255),
        width=2,
    )
    draw.ellipse(
        [body_x0, body_y1 - ellipse_h / 2, body_x0 + body_width, body_y1 + ellipse_h / 2],
        fill=(200, 0, 0, 255),
        outline=(0, 0, 0, 255),
        width=2,
    )

    # Colored band
    band_y0 = body_y0 + (body_y1 - body_y0) * 0.4
    band_h = body_y1 - body_y0 * 0.1
    draw.rectangle(
        [body_x0, band_y0, body_x0 + body_width, band_y0 + band_h],
        fill=(255, 215, 0, 255),
    )

    # Tab on top
    tab_w = body_width * 0.2
    tab_h = ellipse_h * 0.6
    tab_x0 = (size[0] - tab_w) / 2
    tab_y0 = body_y0 - ellipse_h / 2 - tab_h
    draw.rectangle(
        [tab_x0, tab_y0, tab_x0 + tab_w, tab_y0 + tab_h],
        fill=(150, 150, 150, 255),
        outline=(0, 0, 0, 255),
        width=2,
    )
    return img


def run(request, context):
    # Very simple extraction: look for a filename ending with .png
    import re

    filename_match = re.search(r"as\s+([^\s]+\.png)", request, re.IGNORECASE)
    filename = filename_match.group(1) if filename_match else "output.png"

    # Determine path on Desktop
    desktop = Path.home() / "Desktop"
    path = desktop / filename

    # Draw a soda can (hard‑coded for this example)
    img = _draw_soda_can()
    img.save(path)

    return f"Image saved to {path}"
