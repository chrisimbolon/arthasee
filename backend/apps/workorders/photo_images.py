# =============================================================================
# === backend/apps/workorders/photo_images.py ===
# =============================================================================
"""
Work Order photos — the image pipeline (13 Dec 2026). Pillow only, no
Django, so it can be tested on its own.

Chris: "Uploaded photos must be very light when rendered in the
browser... it doesn't matter if they have to be reduced in size, the
important thing is, the photo quality is maintained."

What every upload becomes (the original is NOT kept):
  * full  — WebP, longest side at most 1600 px, quality 80
            (~150–250 KB for a phone photo; sharp enough to read a part
            number or see a scratch on a laptop screen)
  * thumb — WebP, longest side at most 400 px, quality 72 (~15–30 KB);
            every grid shows only these.
Along the way:
  * the photo is turned upright using its EXIF orientation, then ALL
    metadata is dropped (EXIF, GPS location, camera serial) — only the
    colour profile is kept, so colours don't shift;
  * transparent PNG/WebP gets a white background;
  * JPEGs are decoded at reduced size straight away (Pillow "draft"),
    so a 50-megapixel phone photo never needs ~150 MB of memory;
  * refused with a clear message: not an image, an unsupported format
    (e.g. HEIC that the phone didn't convert), a broken file, or an
    image too large to decode safely (decompression-bomb guard).
The phone already shrinks photos before sending (frontend
lib/imageResize.ts), so this mostly re-encodes ~300 KB JPEGs — the
limits here are the safety net for anything that skips that step.
"""
import io
import warnings
from dataclasses import dataclass

from PIL import Image, ImageOps

FULL_EDGE = 1600
THUMB_EDGE = 400
FULL_QUALITY = 80
THUMB_QUALITY = 72
MAX_UPLOAD_BYTES = 15 * 1024 * 1024
# Pixels we are willing to decode. JPEG gets a higher ceiling because it
# is decoded at 1/2–1/8 scale via draft(), so memory stays small.
MAX_PIXELS_JPEG = 170_000_000   # Pillow itself refuses > ~179 MP outright
MAX_PIXELS_OTHER = 40_000_000
ALLOWED_FORMATS = {"JPEG", "MPO", "PNG", "WEBP"}

MSG_TOO_BIG = "Ukuran file foto lebih dari 15 MB."
MSG_NOT_IMAGE = "File ini bukan foto yang bisa dibaca (gunakan JPG, PNG atau WebP)."
MSG_FORMAT = "Format foto tidak didukung (gunakan JPG, PNG atau WebP)."
MSG_PIXELS = "Resolusi foto terlalu besar untuk diproses."
MSG_BROKEN = "File foto rusak atau tidak lengkap. Coba ambil ulang fotonya."


class PhotoRejected(ValueError):
    """Message is safe to show the person who uploaded."""


@dataclass
class ProcessedPhoto:
    full: bytes
    thumb: bytes
    width: int
    height: int


def _flatten(img: Image.Image) -> Image.Image:
    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        rgba = img.convert("RGBA")
        bg = Image.new("RGB", rgba.size, (255, 255, 255))
        bg.paste(rgba, mask=rgba.getchannel("A"))
        return bg
    return img.convert("RGB") if img.mode != "RGB" else img


def _encode(img: Image.Image, quality: int, icc) -> bytes:
    out = io.BytesIO()
    kwargs = {"quality": quality, "method": 4}
    if icc:
        kwargs["icc_profile"] = icc
    img.save(out, "WEBP", **kwargs)
    return out.getvalue()


def process_photo(fileobj, size_bytes=None) -> ProcessedPhoto:
    """
    fileobj: anything Pillow can read (an UploadedFile, BytesIO...).
    size_bytes: the upload's size if known (checked before decoding).
    """
    if size_bytes is not None and size_bytes > MAX_UPLOAD_BYTES:
        raise PhotoRejected(MSG_TOO_BIG)
    try:
        # Pillow's own size warning is silenced: our limits below decide
        # (JPEG may be bigger because it is decoded at reduced size).
        # Its hard DecompressionBombError still applies.
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", Image.DecompressionBombWarning)
            img = Image.open(fileobj)
            fmt = img.format
    except Image.DecompressionBombError:
        raise PhotoRejected(MSG_PIXELS)
    except Exception:
        raise PhotoRejected(MSG_NOT_IMAGE)

    if fmt not in ALLOWED_FORMATS:
        raise PhotoRejected(MSG_FORMAT)
    w, h = img.size
    limit = MAX_PIXELS_JPEG if fmt in ("JPEG", "MPO") else MAX_PIXELS_OTHER
    if w * h > limit:
        raise PhotoRejected(MSG_PIXELS)

    icc = img.info.get("icc_profile")
    try:
        if fmt in ("JPEG", "MPO"):
            # Decode at the smallest scale still >= 1600 px on both sides
            # of the box (Pillow picks it); EXIF is still read after this.
            img.draft("RGB", (FULL_EDGE, FULL_EDGE))
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", Image.DecompressionBombWarning)
            img.load()
        img = ImageOps.exif_transpose(img)
        img = _flatten(img)
    except PhotoRejected:
        raise
    except Image.DecompressionBombError:
        raise PhotoRejected(MSG_PIXELS)
    except Exception:
        raise PhotoRejected(MSG_BROKEN)

    full = img.copy()
    full.thumbnail((FULL_EDGE, FULL_EDGE), Image.LANCZOS)
    thumb = full.copy()
    thumb.thumbnail((THUMB_EDGE, THUMB_EDGE), Image.LANCZOS)
    return ProcessedPhoto(
        full=_encode(full, FULL_QUALITY, icc),
        thumb=_encode(thumb, THUMB_QUALITY, icc),
        width=full.width,
        height=full.height,
    )
