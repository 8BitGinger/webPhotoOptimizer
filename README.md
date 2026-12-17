<p align="center">
  <img src="webPhotoLogo.webp" alt="Web Media Optimizer logo" width="300">
</p>

# Web Media Optimizer

A Python script that batch-converts, crops, resizes and compresses images, **videos and audio** for the web. Drop files into `input_folder`, run the script, and collect the results from `output_folder`.

- **Images:** PNG, JPG, WebP, TIFF, BMP, GIF, ICO (Windows / favicon icons)
- **Videos:** MP4, WebM, MOV, MKV, GIF (via ffmpeg). Animated GIFs can be used as video input
- **Image sequences** (numbered PNG/JPG/TIFF... frames from a render or export) become one MP4, WebM, GIF or other video at the frame rate you choose
- **Audio:** MP3, M4A (AAC), Opus, FLAC (via ffmpeg)
- Center-crop to any aspect ratio (or frame each image by hand in the GUI's visual crop editor, with zoom, flip and tilt), and downscale to a maximum size (never upscales)
- Lossy or lossless output with a single quality setting
- Metadata (EXIF, GPS, camera info) stripped by default for smaller, more private files
- Automatic de-interlacing for videos (or always / off)
- **Remove image backgrounds** (transparent cut-outs, optional, via [rembg](https://github.com/danielgatis/rembg))
- **Shape images**: rounded corners, circle, hexagon, diamond, star or heart, with a transparent outside
- **Cut videos** to an exact time range such as `0:30` to `1:01`
- Split a video's sound into a separate audio file, leaving a silent video, or save **just the audio** with no video file
- **Download from YouTube**: just the audio, or the video with its audio (via [yt-dlp](https://github.com/yt-dlp/yt-dlp))
- Simple desktop **GUI**, an interactive menu, **or** command-line flags for scripting

## Requirements

**On Windows, just double-click `launch_gui.bat`.** If Python or a package is missing, it tells you what and asks before installing it:

- **Python** is downloaded from python.org, installed for your user only (no administrator rights needed) and added to your `PATH`.
- **Packages** for images, video, audio and YouTube are installed with pip. SVG support and background removal are extras you add yourself (see the table below).

To set things up by hand instead, you need:

- Python 3.11+ (the command-line converter, `script.py`, also runs on 3.9 and 3.10)
- [Pillow](https://pypi.org/project/pillow/) and [tqdm](https://pypi.org/project/tqdm/)
- ffmpeg (only needed for videos, audio and YouTube downloads)
- [yt-dlp](https://pypi.org/project/yt-dlp/) with [Deno](https://pypi.org/project/deno/) (only needed for YouTube downloads)
- [resvg-py](https://pypi.org/project/resvg-py/) (only needed for SVG files)
- [rembg](https://pypi.org/project/rembg/) (only needed for background removal)

```bash
pip install -r requirements.txt
```

This installs everything, including the optional packages and [imageio-ffmpeg](https://pypi.org/project/imageio-ffmpeg/), which bundles a copy of ffmpeg. For a smaller install, `pip install pillow tqdm` is the minimum, and you can add only what you need:

| For | Install |
| --- | --- |
| Videos and audio | `pip install imageio-ffmpeg`, or have [ffmpeg](https://ffmpeg.org/download.html) on your `PATH` |
| YouTube downloads | `python youtube.py --update` (also needs ffmpeg). `launch_gui.bat` offers to do this for you |
| SVG files | `pip install resvg-py` |
| Background removal | `pip install "rembg[cpu]"`. The first time it runs, rembg downloads its AI model (about 170 MB) to your user folder |

## Quick start

Double-click **`launch_gui.bat`** to open the GUI (see [GUI](#gui)), or use the terminal:

1. Put your files in `input_folder/` next to `script.py`.
2. Run the script:

   ```bash
   python script.py
   ```
3. Answer the prompts. Press Enter to accept the default shown in `[brackets]`.
4. Find the converted files in `output_folder/`.

## GUI

`launch_gui.bat` (or `python gui.py`) opens a window with two tabs. **YouTube** downloads from YouTube links (see [YouTube downloads](#youtube-downloads)). **Convert files** has the same options as the interactive menu:

- Pick the input and output folders (defaults are `input_folder` and `output_folder`); **Open** shows a folder in Explorer. The two must be different folders, so your originals can't be overwritten.
- Tick **Images**, **Videos** and/or **Audio** and choose an output type for each.
- **Video sound** (when Videos is ticked): keep it in the video, split it out into a silent video plus an audio file, or **audio only** to save just the sound with no video file. Audio taken from videos uses the Audio type.
- **Image shape** cuts images to rounded corners (set the radius in the box: % of the shorter side, 50 = fully round), a circle, hexagon, diamond, star or heart. Shapes fill the picture, so pick the 1:1 crop for a perfect circle or star.
- **Remove background** (when Images is ticked) makes the background transparent. **Cut videos** takes a start and end time (leave one blank for the start or end of the video).
- **De-interlace videos**: **Auto** fixes only videos found to be interlaced, **Always** de-interlaces every video (use it if comb-like lines remain), **Off** never does.
- **Image sequences** sets the frame rate (fps) for numbered frames turned into videos; see [Image sequences](#image-sequences).
- Set crop ratio, maximum size, quality and metadata. Choose **Custom...** to type your own value. Options that don't apply to your choices are greyed out.
- **Visual crop...** opens a crop editor for the images in the input folder. A crop frame in the chosen ratio floats over the picture; **drag** the picture to move it, **scroll** to zoom at the pointer, **flip** or **rotate** it 90°, and **tilt** it up to ±45° to straighten a horizon (a tilted crop zooms in just enough to never show empty corners). Each image you adjust gets a ✓ and is cropped exactly as framed; untouched images use the normal centre crop. **Clear** forgets them all.
- **Convert** runs in the background with a progress bar, a log, and a live percentage for the video or audio file being encoded. **Stop** cancels immediately, even mid-encode, and removes the unfinished file.

The GUI uses tkinter, which ships with Python, so it needs no extra packages.

## YouTube downloads

Save just the audio, or the video with its audio, from a YouTube link. Only download videos you own or have permission to use.

In the GUI, open the **YouTube** tab, paste a link, choose **Audio only** or **Video with audio**, and click **Download**. Or use the terminal (`python youtube.py` with no arguments asks you for each choice):

```bash
python youtube.py audio "https://www.youtube.com/watch?v=VIDEO_ID"            # MP3
python youtube.py audio "https://www.youtube.com/watch?v=VIDEO_ID" -f m4a
python youtube.py video "https://www.youtube.com/watch?v=VIDEO_ID"            # MP4, up to 1080p
python youtube.py video "https://www.youtube.com/watch?v=VIDEO_ID" -r best
```

Keep the quotes: links often contain `&`, which the terminal would otherwise treat as a command separator.

| Flag | Description | Default |
| --- | --- | --- |
| `-o`, `--output` | Folder to save to | `output_folder` next to `youtube.py` |
| `-f`, `--format` | Audio type: `mp3`, `m4a`, `opus` or `wav` | `mp3` |
| `-r`, `--resolution` | Maximum video resolution: `2160`, `1440`, `1080`, `720`, `480`, `360` or `best` | `1080` |
| `-p`, `--playlist` | Download the whole playlist a link belongs to | just the video |
| `--update` | Install or update yt-dlp, then exit | |

- **Audio:** M4A and Opus are YouTube's own audio, copied without re-encoding when the video has it. MP3 and WAV are converted from the best audio available. Title and artist tags are added where the file type supports them.
- **Video:** saved as MP4. Up to 1080p, H.264 video with AAC sound is preferred because it plays everywhere. Above that YouTube only has VP9 or AV1, which some older players and editors can't open.
- **Links:** normal, `youtu.be`, Shorts, YouTube Music and finished live-stream links work, and you can give several at once. Streams that are live right now are skipped, and channel links aren't supported.
- **Files** are named `Title [video ID]`, and downloading the same thing again replaces the old file. Stopping a download leaves no partial files.
- To crop, shrink or cut a download, save it to `input_folder` and convert it from the **Convert files** tab.

YouTube changes often, and downloads start failing when yt-dlp is out of date. Click **Update downloader** in the YouTube tab (then restart the app), or run `python youtube.py --update`.

## Interactive mode

Running with no arguments walks you through each choice:

| Prompt | Options |
| --- | --- |
| What to convert | Images, videos, audio, images and videos, or everything |
| Output file type | Image: PNG, JPG, WebP, TIFF, BMP, GIF, ICO. Video: MP4, WebM, MOV, MKV, GIF. Audio: MP3, M4A, Opus, FLAC |
| Video sound (videos only) | Keep it in the video (default), split it out into a silent video plus a separate audio file, or audio only (no video file). The audio format is the one you pick |
| Crop to aspect ratio (not asked for audio only) | Original, 1:1, 16:9, 9:16, 4:3, 3:2, 4:5, 21:9, or custom |
| Maximum output size (not asked for audio only) | Original, 4K, QHD, Full HD (default), HD, square/portrait/vertical presets, thumbnail, or custom |
| Quality | Lossless, High (95), Good (80, default), Medium (65), Low (50), or custom 1–100 |
| Remove background (images only) | No (default) or yes |
| Cut videos (videos only) | No (default), or yes with a start and end time |
| Frames per second (only when image sequences are found) | 24 (default), or any rate such as 30 or 12.5 |
| Keep metadata | No (default) or yes |

The quality prompt is skipped when the chosen formats ignore it (PNG, TIFF, BMP, GIF, ICO, FLAC).

## Command-line usage

Passing any argument switches to non-interactive mode. The default folders are the ones next to `script.py`, so it works from any directory. The output folder must differ from the input folder.

```bash
python script.py [-i INPUT] [-o OUTPUT] [-m {image,video,audio,both,all}] [-f FORMAT]
                 [--image-format FMT] [--video-format FMT] [--audio-format FMT]
                 [-a] [--audio-only] [-r RATIO] [-s SIZE] [-q QUALITY] [-k]
                 [--remove-bg] [--shape SHAPE] [--radius PCT] [--start TIME] [--end TIME] [--no-alpha]
                 [--fps FPS] [--deinterlace {auto,on,off}]
```

| Flag | Description | Default |
| --- | --- | --- |
| `-i`, `--input` | Input folder | `input_folder` next to `script.py` |
| `-o`, `--output` | Output folder (created if missing) | `output_folder` next to `script.py` |
| `-m`, `--media` | `image`, `video`, `audio`, `both` (images and videos) or `all` | `image` |
| `-f`, `--format` | Output type when `-m` is `image`, `video` or `audio` | `webp` for images, `mp4` for videos, `mp3` for audio |
| `--image-format` | Image output type when `-m both` or `all` | `webp` |
| `--video-format` | Video output type when `-m both` or `all` | `mp4` |
| `--audio-format` | Audio output type when `-m all`, and for audio taken from videos with `-a` or `--audio-only` | `mp3` |
| `-a`, `--split-audio` | Remove the sound from videos and save it as a separate audio file | off |
| `--audio-only` | Save just the sound from videos as audio files and write no video. With `-m video`, `-f` sets the audio type | off |
| `-r`, `--ratio` | Center-crop to an aspect ratio, e.g. `16:9`, `1:1`, `4:5` | no crop |
| `-s`, `--size` | Maximum size as `WxH`, or `original` to keep | `1920x1080` |
| `-q`, `--quality` | `1`–`100` or `lossless` | `80` |
| `-k`, `--keep-metadata` | Keep camera info, dates and GPS location | stripped |
| `--remove-bg` | Make image backgrounds transparent (needs rembg) | off |
| `--shape` | Cut images to `rounded`, `circle`, `hexagon`, `diamond`, `star` or `heart` | none |
| `--radius` | Corner radius for `--shape rounded`, as % of the shorter side (50 = fully round) | `10` |
| `--start` | Cut videos from this time: `0:30`, `1:02:03` or seconds | start of video |
| `--end` | Cut videos at this time | end of video |
| `--no-alpha` | Flatten transparent videos onto black instead of keeping their transparency | keep |
| `--fps` | Frame rate for [image sequences](#image-sequences) turned into videos | `24` |
| `--deinterlace` | `auto` de-interlaces videos found to be interlaced, `on` every video, `off` none | `auto` |

### Examples

Convert all images to WebP at quality 80, max 1920x1080:

```bash
python script.py -f webp
```

Square 1080px JPG thumbnails at high quality:

```bash
python script.py -f jpg -r 1:1 -s 1080x1080 -q 95
```

Lossless WebP at original size:

```bash
python script.py -f webp -s original -q lossless
```

Convert videos to web-friendly MP4:

```bash
python script.py -m video -f mp4 -s 1280x720
```

Convert images to WebP and videos to WebM in one pass, from a custom folder:

```bash
python script.py -m both --image-format webp --video-format webm -i ./photos -o ./web
```

Compress audio for the web (Opus at quality 80 is about 128 kbps):

```bash
python script.py -m audio -f opus
```

Convert animated GIFs to much smaller MP4s:

```bash
python script.py -m video -f mp4
```

Make silent MP4s and save each video's sound as an M4A next to it (`clip.mp4` + `clip.m4a`):

```bash
python script.py -m video -f mp4 -a --audio-format m4a
```

Save only the sound from videos (no video files), here as MP3:

```bash
python script.py -m video --audio-only -f mp3
```

Convert everything in one pass:

```bash
python script.py -m all --image-format webp --video-format mp4 --audio-format m4a
```

Transparent cut-out PNGs of your photos' subjects:

```bash
python script.py -f png --remove-bg
```

Keep only 0:30 to 1:01 of each video:

```bash
python script.py -m video -f mp4 --start 0:30 --end 1:01
```

Turn a clip into an animated GIF:

```bash
python script.py -m video -f gif -s 640x360
```

Turn rendered frames (`shot_00000.png`, `shot_00001.png`...) into a 30 fps MP4 and a GIF:

```bash
python script.py -m video -f mp4 --fps 30
python script.py -m video -f gif --fps 30 -s 960x540
```

## How it works

### Supported inputs

- **Images:** `.png .jpg .jpeg .jfif .tif .tiff .webp .bmp .gif .ico .svg` (SVG needs `pip install resvg-py`; it is rendered to pixels at the output size)
- **Videos:** `.mp4 .mov .mkv .avi .webm .m4v .mpg .mpeg .ts .mts .m2ts .vob .wmv .flv`, plus animated `.gif`
- **Image sequences:** numbered `.png .jpg .jpeg .tif .tiff .webp .bmp` frames (see [Image sequences](#image-sequences))
- **Audio:** `.mp3 .wav .flac .m4a .aac .ogg .oga .opus .wma .aif .aiff .alac .amr .ape .wv`

Only files directly inside the input folder are processed. Subfolders are ignored, except that a subfolder of frames becomes an image sequence when converting videos.

### Cropping and resizing

- **Crop** is always centered and applied before resizing.
- **Size** is a bounding box: the image keeps its aspect ratio and is scaled down to fit. Smaller images are never enlarged.
- Image rotation from EXIF orientation is applied before cropping, so phone photos come out the right way up.
- Video dimensions are kept even, as required by the encoders.

### Quality

| Format | Behavior |
| --- | --- |
| JPG, WebP, MP4/MOV/MKV (H.264), WebM (VP9) | Quality 1–100 controls compression. Higher is better quality and larger files. |
| `lossless` | WebP and video formats are encoded losslessly. JPG uses quality 100 with full colour detail (JPG can't be truly lossless). |
| PNG, TIFF, BMP | Always lossless, so quality has no effect. |
| ICO | Lossless. Each icon stores 16, 24, 32, 48, 64, 128 and 256 px versions (only sizes up to the source size). Non-square images are centred on a transparent square; pick the 1:1 crop to fill the icon instead. |
| GIF | Always limited to 256 colours, so quality has no effect. Video GIFs are 15 fps; image sequences keep their own frame rate (up to 50 fps). |
| MP3 | Quality maps to LAME VBR presets: 95 → V0 (~245 kbps), 80 → V2 (~190 kbps), 50 → V5 (~130 kbps). `lossless` uses 320 kbps. |
| M4A (AAC) | Quality 80 → 192 kbps (max 256). `lossless` uses 256 kbps. |
| Opus | Quality 80 → 128 kbps (max 192). Best quality per byte, especially for speech. `lossless` uses 192 kbps. |
| FLAC | Always lossless, so quality has no effect. |

### Removing backgrounds

- Uses rembg's `u2net` model, which works best on a clear main subject (people, products, animals). Results are not perfect on busy scenes.
- Runs on the CPU, so expect roughly a second or more per photo; the model loads once per run.
- It runs after cropping and resizing. Output formats without transparency (JPG, BMP) get a white background; use PNG, WebP, TIFF or ICO to keep it transparent.
- Animated images and videos are not processed; they are left as is.

### Shapes

Round profile pictures, app-style rounded corners and other cut-outs:

```bash
python script.py -f png -r 1:1 --shape circle          # round avatar
python script.py -f webp --shape rounded --radius 8    # gently rounded corners
```

- The shape is applied last, after cropping, resizing and background removal, so its edges are smooth at the final size. It combines with **Remove background**: anything already transparent stays transparent.
- Shapes stretch to fill the picture: a circle on a 16:9 photo is an oval. Crop to 1:1 for a regular circle, star or heart.
- Use PNG, WebP, GIF, TIFF or ICO to keep the outside transparent; JPG and BMP fill it with white. Animated GIF/WebP/PNG get the shape on every frame.

### Transparency

Transparent images keep their alpha channel in formats that support it (PNG, WebP, TIFF, GIF, ICO). For JPG and BMP, transparency is flattened onto a white background.

Transparent videos (ProRes 4444 or QuickTime Animation MOVs, WebM with alpha, transparent GIFs) are detected automatically and keep their transparency when the output can hold it. Untick **Keep video transparency** (or pass `--no-alpha`) to flatten them onto black instead.

| Output | Transparent videos are written as |
| --- | --- |
| WebM | VP9 with alpha |
| MOV | ProRes 4444, or QuickTime Animation for lossless. Both are much larger than H.264, but they're what video editors expect |
| MKV | VP9 with alpha, or FFV1 for lossless |
| GIF | Transparent GIF (each pixel is either fully see-through or solid) |
| MP4 | Can't hold transparency: flattened onto black, with a note in the log |

Videos without transparency are encoded the same as always (H.264 for MP4/MOV/MKV).

### Metadata

By default metadata such as GPS location and recording device is stripped. Use `-k` (or answer "Yes" in the menu) to keep it. Colour profiles are always preserved for images so colours don't shift (CMYK profiles are dropped, since they'd be wrong after conversion to RGB).

### Video details

- Videos are checked for interlacing and de-interlaced automatically (`bwdif`). Short stretches from across the whole video (or the cut part) are checked, so a black or still intro doesn't hide it. If a video still shows comb-like lines, choose **Always** under **De-interlace videos** in the GUI (or `--deinterlace on`); **Off** (`--deinterlace off`) never de-interlaces.
- MP4/MOV are encoded with `+faststart` so playback can begin before the full download finishes.
- GIF output is built with a generated palette for better colour and has no audio.
- With audio only, no video is written; each video produces just its audio file. Videos with no audio track are skipped with a note, and animated GIFs are ignored.
- With split audio, the first audio track is saved using the same settings as audio conversion (see the quality table). Videos with no audio track are still converted, with a note that no audio file was made.

### Cutting videos

- The start and end apply to every video in the run (and to the audio split from them), so use a separate run for clips that need different times. Standalone audio files are not cut.
- Times can be `seconds`, `minutes:seconds` or `hours:minutes:seconds`, with decimals allowed (`1:01.5`). A blank start means the beginning, a blank end means the end.
- The cut is frame-accurate because the video is re-encoded. An end past the video's length just means "to the end"; a start past the end is reported as an error for that file.

### Audio details

- Only the first audio track is kept. Embedded cover art is dropped, since it's often larger than a short clip's audio.
- Sample rates the encoder doesn't support (e.g. 96 kHz into MP3) are resampled automatically.
- Browser support: MP3 and M4A play everywhere; Opus plays in Chrome, Firefox and Edge, but Safari support for `.opus` files is recent and patchy, so use M4A or MP3 if Apple devices matter.

### Animated GIFs

- **Image mode** keeps the animation when the output is GIF, WebP or PNG (APNG). JPG, BMP, TIFF and ICO keep only the first frame, with a warning.
- **Video mode** picks up animated GIFs as input. MP4/WebM is usually 5–10× smaller than the GIF; embed it with `<video autoplay loop muted playsinline>`. Transparent GIFs stay transparent in WebM (and MOV/MKV/GIF); in MP4 transparent areas become black.

### Image sequences

When **Videos** is ticked (`-m video`, `both` or `all`), numbered still frames are turned into one video each, using the video output type:

- **Loose frames in the input folder** whose names differ only in the number at the end form one sequence, named after the part before the number. `backdrop_matrix_1786490133_1920x1080_00000.png`, `..._00001.png` and so on become `backdrop_matrix_1786490133_1920x1080.mp4`. Numbers earlier in the name are just part of the name.
- **A subfolder of frames** (for example `input_folder/explosion/`) becomes one sequence named after the folder (`explosion.mp4`), with its images in natural order (`frame2` before `frame10`).

Details:

- A sequence needs at least two frames of the same type. Gaps in the numbering are skipped, and padding doesn't matter (`frame9`, `frame10` work as well as `frame_0009`).
- The frame rate comes from **Image sequences ... fps** in the GUI, `--fps` on the command line, or a prompt in the menu (default 24). The video's length is frames ÷ fps, so 240 frames at 24 fps is 10 seconds.
- Crop, size, quality, cut times and transparency work the same as for videos. Frames with see-through pixels stay transparent in WebM, MOV, MKV and GIF; frames that are RGBA but fully solid are treated as opaque.
- GIF plays at most 50 fps; faster sequences drop frames to 50 fps and keep the same length.
- When images are converted in the same run, frames that belong to a sequence are only turned into the video, not also converted one by one. A run of numbered photos such as `IMG_0001.jpg`, `IMG_0002.jpg` would count as a sequence too, so convert photos with **Images** alone.

### Output naming

`photo.jpg` becomes `photo.webp` in the output folder. If several inputs would produce the same name (for example `photo.jpg` and `photo.png`), the source extension is added to each: `photo-jpg.webp` and `photo-png.webp`. A sequence that clashes gets its frame type (`shot-png.mp4`), or `-frames` for a subfolder. Existing files in the output folder with the same name are overwritten.

## Troubleshooting

- **"ffmpeg not found"**: install ffmpeg and add it to your `PATH`, or run `pip install imageio-ffmpeg`.
- **YouTube downloads stopped working**: click **Update downloader** in the YouTube tab and restart the app, or run `python youtube.py --update`. Use Python 3.11 or newer; older versions of Python only get an outdated yt-dlp.
- **A YouTube video asks you to sign in**: private, members-only and age-restricted videos can't be downloaded, because the app doesn't use your YouTube account.
- **"No image files found"**: check that your files are directly inside the input folder and have a supported extension.
- **A file fails to convert**: the error is printed and the script moves on to the next file.
- **Invalid ratio or size**: use the `W:H` form for ratios (`16:9`) and `WxH` for sizes (`1920x1080`).

## License

See [LICENSE](LICENSE).
