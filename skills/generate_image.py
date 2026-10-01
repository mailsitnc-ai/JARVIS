# Evolved by JARVIS on 2026-10-01 11:07 for: write a soda can image, save it to the desktop as soda_can.png and open it
from PIL import Image, ImageDraw

SKILL = {'name': 'generate_image', 'description': 'Create a simple graphic, save it, and open it on macOS.', 'triggers': ['\\bwrite\\b[^\\n]*\\bimage\\b'], 'version': 1, 'origin': 'evolved', 'requires': ['Pillow']}


def _parse_path(request: str) -> str:
    # Look for a path ending with .png, .jpg, .jpeg, .gif
    import re
    m = re.search(r"([^\s]+?\.(?:png|jpg|jpeg|gif))", request, re.IGNORECASE)
    return m.group(1) if m else ""


def run(request, context):
    path = _parse_path(request)
    if not path:
        return "I couldn't find a file name to save the image. Please specify a path ending with .png, .jpg, .jpeg or .gif."

    # Create a simple soda‑can‑like graphic
    img = Image.new("RGB", (200, 400), "white")
    draw = ImageDraw.Draw(img)

    # Draw the can body
    draw.rectangle([50, 50, 150, 350], fill="#d0d0d0", outline="black")
    # Draw the top rim
    draw.ellipse([50, 30, 150, 70], fill="#c0c0c0", outline="black")
    # Draw the bottom rim
    draw.ellipse([50, 330, 150, 370], fill="#c0c0c0", outline="black")
    # Add a simple label stripe
    draw.rectangle([60, 150, 140, 250], fill="#ff6666", outline="black")

    # Save to bytes
    from io import BytesIO
    buf = BytesIO()
    img.save(buf, format="PNG")
    data = buf.getvalue()

    # Write the image file
    context["actions"].write_bytes(path, data)

    # Open the image file
    context["actions"].open_app(path)

    return f"Created a simple soda‑can image and saved it to '{path}'. The file has been opened."
