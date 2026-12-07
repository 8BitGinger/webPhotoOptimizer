"""Save the audio, or the video with its audio, from YouTube links (uses yt-dlp).

    python youtube.py audio LINK            -> MP3
    python youtube.py video LINK            -> MP4
    python youtube.py --update              -> install or update yt-dlp

Run with no arguments for interactive mode. The GUI's YouTube tab uses the same functions.
"""
import argparse
import importlib.util
import os
import re
import shutil
import subprocess
import sys
import tempfile
from urllib.parse import parse_qs, urlsplit

import script

# default: yt-dlp's recommended extras, including the scripts that solve YouTube's JavaScript challenges.
# deno: the JavaScript runtime those scripts run in. Without both, many formats are missing or blocked.
PACKAGE = 'yt-dlp[default,deno]'

AUDIO_CHOICES = [
    ('MP3   Plays everywhere', 'mp3'),
    ("M4A   YouTube's own AAC, not re-encoded", 'm4a'),
    ("OPUS  YouTube's own Opus, not re-encoded", 'opus'),
    ('WAV   Uncompressed, for editing (large)', 'wav'),
]
AUDIO_FORMATS = tuple(value for _, value in AUDIO_CHOICES)

RESOLUTION_CHOICES = [
    ('Best available (up to 4K/8K)', None),
    ('2160p  4K', 2160),
    ('1440p  QHD', 1440),
    ('1080p  Full HD', 1080),
    ('720p   HD', 720),
    ('480p', 480),
    ('360p   Smallest', 360),
]
DEFAULT_RESOLUTION = 1080

YOUTUBE_HOSTS = ('youtube.com', 'youtube-nocookie.com', 'youtu.be')
VIDEO_ID = re.compile(r'[\w-]{11}')


def have_ytdlp():
    return importlib.util.find_spec('yt_dlp') is not None


def ensure_streams():
    """Under pythonw (no console) sys.stdout/stderr are None, which libraries that print don't expect."""
    for name in ('stdout', 'stderr'):
        if getattr(sys, name) is None:
            setattr(sys, name, open(os.devnull, 'w'))


def update_ytdlp(log=print):
    """Install or update yt-dlp and Deno with pip. YouTube changes often, and an old yt-dlp stops working."""
    flags = subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0
    log('Getting the latest yt-dlp...')
    result = subprocess.run([sys.executable, '-m', 'pip', 'install', '--upgrade', '--disable-pip-version-check', PACKAGE],
                            capture_output=True, text=True, errors='replace', stdin=subprocess.DEVNULL,
                            creationflags=flags)
    if result.returncode != 0:
        lines = (result.stderr or result.stdout).strip().splitlines()
        raise RuntimeError('Could not update yt-dlp: ' + (lines[-1] if lines else 'pip failed'))
    installed = [line for line in result.stdout.splitlines() if line.startswith('Successfully installed')]
    log(installed[-1] if installed else 'yt-dlp is already up to date.')
    if installed and 'yt_dlp' in sys.modules:
        log('Restart the app to use the new version.')


def parse_links(text, playlist=False):
    """Split text into YouTube links and check each one, so a typo or a channel link fails up front.

    Returns the links to download. Without playlist, a video link that also names a playlist
    (watch?v=...&list=...) means just that video, and a link to a playlist itself is refused.
    """
    links = text.split()
    if not links:
        raise ValueError('Paste a YouTube link first.')
    return [check_link(link, playlist) for link in dict.fromkeys(links)]


def check_link(link, playlist=False):
    url = link if '://' in link else 'https://' + link
    try:
        parts = urlsplit(url)
        host = (parts.hostname or '').lower()
    except ValueError:
        host = ''
    if not any(host == h or host.endswith('.' + h) for h in YOUTUBE_HOSTS):
        raise ValueError(f"'{link}' is not a YouTube link.")

    query = parse_qs(parts.query)
    path = [p for p in parts.path.split('/') if p]
    if host.endswith('youtu.be'):
        video = path[0] if path else ''
    elif path[:1] == ['watch']:
        video = query.get('v', [''])[0]
    elif len(path) > 1 and path[0] in ('shorts', 'live', 'embed', 'v'):
        video = path[1]
    else:
        video = ''
    has_video = VIDEO_ID.fullmatch(video) is not None
    has_list = bool(query.get('list'))

    if playlist and has_list:
        return url
    if has_video:
        return f'https://www.youtube.com/watch?v={video}'
    if has_list:
        raise ValueError(f"'{link}' is a whole playlist. Turn on the playlist option to download all of it.")
    raise ValueError(f"'{link}' is not a link to a YouTube video or playlist.")


def js_runtimes():
    """JavaScript runtimes yt-dlp may use: Deno (from pip or PATH), or an installed Node.js."""
    deno = {}
    try:
        # A per-user pip install puts deno.exe in a folder yt-dlp doesn't search
        from deno import find_deno_bin
        deno = {'path': find_deno_bin()}
    except (ImportError, OSError):
        pass
    return {'deno': deno, 'node': {}}


def format_options(mode, audio_fmt, resolution):
    """yt-dlp options that pick the streams and turn them into the final file."""
    if mode == 'audio':
        # Take the stream that already has the wanted codec, so M4A and Opus are copied without quality loss
        wanted = {'m4a': 'ba[acodec^=mp4a]/', 'opus': 'ba[acodec=opus]/'}.get(audio_fmt, '')
        return {
            'format': wanted + 'ba/b',
            'postprocessors': [
                {'key': 'FFmpegExtractAudio', 'preferredcodec': audio_fmt, 'preferredquality': '0'},  # 0 = best VBR
                {'key': 'FFmpegMetadata'},  # title and artist tags for music players
            ],
        }
    return {
        'format': 'bv*+ba/b',
        # Original language first (not a dub), then the largest picture up to the limit. H.264 + AAC wins
        # at equal size because it plays everywhere; YouTube only has VP9/AV1 above 1080p.
        'format_sort': ['lang', f'res:{resolution}' if resolution else 'res', 'fps', 'vcodec:h264', 'acodec:aac'],
        'merge_output_format': 'mp4',
        'postprocessors': [{'key': 'FFmpegVideoRemuxer', 'preferedformat': 'mp4'}],
    }


class Logger:
    """Passes yt-dlp's warnings and errors on to log() and drops its chatter."""

    def __init__(self, log):
        self.log = log
        self.errors = 0

    def debug(self, message):
        pass

    info = debug

    def warning(self, message):
        self.log(f'Warning: {message}')

    def error(self, message):
        self.errors += 1
        self.log(re.sub(r'^ERROR:\s*', 'Error: ', message))


def download(links, output_folder, mode='audio', audio_fmt='mp3', resolution=DEFAULT_RESOLUTION, playlist=False,
             log=print, progress=None, cancel=None):
    """Download links (from parse_links) into output_folder. Returns (files saved, how many failed).

    mode 'audio' saves just the sound as audio_fmt; 'video' saves an MP4 with sound, at most
    resolution pixels high (None = the best there is).
    progress(text, fraction) describes the current step; fraction is 0-1, or None when unknown.
    cancel(), if given, is polled while downloading and stops everything when it returns True.
    """
    if not have_ytdlp():
        raise RuntimeError(f'Downloading from YouTube needs yt-dlp. Install it with: pip install -U "{PACKAGE}"')
    ffmpeg = script.find_ffmpeg()
    if not ffmpeg:
        raise RuntimeError('ffmpeg not found. Install it, or run: pip install imageio-ffmpeg')
    ensure_streams()
    import yt_dlp
    from yt_dlp.utils import DownloadCancelled

    logger = Logger(log)
    saved, live = [], set()

    def report(text, fraction=None):
        if cancel and cancel():
            raise DownloadCancelled()
        if progress:
            progress(text, fraction)

    def title_of(info):
        place = f"{info['playlist_index']} of {info['n_entries']}: " \
            if info.get('playlist_index') and info.get('n_entries') else ''
        return place + (info.get('title') or info.get('id') or 'video')

    def on_progress(d):
        info = d['info_dict']
        total = d.get('total_bytes') or d.get('total_bytes_estimate')
        fraction = min(1.0, d.get('downloaded_bytes', 0) / total) if total else None
        # Video and audio are separate downloads on YouTube, so say which one the percentage is for
        kind = 'audio' if info.get('vcodec') == 'none' else 'video'
        report(f'Downloading {kind} - {title_of(info)}', fraction)

    def on_postprocess(d):
        if d['status'] == 'started' and d['postprocessor'] != 'MoveFiles':
            report(f"Finishing - {title_of(d['info_dict'])}")

    def check_video(info, *, incomplete=False):
        report(f'Reading - {title_of(info)}')
        if info.get('is_live') or info.get('live_status') == 'is_live':  # would record until the stream ends
            if info.get('id') not in live:
                live.add(info.get('id'))
                log(f"Skipped {info.get('title')}: it is live now. Try again when the stream has ended.")
            return 'live stream'
        return None

    def on_saved(path):
        saved.append(path)
        log(f'Saved {os.path.basename(path)}')

    os.makedirs(output_folder, exist_ok=True)
    # Work in a temporary folder, so a stopped or failed download leaves nothing half-finished behind
    temp = tempfile.mkdtemp(prefix='.youtube-', dir=output_folder)
    options = {
        'paths': {'home': os.path.abspath(output_folder), 'temp': os.path.abspath(temp)},
        # The ID keeps different videos with the same title apart
        'outtmpl': {'default': '%(title).150B [%(id)s].%(ext)s'},
        'windowsfilenames': True,
        'overwrites': True,
        'noplaylist': not playlist,
        'ignoreerrors': True,  # one unavailable video shouldn't stop the rest; Logger counts the errors
        'ffmpeg_location': ffmpeg,
        'js_runtimes': js_runtimes(),
        'logger': logger,
        'noprogress': True,
        'color': 'no_color',
        'match_filter': check_video,
        'progress_hooks': [on_progress],
        'postprocessor_hooks': [on_postprocess],
        'post_hooks': [on_saved],
        **format_options(mode, audio_fmt, resolution),
    }
    try:
        with yt_dlp.YoutubeDL(options) as ydl:
            for link in links:
                report(f'Reading {link}')
                ydl.extract_info(link)
    except DownloadCancelled:
        log('Stopped.')
    finally:
        shutil.rmtree(temp, ignore_errors=True)

    if logger.errors:
        log('If videos that play in your browser fail here, yt-dlp is probably out of date: use "Update downloader" '
            'in the GUI, or run: python youtube.py --update')
    return saved, logger.errors + len(live)


# ---------- command line ----------

def console_progress():
    """A progress(text, fraction) that keeps one console line up to date."""
    width = 0

    def show(text, fraction):
        nonlocal width
        line = (f'{fraction:4.0%} ' if fraction is not None else '     ') + text
        line = line[:shutil.get_terminal_size().columns - 1]
        sys.stdout.write('\r' + line.ljust(width))
        sys.stdout.flush()
        width = len(line)

    def log(message):
        nonlocal width
        sys.stdout.write('\r' + ' ' * width + '\r')
        width = 0
        print(message)

    return show, log


def interactive():
    print('=== YouTube downloader ===')
    print("Saving to 'output_folder'.")
    playlist = False
    while True:
        text = input('\nYouTube link (several can be separated by spaces): ')
        try:
            if 'list=' in text:
                playlist = script.choose('This link is part of a playlist. Download:',
                                         [('Just the video', False), ('The whole playlist', True)])
            links = parse_links(text, playlist)
            break
        except ValueError as e:
            print(f'  {e}')

    mode = script.choose('What do you want to save?', [('Audio only', 'audio'), ('Video with audio (MP4)', 'video')])
    settings = dict(links=links, output_folder=script.DEFAULT_OUTPUT, mode=mode, playlist=playlist)
    if mode == 'audio':
        settings['audio_fmt'] = script.choose('Audio file type:', AUDIO_CHOICES)
    else:
        settings['resolution'] = script.choose(
            'Maximum resolution:', RESOLUTION_CHOICES,
            default=[value for _, value in RESOLUTION_CHOICES].index(DEFAULT_RESOLUTION) + 1)
    return settings


def parse_resolution(text):
    if text.lower() == 'best':
        return None
    m = re.fullmatch(r'(\d{3,4})p?', text.lower())
    if not m:
        raise argparse.ArgumentTypeError(f"invalid resolution '{text}' (use e.g. 1080, 720 or best)")
    return int(m.group(1))


def read_arguments():
    p = argparse.ArgumentParser(description='Save the audio, or the video with its audio, from YouTube links. '
                                            'Run with no arguments for interactive mode.')
    p.add_argument('mode', nargs='?', choices=['audio', 'video'],
                   help='audio = just the sound, video = MP4 with sound')
    p.add_argument('links', nargs='*', metavar='LINK', help='YouTube links (put them in quotes)')
    p.add_argument('-o', '--output', default=script.DEFAULT_OUTPUT,
                   help='folder to save to (default: output_folder next to this script)')
    p.add_argument('-f', '--format', choices=AUDIO_FORMATS, help='audio file type (default: mp3)')
    p.add_argument('-r', '--resolution', type=parse_resolution, default=DEFAULT_RESOLUTION,
                   help=f'maximum video resolution, e.g. 2160, 1080, 720 or best (default: {DEFAULT_RESOLUTION})')
    p.add_argument('-p', '--playlist', action='store_true', help='download the whole playlist a link belongs to')
    p.add_argument('--update', action='store_true', help='install or update yt-dlp, then exit')
    args = p.parse_args()
    if args.update:
        return None
    if not args.mode or not args.links:
        p.error('give a mode and at least one link, e.g. youtube.py audio "https://youtu.be/..."')
    if args.mode == 'video' and args.format:
        p.error('-f is only for audio; videos are always saved as MP4')
    try:
        links = parse_links(' '.join(args.links), args.playlist)
    except ValueError as e:
        p.error(str(e))
    return dict(links=links, output_folder=args.output, mode=args.mode, audio_fmt=args.format or 'mp3',
                resolution=args.resolution, playlist=args.playlist)


def main():
    if sys.stdout is not None:  # titles can hold characters the console's code page can't show
        sys.stdout.reconfigure(errors='replace')
    try:
        settings = interactive() if len(sys.argv) == 1 else read_arguments()
        if settings is None:
            update_ytdlp()
            return
        progress, log = console_progress()
        saved, failed = download(**settings, progress=progress, log=log)
        log(f"Saved {len(saved)} file{'s' if len(saved) != 1 else ''} to {settings['output_folder']}"
            + (f', {failed} failed' if failed else ''))
        if failed:
            sys.exit(1)
    except RuntimeError as e:
        sys.exit(str(e))
    except KeyboardInterrupt:
        sys.exit('\nStopped.')


if __name__ == '__main__':
    main()
