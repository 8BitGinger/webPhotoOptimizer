import argparse
import importlib.util
import io
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections import namedtuple

from PIL import Image, ImageOps, ImageSequence
from tqdm import tqdm

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_INPUT = os.path.join(BASE_DIR, 'input_folder')
DEFAULT_OUTPUT = os.path.join(BASE_DIR, 'output_folder')

IMAGE_EXTS = ('.png', '.jpg', '.jpeg', '.jfif', '.tif', '.tiff', '.webp', '.bmp', '.gif', '.ico', '.svg')
VIDEO_EXTS = ('.mp4', '.mov', '.mkv', '.avi', '.webm', '.m4v', '.mpg', '.mpeg', '.ts', '.mts', '.m2ts', '.vob', '.wmv', '.flv', '.mxf')

IMAGE_FORMATS = {
    
    'png': 'PNG',
    'jpg': 'JPEG',
    'webp': 'WEBP',
    'tiff': 'TIFF',
    'bmp': 'BMP',
    'gif': 'GIF',
    'ico': 'ICO',
}
ICO_SIZES = (16, 24, 32, 48, 64, 128, 256)  # icon sizes stored in each .ico; 256 is the format's maximum
VIDEO_FORMATS = ('mp4', 'webm', 'mov', 'mkv', 'gif')
AUDIO_EXTS = ('.mp3', '.wav', '.flac', '.m4a', '.aac', '.ogg', '.oga', '.opus', '.wma',
              '.aif', '.aiff', '.alac', '.amr', '.ape', '.wv')
AUDIO_FORMATS = ('mp3', 'm4a', 'opus', 'flac')
LOSSY_AUDIO_FORMATS = ('mp3', 'm4a', 'opus')
ANIMATED_FORMATS = ('GIF', 'WEBP', 'PNG')  # image formats Pillow can save with multiple frames
FRAME_EXTS = ('.png', '.jpg', '.jpeg', '.tif', '.tiff', '.webp', '.bmp')  # still images usable as sequence frames
DEFAULT_FPS = 24
GIF_MAX_FPS = 50  # GIF delays are in 1/100 s, and browsers slow anything faster than 50 fps down to 10 fps

LOSSLESS = 'lossless'  # special quality value: no added compression loss
FIXED_QUALITY_FORMATS = ('png', 'tiff', 'bmp', 'gif', 'ico', 'flac')  # the quality setting has no effect


# ---------- helpers ----------

def parse_ratio(text):
    """'16:9' -> (16, 9). Empty/'original' -> None."""
    if not text or text.lower() in ('original', 'none'):
        return None
    m = re.fullmatch(r'\s*(\d+(?:\.\d+)?)\s*[:/x]\s*(\d+(?:\.\d+)?)\s*', text)
    if not m or float(m.group(1)) <= 0 or float(m.group(2)) <= 0:
        raise ValueError(f"Invalid ratio '{text}' (use e.g. 16:9, 1:1, 4:5)")
    return float(m.group(1)), float(m.group(2))


def parse_size(text):
    """'1920x1080' -> (1920, 1080). Empty/'original' -> None."""
    if not text or text.lower() in ('original', 'none'):
        return None
    m = re.fullmatch(r'\s*(\d+)\s*[x*]\s*(\d+)\s*', text.lower())
    if not m or int(m.group(1)) <= 0 or int(m.group(2)) <= 0:
        raise ValueError(f"Invalid size '{text}' (use e.g. 1920x1080)")
    return int(m.group(1)), int(m.group(2))


def parse_fps(text):
    """'24' -> 24.0, '29.97' -> 29.97 frames per second."""
    try:
        value = float(str(text).strip())
    except ValueError:
        value = 0
    if not 0 < value <= 240:
        raise ValueError(f"Invalid frame rate '{text}' (use e.g. 24, 30 or 12.5; up to 240)")
    return value


def parse_time(text):
    """'1:01' -> 61.0, '1:02:03' -> 3723.0, '90' or '90.5' -> seconds. Empty -> None."""
    if text is None or not str(text).strip():
        return None
    m = re.fullmatch(r'(?:(?:(\d+):)?(\d+):)?(\d+(?:\.\d+)?)', str(text).strip())
    if not m:
        raise ValueError(f"Invalid time '{text}' (use e.g. 0:30, 1:01, 1:02:03 or plain seconds)")
    hours, minutes, seconds = m.groups()
    return int(hours or 0) * 3600 + int(minutes or 0) * 60 + float(seconds)


def parse_trim(start_text, end_text):
    """Turn start/end times into (start, end) seconds, either of which may be None. Both empty -> None."""
    start, end = parse_time(start_text), parse_time(end_text)
    if not start:  # blank or 0 means from the beginning
        start = None
    if start is None and end is None:
        return None
    if end is not None and end <= (start or 0):
        raise ValueError("The end time must be after the start time")
    return start, end


def format_time(seconds):
    minutes, secs = divmod(round(seconds, 1), 60)
    hours, minutes = divmod(int(minutes), 60)
    text = f"{secs:04.1f}".removesuffix('.0')
    return f"{hours}:{minutes:02d}:{text}" if hours else f"{minutes}:{text}"


def resolve_trim(trim, duration):
    """Return (start, length, clip_duration) for ffmpeg. start/length are None when not cutting;
    clip_duration is the length of what will be written, for progress (None if unknown)."""
    start, end = trim or (None, None)
    if duration:
        if start and start >= duration:
            raise RuntimeError(f"Cut start {format_time(start)} is past the end of the video ({format_time(duration)})")
        if end and end >= duration:
            end = None  # a cut past the end just means "to the end"
    length = end - (start or 0) if end else None
    clip = length or (duration - (start or 0) if duration else None)
    return start, length, clip


def find_ffmpeg():
    exe = shutil.which('ffmpeg')
    if exe:
        return exe
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except ImportError:
        return None


class Cancelled(Exception):
    """Raised when a running ffmpeg job was stopped on request."""


FFMPEG_PROGRESS_LINE = re.compile(r'^[a-z_0-9:]+=')  # key=value lines from ffmpeg's -progress output


def run_ffmpeg(cmd, duration=None, watch=None):
    """Run ffmpeg capturing its output. Without a console (pythonw) Windows would open a window per call,
    and a closed stdin keeps ffmpeg from waiting on keyboard input.

    With watch, ffmpeg's progress is read as it runs: watch(fraction) is called about twice a second
    (fraction is 0-1 of duration seconds, or None if the length is unknown) and returns True to
    stop ffmpeg, which raises Cancelled.
    """
    flags = subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0
    if not watch:
        return subprocess.run(cmd, capture_output=True, text=True, errors='replace', stdin=subprocess.DEVNULL,
                              creationflags=flags)

    cmd = cmd[:1] + ['-progress', 'pipe:1', '-nostats'] + cmd[1:]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                            text=True, errors='replace', creationflags=flags)
    fraction, errors = None, []
    for line in proc.stdout:
        line = line.strip()
        m = re.match(r'out_time_us=(\d+)', line)
        if m and duration:
            fraction = min(1.0, int(m.group(1)) / 1e6 / duration)
        elif line == 'progress=continue' or line == 'progress=end':
            if watch(fraction):
                proc.kill()
                proc.wait()
                raise Cancelled()
        elif line and not FFMPEG_PROGRESS_LINE.match(line):  # anything else is an error message
            errors.append(line)
    proc.wait()
    return subprocess.CompletedProcess(cmd, proc.returncode, '', '\n'.join(errors))


def is_animated(path):
    try:
        with Image.open(path) as img:
            return getattr(img, 'is_animated', False)
    except OSError:
        return False


def collect_files(input_folder, media):
    if media in ('image', 'audio'):
        exts = IMAGE_EXTS if media == 'image' else AUDIO_EXTS
        return sorted(f for f in os.listdir(input_folder) if f.lower().endswith(exts))
    # Animated GIFs are short silent videos, so the video pipeline accepts them too
    return sorted(f for f in os.listdir(input_folder)
                  if f.lower().endswith(VIDEO_EXTS)
                  or (f.lower().endswith('.gif') and is_animated(os.path.join(input_folder, f))))


class Sequence(namedtuple('Sequence', 'name ext frames label')):
    """Numbered still images that are converted together as one video.

    name is the output's base name, ext tells clashing outputs apart (see assign_output_names),
    frames are paths relative to the input folder in playing order, and label is how messages show it.
    """


FRAME_NUMBER = re.compile(r'^(.*?)(\d+)$')  # 'render_0042' -> ('render_', '0042')


def natural_key(name):
    """Sort key that puts 'frame2' before 'frame10'."""
    return [int(part) if part.isdigit() else part.lower() for part in re.split(r'(\d+)', name)]


def find_sequences(input_folder, output_folder=None):
    """Find image sequences to turn into videos:

    - loose files in input_folder whose names differ only in a trailing number, e.g.
      'shot_1920x1080_00000.png', 'shot_1920x1080_00001.png' (named 'shot_1920x1080'). Earlier numbers
      in the name are part of the sequence's name; gaps in the numbering are fine.
    - each subfolder holding two or more images, named after the folder (frames in natural order).

    A sequence needs at least two frames of the same file type.
    """
    groups = {}
    for f in os.listdir(input_folder):
        stem, ext = os.path.splitext(f)
        m = FRAME_NUMBER.match(stem)
        if m and ext.lower() in FRAME_EXTS and os.path.isfile(os.path.join(input_folder, f)):
            groups.setdefault((m.group(1).lower(), ext.lower()), []).append((int(m.group(2)), f))

    sequences = []
    for (_, ext), numbered in groups.items():
        if len(numbered) < 2:
            continue
        numbered.sort()
        frames = [f for _, f in numbered]
        prefix, first = FRAME_NUMBER.match(os.path.splitext(frames[0])[0]).groups()
        last = FRAME_NUMBER.match(os.path.splitext(frames[-1])[0]).group(2)
        name = prefix.rstrip(' ._-') or 'sequence'
        sequences.append(Sequence(name, ext.lstrip('.'), frames, f"{prefix}[{first}-{last}]{ext}"))

    for d in os.listdir(input_folder):
        sub = os.path.join(input_folder, d)
        if d.startswith('.') or not os.path.isdir(sub) or (output_folder and same_folder(sub, output_folder)):
            continue
        frames = sorted((f for f in os.listdir(sub)
                         if f.lower().endswith(FRAME_EXTS) and os.path.isfile(os.path.join(sub, f))),
                        key=natural_key)
        if len(frames) >= 2:
            sequences.append(Sequence(d, 'frames', [os.path.join(d, f) for f in frames], f"folder '{d}'"))
    return sorted(sequences, key=lambda s: natural_key(s.name))


def sequence_alpha(paths):
    """probe()'s alpha for an image sequence: [] when the first, middle or last frame has see-through
    pixels, else None. Renders are often saved as RGBA with every pixel solid; those count as opaque."""
    for path in dict.fromkeys((paths[0], paths[len(paths) // 2], paths[-1])):
        try:
            with Image.open(path) as im:
                if (im.mode in ('RGBA', 'LA', 'PA') or 'transparency' in im.info) \
                        and im.convert('RGBA').getchannel('A').getextrema()[0] < 255:
                    return []
        except OSError:
            pass
    return None


# ---------- images ----------

def center_crop(img, ratio):
    rw, rh = ratio
    w, h = img.size
    target = rw / rh
    if w / h > target:  # too wide
        new_w = round(h * target)
        left = (w - new_w) // 2
        return img.crop((left, 0, left + new_w, h))
    new_h = round(w / target)
    top = (h - new_h) // 2
    return img.crop((0, top, w, top + new_h))


# Flips and quarter turns from the visual crop editor, applied in the order they were made
ORIENT_OPS = {
    'flip_h': Image.Transpose.FLIP_LEFT_RIGHT,
    'flip_v': Image.Transpose.FLIP_TOP_BOTTOM,
    'rotate_cw': Image.Transpose.ROTATE_270,
    'rotate_ccw': Image.Transpose.ROTATE_90,
}


def orient(img, ops):
    for op in ops:
        img = img.transpose(ORIENT_OPS[op])
    return img


def crop_rotation(angle):
    """(cos, sin) that turn a vector in the cropped output into one in the source image, for a
    tilt of `angle` degrees clockwise. Shared with the crop editor so its preview matches."""
    t = math.radians(-angle)
    return math.cos(t), math.sin(t)


def apply_crop(img, crop):
    """Apply a crop made in the visual crop editor.

    crop = {'ops': flips/turns (see ORIENT_OPS), 'angle': tilt in degrees clockwise,
            'cx', 'cy', 'cw', 'ch': centre and size of the crop as fractions of the oriented image}.
    Fractions keep it valid at any resolution (e.g. an SVG rendered larger than its preview).
    """
    img = orient(img, crop.get('ops', ()))
    w, h = img.size
    cx, cy = crop['cx'] * w, crop['cy'] * h
    ow = min(w, max(1, round(crop['cw'] * w)))
    oh = min(h, max(1, round(crop['ch'] * h)))
    angle = crop.get('angle', 0)
    if not angle:  # a plain crop is exact and keeps every pixel untouched
        left = min(max(round(cx - ow / 2), 0), w - ow)
        top = min(max(round(cy - oh / 2), 0), h - oh)
        return img.crop((left, top, left + ow, top + oh))
    cos, sin = crop_rotation(angle)
    data = (cos, -sin, cx - ow / 2 * cos + oh / 2 * sin,
            sin, cos, cy - ow / 2 * sin - oh / 2 * cos)
    return img.transform((ow, oh), Image.Transform.AFFINE, data, Image.Resampling.BICUBIC)


def fit(img, ratio, size, crop=None):
    if crop:
        img = apply_crop(img, crop)
    elif ratio:
        img = center_crop(img, ratio)
    if size:
        img.thumbnail(size, Image.Resampling.LANCZOS)
    return img


def make_icon_square(img):
    """Icons are square and at most 256px: shrink to fit, then centre on a transparent square."""
    img = img.convert('RGBA')
    img.thumbnail((ICO_SIZES[-1], ICO_SIZES[-1]), Image.Resampling.LANCZOS)
    side = max(img.size)
    if img.width == img.height:
        return img
    canvas = Image.new('RGBA', (side, side), (0, 0, 0, 0))
    canvas.paste(img, ((side - img.width) // 2, (side - img.height) // 2))
    return canvas


SHAPES = ('rounded', 'circle', 'hexagon', 'diamond', 'star', 'heart')
MASK_SUPERSAMPLE = 4        # draw masks this much larger, then shrink: smooth, anti-aliased edges
MASK_MAX_SIDE = 8000        # ...but never draw one bigger than this, to keep memory in check


def star_points(points=5, inner=0.5):
    """Corners of a star in a unit box (0..1 on both axes), pointing up.
    points: how many tips; inner: radius of the inner corners as a fraction of the tips' radius."""
    # TODO(human): return the 2 * points (x, y) corners, alternating tip / inner corner
    raise NotImplementedError


def heart_points(steps=200):
    """Outline of the classic parametric heart, scaled to fill a unit box."""
    pts = [(16 * math.sin(t) ** 3, -(13 * math.cos(t) - 5 * math.cos(2 * t) - 2 * math.cos(3 * t) - math.cos(4 * t)))
           for t in (2 * math.pi * i / steps for i in range(steps))]
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return [((x - min(xs)) / (max(xs) - min(xs)), (y - min(ys)) / (max(ys) - min(ys))) for x, y in pts]


# Polygon shapes in a unit box; they stretch to the image, so crop to 1:1 for a regular shape
SHAPE_POLYGONS = {
    'hexagon': lambda: [(0.5 + 0.5 * math.cos(math.radians(a)), 0.5 + 0.5 * math.sin(math.radians(a)))
                        for a in range(-90, 270, 60)],  # flat sides left and right, a point on top
    'diamond': lambda: [(0.5, 0), (1, 0.5), (0.5, 1), (0, 0.5)],
    'star': star_points,
    'heart': heart_points,
}


def shape_mask(size, shape, radius=10):
    """An 'L' mask the size of the image: 255 inside the shape, 0 outside, smooth in between.
    radius is for 'rounded': the corner radius as a percentage of the shorter side (50 = fully round ends)."""
    from PIL import ImageDraw
    w, h = size
    k = max(1, min(MASK_SUPERSAMPLE, MASK_MAX_SIDE // max(w, h)))
    big = Image.new('L', (w * k, h * k), 0)
    draw = ImageDraw.Draw(big)
    box = (0, 0, w * k - 1, h * k - 1)
    if shape == 'rounded':
        draw.rounded_rectangle(box, radius=min(w, h) * k * min(max(radius, 0), 50) / 100, fill=255)
    elif shape == 'circle':
        draw.ellipse(box, fill=255)
    else:
        draw.polygon([(x * (w * k - 1), y * (h * k - 1)) for x, y in SHAPE_POLYGONS[shape]()], fill=255)
    return big.resize((w, h), Image.Resampling.LANCZOS) if k > 1 else big


def apply_shape(img, shape, radius=10):
    """Cut an RGBA image to a shape; whatever was already transparent stays transparent."""
    from PIL import ImageChops
    img = img.convert('RGBA')
    img.putalpha(ImageChops.multiply(img.getchannel('A'), shape_mask(img.size, shape, radius)))
    return img


BG_MODEL = 'u2net'  # general-purpose model; rembg downloads it (~170 MB) on first use
_bg_session = None


def have_rembg():
    return importlib.util.find_spec('rembg') is not None


def remove_background(img):
    """Cut the subject out of a PIL image; the background becomes transparent."""
    global _bg_session
    # Under pythonw (no console) sys.stdout/stderr are None, and rembg's model download
    # progress bar crashes with "'NoneType' object has no attribute 'write'".
    for name in ('stdout', 'stderr'):
        if getattr(sys, name) is None:
            setattr(sys, name, open(os.devnull, 'w'))
    from rembg import new_session, remove
    if _bg_session is None:  # loading the model is slow, so do it once per run
        _bg_session = new_session(BG_MODEL)
    return remove(img, session=_bg_session).convert('RGBA')


def convert_animation(img, dst, pil_format, ratio, size, quality, crop=None, shape=None, radius=10):
    """Crop/resize (and shape) every frame of an animated image and save it as an animation."""
    frames, durations = [], []
    for frame in ImageSequence.Iterator(img):
        durations.append(frame.info.get('duration', 100))
        frame = fit(frame.convert('RGBA'), ratio, size, crop)
        frames.append(apply_shape(frame, shape, radius) if shape else frame)

    save_args = {'save_all': True, 'append_images': frames[1:], 'duration': durations,
                 'loop': img.info.get('loop', 0)}
    if pil_format == 'GIF':
        save_args.update(optimize=True, disposal=2)  # frames are already full composited images
    elif pil_format == 'WEBP':
        if quality == LOSSLESS:
            save_args.update(lossless=True, quality=100, method=6)
        else:
            save_args.update(quality=quality, method=6)
    frames[0].save(dst, pil_format, **save_args)


SVG_MAX_SIDE = 8192  # cap on the rendered size, so a huge target can't exhaust memory


def open_svg(src, ratio, size, crop=None):
    """Render an SVG to a PIL image. Vectors have no fixed pixel size, so render at the size needed
    to cover the requested box (sharp, rather than upscaled later); without a size use its own."""
    try:
        import resvg_py
    except ImportError as e:
        raise RuntimeError('SVG input needs the resvg-py package. Install it with: pip install resvg-py') from e

    def render(zoom):
        return Image.open(io.BytesIO(bytes(resvg_py.svg_to_bytes(svg_path=src, zoom=zoom)))).convert('RGBA')

    img = render(1)
    scale = 1.0
    if size:
        w, h = img.size
        if crop:  # the crop is only part of the image, so render big enough for that part to fill the box
            if sum(op.startswith('rotate') for op in crop.get('ops', ())) % 2:
                w, h = h, w
            w, h = w * crop['cw'], h * crop['ch']
        scale = max(size[0] / w, size[1] / h)
    scale = min(scale, SVG_MAX_SIDE / max(img.size))
    return img if abs(scale - 1) < 0.01 else render(scale)


def convert_image(src, dst, fmt, ratio=None, size=None, quality=80, keep_metadata=False, remove_bg=False,
                  crop=None, shape=None, radius=10):
    """Returns True if an animation was flattened to its first frame.
    crop, from the visual crop editor (see apply_crop), replaces the centre crop to ratio.
    shape (one of SHAPES) cuts the picture to that shape; radius is the 'rounded' corner size in %."""
    pil_format = IMAGE_FORMATS[fmt]
    lossless = quality == LOSSLESS
    is_svg = src.lower().endswith('.svg')
    with (open_svg(src, ratio, size, crop) if is_svg else Image.open(src)) as img:
        animated = getattr(img, 'is_animated', False)
        if animated and pil_format in ANIMATED_FORMATS:
            convert_animation(img, dst, pil_format, ratio, size, quality, crop, shape, radius)
            return False

        img = ImageOps.exif_transpose(img)  # respect camera rotation before cropping

        # Grab metadata before converting. The colour profile is always kept (dropping it
        # shifts colours) unless the source is CMYK, since that profile would be wrong on RGB.
        exif = img.getexif().tobytes() if keep_metadata else None
        icc = img.info.get('icc_profile') if img.mode != 'CMYK' else None

        if img.mode in ('RGBA', 'LA', 'P'):
            img = img.convert('RGBA')
        else:
            img = img.convert('RGB')

        img = fit(img, ratio, size, crop)
        if remove_bg:  # after resizing: faster, and the model works at low resolution anyway
            img = remove_background(img)
        if shape:  # last, so the shape is drawn at the final pixel size
            img = apply_shape(img, shape, radius)

        # Formats without alpha support: flatten onto white
        if pil_format in ('JPEG', 'BMP') and img.mode == 'RGBA':
            background = Image.new('RGB', img.size, (255, 255, 255))
            background.paste(img, mask=img.getchannel('A'))
            img = background

        save_args = {}
        if pil_format == 'JPEG':
            if lossless:  # JPEG can't be lossless; use its best setting with full colour detail
                save_args = {'quality': 100, 'subsampling': 0}
            else:
                save_args = {'quality': quality}
            save_args.update(optimize=True, progressive=True)
        elif pil_format == 'WEBP':
            if lossless:  # in lossless mode 'quality' is compression effort, not fidelity
                save_args = {'lossless': True, 'quality': 100, 'method': 6}
            else:
                save_args = {'quality': quality, 'method': 6}
        elif pil_format == 'PNG':
            save_args = {'optimize': True}
        elif pil_format == 'TIFF':
            save_args = {'compression': 'tiff_adobe_deflate'}
        elif pil_format == 'ICO':
            img = make_icon_square(img)
            sizes = [(s, s) for s in ICO_SIZES if s <= img.width] or [img.size]
            save_args = {'sizes': sizes}

        if pil_format in ('JPEG', 'WEBP', 'PNG', 'TIFF'):
            if exif:
                save_args['exif'] = exif
            if icc:
                save_args['icc_profile'] = icc

        img.save(dst, pil_format, **save_args)
    return animated


# ---------- videos ----------

DEINTERLACE_MODES = ('auto', 'on', 'off')


def is_interlaced(ffmpeg, src, start=None, length=None, samples=6, frames=120):
    """Run ffmpeg's idet filter on a few short stretches spread across the video (or the cut part of it)
    and report whether most frames that show motion are interlaced.

    Sampling only the opening would miss interlacing behind a black, title or still intro: frames
    without motion show no combing, so idet can't tell and calls them undetermined."""
    start = start or 0
    if length and length > samples * frames / 25:
        points = [start + length * (i + 0.5) / samples for i in range(samples)]
    else:  # short or unknown length: one pass from the start
        points, frames = [start], frames * samples
    tff = bff = progressive = 0
    for point in points:
        cmd = [ffmpeg, '-hide_banner', '-nostats'] + (['-ss', f'{point:.3f}'] if point else []) + [
               '-i', src, '-map', '0:v:0', '-vf', 'idet', '-frames:v', str(frames), '-an', '-f', 'null', '-']
        # ffmpeg may print several summaries (e.g. after a filter reinit); the last one is the real total
        matches = re.findall(r'Multi frame detection:\s*TFF:\s*(\d+)\s*BFF:\s*(\d+)\s*Progressive:\s*(\d+)',
                             run_ffmpeg(cmd).stderr)
        if matches:
            t, b, p = map(int, matches[-1])
            tff, bff, progressive = tff + t, bff + b, progressive + p
    # Be conservative: detail-heavy progressive footage can produce false TFF/BFF hits, but those
    # scatter across both field orders, while real interlacing keeps one order throughout
    return max(tff, bff) > 2 * (progressive + min(tff, bff))


def build_video_filter(ratio, size, interlaced, fmt, gif_fps=15, deinterlace='auto'):
    filters = []

    # De-interlace (bwdif): with 'auto', always process frames flagged as interlaced, and every frame
    # if detection found interlacing (often unflagged); 'on' processes every frame; 'off' none.
    if deinterlace != 'off':
        filters.append(f"bwdif=mode=send_frame:deint={'all' if interlaced else 'interlaced'}")

    if ratio:
        rw, rh = ratio
        filters.append(
            f"crop='trunc(min(iw,ih*{rw}/{rh})/2)*2':'trunc(min(ih,iw*{rh}/{rw})/2)*2'"
        )
    if size:
        w, h = size
        # Fit inside the box, never upscale, keep dimensions even for the encoder
        filters.append(
            f"scale='min({w},iw)':'min({h},ih)':force_original_aspect_ratio=decrease"
            ":force_divisible_by=2:flags=lanczos"
        )
    elif fmt != 'gif':
        # yuv420p encoders need even dimensions; GIF sources are often odd-sized
        filters.append("scale='trunc(iw/2)*2':'trunc(ih/2)*2'")
    filters.append('setsar=1')

    if fmt == 'gif':
        filters.append(f'fps={gif_fps:g}')
        return ','.join(filters) + ',split[a][b];[a]palettegen[p];[b][p]paletteuse'
    return ','.join(filters)


# Pixel formats with an alpha channel, as ffmpeg names them in its stream info
ALPHA_PIX_FMT = re.compile(r'\b(yuva\w*|rgba\w*|bgra\w*|argb|abgr|gbrap\w*|ya8|ya16\w*)\b')

# Video types that can hold transparency (MP4 can't)
ALPHA_VIDEO_FORMATS = ('webm', 'mov', 'mkv', 'gif')


def probe(ffmpeg, src):
    """Return (duration in seconds or None, whether the file has an audio stream, alpha).

    alpha is None for opaque video, otherwise the extra input options ffmpeg needs to decode the
    transparency: VP8/VP9 keep it in a side channel that only the libvpx decoders read.
    """
    stderr = run_ffmpeg([ffmpeg, '-hide_banner', '-i', src]).stderr
    m = re.search(r'Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)', stderr)
    duration = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3)) if m else None
    audio_present = re.search(r'Stream #\d+:\d+.*?: Audio:', stderr) is not None

    alpha = None
    video = re.search(r'Stream #\d+:\d+.*?: Video: (\w+)(.*)', stderr)
    if video:
        codec, details = video.groups()
        if codec in ('vp8', 'vp9'):
            if re.search(r'alpha_mode\s*:\s*1', stderr):
                alpha = ['-c:v', 'libvpx' if codec == 'vp8' else 'libvpx-vp9']
        elif codec == 'gif':
            # ffmpeg reports every GIF as bgra, so ask Pillow whether it really has transparent pixels
            try:
                with Image.open(src) as im:
                    alpha = [] if 'transparency' in im.info else None
            except Exception:
                alpha = []
        elif ALPHA_PIX_FMT.search(details):
            alpha = []
    return duration or None, audio_present, alpha


def convert_video(ffmpeg, src, dst, fmt, ratio=None, size=None, quality=80, keep_metadata=False,
                  strip_audio=False, duration=None, watch=None, trim=None, alpha=None, keep_alpha=True,
                  sequence_fps=None, deinterlace='auto'):
    """deinterlace: 'auto' detects interlacing, 'on' de-interlaces every frame, 'off' never does.
    Returns True if every frame was de-interlaced.

    alpha: probe()'s alpha for the source (None = opaque). With keep_alpha the transparency is kept
    when fmt can hold it (MP4 can't); otherwise transparent areas are flattened onto black.

    With sequence_fps, src is an ffmpeg concat list of still frames (see convert_sequence) played at
    that many frames per second."""
    lossless = quality == LOSSLESS
    keep = alpha is not None and keep_alpha and fmt in ALPHA_VIDEO_FORMATS
    start, length, duration = resolve_trim(trim, duration)
    sequence = sequence_fps is not None
    if sequence:  # rendered frames are never interlaced
        deinterlace = 'off'
    if deinterlace == 'auto':
        interlaced = not src.lower().endswith('.gif') and is_interlaced(ffmpeg, src, start, length or duration)
    else:
        interlaced = deinterlace == 'on'
    gif_fps = min(sequence_fps, GIF_MAX_FPS) if sequence else 15
    vf = build_video_filter(ratio, size, interlaced, fmt, gif_fps, deinterlace)
    if alpha is not None and not keep:
        # Just dropping alpha shows whatever colour hides under transparent pixels; premultiplying
        # fades them to black first, the way a player would show them over a black background
        vf = 'premultiply=inplace=1,format=' + ('rgb24,' if fmt == 'gif' else 'yuv444p,') + vf

    seek = ['-ss', str(start)] if start else []
    cmd = [ffmpeg, '-hide_banner', '-loglevel', 'error', '-y']
    if sequence:
        # -r gives the frames their timing. Seeking before the input would go by the concat list's own
        # timestamps, so a sequence is cut after decoding instead
        cmd += ['-f', 'concat', '-safe', '0', '-r', f'{sequence_fps:g}', '-i', src] + seek
    else:
        # -ss before -i seeks quickly, and since everything is re-encoded the cut is still frame-accurate
        cmd += seek + (alpha or []) + ['-i', src]
    if length:
        cmd += ['-t', str(length)]
    if fmt == 'gif':
        cmd += ['-filter_complex', vf, '-an']
    else:
        cmd += ['-vf', vf]

    if not keep_metadata:  # strips tags like GPS location and recording device
        cmd += ['-map_metadata', '-1']

    # Lossy modes map 0-100 quality onto encoder CRF (higher quality -> lower CRF).
    # Lossless modes keep the source colour format instead of forcing yuv420p.
    if keep and fmt == 'mov':
        # H.264 has no alpha. ProRes 4444 is what editors (Premiere, Resolve, Final Cut) expect for
        # transparent MOV; lossless uses QuickTime Animation, which is exact RGBA but large.
        if lossless:
            cmd += ['-c:v', 'qtrle', '-pix_fmt', 'argb', '-c:a', 'alac']
        else:
            qscale = max(1, round((100 - quality) / 5))  # 80 -> 4 (lower = better)
            cmd += ['-c:v', 'prores_ks', '-profile:v', '4444', '-vendor', 'apl0', '-qscale:v', str(qscale),
                    '-pix_fmt', 'yuva444p10le', '-c:a', 'aac', '-b:a', '160k']
    elif keep and fmt == 'mkv':
        if lossless:  # FFV1 keeps the source colour format, alpha included
            cmd += ['-c:v', 'ffv1', '-level', '3', '-c:a', 'flac']
        else:
            crf = round(50 - quality * 0.25)
            cmd += ['-c:v', 'libvpx-vp9', '-crf', str(crf), '-b:v', '0', '-row-mt', '1',
                    '-pix_fmt', 'yuva420p', '-c:a', 'aac', '-b:a', '160k']
    elif fmt in ('mp4', 'mov', 'mkv'):
        if lossless:
            audio = 'flac' if fmt == 'mkv' else 'alac'
            cmd += ['-c:v', 'libx264', '-preset', 'slow', '-qp', '0', '-c:a', audio]
        else:
            crf = round(35 - quality * 0.17)  # 80 -> 21
            cmd += ['-c:v', 'libx264', '-preset', 'slow', '-crf', str(crf), '-pix_fmt', 'yuv420p',
                    '-c:a', 'aac', '-b:a', '160k']
        if fmt in ('mp4', 'mov'):
            cmd += ['-movflags', '+faststart']
    elif fmt == 'webm':
        # VP9 stores transparency only as yuva420p
        alpha_fmt = ['-pix_fmt', 'yuva420p'] if keep else []
        if lossless:  # WebM only allows lossy audio, so use a high Opus bitrate
            cmd += ['-c:v', 'libvpx-vp9', '-lossless', '1', '-row-mt', '1'] + alpha_fmt + [
                    '-c:a', 'libopus', '-b:a', '256k']
        else:
            crf = round(50 - quality * 0.25)  # 80 -> 30
            cmd += ['-c:v', 'libvpx-vp9', '-crf', str(crf), '-b:v', '0', '-row-mt', '1'] + (
                    alpha_fmt or ['-pix_fmt', 'yuv420p']) + ['-c:a', 'libopus', '-b:a', '128k']

    if strip_audio:  # overrides the audio codec settings above
        cmd.append('-an')

    cmd.append(dst)
    result = run_ffmpeg(cmd, duration, watch)
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip().splitlines()[-1] if result.stderr.strip() else 'ffmpeg failed')
    return interlaced


def convert_sequence(ffmpeg, frames, dst, fmt, fps=DEFAULT_FPS, ratio=None, size=None, quality=80,
                     keep_metadata=False, watch=None, trim=None, alpha=None, keep_alpha=True):
    """Turn still frames (full paths, in playing order) into a video or GIF at fps frames per second.
    The frames are handed to ffmpeg as a list, so any names and gaps in the numbering work."""
    fd, list_path = tempfile.mkstemp(prefix='frames-', suffix='.txt')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as fh:
            for path in frames:
                path = os.path.abspath(path).replace('\\', '/').replace("'", "'\\''")  # concat list quoting
                fh.write(f"file '{path}'\n")
        convert_video(ffmpeg, list_path, dst, fmt, ratio, size, quality, keep_metadata, strip_audio=True,
                      duration=len(frames) / fps, watch=watch, trim=trim, alpha=alpha, keep_alpha=keep_alpha,
                      sequence_fps=fps)
    finally:
        os.remove(list_path)


# ---------- audio ----------

def convert_audio(ffmpeg, src, dst, fmt, quality=80, keep_metadata=False, duration=None, watch=None, trim=None):
    start, length, duration = resolve_trim(trim, duration)
    # Only the first audio track; drops embedded cover art, which can be larger than the audio
    cmd = [ffmpeg, '-hide_banner', '-loglevel', 'error', '-y'] + (['-ss', str(start)] if start else []) + ['-i', src]
    if length:
        cmd += ['-t', str(length)]
    cmd += ['-map', '0:a:0', '-vn']
    if not keep_metadata:
        cmd += ['-map_metadata', '-1']

    # Lossy formats can't be lossless, so 'lossless' means their highest setting
    q = 100 if quality == LOSSLESS else quality
    if fmt == 'mp3':
        if quality == LOSSLESS:
            cmd += ['-c:a', 'libmp3lame', '-b:a', '320k']
        else:  # LAME VBR: 0 best .. 9 smallest. 80 -> V2 (~190 kbps)
            cmd += ['-c:a', 'libmp3lame', '-q:a', str(min(9, max(0, round((100 - q) / 10))))]
    elif fmt == 'm4a':
        cmd += ['-c:a', 'aac', '-b:a', f"{min(256, 32 + q * 2)}k", '-movflags', '+faststart']  # 80 -> 192k
    elif fmt == 'opus':
        cmd += ['-c:a', 'libopus', '-b:a', f"{min(192, round(16 + q * 1.4))}k"]  # 80 -> 128k
    elif fmt == 'flac':
        cmd += ['-c:a', 'flac', '-compression_level', '8']

    cmd.append(dst)
    result = run_ffmpeg(cmd, duration, watch)
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip().splitlines()[-1] if result.stderr.strip() else 'ffmpeg failed')


# ---------- driver ----------

def split_name(item):
    """(base name, extension without the dot) of a job's input: a file name or a Sequence."""
    if isinstance(item, Sequence):
        return item.name, item.ext
    base, ext = os.path.splitext(item)
    return base, ext.lstrip('.')


def assign_output_names(jobs):
    """Give each (filename or Sequence, media, fmt) job a unique output name.

    Normally 'photo.jpg' -> 'photo.webp'. When several inputs would produce the
    same name (e.g. photo.jpg and photo.png), the source extension is added
    to each of them: 'photo-jpg.webp', 'photo-png.webp'. A sequence uses its
    frames' type ('png'), or 'frames' for a subfolder.
    """
    def key(name):  # Windows file names are case-insensitive
        return name.lower()

    simple = [f"{split_name(f)[0]}.{fmt}" for f, _, fmt in jobs]
    counts = {}
    for name in simple:
        counts[key(name)] = counts.get(key(name), 0) + 1

    names, used = [], set()
    for (filename, _, fmt), name in zip(jobs, simple):
        base, ext = split_name(filename)
        if counts[key(name)] > 1:
            name = f"{base}-{ext}.{fmt}"
        # Last resort, e.g. an input literally named 'photo-png.jpg'
        n, candidate = 2, name
        while key(candidate) in used:
            candidate = f"{os.path.splitext(name)[0]}-{n}.{fmt}"
            n += 1
        used.add(key(candidate))
        names.append(candidate)
    return names


def load_preview(path, max_side=2000):
    """Open an image the way convert_image sees it before cropping (camera rotation applied, first frame
    of an animation), shrunk to at most max_side for display. Returns (RGBA preview, full (w, h))."""
    if path.lower().endswith('.svg'):
        img = open_svg(path, None, None)
        full = img.size
    else:
        img = Image.open(path)
        full = img.size
        if img.getexif().get(0x0112) in (5, 6, 7, 8):  # these EXIF orientations turn the picture sideways
            full = full[::-1]
        img.draft('RGB', (max_side, max_side))  # JPEGs decode much faster at reduced size
        img = ImageOps.exif_transpose(img)
    img = img.convert('RGBA')
    img.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
    return img, full


def same_folder(a, b):
    """True if both paths point at the same folder (case-insensitive on Windows, follows links)."""
    return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))


def process_folder(input_folder, output_folder, image_fmt=None, video_fmt=None, ratio=None, size=None,
                   quality=80, keep_metadata=False, audio_fmt=None, split_audio_fmt=None, audio_only=False,
                   log=tqdm.write, progress=None, cancel=None, remove_bg=False, trim=None, crops=None,
                   keep_alpha=True, shape=None, radius=10, fps=DEFAULT_FPS, deinterlace='auto'):
    """Convert every image, video and/or audio file in input_folder to the given formats.

    With split_audio_fmt, videos are written without sound and each video's audio
    is saved as a separate file in that format. Adding audio_only skips the video
    files entirely, so only the audio files are written (video_fmt is then ignored).

    log(message) receives status messages. progress(done, total, current, fraction), if given, replaces the console progress bar;
    current names the file in progress (None once it finishes) and fraction is how far through
    it ffmpeg is, 0-1 (None when unknown, e.g. for images).
    cancel(), if given, is polled between files and stops the run when it returns True.

    remove_bg makes image backgrounds transparent (needs the rembg package). trim=(start, end) in seconds
    cuts every video, and the audio taken from it, to that range; either end may be None.
    crops maps image file names to crops from the visual crop editor (see apply_crop); those images
    use their own crop instead of the centre crop to ratio.
    keep_alpha keeps the transparency of videos that have it (ProRes 4444 or Animation MOVs, WebM
    with alpha, transparent GIFs) when the output type can hold it; MP4 can't.
    shape (one of SHAPES) cuts images to a rounded rectangle, circle, star...; radius is the
    'rounded' corner size as a percentage of the shorter side.
    When videos are converted, image sequences (see find_sequences) become videos too, played at fps
    frames per second; their frames are then not converted as separate images.
    """
    audio_only = audio_only and bool(split_audio_fmt)
    if audio_only:
        video_fmt = None

    if same_folder(input_folder, output_folder):
        # Converting into the source folder can overwrite originals (photo.png -> photo.png)
        raise RuntimeError("The output folder must be different from the input folder, "
                           "or your original files could be overwritten.")

    os.makedirs(output_folder, exist_ok=True)

    jobs = []
    video_files = collect_files(input_folder, 'video') if (video_fmt or audio_only) else []
    sequences = find_sequences(input_folder, output_folder) if video_fmt else []
    if image_fmt:
        # When converting both, animated GIFs and sequence frames go through the video pipeline only
        as_video = set(video_files if video_fmt else []) | {f for s in sequences for f in s.frames}
        jobs += [(f, 'image', image_fmt) for f in collect_files(input_folder, 'image') if f not in as_video]
    for f in video_files:
        if video_fmt:
            jobs.append((f, 'video', video_fmt))
        if split_audio_fmt and not f.lower().endswith('.gif'):  # GIFs never have sound
            jobs.append((f, 'extract', split_audio_fmt))
    for seq in sequences:
        log(f"Image sequence: {seq.label}, {len(seq.frames)} frames = {format_time(len(seq.frames) / fps)} "
            f"at {fps:g} fps")
        jobs.append((seq, 'sequence', video_fmt))
    if video_fmt == 'gif' and sequences and fps > GIF_MAX_FPS:
        log(f"Note: GIF can't play faster than {GIF_MAX_FPS} fps, so sequences drop frames to play at "
            f"{GIF_MAX_FPS} fps (same length).")
    if audio_fmt:
        jobs += [(f, 'audio', audio_fmt) for f in collect_files(input_folder, 'audio')]
    if not jobs:
        kinds = ' or '.join(k for k, f in (('image', image_fmt), ('video', video_fmt or audio_only),
                                           ('audio', audio_fmt)) if f)
        log(f"No {kinds} files found in '{input_folder}'."
            + (" Image sequences need two or more numbered frames, e.g. name_0000.png, name_0001.png."
               if video_fmt else ''))
        return

    if quality == LOSSLESS:
        if 'jpg' == image_fmt:
            log("Note: JPG can't be lossless; using its highest quality setting (100, full colour detail).")
        if 'gif' in (image_fmt, video_fmt):
            log("Note: GIF is limited to 256 colours, so it can't be lossless for photos or video.")
        for fmt in dict.fromkeys(f for f in (audio_fmt, split_audio_fmt) if f in LOSSY_AUDIO_FORMATS):
            log(f"Note: {fmt.upper()} can't be lossless; using its highest bitrate. Choose FLAC for lossless audio.")

    if remove_bg and image_fmt and not have_rembg():
        raise RuntimeError('Removing backgrounds needs the rembg package. Install it with: pip install "rembg[cpu]"')
    if remove_bg and image_fmt in ('jpg', 'bmp'):
        log(f"Note: {image_fmt.upper()} has no transparency, so removed backgrounds become white.")
    if shape and image_fmt in ('jpg', 'bmp'):
        log(f"Note: {image_fmt.upper()} has no transparency, so the area outside the shape becomes white.")

    ffmpeg = None
    if any(media != 'image' for _, media, _ in jobs):
        ffmpeg = find_ffmpeg()
        if not ffmpeg:
            raise RuntimeError("ffmpeg not found. Install it, or run: pip install imageio-ffmpeg")

    out_names = assign_output_names(jobs)
    work = list(zip(jobs, out_names))
    total = len(work)
    if progress:
        progress(0, total, None, None)
    else:
        work = tqdm(work, desc='Converting', unit='file')
    for done, ((item, media, fmt), out_name) in enumerate(work):
        if cancel and cancel():
            log("Stopped.")
            break
        filename = item.label if media == 'sequence' else item
        src = None if media == 'sequence' else os.path.join(input_folder, item)
        dst = os.path.join(output_folder, out_name)
        current = f"{filename} -> {out_name}"
        if out_name != f"{split_name(item)[0]}.{fmt}":
            log(f"Name clash: {filename} -> {out_name}")
        if progress:
            progress(done, total, current, None)

        def watch(fraction):
            if progress:
                progress(done, total, current, fraction)
            return bool(cancel and cancel())

        def check_alpha(alpha):
            if media in ('video', 'sequence') and alpha is not None and keep_alpha and fmt not in ALPHA_VIDEO_FORMATS:
                log(f"{filename} has transparency, but {fmt.upper()} can't keep it, so it gets a black "
                    f"background. Choose WEBM or MOV to keep it.")

        watcher = watch if (progress or cancel) else None
        try:
            if media == 'image':
                if remove_bg and is_animated(src) and IMAGE_FORMATS[fmt] in ANIMATED_FORMATS:
                    log(f"{filename} is animated; background removal only works on still images, so it was left as is.")
                if convert_image(src, dst, fmt, ratio, size, quality, keep_metadata, remove_bg,
                                 (crops or {}).get(filename), shape, radius):
                    log(f"{filename} is animated; {fmt.upper()} can't animate, so only the first frame "
                        f"was kept. Use GIF/WEBP/PNG, or convert it as a video.")
            elif media == 'sequence':
                frames = [os.path.join(input_folder, f) for f in item.frames]
                alpha = sequence_alpha(frames)
                check_alpha(alpha)
                convert_sequence(ffmpeg, frames, dst, fmt, fps, ratio, size, quality, keep_metadata, watcher,
                                 trim, alpha, keep_alpha)
            else:
                duration, audio_present, alpha = probe(ffmpeg, src)
                check_alpha(alpha)
                if media == 'audio':
                    convert_audio(ffmpeg, src, dst, fmt, quality, keep_metadata, duration, watcher)
                elif media == 'extract':
                    if audio_present:
                        convert_audio(ffmpeg, src, dst, fmt, quality, keep_metadata, duration, watcher, trim)
                    else:
                        log(f"{filename} has no audio track; no audio file was created")
                elif convert_video(ffmpeg, src, dst, fmt, ratio, size, quality, keep_metadata,
                                   bool(split_audio_fmt), duration, watcher, trim,
                                   alpha, keep_alpha, deinterlace=deinterlace) and deinterlace == 'auto':
                    log(f"{filename} was interlaced, so it was de-interlaced")
        except Cancelled:
            if os.path.exists(dst):  # ffmpeg was killed mid-write, so the file is incomplete
                os.remove(dst)
            log(f"Stopped while converting {filename}.")
            break
        except Exception as e:
            log(f"Error processing {filename}: {e}")
        if progress:
            progress(done + 1, total, None, None)


CUSTOM = object()

RATIO_CHOICES = [
    ('Original (no crop)', None),
    ('1:1   Square', (1, 1)),
    ('16:9  Widescreen', (16, 9)),
    ('9:16  Vertical / Stories', (9, 16)),
    ('4:3   Standard', (4, 3)),
    ('3:2   Classic photo', (3, 2)),
    ('4:5   Portrait (Instagram)', (4, 5)),
    ('21:9  Ultrawide', (21, 9)),
    ('Custom...', CUSTOM),
]

SIZE_CHOICES = [
    ('Original (no resize)', None),
    ('3840x2160  4K', (3840, 2160)),
    ('2560x1440  QHD', (2560, 1440)),
    ('1920x1080  Full HD', (1920, 1080)),
    ('1280x720   HD', (1280, 720)),
    ('1080x1080  Square', (1080, 1080)),
    ('1080x1350  Portrait', (1080, 1350)),
    ('1080x1920  Vertical', (1080, 1920)),
    ('800x800    Thumbnail', (800, 800)),
    ('Custom...', CUSTOM),
]

QUALITY_CHOICES = [
    ('Lossless (no quality loss, larger files)', LOSSLESS),
    ('High    (95)', 95),
    ('Good    (80)', 80),
    ('Medium  (65)', 65),
    ('Low     (50)', 50),
    ('Custom...', CUSTOM),
]

SHAPE_CHOICES = [
    ('None (keep the rectangle)', None),
    ('Rounded corners', 'rounded'),
    ('Circle / oval', 'circle'),
    ('Hexagon', 'hexagon'),
    ('Diamond', 'diamond'),
    ('Star', 'star'),
    ('Heart', 'heart'),
]

AUDIO_CHOICES = [
    ('MP3   Plays everywhere', 'mp3'),
    ('M4A   AAC, smaller than MP3 at the same quality', 'm4a'),
    ('OPUS  Smallest, best for speech and podcasts', 'opus'),
    ('FLAC  Lossless (large, for archiving)', 'flac'),
]


def choose(title, options, default=1):
    """Show a numbered menu of (label, value) pairs and return the chosen value."""
    print(f"\n{title}")
    for n, (label, _) in enumerate(options, 1):
        marker = '  (default)' if n == default else ''
        print(f"  {n}. {label}{marker}")
    while True:
        answer = input(f"Enter 1-{len(options)} [{default}]: ").strip() or str(default)
        if answer.isdigit() and 1 <= int(answer) <= len(options):
            return options[int(answer) - 1][1]
        print(f"  Please enter a number from 1 to {len(options)}.")


def ask_custom(prompt, parser):
    while True:
        try:
            return parser(input(f"{prompt}: "))
        except ValueError as e:
            print(f"  {e}")


def parse_radius(text):
    text = text.strip().rstrip('%')
    try:
        value = float(text)
    except ValueError:
        value = -1
    if not 0 <= value <= 50:
        raise ValueError("Enter a corner radius from 0 to 50 (% of the shorter side; 50 = fully round)")
    return value


def parse_quality(text):
    if text.strip().lower() == LOSSLESS:
        return LOSSLESS
    if not text.strip().isdigit() or not 1 <= int(text) <= 100:
        raise ValueError("Enter a whole number from 1 to 100, or 'lossless'")
    return int(text)


def interactive():
    print("=== Web Media Optimizer ===")
    print("Reading from 'input_folder', writing to 'output_folder'.")

    media = choose("What do you want to convert?",
                   [('Images', 'image'), ('Videos', 'video'), ('Audio', 'audio'),
                    ('Images and videos', 'both'), ('Everything', 'all')])

    image_fmt = video_fmt = audio_fmt = split_audio_fmt = None
    audio_only = False
    if media in ('image', 'both', 'all'):
        image_fmt = choose("Output file type for images:", [(f.upper(), f) for f in IMAGE_FORMATS],
                           default=list(IMAGE_FORMATS).index('webp') + 1)
    if media in ('video', 'both', 'all'):
        sound = choose("Video sound:", [('Keep it in the video', 'keep'),
                                        ('Split it out: silent video + separate audio file', 'split'),
                                        ('Audio only: save just the sound, no video file', 'only')])
        audio_only = sound == 'only'
        if not audio_only:
            video_fmt = choose("Output file type for videos:", [(f.upper(), f) for f in VIDEO_FORMATS])
        if sound != 'keep':
            split_audio_fmt = choose("Output file type for the audio taken from videos:", AUDIO_CHOICES)
    if media in ('audio', 'all'):
        audio_fmt = choose("Output file type for audio:", AUDIO_CHOICES)

    fps = DEFAULT_FPS
    sequences = find_sequences(DEFAULT_INPUT, DEFAULT_OUTPUT) if video_fmt and os.path.isdir(DEFAULT_INPUT) else []
    if sequences:
        print(f"\nFound {len(sequences)} image sequence{'s' if len(sequences) != 1 else ''}, "
              f"e.g. {sequences[0].label} ({len(sequences[0].frames)} frames).")
        while True:
            try:
                fps = parse_fps(input(f"Frames per second for image sequences [{DEFAULT_FPS}]: ") or DEFAULT_FPS)
                break
            except ValueError as e:
                print(f"  {e}")

    ratio = size = None
    if image_fmt or video_fmt:  # cropping and resizing don't apply to audio
        ratio = choose("Crop to aspect ratio:", RATIO_CHOICES)
        if ratio is CUSTOM:
            ratio = ask_custom("Enter ratio, e.g. 5:4", parse_ratio)

        size = choose("Maximum output size:", SIZE_CHOICES, default=4)
        if size is CUSTOM:
            size = ask_custom("Enter size WxH, e.g. 1600x900", parse_size)

    # PNG/TIFF/BMP/FLAC are always lossless and GIF is always 256 colours, so only
    # ask about quality when a chosen format actually uses it
    if any(f and f not in FIXED_QUALITY_FORMATS for f in (image_fmt, video_fmt, audio_fmt, split_audio_fmt)):
        quality = choose("Quality:", QUALITY_CHOICES, default=3)
        if quality is CUSTOM:
            quality = ask_custom("Enter quality 1-100", parse_quality)
    else:
        quality = LOSSLESS

    remove_bg = False
    if image_fmt:
        remove_bg = choose("Remove the background from images (needs rembg)?",
                           [('No', False), ('Yes, make it transparent', True)])

    shape, radius = None, 10
    if image_fmt:
        shape = choose("Cut images to a shape? (crop to 1:1 for a perfect circle, star...)", SHAPE_CHOICES)
        if shape == 'rounded':
            radius = ask_custom("Corner radius, 0-50 (% of the shorter side; 50 = fully round)", parse_radius)

    trim = None
    if video_fmt or split_audio_fmt:
        if choose("Cut videos to a time range?", [('No, keep the whole video', False), ('Yes', True)]):
            while trim is None:
                try:
                    trim = parse_trim(input("Start time, e.g. 0:30 (blank = beginning): "),
                                      input("End time, e.g. 1:01 (blank = end): "))
                except ValueError as e:
                    print(f"  {e}")

    keep_alpha = True
    if video_fmt in ALPHA_VIDEO_FORMATS:
        keep_alpha = choose("Keep transparency in videos that have it?",
                            [('Yes, keep it transparent', True), ('No, flatten onto black', False)])

    deinterlace = 'auto'
    if video_fmt:
        deinterlace = choose("De-interlace videos (removes the comb-like lines in old TV and camcorder footage)?",
                             [('Auto: only videos that are interlaced', 'auto'),
                              ('Always: de-interlace every video', 'on'), ('Off', 'off')])

    keep_metadata = choose("Keep metadata (camera info, date, GPS location, audio tags)?",
                           [('No, strip it (smaller, more private)', False), ('Yes, keep it', True)])

    return dict(input_folder=DEFAULT_INPUT, output_folder=DEFAULT_OUTPUT, image_fmt=image_fmt,
                video_fmt=video_fmt, audio_fmt=audio_fmt, ratio=ratio, size=size, quality=quality,
                keep_metadata=keep_metadata, split_audio_fmt=split_audio_fmt, audio_only=audio_only,
                remove_bg=remove_bg, trim=trim, keep_alpha=keep_alpha, shape=shape, radius=radius, fps=fps,
                deinterlace=deinterlace)


def main():
    try:
        run()
    except RuntimeError as e:
        sys.exit(str(e))


def run():
    if len(sys.argv) == 1:
        process_folder(**interactive())
        return

    p = argparse.ArgumentParser(
        description="Crop, resize and convert images or videos, and compress audio. Interlaced videos are "
                    "de-interlaced automatically (see --deinterlace). Run with no arguments for interactive mode.")
    p.add_argument('-i', '--input', default=DEFAULT_INPUT,
                   help="input folder (default: input_folder next to this script)")
    p.add_argument('-o', '--output', default=DEFAULT_OUTPUT,
                   help="output folder (default: output_folder next to this script)")
    p.add_argument('-m', '--media', choices=['image', 'video', 'audio', 'both', 'all'], default='image',
                   help="type of files to convert; both = images and videos, all = everything (default: image)")
    p.add_argument('-f', '--format', help=f"output type with a single -m type. images: {', '.join(IMAGE_FORMATS)}; "
                                          f"videos: {', '.join(VIDEO_FORMATS)}; audio: {', '.join(AUDIO_FORMATS)}")
    p.add_argument('--image-format', help="output type for images with -m both/all (default: webp)")
    p.add_argument('--video-format', help="output type for videos with -m both/all (default: mp4)")
    p.add_argument('--audio-format', help="output type for audio with -m all, and for audio split from videos "
                                          "with -a (default: mp3)")
    p.add_argument('-a', '--split-audio', action='store_true',
                   help="remove the sound from videos and save it as a separate audio file")
    p.add_argument('--audio-only', action='store_true',
                   help="save just the sound from videos as audio files, with no video output "
                        "(with -m video, -f then sets the audio type)")
    p.add_argument('-r', '--ratio', type=parse_ratio, help="center-crop to aspect ratio, e.g. 16:9, 1:1, 4:5")
    p.add_argument('-s', '--size', type=parse_size, default=(1920, 1080),
                   help="max output size WxH (default: 1920x1080, 'original' to keep)")
    p.add_argument('-q', '--quality', type=parse_quality, default=80,
                   help="quality 1-100 or 'lossless' (default: 80)")
    p.add_argument('-k', '--keep-metadata', action='store_true',
                   help="keep camera info, dates and GPS location (stripped by default)")
    p.add_argument('--remove-bg', action='store_true',
                   help="make image backgrounds transparent (needs: pip install \"rembg[cpu]\"); "
                        "JPG and BMP get a white background")
    p.add_argument('--shape', choices=SHAPES,
                   help="cut images to a shape; outside it becomes transparent (white for JPG/BMP). "
                        "Shapes fill the picture, so add -r 1:1 for a perfect circle, star...")
    p.add_argument('--radius', type=parse_radius, default=10,
                   help="corner radius for --shape rounded, as %% of the shorter side; 50 = fully round (default: 10)")
    p.add_argument('--start', help="cut videos (and audio taken from them) from this time, e.g. 0:30 or 1:02:03")
    p.add_argument('--end', help="cut videos (and audio taken from them) at this time, e.g. 1:01")
    p.add_argument('--no-alpha', action='store_true',
                   help="flatten transparent videos onto black (by default WEBM, MOV, MKV and GIF keep "
                        "transparency; MOV then uses ProRes 4444)")
    p.add_argument('--deinterlace', choices=DEINTERLACE_MODES, default='auto',
                   help="auto: de-interlace videos found to be interlaced; on: de-interlace every video, "
                        "for interlacing auto misses; off: never (default: auto)")
    p.add_argument('--fps', type=parse_fps, default=DEFAULT_FPS,
                   help=f"frame rate for image sequences turned into videos, e.g. 24, 30 or 12.5 (default: "
                        f"{DEFAULT_FPS}). With -m video/both/all, numbered images such as render_00000.png, "
                        f"render_00001.png... or a subfolder of frames become one video")
    args = p.parse_args()

    valid_formats = {'image': IMAGE_FORMATS, 'video': VIDEO_FORMATS, 'audio': AUDIO_FORMATS}
    aliases = {'jpeg': 'jpg', 'aac': 'm4a'}

    def check_format(fmt, kind, default):
        valid = valid_formats[kind]
        fmt = (fmt or default).lower().lstrip('.')
        fmt = aliases.get(fmt, fmt)
        if fmt not in valid:
            p.error(f"'{fmt}' is not a valid {kind} format. Choose from: {', '.join(valid)}")
        return fmt

    try:
        trim = parse_trim(args.start, args.end)
    except ValueError as e:
        p.error(str(e))
    kinds = {'both': ('image', 'video'), 'all': ('image', 'video', 'audio')}.get(args.media, (args.media,))
    if len(kinds) > 1 and args.format:
        p.error(f"with -m {args.media}, use --image-format, --video-format and --audio-format instead of -f")
    if args.audio_only and 'video' not in kinds:
        p.error("--audio-only needs -m video, both or all")

    # Audio-only video runs write no video, so a lone -f names the audio type instead
    audio_format = args.audio_format
    if args.audio_only and kinds == ('video',):
        audio_format = args.format or audio_format
        kinds = ()
    per_kind = {'image': (args.image_format, 'webp'), 'video': (args.video_format, 'mp4'),
                'audio': (args.audio_format, 'mp3')}
    fmts = {k: check_format(args.format or per_kind[k][0], k, per_kind[k][1]) for k in kinds}
    if args.audio_only:
        fmts.pop('video', None)

    if args.remove_bg and 'image' not in kinds:
        p.error("--remove-bg needs -m image, both or all")
    if args.shape and 'image' not in kinds:
        p.error("--shape needs -m image, both or all")
    if trim and 'video' not in kinds and not args.audio_only:
        p.error("--start/--end need -m video, both or all")

    split_audio_fmt = None
    if args.split_audio or args.audio_only:
        if 'video' not in kinds and not args.audio_only:
            p.error("-a/--split-audio needs -m video, both or all")
        split_audio_fmt = check_format(audio_format, 'audio', 'mp3')

    process_folder(args.input, args.output, fmts.get('image'), fmts.get('video'), args.ratio, args.size,
                   args.quality, args.keep_metadata, fmts.get('audio'), split_audio_fmt, args.audio_only,
                   remove_bg=args.remove_bg, trim=trim, keep_alpha=not args.no_alpha,
                   shape=args.shape, radius=args.radius, fps=args.fps, deinterlace=args.deinterlace)


if __name__ == '__main__':
    main()
