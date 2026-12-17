import ctypes
import os
import queue
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import crop_editor
import script
import youtube

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ICON_PATH = os.path.join(BASE_DIR, 'dino.ico')

# Dark colour scheme
BG = '#1e1f22'        # window background
SURFACE = '#2b2d31'   # inputs, buttons, log
BORDER = '#3c3f45'
FG = '#e3e5e8'        # main text
MUTED = '#8e9297'     # hints and disabled text
ACCENT = '#5b8def'    # progress bar, focus, selection

SOUND_CHOICES = [
    ('Keep it in the video', 'keep'),
    ('Split out: silent video + separate audio file', 'split'),
    ('Audio only: just the sound, no video file', 'only'),
]

DEINTERLACE_CHOICES = [
    ('Auto: only interlaced videos', 'auto'),
    ('Always: every video', 'on'),
    ('Off', 'off'),
]


def browse_folder(var):
    folder = filedialog.askdirectory(initialdir=var.get() if os.path.isdir(var.get()) else BASE_DIR)
    if folder:
        var.set(os.path.normpath(folder))


def open_folder(var):
    folder = var.get()
    os.makedirs(folder, exist_ok=True)
    os.startfile(folder)


def folder_row(parent, row, label, var):
    ttk.Label(parent, text=label).grid(row=row, column=0, sticky='w', pady=2)
    ttk.Entry(parent, textvariable=var).grid(row=row, column=1, sticky='ew', padx=6, pady=2)
    ttk.Button(parent, text='Browse...', command=lambda: browse_folder(var)).grid(row=row, column=2)
    ttk.Button(parent, text='Open', command=lambda: open_folder(var)).grid(row=row, column=3, padx=(4, 0))


class LogBox(ttk.Frame):
    """A read-only, scrolling list of messages."""

    def __init__(self, parent):
        super().__init__(parent)
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        self.text = tk.Text(self, height=10, state='disabled', wrap='word', bg=SURFACE, fg=FG,
                            insertbackground=FG, selectbackground=ACCENT, relief='flat',
                            highlightthickness=1, highlightbackground=BORDER, highlightcolor=BORDER)
        self.text.grid(row=0, column=0, sticky='nsew')
        scroll = ttk.Scrollbar(self, command=self.text.yview)
        scroll.grid(row=0, column=1, sticky='ns')
        self.text['yscrollcommand'] = scroll.set

    def add(self, message):
        self.text.configure(state='normal')
        self.text.insert('end', message + '\n')
        self.text.see('end')
        self.text.configure(state='disabled')


class App(ttk.Frame):
    """The Convert tab: everything that turns files in the input folder into files in the output folder."""

    def __init__(self, parent):
        super().__init__(parent, padding=12)
        self.root = self.winfo_toplevel()
        self.messages = queue.Queue()
        self.cancel_requested = threading.Event()
        self.worker = None
        self.current_file = None
        self.crops = {}  # file name -> crop made in the visual crop editor
        self.crop_folder = None
        self.editor = None

        self.input_var = tk.StringVar(value=script.DEFAULT_INPUT)
        self.output_var = tk.StringVar(value=script.DEFAULT_OUTPUT)
        self.do_image = tk.BooleanVar(value=True)
        self.do_video = tk.BooleanVar(value=False)
        self.do_audio = tk.BooleanVar(value=False)
        self.image_fmt = tk.StringVar(value='webp')
        self.video_fmt = tk.StringVar(value='mp4')
        self.audio_fmt = tk.StringVar(value='mp3')
        self.sound = tk.StringVar(value='keep')
        self.keep_metadata = tk.BooleanVar(value=False)
        self.remove_bg = tk.BooleanVar(value=False)
        self.keep_alpha = tk.BooleanVar(value=True)
        self.deinterlace_var = tk.StringVar(value=DEINTERLACE_CHOICES[0][0])
        self.shape_var = tk.StringVar(value=script.SHAPE_CHOICES[0][0])
        self.radius_var = tk.StringVar(value='10')
        self.trim_start = tk.StringVar()
        self.trim_end = tk.StringVar()
        self.fps_var = tk.StringVar(value=f'{script.DEFAULT_FPS:g}')

        self.ratio_var = tk.StringVar(value=script.RATIO_CHOICES[0][0])
        self.size_var = tk.StringVar(value=script.SIZE_CHOICES[3][0])
        self.quality_var = tk.StringVar(value=script.QUALITY_CHOICES[2][0])
        self.ratio_custom = tk.StringVar()
        self.size_custom = tk.StringVar()
        self.quality_custom = tk.StringVar()

        self.build()
        self.update_state()
        self.poll()

    # ---------- layout ----------

    def build(self):
        self.columnconfigure(1, weight=1)
        row = 0

        for label, var in (('Input folder', self.input_var), ('Output folder', self.output_var)):
            folder_row(self, row, label, var)
            row += 1

        # What to convert
        box = ttk.LabelFrame(self, text='What to convert', padding=8)
        box.grid(row=row, column=0, columnspan=4, sticky='ew', pady=(10, 0))
        box.columnconfigure(2, weight=1)
        row += 1

        def media_row(r, text, flag, fmt_var, formats):
            ttk.Checkbutton(box, text=text, variable=flag, command=self.update_state).grid(row=r, column=0, sticky='w')
            ttk.Label(box, text='to').grid(row=r, column=1, padx=6)
            combo = ttk.Combobox(box, textvariable=fmt_var, values=[f.upper() for f in formats],
                                 state='readonly', width=8)
            combo.grid(row=r, column=2, sticky='w')
            combo.bind('<<ComboboxSelected>>', lambda e: self.update_state())
            return combo

        self.image_combo = media_row(0, 'Images', self.do_image, self.image_fmt, script.IMAGE_FORMATS)
        self.video_combo = media_row(1, 'Videos', self.do_video, self.video_fmt, script.VIDEO_FORMATS)
        self.audio_combo = media_row(2, 'Audio', self.do_audio, self.audio_fmt, script.AUDIO_FORMATS)
        for var, combo in ((self.image_fmt, self.image_combo), (self.video_fmt, self.video_combo),
                           (self.audio_fmt, self.audio_combo)):
            combo.set(var.get().upper())

        ttk.Label(box, text='Video sound').grid(row=3, column=0, sticky='w', pady=(8, 0))
        self.sound_buttons = []
        for n, (text, value) in enumerate(SOUND_CHOICES):
            rb = ttk.Radiobutton(box, text=text, value=value, variable=self.sound, command=self.update_state)
            rb.grid(row=3 + n, column=1, columnspan=3, sticky='w', pady=(8 if n == 0 else 0, 0))
            self.sound_buttons.append(rb)
        ttk.Label(box, text='Audio from videos uses the Audio type above.', style='Hint.TLabel').grid(
            row=6, column=1, columnspan=3, sticky='w')

        # Options
        opts = ttk.LabelFrame(self, text='Options', padding=8)
        opts.grid(row=row, column=0, columnspan=4, sticky='ew', pady=(10, 0))
        opts.columnconfigure(1, weight=1)
        row += 1

        self.ratio_combo, self.ratio_entry = self.option_row(
            opts, 0, 'Crop to ratio', self.ratio_var, [l for l, _ in script.RATIO_CHOICES], self.ratio_custom, 'e.g. 5:4')
        crop_row = ttk.Frame(opts)
        crop_row.grid(row=1, column=1, columnspan=3, sticky='w', padx=6, pady=2)
        self.visual_btn = ttk.Button(crop_row, text='Visual crop...', command=self.open_crop_editor)
        self.visual_btn.grid(row=0, column=0)
        self.clear_crops_btn = ttk.Button(crop_row, text='Clear', command=self.clear_crops)
        self.clear_crops_btn.grid(row=0, column=1, padx=6)
        self.crop_status = tk.StringVar()
        ttk.Label(crop_row, textvariable=self.crop_status, style='Hint.TLabel').grid(row=0, column=2)
        self.size_combo, self.size_entry = self.option_row(
            opts, 2, 'Maximum size', self.size_var, [l for l, _ in script.SIZE_CHOICES], self.size_custom, 'e.g. 1600x900')
        self.quality_combo, self.quality_entry = self.option_row(
            opts, 3, 'Quality', self.quality_var, [l for l, _ in script.QUALITY_CHOICES], self.quality_custom, '1-100')
        # Shape reuses the option row layout; its entry is the corner radius, live only for rounded corners
        self.shape_combo, self.radius_entry = self.option_row(
            opts, 4, 'Image shape', self.shape_var, [l for l, _ in script.SHAPE_CHOICES], self.radius_var,
            'corner radius % (50 = round); 1:1 crop for a true circle')
        self.bg_check = ttk.Checkbutton(opts, text='Remove background from images (needs rembg; JPG/BMP get white)',
                                        variable=self.remove_bg)
        self.bg_check.grid(row=5, column=0, columnspan=4, sticky='w', pady=(6, 0))

        trim_row = ttk.Frame(opts)
        trim_row.grid(row=6, column=0, columnspan=4, sticky='w', pady=(6, 0))
        ttk.Label(trim_row, text='Cut videos: from').grid(row=0, column=0)
        self.trim_start_entry = ttk.Entry(trim_row, textvariable=self.trim_start, width=9)
        self.trim_start_entry.grid(row=0, column=1, padx=6)
        ttk.Label(trim_row, text='to').grid(row=0, column=2)
        self.trim_end_entry = ttk.Entry(trim_row, textvariable=self.trim_end, width=9)
        self.trim_end_entry.grid(row=0, column=3, padx=6)
        ttk.Label(trim_row, text='e.g. 0:30 to 1:01 (blank = start / end of video)', style='Hint.TLabel').grid(
            row=0, column=4)

        fps_row = ttk.Frame(opts)
        fps_row.grid(row=7, column=0, columnspan=4, sticky='w', pady=(6, 0))
        ttk.Label(fps_row, text='Image sequences:').grid(row=0, column=0)
        self.fps_entry = ttk.Entry(fps_row, textvariable=self.fps_var, width=6)
        self.fps_entry.grid(row=0, column=1, padx=6)
        ttk.Label(fps_row, text='fps').grid(row=0, column=2)
        ttk.Label(fps_row, text='numbered frames (name_00000.png, name_00001.png...) or a subfolder of frames '
                               'become one video', style='Hint.TLabel').grid(row=0, column=3, padx=(6, 0))

        self.alpha_check = ttk.Checkbutton(
            opts, text='Keep video transparency (WEBM, MOV, MKV, GIF; MP4 gets black; MOV becomes ProRes 4444)',
            variable=self.keep_alpha)
        self.alpha_check.grid(row=8, column=0, columnspan=4, sticky='w', pady=(6, 0))

        deint_row = ttk.Frame(opts)
        deint_row.grid(row=9, column=0, columnspan=4, sticky='w', pady=(6, 0))
        ttk.Label(deint_row, text='De-interlace videos:').grid(row=0, column=0)
        self.deinterlace_combo = ttk.Combobox(deint_row, textvariable=self.deinterlace_var, state='readonly',
                                              values=[l for l, _ in DEINTERLACE_CHOICES], width=34)
        self.deinterlace_combo.grid(row=0, column=1, padx=6)
        ttk.Label(deint_row, text='removes comb-like lines in old TV / camcorder footage',
                  style='Hint.TLabel').grid(row=0, column=2)

        ttk.Checkbutton(opts, text='Keep metadata (camera info, date, GPS location, audio tags)',
                        variable=self.keep_metadata).grid(row=10, column=0, columnspan=4, sticky='w', pady=(6, 0))

        # Run controls
        controls = ttk.Frame(self)
        controls.grid(row=row, column=0, columnspan=4, sticky='ew', pady=(12, 0))
        controls.columnconfigure(2, weight=1)
        row += 1
        self.start_btn = ttk.Button(controls, text='Convert', command=self.start)
        self.start_btn.grid(row=0, column=0)
        self.stop_btn = ttk.Button(controls, text='Stop', command=self.cancel_requested.set, state='disabled')
        self.stop_btn.grid(row=0, column=1, padx=6)
        self.progress = ttk.Progressbar(controls, mode='determinate')
        self.progress.grid(row=0, column=2, sticky='ew', padx=(6, 0))
        self.status = tk.StringVar()
        ttk.Label(self, textvariable=self.status).grid(row=row, column=0, columnspan=4, sticky='w', pady=(4, 0))
        row += 1

        self.log_box = LogBox(self)
        self.log_box.grid(row=row, column=0, columnspan=4, sticky='nsew', pady=(8, 0))
        self.rowconfigure(row, weight=1)
        self.log = self.log_box.add

    def option_row(self, parent, r, label, var, values, custom_var, hint):
        ttk.Label(parent, text=label).grid(row=r, column=0, sticky='w', pady=2)
        combo = ttk.Combobox(parent, textvariable=var, values=values, state='readonly', width=40)
        combo.grid(row=r, column=1, sticky='w', padx=6, pady=2)
        combo.bind('<<ComboboxSelected>>', lambda e: self.update_state())
        entry = ttk.Entry(parent, textvariable=custom_var, width=14)
        entry.grid(row=r, column=2, pady=2)
        ttk.Label(parent, text=hint, style='Hint.TLabel').grid(row=r, column=3, padx=(6, 0), sticky='w')
        return combo, entry

    # ---------- state ----------

    def formats(self):
        """Resolve the form into the output type for each media kind (None = not converted)."""
        video_on = self.do_video.get()
        sound = self.sound.get() if video_on else 'keep'
        image_fmt = self.image_combo.get().lower() if self.do_image.get() else None
        video_fmt = self.video_combo.get().lower() if video_on and sound != 'only' else None
        audio_fmt = self.audio_combo.get().lower() if self.do_audio.get() else None
        split_fmt = self.audio_combo.get().lower() if video_on and sound != 'keep' else None
        return image_fmt, video_fmt, audio_fmt, split_fmt, sound == 'only'

    def update_state(self):
        image_fmt, video_fmt, audio_fmt, split_fmt, audio_only = self.formats()

        def enable(widget, on, readonly=False):
            widget.configure(state=('readonly' if readonly else 'normal') if on else 'disabled')

        enable(self.image_combo, self.do_image.get(), readonly=True)
        enable(self.video_combo, self.do_video.get() and not audio_only, readonly=True)
        enable(self.audio_combo, self.do_audio.get() or split_fmt is not None, readonly=True)
        for rb in self.sound_buttons:
            rb.configure(state='normal' if self.do_video.get() else 'disabled')

        # Cropping and resizing only apply when images or video are written
        visual = bool(image_fmt or video_fmt)
        for combo, entry in ((self.ratio_combo, self.ratio_entry), (self.size_combo, self.size_entry)):
            enable(combo, visual, readonly=True)
            enable(entry, visual and combo.get() == 'Custom...')

        self.bg_check.configure(state='normal' if image_fmt else 'disabled')
        enable(self.shape_combo, bool(image_fmt), readonly=True)
        enable(self.radius_entry, bool(image_fmt) and dict(script.SHAPE_CHOICES)[self.shape_combo.get()] == 'rounded')
        self.alpha_check.configure(state='normal' if video_fmt in script.ALPHA_VIDEO_FORMATS else 'disabled')
        self.visual_btn.configure(state='normal' if image_fmt else 'disabled')
        self.clear_crops_btn.configure(state='normal' if image_fmt and self.crops else 'disabled')
        n = len(self.crops)
        self.crop_status.set(f"{n} image{'s' if n != 1 else ''} cropped by hand; the rest use the ratio above"
                             if n else 'Move, zoom, flip and tilt each image under a crop frame')
        for entry in (self.trim_start_entry, self.trim_end_entry):
            enable(entry, self.do_video.get())
        enable(self.fps_entry, bool(video_fmt))
        enable(self.deinterlace_combo, bool(video_fmt), readonly=True)

        # Quality is ignored by always-lossless formats
        uses_quality = any(f and f not in script.FIXED_QUALITY_FORMATS
                           for f in (image_fmt, video_fmt, audio_fmt, split_fmt))
        enable(self.quality_combo, uses_quality, readonly=True)
        enable(self.quality_entry, uses_quality and self.quality_combo.get() == 'Custom...')

    def read_choice(self, combo, choices, custom_var, parser):
        label = combo.get()
        value = dict(choices)[label]
        if value is script.CUSTOM:
            value = parser(custom_var.get())
        return value

    def collect_settings(self):
        image_fmt, video_fmt, audio_fmt, split_fmt, audio_only = self.formats()
        if not (image_fmt or video_fmt or audio_fmt or audio_only):
            raise ValueError("Tick at least one of Images, Videos or Audio.")

        ratio = size = None
        quality = script.LOSSLESS
        if str(self.ratio_combo.cget('state')) != 'disabled':
            ratio = self.read_choice(self.ratio_combo, script.RATIO_CHOICES, self.ratio_custom, script.parse_ratio)
            size = self.read_choice(self.size_combo, script.SIZE_CHOICES, self.size_custom, script.parse_size)
        if str(self.quality_combo.cget('state')) != 'disabled':
            quality = self.read_choice(self.quality_combo, script.QUALITY_CHOICES, self.quality_custom,
                                       script.parse_quality)

        trim = None
        if self.do_video.get():
            trim = script.parse_trim(self.trim_start.get(), self.trim_end.get())

        fps = script.parse_fps(self.fps_var.get()) if video_fmt else script.DEFAULT_FPS

        shape, radius = None, 10
        if image_fmt:
            shape = dict(script.SHAPE_CHOICES)[self.shape_combo.get()]
            if shape == 'rounded':
                radius = script.parse_radius(self.radius_var.get())

        crops = None
        if image_fmt and self.crops and script.same_folder(self.crop_folder, self.input_var.get()):
            crops = dict(self.crops)

        return dict(input_folder=self.input_var.get(), output_folder=self.output_var.get(),
                    image_fmt=image_fmt, video_fmt=video_fmt, audio_fmt=audio_fmt, ratio=ratio, size=size,
                    quality=quality, keep_metadata=self.keep_metadata.get(), split_audio_fmt=split_fmt,
                    audio_only=audio_only, remove_bg=bool(image_fmt) and self.remove_bg.get(), trim=trim,
                    crops=crops, keep_alpha=self.keep_alpha.get(), shape=shape, radius=radius, fps=fps,
                    deinterlace=dict(DEINTERLACE_CHOICES)[self.deinterlace_combo.get()])

    # ---------- actions ----------

    def open_crop_editor(self):
        if self.editor and self.editor.winfo_exists():
            self.editor.lift()
            return
        folder = self.input_var.get()
        if not os.path.isdir(folder):
            messagebox.showerror('Input folder not found', f"'{folder}' does not exist.")
            return
        files = script.collect_files(folder, 'image')
        if not files:
            messagebox.showinfo('No images', f"There are no images in '{folder}' to crop.")
            return
        if not (self.crop_folder and script.same_folder(self.crop_folder, folder)):
            self.crops.clear()  # crops belong to the files of one folder
        self.crop_folder = folder
        ratio = self.ratio_combo.get() if str(self.ratio_combo.cget('state')) != 'disabled'             else script.RATIO_CHOICES[0][0]
        theme = dict(bg=BG, surface=SURFACE, border=BORDER, fg=FG, muted=MUTED, accent=ACCENT)
        self.editor = crop_editor.CropEditor(self.root, folder, files, self.crops, ratio, self.ratio_custom.get(),
                                             theme, self.update_state)
        if sys.platform == 'win32':
            dark_title_bar(self.editor)

    def clear_crops(self):
        if self.editor and self.editor.winfo_exists():
            self.editor.destroy()
        self.crops.clear()
        self.update_state()

    def start(self):
        try:
            settings = self.collect_settings()
        except ValueError as e:
            messagebox.showerror('Check your settings', str(e))
            return
        if not os.path.isdir(settings['input_folder']):
            messagebox.showerror('Input folder not found', f"'{settings['input_folder']}' does not exist.")
            return
        if script.same_folder(settings['input_folder'], settings['output_folder']):
            messagebox.showerror('Choose a different output folder',
                                 'The output folder must be different from the input folder, '
                                 'or your original files could be overwritten.')
            return

        self.cancel_requested.clear()
        self.current_file = None
        self.start_btn.configure(state='disabled')
        self.stop_btn.configure(state='normal')
        self.progress.configure(value=0)
        self.log('Starting...')

        def run():
            try:
                script.process_folder(
                    **settings,
                    log=lambda m: self.messages.put(('log', m)),
                    progress=lambda *args: self.messages.put(('progress', *args)),
                    cancel=self.cancel_requested.is_set)
                self.messages.put(('done',))
            except Exception as e:
                self.messages.put(('error', str(e)))

        self.worker = threading.Thread(target=run, daemon=True)
        self.worker.start()

    def poll(self):
        """Drain messages from the worker thread; Tk widgets must only be touched from this thread."""
        try:
            while True:
                kind, *data = self.messages.get_nowait()
                if kind == 'log':
                    self.log(data[0])
                elif kind == 'progress':
                    done, total, current, fraction = data
                    self.progress.configure(maximum=max(total, 1), value=done + (fraction or 0))
                    if current:  # large videos can take minutes, so show what is being worked on
                        percent = f" - {fraction:.0%}" if fraction is not None else ''
                        self.status.set(f"Converting {done + 1} of {total}: {current}{percent}")
                        if current != self.current_file:
                            self.log(f"Converting {current}")
                            self.current_file = current
                else:
                    self.status.set('')
                    if kind == 'error':
                        self.log(f'Error: {data[0]}')
                    elif not self.cancel_requested.is_set():  # a stop already logged that it stopped
                        self.log('Finished.')
                    self.start_btn.configure(state='normal')
                    self.stop_btn.configure(state='disabled')
        except queue.Empty:
            pass
        self.root.after(100, self.poll)


class YouTubeTab(ttk.Frame):
    """Saves the audio, or the video with its audio, from YouTube links (see youtube.py)."""

    def __init__(self, parent):
        super().__init__(parent, padding=12)
        self.messages = queue.Queue()
        self.cancel_requested = threading.Event()

        self.links_var = tk.StringVar()
        self.output_var = tk.StringVar(value=script.DEFAULT_OUTPUT)
        self.mode = tk.StringVar(value='audio')
        self.playlist = tk.BooleanVar(value=False)
        self.status = tk.StringVar()

        self.build()
        self.update_state()
        self.poll()

    def build(self):
        self.columnconfigure(1, weight=1)

        ttk.Label(self, text='YouTube link').grid(row=0, column=0, sticky='w', pady=2)
        self.links_entry = ttk.Entry(self, textvariable=self.links_var)
        self.links_entry.grid(row=0, column=1, sticky='ew', padx=6, pady=2)
        self.links_entry.bind('<Return>', lambda e: self.start())
        ttk.Button(self, text='Paste', command=self.paste).grid(row=0, column=2, sticky='ew')
        ttk.Button(self, text='Clear', command=lambda: self.links_var.set('')).grid(
            row=0, column=3, sticky='ew', padx=(4, 0))
        ttk.Label(self, text='Separate several links with spaces.', style='Hint.TLabel').grid(
            row=1, column=1, sticky='w', padx=6)
        folder_row(self, 2, 'Save to', self.output_var)

        box = ttk.LabelFrame(self, text='What to save', padding=8)
        box.grid(row=3, column=0, columnspan=4, sticky='ew', pady=(10, 0))

        def mode_row(r, text, value, label, choices, default):
            ttk.Radiobutton(box, text=text, value=value, variable=self.mode, command=self.update_state).grid(
                row=r, column=0, sticky='w', pady=2)
            ttk.Label(box, text=label).grid(row=r, column=1, sticky='w', padx=(16, 6))
            combo = ttk.Combobox(box, values=[l for l, _ in choices], state='readonly', width=40)
            combo.current([v for _, v in choices].index(default))
            combo.grid(row=r, column=2, sticky='w')
            return combo

        self.audio_combo = mode_row(0, 'Audio only', 'audio', 'File type', youtube.AUDIO_CHOICES, 'mp3')
        self.resolution_combo = mode_row(1, 'Video with audio (MP4)', 'video', 'Up to', youtube.RESOLUTION_CHOICES,
                                         youtube.DEFAULT_RESOLUTION)
        ttk.Label(box, text='Above 1080p YouTube only has VP9/AV1 video, which some older players and editors '
                            "can't open.", style='Hint.TLabel').grid(row=2, column=0, columnspan=3, sticky='w')
        ttk.Checkbutton(box, text='Download the whole playlist when the link has one', variable=self.playlist).grid(
            row=3, column=0, columnspan=3, sticky='w', pady=(6, 0))

        controls = ttk.Frame(self)
        controls.grid(row=4, column=0, columnspan=4, sticky='ew', pady=(12, 0))
        controls.columnconfigure(2, weight=1)
        self.start_btn = ttk.Button(controls, text='Download', command=self.start)
        self.start_btn.grid(row=0, column=0)
        self.stop_btn = ttk.Button(controls, text='Stop', command=self.stop, state='disabled')
        self.stop_btn.grid(row=0, column=1, padx=6)
        self.progress = ttk.Progressbar(controls, mode='determinate', maximum=1)
        self.progress.grid(row=0, column=2, sticky='ew', padx=6)
        self.update_btn = ttk.Button(controls, text='Update downloader', command=self.update_downloader)
        self.update_btn.grid(row=0, column=3)
        # A long video title must not widen the window, so the label takes the width it is given
        ttk.Label(self, textvariable=self.status, width=1).grid(row=5, column=0, columnspan=4, sticky='ew', pady=(4, 0))

        self.log_box = LogBox(self)
        self.log_box.grid(row=6, column=0, columnspan=4, sticky='nsew', pady=(8, 0))
        self.rowconfigure(6, weight=1)
        self.log = self.log_box.add
        if not youtube.have_ytdlp():
            self.log('yt-dlp is not installed yet. Click "Update downloader" to install it.')

    def update_state(self):
        audio = self.mode.get() == 'audio'
        self.audio_combo.configure(state='readonly' if audio else 'disabled')
        self.resolution_combo.configure(state='disabled' if audio else 'readonly')

    def paste(self):
        try:
            self.links_var.set(' '.join(self.clipboard_get().split()))
        except tk.TclError:  # the clipboard is empty or holds something other than text
            pass

    def start(self):
        if str(self.start_btn.cget('state')) == 'disabled':  # Enter was pressed during a download
            return
        try:
            links = youtube.parse_links(self.links_var.get(), self.playlist.get())
        except ValueError as e:
            messagebox.showerror('Check the link', str(e))
            return
        settings = dict(links=links, output_folder=self.output_var.get(), mode=self.mode.get(),
                        audio_fmt=dict(youtube.AUDIO_CHOICES)[self.audio_combo.get()],
                        resolution=dict(youtube.RESOLUTION_CHOICES)[self.resolution_combo.get()],
                        playlist=self.playlist.get())
        self.cancel_requested.clear()

        def job(log):
            _, failed = youtube.download(**settings, log=log, cancel=self.cancel_requested.is_set,
                                         progress=lambda *args: self.messages.put(('progress', *args)))
            if not self.cancel_requested.is_set():  # a stop already logged that it stopped
                log(f'Finished, {failed} not downloaded.' if failed else 'Finished.')

        self.stop_btn.configure(state='normal')
        self.run(job)

    def stop(self):
        self.cancel_requested.set()
        self.stop_btn.configure(state='disabled')
        self.status.set('Stopping...')

    def update_downloader(self):
        self.status.set('Updating...')
        self.run(youtube.update_ytdlp)

    def run(self, job):
        """Run job(log) on a worker thread; poll() shows what it reports."""
        self.start_btn.configure(state='disabled')
        self.update_btn.configure(state='disabled')
        self.progress.configure(value=0)

        def work():
            try:
                job(lambda message: self.messages.put(('log', message)))
            except Exception as e:
                self.messages.put(('log', f'Error: {e}'))
            self.messages.put(('done',))

        threading.Thread(target=work, daemon=True).start()

    def poll(self):
        """Drain messages from the worker thread; Tk widgets must only be touched from this thread."""
        try:
            while True:
                kind, *data = self.messages.get_nowait()
                if kind == 'log':
                    self.log(data[0])
                elif kind == 'progress':
                    text, fraction = data
                    if not self.cancel_requested.is_set():
                        self.status.set(text if fraction is None else f'{fraction:.0%}  {text}')
                    if fraction is not None:
                        self.progress.configure(value=fraction)
                else:
                    self.status.set('')
                    self.progress.configure(value=0)
                    self.start_btn.configure(state='normal')
                    self.update_btn.configure(state='normal')
                    self.stop_btn.configure(state='disabled')
        except queue.Empty:
            pass
        self.after(100, self.poll)


def apply_dark_theme(root):
    root.configure(bg=BG)
    style = ttk.Style(root)
    style.theme_use('clam')  # the native Windows theme ignores most colour settings

    style.configure('.', background=BG, foreground=FG, fieldbackground=SURFACE, bordercolor=BORDER,
                    lightcolor=BORDER, darkcolor=BORDER, troughcolor=SURFACE, focuscolor=ACCENT,
                    selectbackground=ACCENT, selectforeground='#ffffff', insertcolor=FG, arrowcolor=FG)
    style.map('.', foreground=[('disabled', MUTED)])

    style.configure('TLabelframe', background=BG, bordercolor=BORDER)
    style.configure('TLabelframe.Label', background=BG, foreground=FG)
    style.configure('Hint.TLabel', foreground=MUTED)

    style.configure('TButton', background=SURFACE, padding=(10, 4))
    style.map('TButton', background=[('disabled', BG), ('pressed', BORDER), ('active', BORDER)])

    for widget in ('TCheckbutton', 'TRadiobutton'):
        style.configure(widget, background=BG, indicatorbackground=SURFACE, indicatorforeground=FG)
        style.map(widget, background=[('active', BG)],
                  indicatorbackground=[('selected', ACCENT), ('disabled', BG), ('active', BORDER)])

    style.configure('TNotebook', background=BG, tabmargins=(8, 8, 8, 0))
    style.configure('TNotebook.Tab', background=BG, foreground=MUTED, padding=(14, 5))
    style.map('TNotebook.Tab', background=[('selected', SURFACE), ('active', BORDER)], foreground=[('selected', FG)],
              padding=[('selected', (14, 5))])  # clam shrinks the selected tab otherwise

    style.configure('TEntry', fieldbackground=SURFACE)
    style.map('TEntry', fieldbackground=[('disabled', BG)])
    style.configure('TCombobox', fieldbackground=SURFACE, background=SURFACE)
    style.map('TCombobox', fieldbackground=[('disabled', BG), ('readonly', SURFACE)],
              foreground=[('disabled', MUTED), ('readonly', FG)],
              selectbackground=[('readonly', SURFACE)], selectforeground=[('readonly', FG)],
              background=[('active', BORDER)])
    # The combobox drop-down list is a plain Tk listbox, styled through the option database
    root.option_add('*TCombobox*Listbox.background', SURFACE)
    root.option_add('*TCombobox*Listbox.foreground', FG)
    root.option_add('*TCombobox*Listbox.selectBackground', ACCENT)
    root.option_add('*TCombobox*Listbox.selectForeground', '#ffffff')

    style.configure('Horizontal.TProgressbar', background=ACCENT, troughcolor=SURFACE)
    style.configure('Vertical.TScrollbar', background=SURFACE, troughcolor=BG, arrowcolor=FG)
    style.map('Vertical.TScrollbar', background=[('active', BORDER)])


def dark_title_bar(root):
    """Ask Windows 10/11 to draw this window's title bar dark. Older Windows ignores it."""
    try:
        root.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
        value = ctypes.c_int(1)
        for attribute in (20, 19):  # DWMWA_USE_IMMERSIVE_DARK_MODE (20 on newer builds, 19 on older)
            if ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attribute, ctypes.byref(value),
                                                          ctypes.sizeof(value)) == 0:
                break
    except (AttributeError, OSError):
        pass


def set_icon(root):
    if not os.path.exists(ICON_PATH):
        return
    if sys.platform == 'win32':
        # Without its own app ID, Windows groups the window under python.exe and shows Python's icon
        # on the taskbar instead of ours
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID('webPhotoOptimizer.gui')
        except (AttributeError, OSError):
            pass
    try:
        root.iconbitmap(default=ICON_PATH)  # default= also applies it to dialogs
    except tk.TclError:
        pass


def main():
    root = tk.Tk()
    set_icon(root)
    apply_dark_theme(root)
    if sys.platform == 'win32':
        dark_title_bar(root)
    root.title('Web Media Optimizer')
    root.minsize(640, 600)
    tabs = ttk.Notebook(root)
    tabs.add(App(tabs), text='Convert files')
    tabs.add(YouTubeTab(tabs), text='YouTube')
    tabs.grid(sticky='nsew')
    root.columnconfigure(0, weight=1)
    root.rowconfigure(0, weight=1)
    root.mainloop()


if __name__ == '__main__':
    main()
