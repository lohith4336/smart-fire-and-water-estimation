"""Check that an attachment can be opened. Incident assessment is done by station staff."""

import os
import warnings
from pathlib import Path

from PIL import Image, ImageOps, UnidentifiedImageError
from pillow_heif import register_heif_opener

register_heif_opener(thumbnails=False)

MAX_IMAGE_BYTES = 15 * 1024 * 1024
MAX_VIDEO_BYTES = 40 * 1024 * 1024
MAX_IMAGE_PIXELS = 24_000_000
MAX_VIDEO_PIXELS = 4096 * 2160

# Set decoder limits before OpenCV loads its video backend.
os.environ.setdefault("OPENCV_IO_MAX_IMAGE_PIXELS", str(MAX_VIDEO_PIXELS))
os.environ.setdefault("OPENCV_FFMPEG_CAPTURE_OPTIONS", "protocol_whitelist;file,pipe")
import cv2

IMAGE_FORMATS = {"JPEG", "PNG", "WEBP", "GIF", "HEIF"}
VIDEO_FORMATS = {
    ".mp4": "video/mp4", ".mov": "video/quicktime",
    ".webm": "video/webm", ".avi": "video/x-msvideo",
}


class InvalidMedia(ValueError):
    pass


def inspect_image(path, normalized_path=None):
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(path) as image:
                if image.format not in IMAGE_FORMATS:
                    raise InvalidMedia("Use a JPEG, PNG, WebP, HEIC, HEIF or GIF image.")
                if image.width * image.height > MAX_IMAGE_PIXELS:
                    raise InvalidMedia("Images must be 24 megapixels or smaller.")
                oriented = ImageOps.exif_transpose(image)
                oriented.load()
                width, height = oriented.size
                if normalized_path:
                    oriented.thumbnail((2560, 2560))
                    clean = oriented.convert("RGB")
                    clean.info.clear()
                    clean.save(normalized_path, format="JPEG", quality=87)
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError,
            Image.DecompressionBombWarning, Image.DecompressionBombError) as exc:
        if isinstance(exc, InvalidMedia):
            raise
        raise InvalidMedia("This image could not be opened.") from exc

    return {"media_type": "image", "width": width, "height": height}


def inspect_video(path, extension):
    if extension not in VIDEO_FORMATS:
        raise InvalidMedia("Use an MP4, WebM, MOV, or AVI video.")
    with Path(path).open("rb") as file:
        header = file.read(32)
    if extension == ".webm":
        valid = header.startswith(b"\x1a\x45\xdf\xa3")
    elif extension == ".avi":
        valid = header.startswith(b"RIFF") and header[8:12] == b"AVI "
    else:
        valid = header[4:8] == b"ftyp"
    if not valid:
        raise InvalidMedia("The video format does not match its file extension.")

    try:
        capture = cv2.VideoCapture(str(path), cv2.CAP_FFMPEG)
        try:
            if not capture.isOpened():
                raise InvalidMedia("This video could not be opened.")
            width = int(capture.get(cv2.CAP_PROP_FRAME_WIDTH))
            height = int(capture.get(cv2.CAP_PROP_FRAME_HEIGHT))
            if not 0 < width * height <= MAX_VIDEO_PIXELS:
                raise InvalidMedia("Use a video up to 4K resolution.")
            ok, frame = capture.read()
            if not ok or frame is None:
                raise InvalidMedia("No video frame could be read.")
        finally:
            capture.release()
    except (cv2.error, OverflowError, ValueError) as exc:
        if isinstance(exc, InvalidMedia):
            raise
        raise InvalidMedia("This video could not be read.") from exc

    return {"media_type": "video", "width": width, "height": height}
