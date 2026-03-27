# -*- coding: utf-8 -*-
import os
import re
import json
import sys
import threading
import subprocess
from pathlib import Path
from pydub import AudioSegment
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from concurrent.futures import ThreadPoolExecutor


def get_base_path():
    """获取资源文件的基础路径（支持打包后运行）"""
    if getattr(sys, "frozen", False):
        return Path(sys._MEIPASS)
    return Path(__file__).parent.parent


def get_config_path():
    """获取配置文件路径（打包后保存到 exe 所在目录）"""
    if getattr(sys, "frozen", False):
        return str(
            Path(sys.executable).parent
            / "resources"
            / "configs"
            / "audio_mixer_config.json"
        )
    return str(
        Path(__file__).parent.parent
        / "resources"
        / "configs"
        / "audio_mixer_config.json"
    )


BASE_PATH = get_base_path()
CONFIG_FILE = get_config_path()


# Windows 任务栏图标支持
if os.name == "nt":
    import ctypes
    from ctypes import wintypes

# 隐藏子进程的cmd窗口
_startupinfo = None
if os.name == "nt":
    _startupinfo = subprocess.STARTUPINFO()
    _startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    _startupinfo.wShowWindow = subprocess.SW_HIDE

# Monkey patch subprocess.Popen 以自动隐藏窗口
_original_popen = subprocess.Popen


class _HiddenPopen(_original_popen):
    def __init__(self, *args, **kwargs):
        if "startupinfo" not in kwargs and _startupinfo is not None:
            kwargs["startupinfo"] = _startupinfo
        super().__init__(*args, **kwargs)


subprocess.Popen = _HiddenPopen

try:
    from tkinterdnd2 import TkinterDnD, DND_FILES

    HAS_DND = True
except ImportError:
    HAS_DND = False


def load_config():
    config = {
        "volume_db": 0,
        "output_format": "wav",
        "output_folder": "",
        "add_suffix": True,
    }
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                saved = json.load(f)
                config.update(saved)
        except:
            pass
    return config


def save_config(config):
    try:
        config_dir = os.path.dirname(CONFIG_FILE)
        if not os.path.exists(config_dir):
            os.makedirs(config_dir)
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(config, f, ensure_ascii=False, indent=2)
    except:
        pass


def parse_filename(filename):
    pattern = r"^(\d{4})_(\d{2})-(\d{2})-(\d{2})_(.+)\.wav$"
    match = re.match(pattern, filename)
    if not match:
        return None

    seq = int(match.group(1))
    minutes = int(match.group(2))
    seconds = int(match.group(3))
    centiseconds = int(match.group(4))
    text = match.group(5)

    timestamp_ms = (minutes * 60 * 1000) + (seconds * 1000) + (centiseconds * 10)

    return {
        "sequence": seq,
        "timestamp_ms": timestamp_ms,
        "text": text,
        "filename": filename,
    }


def get_mix_audio_files(mix_folder):
    audio_files = []
    for f in os.listdir(mix_folder):
        if f.endswith(".wav"):
            parsed = parse_filename(f)
            if parsed:
                audio_files.append(parsed)

    audio_files.sort(key=lambda x: x["sequence"])
    return audio_files


class AudioMixerApp:
    def __init__(self, root):
        self.root = root
        self.root.title("音频混音助手 v1.0.4")
        self.root.geometry("1050x800")
        self.root.resizable(True, True)

        self.audio_extensions = [".mp3", ".wav", ".flac", ".ogg", ".m4a"]

        self.original_audios = []
        self.mix_folders = []
        self.matched_tasks = []

        config = load_config()

        self.output_folder = tk.StringVar(value=config.get("output_folder", ""))
        self.output_format = tk.StringVar(value=config.get("output_format", "wav"))
        self.volume_db = tk.DoubleVar(value=config.get("volume_db", 0))
        self.thread_count = tk.IntVar(value=config.get("thread_count", 4))
        self.add_suffix = tk.BooleanVar(value=config.get("add_suffix", True))
        self.is_processing = False

        self.setup_ui()
        self.setup_drag_drop()

        self.root.protocol("WM_DELETE_WINDOW", self.on_closing)

    def setup_ui(self):
        main_frame = ttk.Frame(self.root, padding="10")
        main_frame.pack(fill=tk.BOTH, expand=True)

        self.setup_audio_list(main_frame)
        self.setup_mix_folder_list(main_frame)
        self.setup_match_section(main_frame)
        self.setup_volume_control(main_frame)
        self.setup_progress(main_frame)
        self.setup_buttons(main_frame)

    def setup_audio_list(self, parent):
        audio_frame = ttk.LabelFrame(
            parent, text="原始音频列表 (拖拽音频文件到此处)", padding="10"
        )
        audio_frame.pack(fill=tk.BOTH, expand=True, pady=(0, 10))

        columns = ("序号", "文件名", "路径")
        self.audio_tree = ttk.Treeview(
            audio_frame, columns=columns, show="headings", height=5
        )

        self.audio_tree.heading("序号", text="序号")
        self.audio_tree.heading("文件名", text="文件名")
        self.audio_tree.heading("路径", text="路径")

        self.audio_tree.column("序号", width=50, anchor=tk.CENTER)
        self.audio_tree.column("文件名", width=200)
        self.audio_tree.column("路径", width=400)

        scrollbar = ttk.Scrollbar(
            audio_frame, orient=tk.VERTICAL, command=self.audio_tree.yview
        )
        self.audio_tree.configure(yscrollcommand=scrollbar.set)

        self.audio_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)

        btn_frame = ttk.Frame(audio_frame)
        btn_frame.pack(side=tk.RIGHT, padx=5)
        ttk.Button(
            btn_frame, text="添加文件", command=self.add_audio_files, width=10
        ).pack(pady=2)
        ttk.Button(
            btn_frame, text="添加文件夹", command=self.add_audio_folder, width=10
        ).pack(pady=2)
        ttk.Button(
            btn_frame, text="删除选中", command=self.remove_audio, width=10
        ).pack(pady=2)
        ttk.Button(
            btn_frame, text="清空全部", command=self.clear_audios, width=10
        ).pack(pady=2)

    def setup_mix_folder_list(self, parent):
        mix_frame = ttk.LabelFrame(
            parent, text="混音文件夹列表 (拖拽音频文件夹的上级到此处)", padding="10"
        )
        mix_frame.pack(fill=tk.BOTH, expand=True, pady=(0, 10))

        columns = ("序号", "文件夹名", "路径")
        self.mix_tree = ttk.Treeview(
            mix_frame, columns=columns, show="headings", height=5
        )

        self.mix_tree.heading("序号", text="序号")
        self.mix_tree.heading("文件夹名", text="文件夹名")
        self.mix_tree.heading("路径", text="路径")

        self.mix_tree.column("序号", width=50, anchor=tk.CENTER)
        self.mix_tree.column("文件夹名", width=200)
        self.mix_tree.column("路径", width=400)

        scrollbar = ttk.Scrollbar(
            mix_frame, orient=tk.VERTICAL, command=self.mix_tree.yview
        )
        self.mix_tree.configure(yscrollcommand=scrollbar.set)

        self.mix_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)

        btn_frame = ttk.Frame(mix_frame)
        btn_frame.pack(side=tk.RIGHT, padx=5)
        ttk.Button(
            btn_frame, text="添加文件夹", command=self.add_mix_folder, width=10
        ).pack(pady=2)
        ttk.Button(
            btn_frame, text="删除选中", command=self.remove_mix_folder, width=10
        ).pack(pady=2)
        ttk.Button(
            btn_frame, text="清空全部", command=self.clear_mix_folders, width=10
        ).pack(pady=2)

    def setup_match_section(self, parent):
        match_frame = ttk.LabelFrame(
            parent, text="匹配结果 (双击可手动匹配)", padding="10"
        )
        match_frame.pack(fill=tk.BOTH, expand=True, pady=(0, 10))

        columns = ("序号", "原始音频", "混音文件夹", "状态")
        self.match_tree = ttk.Treeview(
            match_frame, columns=columns, show="headings", height=6
        )

        self.match_tree.heading("序号", text="序号")
        self.match_tree.heading("原始音频", text="原始音频")
        self.match_tree.heading("混音文件夹", text="混音文件夹")
        self.match_tree.heading("状态", text="状态")

        self.match_tree.column("序号", width=50, anchor=tk.CENTER)
        self.match_tree.column("原始音频", width=250)
        self.match_tree.column("混音文件夹", width=250)
        self.match_tree.column("状态", width=80, anchor=tk.CENTER)

        scrollbar = ttk.Scrollbar(
            match_frame, orient=tk.VERTICAL, command=self.match_tree.yview
        )
        self.match_tree.configure(yscrollcommand=scrollbar.set)

        self.match_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)

        # 绑定双击事件进行手动匹配
        self.match_tree.bind("<Double-1>", self.on_match_double_click)

        btn_frame = ttk.Frame(match_frame)
        btn_frame.pack(side=tk.RIGHT, padx=5)
        ttk.Button(btn_frame, text="自动匹配", command=self.auto_match, width=10).pack(
            pady=2
        )
        ttk.Button(
            btn_frame, text="手动匹配", command=self.manual_match_selected, width=10
        ).pack(pady=2)
        ttk.Button(
            btn_frame, text="删除选中", command=self.remove_match, width=10
        ).pack(pady=2)
        ttk.Button(
            btn_frame, text="清空全部", command=self.clear_matches, width=10
        ).pack(pady=2)

        output_frame = ttk.Frame(match_frame)
        output_frame.pack(side=tk.RIGHT, padx=5, fill=tk.Y)
        ttk.Label(output_frame, text="输出目录:").pack(anchor=tk.W)
        self.output_entry = ttk.Entry(
            output_frame, textvariable=self.output_folder, width=25
        )
        self.output_entry.pack(pady=2)
        ttk.Button(
            output_frame, text="选择目录", command=self.select_output_folder, width=10
        ).pack(pady=2)
        ttk.Checkbutton(
            output_frame, text="添加 _mixed 后缀", variable=self.add_suffix
        ).pack(anchor=tk.W, pady=2)

        format_frame = ttk.Frame(match_frame)
        format_frame.pack(side=tk.RIGHT, padx=5, fill=tk.Y)
        ttk.Label(format_frame, text="输出格式:").pack(anchor=tk.W)
        format_combo = ttk.Combobox(
            format_frame,
            textvariable=self.output_format,
            values=["wav", "mp3", "flac", "ogg", "m4a"],
            width=10,
            state="readonly",
        )
        format_combo.pack(pady=2)
        ttk.Label(format_frame, text="格式说明:", foreground="gray").pack(anchor=tk.W)
        ttk.Label(format_frame, text="WAV-无损", foreground="gray").pack(anchor=tk.W)
        ttk.Label(format_frame, text="MP3-通用", foreground="gray").pack(anchor=tk.W)

    def setup_volume_control(self, parent):
        volume_frame = ttk.LabelFrame(parent, text="混音设置", padding="10")
        volume_frame.pack(fill=tk.X, pady=(0, 10))

        # 音量控制
        volume_row = ttk.Frame(volume_frame)
        volume_row.pack(fill=tk.X, pady=5)
        ttk.Label(volume_row, text="音量 (dB):").pack(side=tk.LEFT, padx=(0, 10))

        self.volume_scale = ttk.Scale(
            volume_row,
            from_=-50,
            to=50,
            variable=self.volume_db,
            orient=tk.HORIZONTAL,
            length=400,
            command=self.update_volume_label,
        )
        self.volume_scale.pack(side=tk.LEFT, padx=5, fill=tk.X, expand=True)

        self.volume_label = ttk.Label(volume_row, text="0.0 dB", width=10)
        self.volume_label.pack(side=tk.LEFT, padx=10)

        ttk.Button(volume_row, text="重置", command=self.reset_volume, width=6).pack(
            side=tk.LEFT, padx=10
        )

        # 线程数控制
        thread_row = ttk.Frame(volume_frame)
        thread_row.pack(fill=tk.X, pady=5)
        ttk.Label(thread_row, text="线程数:").pack(side=tk.LEFT, padx=(0, 10))

        self.thread_scale = ttk.Scale(
            thread_row,
            from_=1,
            to=16,
            variable=self.thread_count,
            orient=tk.HORIZONTAL,
            length=400,
            command=self.update_thread_label,
        )
        self.thread_scale.pack(side=tk.LEFT, padx=5, fill=tk.X, expand=True)

        self.thread_label = ttk.Label(thread_row, text="4", width=5)
        self.thread_label.pack(side=tk.LEFT, padx=10)

        # 初始化时更新标签显示
        self.update_volume_label()
        self.update_thread_label()

    def setup_progress(self, parent):
        progress_frame = ttk.Frame(parent)
        progress_frame.pack(fill=tk.X, pady=(0, 10))

        self.progress_var = tk.DoubleVar()
        self.progress_bar = ttk.Progressbar(
            progress_frame, variable=self.progress_var, maximum=100
        )
        self.progress_bar.pack(fill=tk.X, pady=(0, 5))

        self.status_label = ttk.Label(
            progress_frame, text="就绪 - 请添加原始音频和混音文件夹"
        )
        self.status_label.pack(anchor=tk.W)

    def setup_buttons(self, parent):
        btn_frame = ttk.Frame(parent)
        btn_frame.pack(fill=tk.X)

        ttk.Button(
            btn_frame, text="开始混音", command=self.start_mixing, width=12
        ).pack(side=tk.LEFT, padx=5)
        ttk.Button(btn_frame, text="停止", command=self.stop_mixing, width=12).pack(
            side=tk.LEFT, padx=5
        )
        ttk.Button(
            btn_frame, text="打开输出目录", command=self.open_output_folder, width=12
        ).pack(side=tk.RIGHT, padx=5)

    def setup_drag_drop(self):
        if not HAS_DND:
            return

        self.audio_tree.drop_target_register(DND_FILES)
        self.audio_tree.dnd_bind("<<Drop>>", self.on_audio_drop)

        self.mix_tree.drop_target_register(DND_FILES)
        self.mix_tree.dnd_bind("<<Drop>>", self.on_mix_drop)

    def parse_drop_paths(self, event_data):
        """
        将拖拽事件返回的原始文本解析为路径列表。
        支持每行一个路径的格式，自动去除花括号。
        """
        paths = []
        if not event_data:
            return paths

        # 按行分割
        brace_pattern = re.compile(r"\{(.*?)\}", re.DOTALL)
        brace_matches = brace_pattern.findall(event_data)
        if brace_matches:
            for match in brace_matches:
                path = match.strip()
                if path:
                    paths.append(path)
        return paths

    def on_audio_drop(self, event):
        # 添加调试信息
        print(f"拖放数据: {event.data}")

        paths = self.parse_drop_paths(event.data)

        added = 0
        processed_dirs = set()

        # 递归处理文件夹，添加所有子文件夹
        def process_folder_(folder_path_):
            nonlocal added
            # 确保路径是绝对路径
            folder_path = os.path.abspath(folder_path_)
            if os.path.isdir(folder_path):
                for item in os.listdir(folder_path):
                    suffix = item.split(".")[-1]
                    # 在这里添加后缀判断
                    if suffix not in ["wav", "mp3"]:
                        continue
                    item_path = os.path.join(folder_path, item)
                    if os.path.isfile(item_path):
                        if (
                            item_path not in self.original_audios
                            and item_path not in processed_dirs
                        ):
                            self.original_audios.append(item_path)
                            processed_dirs.add(item_path)
                            added += 1
                        else:
                            print(f"文件已存在: {item_path}")

        if paths:
            path = paths[0]
        else:
            path = os.path.abspath(event.data)
        if os.path.isdir(path):
            # 如果是文件夹，递归处理
            process_folder_(path)

        print(f"共添加 {added} 个文件")
        if added > 0:
            self.refresh_audio_list()
            self.auto_match()

    def on_mix_drop(self, event):
        # 添加调试信息
        print(f"拖放数据: {event.data}")

        paths = self.parse_drop_paths(event.data)

        added = 0
        # 用于存储已经处理过的目录，避免重复添加
        processed_dirs = set()

        # 递归处理文件夹，添加所有子文件夹
        def process_folder(folder_path_):
            nonlocal added
            # 确保路径是绝对路径
            folder_path = os.path.abspath(folder_path_)
            if os.path.isdir(folder_path):
                for item in os.listdir(folder_path):
                    item_path = os.path.join(folder_path, item)
                    if os.path.isdir(item_path):
                        if (
                            item_path not in self.mix_folders
                            and item_path not in processed_dirs
                        ):
                            self.mix_folders.append(item_path)
                            processed_dirs.add(item_path)
                            added += 1
                        else:
                            print(f"文件夹已存在: {item_path}")

        # 处理每个拖放的路径
        if paths:
            path = paths[0]
        else:
            path = os.path.abspath(event.data)
        if os.path.isdir(path):
            # 如果是文件夹，递归处理
            process_folder(path)

        print(f"共添加 {added} 个文件夹")
        if added > 0:
            self.refresh_mix_list()
            self.auto_match()

    def add_audio_files(self):
        files = filedialog.askopenfilenames(
            title="选择音频文件",
            filetypes=[
                ("音频文件", "*.mp3 *.wav *.flac *.ogg *.m4a"),
                ("所有文件", "*.*"),
            ],
        )
        added = 0
        for f in files:
            if f not in self.original_audios:
                self.original_audios.append(f)
                added += 1
        if added > 0:
            self.refresh_audio_list()
            self.auto_match()

    def add_audio_folder(self):
        folder = filedialog.askdirectory(title="选择包含音频文件的文件夹")
        if folder:
            added = 0
            for f in Path(folder).iterdir():
                if f.is_file() and f.suffix.lower() in self.audio_extensions:
                    p = str(f)
                    if p not in self.original_audios:
                        self.original_audios.append(p)
                        added += 1
            if added > 0:
                self.refresh_audio_list()
                self.auto_match()

    def remove_audio(self):
        selected = self.audio_tree.selection()
        for item in reversed(selected):
            idx = self.audio_tree.index(item)
            if 0 <= idx < len(self.original_audios):
                self.original_audios.pop(idx)
        self.refresh_audio_list()
        self.auto_match()

    def clear_audios(self):
        self.original_audios.clear()
        self.refresh_audio_list()
        self.clear_matches()

    def refresh_audio_list(self):
        for item in self.audio_tree.get_children():
            self.audio_tree.delete(item)
        for i, path in enumerate(self.original_audios):
            p = Path(path)
            self.audio_tree.insert("", tk.END, values=(i + 1, p.name, str(p.parent)))
        self.status_label.config(text=f"原始音频: {len(self.original_audios)} 个")

    def add_mix_folder(self):
        folder = filedialog.askdirectory(title="选择混音文件夹")
        if folder and folder not in self.mix_folders:
            self.mix_folders.append(folder)
            self.refresh_mix_list()
            self.auto_match()

    def remove_mix_folder(self):
        selected = self.mix_tree.selection()
        for item in reversed(selected):
            idx = self.mix_tree.index(item)
            if 0 <= idx < len(self.mix_folders):
                self.mix_folders.pop(idx)
        self.refresh_mix_list()
        self.auto_match()

    def clear_mix_folders(self):
        self.mix_folders.clear()
        self.refresh_mix_list()
        self.clear_matches()

    def refresh_mix_list(self):
        for item in self.mix_tree.get_children():
            self.mix_tree.delete(item)
        for i, path in enumerate(self.mix_folders):
            p = Path(path)
            self.mix_tree.insert("", tk.END, values=(i + 1, p.name, str(p.parent)))
        self.status_label.config(text=f"混音文件夹: {len(self.mix_folders)} 个")

    def auto_match(self):
        self.matched_tasks.clear()

        for audio_path in self.original_audios:
            audio_name = Path(audio_path).stem

            matched_mix = None
            for mix_path in self.mix_folders:
                mix_name = Path(mix_path).name
                if mix_name == audio_name:
                    matched_mix = mix_path
                    break

            output = self.output_folder.get()
            if not output:
                output = str(Path(audio_path).parent / "双语")

            task = {
                "original": audio_path,
                "mix": matched_mix,
                "output": output,
                "status": "已匹配" if matched_mix else "未匹配",
            }
            self.matched_tasks.append(task)

        self.refresh_match_list()

    def remove_match(self):
        selected = self.match_tree.selection()
        for item in reversed(selected):
            idx = self.match_tree.index(item)
            if 0 <= idx < len(self.matched_tasks):
                self.matched_tasks.pop(idx)
        self.refresh_match_list()

    def clear_matches(self):
        self.matched_tasks.clear()
        self.refresh_match_list()

    def on_match_double_click(self, event):
        """双击匹配列表中的项时触发手动匹配"""
        item = self.match_tree.identify_row(event.y)
        if item:
            idx = self.match_tree.index(item)
            if 0 <= idx < len(self.matched_tasks):
                self.manual_match_by_index(idx)

    def manual_match_selected(self):
        """手动匹配按钮点击事件"""
        selected = self.match_tree.selection()
        if not selected:
            messagebox.showinfo("提示", "请先选择一个匹配项")
            return
        idx = self.match_tree.index(selected[0])
        if 0 <= idx < len(self.matched_tasks):
            self.manual_match_by_index(idx)

    def manual_match_by_index(self, idx):
        """为指定索引的任务从混音列表中选择混音文件夹"""
        task = self.matched_tasks[idx]
        original_name = Path(task["original"]).stem

        if not self.mix_folders:
            messagebox.showinfo("提示", "混音文件夹列表为空，请先添加混音文件夹")
            return

        # 创建选择对话框
        dialog = tk.Toplevel(self.root)
        dialog.title(f"为 [{original_name}] 选择混音文件夹")
        dialog.resizable(True, True)
        dialog.transient(self.root)
        dialog.grab_set()

        # 计算居中位置
        dialog_width, dialog_height = 500, 400
        main_x = self.root.winfo_x()
        main_y = self.root.winfo_y()
        main_w = self.root.winfo_width()
        main_h = self.root.winfo_height()
        pos_x = main_x + (main_w - dialog_width) // 2
        pos_y = main_y + (main_h - dialog_height) // 2
        dialog.geometry(f"{dialog_width}x{dialog_height}+{pos_x}+{pos_y}")

        selected_folder = [None]

        # 标题
        ttk.Label(dialog, text=f"请选择要匹配的混音文件夹:", padding="10").pack(
            anchor=tk.W
        )

        # 列表框
        list_frame = ttk.Frame(dialog, padding="10")
        list_frame.pack(fill=tk.BOTH, expand=True)

        listbox = tk.Listbox(list_frame, selectmode=tk.SINGLE)
        scrollbar = ttk.Scrollbar(list_frame, orient=tk.VERTICAL, command=listbox.yview)
        listbox.configure(yscrollcommand=scrollbar.set)

        listbox.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)

        for folder in self.mix_folders:
            listbox.insert(tk.END, Path(folder).name)

        # 按钮
        btn_frame = ttk.Frame(dialog, padding="10")
        btn_frame.pack(fill=tk.X)

        def on_select():
            selection = listbox.curselection()
            if selection:
                selected_folder[0] = self.mix_folders[selection[0]]
            dialog.destroy()

        def on_cancel():
            dialog.destroy()

        ttk.Button(btn_frame, text="确定", command=on_select, width=10).pack(
            side=tk.LEFT, padx=5
        )
        ttk.Button(btn_frame, text="取消", command=on_cancel, width=10).pack(
            side=tk.LEFT, padx=5
        )

        # 双击确认
        listbox.bind("<Double-1>", lambda e: on_select())

        # 等待对话框关闭
        self.root.wait_window(dialog)

        if selected_folder[0]:
            self.matched_tasks[idx]["mix"] = selected_folder[0]
            self.matched_tasks[idx]["status"] = "手动匹配"
            self.refresh_match_list()
            self.status_label.config(text=f"已手动匹配: {original_name}")

    def refresh_match_list(self):
        for item in self.match_tree.get_children():
            self.match_tree.delete(item)
        for i, task in enumerate(self.matched_tasks):
            original_name = Path(task["original"]).name
            mix_name = Path(task["mix"]).name if task["mix"] else "无"
            self.match_tree.insert(
                "", tk.END, values=(i + 1, original_name, mix_name, task["status"])
            )
        matched_count = sum(1 for t in self.matched_tasks if t["mix"])
        self.status_label.config(
            text=f"匹配结果: {matched_count}/{len(self.matched_tasks)} 个任务已匹配"
        )

    def select_output_folder(self):
        folder = filedialog.askdirectory(title="选择输出文件夹")
        if folder:
            self.output_folder.set(folder)

    def update_volume_label(self, value=None):
        volume = self.volume_db.get()
        self.volume_label.config(text=f"{volume:.1f} dB")

    def update_thread_label(self, value=None):
        threads = self.thread_count.get()
        self.thread_label.config(text=str(threads))

    def reset_volume(self):
        self.volume_db.set(0)
        self.update_volume_label()

    def start_mixing(self):
        if self.is_processing:
            messagebox.showwarning("警告", "正在处理中，请等待完成")
            return

        valid_tasks = [t for t in self.matched_tasks if t["mix"]]
        if not valid_tasks:
            messagebox.showerror(
                "错误", "没有可处理的任务，请确保原始音频和混音文件夹已匹配"
            )
            return

        self.is_processing = True
        self.progress_var.set(0)

        thread = threading.Thread(target=self.mix_thread, args=(valid_tasks,))
        thread.daemon = True
        thread.start()

    def stop_mixing(self):
        self.is_processing = False
        self.status_label.config(text="已停止")

    def mix_thread(self, tasks):
        try:
            total_tasks = len(tasks)
            volume = self.volume_db.get()
            thread_count = self.thread_count.get()

            # 使用锁保护进度更新
            progress_lock = threading.Lock()
            completed_tasks = [0]
            total_sub_tasks = [0]
            completed_sub_tasks = [0]

            # 统计总子任务数
            for task in tasks:
                audio_files = get_mix_audio_files(task["mix"])
                total_sub_tasks[0] += len(audio_files)

            # 定义任务处理函数
            def process_task(task_idx, task):
                if not self.is_processing:
                    return

                self.update_task_status(task_idx, "处理中")
                self.root.after(
                    0,
                    lambda idx=task_idx, t=total_tasks: self.status_label.config(
                        text=f"处理任务 ({idx + 1}/{t}): {Path(task['original']).name}"
                    ),
                )

                def on_sub_progress():
                    with progress_lock:
                        completed_sub_tasks[0] += 1
                        if total_sub_tasks[0] > 0:
                            progress = (
                                completed_sub_tasks[0] / total_sub_tasks[0]
                            ) * 100
                            self.root.after(
                                0, lambda p=progress: self.progress_var.set(p)
                            )

                try:
                    self.mix_single_file(
                        task["original"],
                        task["mix"],
                        task["output"],
                        volume,
                        on_sub_progress,
                    )

                    if self.is_processing:
                        self.update_task_status(task_idx, "完成")
                except Exception as e:
                    self.root.after(
                        0,
                        lambda: messagebox.showerror("错误", f"处理任务失败: {str(e)}"),
                    )
                finally:
                    with progress_lock:
                        completed_tasks[0] += 1
                    if completed_tasks[0] == total_tasks and self.is_processing:
                        self.root.after(
                            0,
                            lambda: self.status_label.config(
                                text=f"混音完成! 共处理 {total_tasks} 个任务"
                            ),
                        )
                        self.root.after(
                            0,
                            lambda: messagebox.showinfo(
                                "完成", f"混音完成!\n共处理 {total_tasks} 个任务"
                            ),
                        )

            # 使用线程池并行处理任务
            with ThreadPoolExecutor(max_workers=thread_count) as executor:
                futures = []
                for task_idx, task in enumerate(tasks):
                    if not self.is_processing:
                        break
                    future = executor.submit(process_task, task_idx, task)
                    futures.append(future)

                # 等待所有任务完成
                for future in futures:
                    try:
                        future.result()
                    except Exception as e:
                        self.root.after(
                            0,
                            lambda: messagebox.showerror(
                                "错误", f"任务执行失败: {str(e)}"
                            ),
                        )

        except Exception as e:
            self.root.after(
                0, lambda: messagebox.showerror("错误", f"处理失败: {str(e)}")
            )
        finally:
            self.is_processing = False

    def update_task_status(self, task_idx, status):
        for i, task in enumerate(self.matched_tasks):
            if task["original"] == self.matched_tasks[task_idx]["original"]:
                self.matched_tasks[i]["status"] = status
                break
        self.root.after(0, lambda: self.refresh_match_list())

    def mix_single_file(
        self, original_path, mix_folder, output_folder, volume, on_progress=None
    ):
        if not output_folder:
            output_folder = str(Path(original_path).parent / "双语")

        original_audio = AudioSegment.from_file(original_path)
        audio_files = get_mix_audio_files(mix_folder)

        if not audio_files:
            return

        for audio_info in audio_files:
            if not self.is_processing:
                return

            audio_path = os.path.join(mix_folder, audio_info["filename"])

            try:
                mix_segment = AudioSegment.from_file(audio_path)

                if volume != 0:
                    mix_segment = mix_segment + volume

                original_audio = original_audio.overlay(
                    mix_segment, position=audio_info["timestamp_ms"]
                )
            except Exception as e:
                print(f"处理 {audio_info['filename']} 时出错: {e}")

            if on_progress:
                on_progress()

        if not os.path.exists(output_folder):
            os.makedirs(output_folder)

        output_format = self.output_format.get()
        original_name = Path(original_path).stem
        suffix = "_mixed" if self.add_suffix.get() else ""
        final_output = os.path.join(
            output_folder, f"{original_name}{suffix}.{output_format}"
        )

        export_params = {}
        if output_format == "mp3":
            export_params = {"format": "mp3", "bitrate": "192k"}
        elif output_format == "ogg":
            export_params = {"format": "ogg"}
        elif output_format == "m4a":
            export_params = {"format": "ipod"}
        else:
            export_params = {"format": output_format}

        original_audio.export(final_output, **export_params)

    def open_output_folder(self):
        output = self.output_folder.get()
        if output and os.path.exists(output):
            os.startfile(output)
        else:
            messagebox.showinfo("提示", "输出文件夹不存在，将在混音时自动创建")

    def on_closing(self):
        config = {
            "volume_db": self.volume_db.get(),
            "output_format": self.output_format.get(),
            "output_folder": self.output_folder.get(),
            "thread_count": self.thread_count.get(),
            "add_suffix": self.add_suffix.get(),
        }
        save_config(config)
        self.root.destroy()


def set_app_icon(root, icon_path):
    """设置应用程序图标（包括任务栏）"""
    if not icon_path.exists():
        return

    icon_str = str(icon_path)

    # 设置窗口图标
    try:
        root.iconbitmap(icon_str)
    except Exception:
        pass

    # Windows 任务栏图标
    if os.name == "nt":
        try:
            root.update_idletasks()

            hwnd = ctypes.windll.user32.GetParent(root.winfo_id())

            # 加载图标
            IMAGE_ICON = 1
            LR_LOADFROMFILE = 0x0010

            hicon = ctypes.windll.user32.LoadImageW(
                None, icon_str, IMAGE_ICON, 0, 0, LR_LOADFROMFILE
            )

            if hicon:
                WM_SETICON = 0x0080
                ICON_SMALL = 0
                ICON_BIG = 1

                ctypes.windll.user32.SendMessageW(hwnd, WM_SETICON, ICON_SMALL, hicon)
                ctypes.windll.user32.SendMessageW(hwnd, WM_SETICON, ICON_BIG, hicon)
        except Exception:
            pass


def main():
    # 必须在创建窗口之前设置 AppUserModelID
    if os.name == "nt":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
                "AudioMixer.App.1.0"
            )
        except Exception:
            pass

    if HAS_DND:
        root = TkinterDnD.Tk()
    else:
        root = tk.Tk()

    icon_path = BASE_PATH / "resources" / "icons" / "1.ico"

    app = AudioMixerApp(root)

    # 窗口显示后再设置图标
    root.after(100, lambda: set_app_icon(root, icon_path))

    root.mainloop()


if __name__ == "__main__":
    main()
