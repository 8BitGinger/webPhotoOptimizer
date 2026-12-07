"""Tells launch_gui.bat and setup.ps1 whether this Python can run the app.

Prints the pip packages that are missing, one per line. Exit codes:
  0  ready
  3  a required package is missing
  4  only optional packages are missing (the app starts, but some features won't work)
  5  this Python is too old or has no tkinter
Anything else means Python itself didn't run.
"""
import sys

if sys.version_info < (3, 11):  # needed by yt-dlp
    sys.exit(5)

import shutil
from importlib.util import find_spec

if not find_spec('tkinter') or not find_spec('_tkinter'):
    sys.exit(5)

required = [package for module, package in (('PIL', 'pillow'), ('tqdm', 'tqdm')) if not find_spec(module)]
optional = []
if not shutil.which('ffmpeg') and not find_spec('imageio_ffmpeg'):
    optional.append('imageio-ffmpeg')
if not find_spec('yt_dlp'):
    optional.append('yt-dlp[default,deno]')

for package in required + optional:
    print(package)
sys.exit(3 if required else 4 if optional else 0)
