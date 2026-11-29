from __future__ import annotations

import os
import platform
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, font as tkfont, messagebox, ttk
from typing import Dict, List, Optional, Set, Tuple

from . import __app_name__, __version__
from .audio_player import MISSING_OGG_DECODER_CODE, AudioPlayer, install_miniaudio_decoder
from .engine_applier import (
    apply_sound_set,
    build_ai_integration_guide,
    build_apply_plan,
    build_rework_requests_guide,
    merge_sound_versions,
)
from .engine_detector import (
    detect_projects,
    find_unconfigured_sounds,
    validate_gms2_path,
    validate_godot_path,
    validate_unity_path,
    validate_unreal_path,
)
from .i18n import SUPPORTED_LANGUAGES, Translator, detect_system_language
from .models import DetectedProject, SoundMatrix
from .scanner import save_selections, scan_sound_folder
from .user_config import load_user_config, save_user_config


# Minimalist neutral palette
BG_WINDOW = "#F8F9FB"
BG_HEADER = "#F1F3F6"
BG_HEADER_HOVER = "#E5E9F0"
BG_HEADER_FOCUS = "#E0EAFF"
BG_CELL = "#FFFFFF"
BG_CELL_ALT = "#FAFBFC"
BG_CELL_HOVER = "#EFF6FF"
BG_CELL_SELECTED = "#DBEAFE"
BG_CELL_PLAYING = "#D1FAE5"
BORDER_GRID = "#E5E7EB"
BORDER_HEADER = "#D1D5DB"
TEXT_PRIMARY = "#111827"
TEXT_SECONDARY = "#4B5563"
TEXT_MUTED = "#9CA3AF"
ACCENT_BLUE = "#2563EB"
ACCENT_GREEN = "#059669"
ACCENT_AMBER = "#B45309"
ACCENT_RED = "#DC2626"

ROW_HEIGHT = 32
HEADER_HEIGHT = 34
COL_WIDTH = 66
NOTE_COL_MIN_WIDTH = 152
NOTE_ACTION_ZONE_WIDTH = 28
MIN_ID_COL_WIDTH = 170
MAX_ID_COL_WIDTH = 300


def _ui_font(size: int = 10, bold: bool = False) -> Tuple[str, int, str]:
    sys_name = platform.system()
    if sys_name == "Darwin":
        family = "PingFang SC"
    elif sys_name == "Windows":
        family = "Microsoft YaHei UI"
    else:
        family = "Sans"
    weight = "bold" if bold else "normal"
    return (family, size, weight)


def open_in_file_manager(target: Path) -> Optional[str]:
    """Open a folder or reveal a specific file inside its folder (Windows & macOS)."""
    try:
        resolved = target.resolve()
        if not resolved.exists():
            return f"路径不存在：{resolved}"
        if sys.platform == "win32":
            if resolved.is_file():
                subprocess.Popen(["explorer", "/select,", str(resolved)])
            else:
                os.startfile(str(resolved))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            if resolved.is_file():
                subprocess.Popen(["open", "-R", str(resolved)])
            else:
                subprocess.Popen(["open", str(resolved)])
        else:
            folder = resolved.parent if resolved.is_file() else resolved
            subprocess.Popen(["xdg-open", str(folder)])
        return None
    except Exception as exc:
        return f"无法打开文件夹：{exc}"


class HoverTooltip:
    """Lightweight floating tooltip for sound ID metadata."""

    def __init__(self, root: tk.Tk) -> None:
        self._root = root
        self._win: Optional[tk.Toplevel] = None
        self._label: Optional[tk.Label] = None
        self._current_text: str = ""

    def show(self, text: str, screen_x: int, screen_y: int) -> None:
        if not text:
            self.hide()
            return
        if self._win is None or not self._win.winfo_exists():
            self._win = tk.Toplevel(self._root)
            self._win.wm_overrideredirect(True)
            self._win.attributes("-topmost", True)
            frame = tk.Frame(self._win, bg="#1F2937", padx=1, pady=1)
            frame.pack(fill="both", expand=True)
            self._label = tk.Label(
                frame,
                text=text,
                justify="left",
                bg="#111827",
                fg="#F9FAFB",
                font=_ui_font(9),
                padx=10,
                pady=7,
                wraplength=340,
            )
            self._label.pack(fill="both", expand=True)
        elif self._current_text != text and self._label is not None:
            self._label.config(text=text)

        self._current_text = text
        self._win.update_idletasks()
        tw = self._win.winfo_reqwidth()
        th = self._win.winfo_reqheight()
        sw = self._root.winfo_screenwidth()
        sh = self._root.winfo_screenheight()

        px = min(screen_x + 16, max(8, sw - tw - 12))
        py = min(screen_y + 14, max(8, sh - th - 12))
        self._win.wm_geometry(f"+{px}+{py}")
        self._win.deiconify()

    def hide(self) -> None:
        if self._win is not None and self._win.winfo_exists():
            self._win.withdraw()


class SoundSetMasterApp:
    """Main Tkinter application for SoundGrid."""

    def __init__(self, app_dir: Path, initial_folder: Optional[Path] = None) -> None:
        self.app_dir = app_dir.resolve()
        self.ai_guide_path = self.app_dir / "AI_GUIDE.md"
        self.user_cfg = load_user_config()

        saved_lang = self.user_cfg.get("language")
        init_lang = saved_lang if isinstance(saved_lang, str) and saved_lang else detect_system_language()
        self.tr = Translator(init_lang)

        self.matrix: Optional[SoundMatrix] = None
        self.active_project: Optional[DetectedProject] = None
        self.unconfigured_ids: Set[str] = set()
        self.id_col_width: int = MIN_ID_COL_WIDTH
        self.note_col_width: int = NOTE_COL_MIN_WIDTH

        self.playing_cell: Optional[Tuple[str, str]] = None
        self.hover_cell: Optional[Tuple[int, int]] = None  # (row_idx, col_idx)
        self.hover_row: Optional[int] = None
        self.focused_row: Optional[int] = None
        self.focused_cell: Optional[Tuple[str, str]] = None  # (sound_id, version_key)

        # Undo buffer for inline single-click note clear (sid -> previous note)
        self._cleared_notes_undo: Dict[str, str] = {}

        # Canvas item caches for fast redraws
        self._cell_rect_ids: Dict[Tuple[int, int], int] = {}
        self._cell_text_ids: Dict[Tuple[int, int], int] = {}
        self._row_bg_ids: Dict[int, int] = {}
        self._note_bg_ids: Dict[int, int] = {}
        self._note_text_ids: Dict[int, int] = {}
        self._note_action_ids: Dict[int, int] = {}

        self.root = tk.Tk()
        self.root.title(f"{__app_name__} v{__version__}")
        self.root.geometry("980x620")
        self.root.minsize(700, 420)
        self.root.configure(bg=BG_WINDOW)

        self._note_font = tkfont.Font(root=self.root, font=_ui_font(9))

        self.tooltip = HoverTooltip(self.root)
        self.player = AudioPlayer(on_state_change=self._on_audio_state_change)

        self._configure_styles()
        self._build_layout()
        self._bind_events()

        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

        # Startup flow
        is_first_launch = not bool(self.user_cfg.get("first_launch_shown", False))
        if initial_folder and initial_folder.is_dir():
            self.root.after(50, lambda: self._load_with_auto_project(initial_folder))
        elif not is_first_launch:
            self.root.after(50, self._restore_last_session)

        if is_first_launch:
            self.root.after(180, self._run_first_launch_flow)

    def _configure_styles(self) -> None:
        style = ttk.Style(self.root)
        try:
            if platform.system() == "Darwin":
                style.theme_use("aqua")
            else:
                style.theme_use("clam")
        except Exception:
            pass

        style.configure("TFrame", background=BG_WINDOW)
        style.configure("Secondary.TButton", font=_ui_font(9), padding=(8, 4))
        style.configure("Primary.TButton", font=_ui_font(9, bold=True), padding=(10, 4))
        style.configure("Mini.TButton", font=_ui_font(8), padding=(4, 1))

    def _build_layout(self) -> None:
        outer = tk.Frame(self.root, bg=BG_WINDOW)
        outer.pack(fill="both", expand=True, padx=10, pady=(10, 0))

        table_border = tk.Frame(outer, bg=BORDER_HEADER, padx=1, pady=1)
        table_border.pack(fill="both", expand=True)

        self.table_frame = tk.Frame(table_border, bg=BG_CELL)
        self.table_frame.pack(fill="both", expand=True)
        self.table_frame.grid_rowconfigure(1, weight=1)
        self.table_frame.grid_columnconfigure(1, weight=1)

        # Top-left frozen corner (Sound ID header)
        self.corner_canvas = tk.Canvas(
            self.table_frame,
            width=self.id_col_width,
            height=HEADER_HEIGHT,
            bg=BG_HEADER,
            highlightthickness=0,
            bd=0,
        )
        self.corner_canvas.grid(row=0, column=0, sticky="nsew")

        # Top-middle frozen version headers (scrolls horizontally with main grid)
        self.col_header_canvas = tk.Canvas(
            self.table_frame,
            height=HEADER_HEIGHT,
            bg=BG_HEADER,
            highlightthickness=0,
            bd=0,
        )
        self.col_header_canvas.grid(row=0, column=1, sticky="ew")

        # Top-right frozen Notes header (always visible on the right, includes Clear All button)
        self.note_header_frame = tk.Frame(
            self.table_frame,
            width=self.note_col_width,
            height=HEADER_HEIGHT,
            bg=BG_HEADER,
        )
        self.note_header_frame.grid(row=0, column=2, sticky="nsew")
        self.note_header_frame.grid_propagate(False)
        self.note_header_frame.pack_propagate(False)

        tk.Frame(self.note_header_frame, width=1, bg=BORDER_HEADER).pack(side="left", fill="y")
        note_hdr_inner = tk.Frame(self.note_header_frame, bg=BG_HEADER)
        note_hdr_inner.pack(side="top", fill="both", expand=True)
        tk.Frame(self.note_header_frame, height=1, bg=BORDER_HEADER).pack(side="bottom", fill="x")

        self.note_header_lbl = tk.Label(
            note_hdr_inner,
            text=self.tr.t("col_notes"),
            bg=BG_HEADER,
            fg=TEXT_PRIMARY,
            font=_ui_font(9, bold=True),
            anchor="w",
        )
        self.note_header_lbl.pack(side="left", padx=(8, 4))

        self.btn_clear_all_notes = ttk.Button(
            note_hdr_inner,
            text=self.tr.t("btn_clear_all"),
            style="Mini.TButton",
            command=self._clear_all_notes,
            state="disabled",
        )
        self.btn_clear_all_notes.pack(side="right", padx=(0, 6))

        # Bottom-left frozen sound ID column
        self.row_header_canvas = tk.Canvas(
            self.table_frame,
            width=self.id_col_width,
            bg=BG_HEADER,
            highlightthickness=0,
            bd=0,
        )
        self.row_header_canvas.grid(row=1, column=0, sticky="ns")

        # Bottom-middle scrollable main version grid
        self.grid_canvas = tk.Canvas(
            self.table_frame,
            bg=BG_CELL,
            highlightthickness=0,
            bd=0,
        )
        self.grid_canvas.grid(row=1, column=1, sticky="nsew")

        # Bottom-right frozen Notes column (always visible on the right, scrolls vertically with grid)
        self.note_canvas = tk.Canvas(
            self.table_frame,
            width=self.note_col_width,
            bg=BG_CELL,
            highlightthickness=0,
            bd=0,
        )
        self.note_canvas.grid(row=1, column=2, sticky="ns")

        self.v_scroll = ttk.Scrollbar(self.table_frame, orient="vertical", command=self._on_vscroll)
        self.v_scroll.grid(row=1, column=3, sticky="ns")

        self.h_scroll = ttk.Scrollbar(self.table_frame, orient="horizontal", command=self._on_hscroll)
        self.h_scroll.grid(row=2, column=1, sticky="ew")

        self.grid_canvas.configure(
            yscrollcommand=self._on_grid_yscroll,
            xscrollcommand=self._on_grid_xscroll,
        )

        # Two-row footer: Row 1 = full-width status info bar, Row 2 = all action buttons aligned right
        footer = tk.Frame(self.root, bg=BG_WINDOW)
        footer.pack(fill="x", padx=10, pady=(6, 10))

        self.status_var = tk.StringVar(value=self.tr.t("status_empty"))
        self.status_label = tk.Label(
            footer,
            textvariable=self.status_var,
            bg=BG_WINDOW,
            fg=TEXT_SECONDARY,
            font=_ui_font(9),
            anchor="w",
        )
        self.status_label.pack(side="top", fill="x", padx=2, pady=(0, 6))

        btn_row = tk.Frame(footer, bg=BG_WINDOW)
        btn_row.pack(side="top", fill="x")

        btn_group = tk.Frame(btn_row, bg=BG_WINDOW)
        btn_group.pack(side="right")

        self.btn_lang = ttk.Button(
            btn_group,
            text=self.tr.t("btn_lang"),
            style="Secondary.TButton",
            command=self._open_language_dialog,
        )
        self.btn_lang.pack(side="left", padx=(0, 5))

        self.btn_stop = ttk.Button(
            btn_group,
            text=self.tr.t("btn_stop"),
            style="Secondary.TButton",
            command=self._stop_audio,
            state="disabled",
        )
        self.btn_stop.pack(side="left", padx=(0, 5))

        self.btn_open_ver_dir = ttk.Button(
            btn_group,
            text=self.tr.t("btn_open_dir"),
            style="Secondary.TButton",
            command=self._open_focused_version_folder,
            state="disabled",
        )
        self.btn_open_ver_dir.pack(side="left", padx=(0, 5))

        self.btn_refresh = ttk.Button(
            btn_group,
            text=self.tr.t("btn_refresh"),
            style="Secondary.TButton",
            command=self._reload_current_folder,
            state="disabled",
        )
        self.btn_refresh.pack(side="left", padx=(0, 5))

        self.btn_merge = ttk.Button(
            btn_group,
            text=self.tr.t("btn_merge"),
            style="Secondary.TButton",
            command=self._open_merge_versions_dialog,
            state="disabled",
        )
        self.btn_merge.pack(side="left", padx=(0, 5))

        self.btn_rework = ttk.Button(
            btn_group,
            text=self.tr.t("btn_rework"),
            style="Secondary.TButton",
            command=self._open_rework_requests_dialog,
            state="disabled",
        )
        self.btn_rework.pack(side="left", padx=(0, 5))

        self.btn_ai_guide = ttk.Button(
            btn_group,
            text=self.tr.t("btn_ai_guide"),
            style="Secondary.TButton",
            command=self._open_ai_guide_dialog,
        )
        self.btn_ai_guide.pack(side="left", padx=(0, 5))

        self.btn_import = ttk.Button(
            btn_group,
            text=self.tr.t("btn_import"),
            style="Secondary.TButton",
            command=self._open_import_project_dialog,
        )
        self.btn_import.pack(side="left", padx=(0, 5))

        self.btn_apply = ttk.Button(
            btn_group,
            text=self.tr.t("btn_apply"),
            style="Primary.TButton",
            command=self._open_apply_dialog,
            state="disabled",
        )
        self.btn_apply.pack(side="left")

        self._draw_empty_state()

    def _bind_events(self) -> None:
        # Grid interactions
        self.grid_canvas.bind("<Button-1>", self._on_grid_left_click)
        self.grid_canvas.bind("<Button-3>", self._on_grid_right_click)
        self.grid_canvas.bind("<Button-2>", self._on_grid_right_click)  # macOS right-click
        self.grid_canvas.bind("<Motion>", self._on_grid_motion)
        self.grid_canvas.bind("<Leave>", self._on_grid_leave)

        # Row header (sound ID) hover tooltip, focus click, & right-click menu
        self.row_header_canvas.bind("<Motion>", self._on_row_header_motion)
        self.row_header_canvas.bind("<Leave>", self._on_row_header_leave)
        self.row_header_canvas.bind("<Button-1>", self._on_row_header_click)
        self.row_header_canvas.bind("<Button-3>", self._on_row_header_right_click)
        self.row_header_canvas.bind("<Button-2>", self._on_row_header_right_click)

        # Column header (version) hover, click, & right-click menu
        self.col_header_canvas.bind("<Motion>", self._on_col_header_motion)
        self.col_header_canvas.bind("<Leave>", self._on_col_header_leave)
        self.col_header_canvas.bind("<Button-1>", self._on_col_header_click)
        self.col_header_canvas.bind("<Button-3>", self._on_col_header_right_click)
        self.col_header_canvas.bind("<Button-2>", self._on_col_header_right_click)

        # Right frozen Notes column interactions
        self.note_canvas.bind("<Button-1>", self._on_note_click)
        self.note_canvas.bind("<Button-3>", self._on_note_click)
        self.note_canvas.bind("<Button-2>", self._on_note_click)
        self.note_canvas.bind("<Motion>", self._on_note_motion)
        self.note_canvas.bind("<Leave>", lambda e: self.tooltip.hide())

        # Cross-platform mouse wheel scrolling
        for widget in (self.grid_canvas, self.row_header_canvas, self.col_header_canvas, self.note_canvas):
            widget.bind("<MouseWheel>", self._on_mousewheel)
            widget.bind("<Shift-MouseWheel>", self._on_shift_mousewheel)
            widget.bind("<Button-4>", lambda e: self._scroll_vertical(-3))
            widget.bind("<Button-5>", lambda e: self._scroll_vertical(3))

        self.root.bind("<Escape>", lambda e: self._stop_audio())
        self.root.bind("<F5>", lambda e: self._reload_current_folder())
        self.table_frame.bind("<Configure>", self._on_table_resize)

    # ------------------------------------------------------------------
    # Scroll synchronization (keeps top version row, left ID col, & right Notes col frozen)
    # ------------------------------------------------------------------

    def _on_vscroll(self, *args: object) -> None:
        self.grid_canvas.yview(*args)
        self.row_header_canvas.yview(*args)
        self.note_canvas.yview(*args)

    def _on_hscroll(self, *args: object) -> None:
        self.grid_canvas.xview(*args)
        self.col_header_canvas.xview(*args)

    def _on_grid_yscroll(self, first: str, last: str) -> None:
        self.v_scroll.set(first, last)
        self.row_header_canvas.yview_moveto(first)
        self.note_canvas.yview_moveto(first)

    def _on_grid_xscroll(self, first: str, last: str) -> None:
        self.h_scroll.set(first, last)
        self.col_header_canvas.xview_moveto(first)

    def _scroll_vertical(self, units: int) -> None:
        self.grid_canvas.yview_scroll(units, "units")
        pos = self.grid_canvas.yview()[0]
        self.row_header_canvas.yview_moveto(pos)
        self.note_canvas.yview_moveto(pos)

    def _scroll_horizontal(self, units: int) -> None:
        self.grid_canvas.xview_scroll(units, "units")
        self.col_header_canvas.xview_moveto(self.grid_canvas.xview()[0])

    def _on_mousewheel(self, event: tk.Event) -> None:
        if platform.system() == "Darwin":
            delta = -int(event.delta)
        else:
            delta = -int(event.delta / 120) if abs(event.delta) >= 120 else (-1 if event.delta > 0 else 1)
        if delta != 0:
            self._scroll_vertical(delta)

    def _on_shift_mousewheel(self, event: tk.Event) -> None:
        if platform.system() == "Darwin":
            delta = -int(event.delta)
        else:
            delta = -int(event.delta / 120) if abs(event.delta) >= 120 else (-1 if event.delta > 0 else 1)
        if delta != 0:
            self._scroll_horizontal(delta)

    # ------------------------------------------------------------------
    # Session restore & project import
    # ------------------------------------------------------------------

    def _restore_last_session(self) -> None:
        last_audio = self.user_cfg.get("last_folder")
        if not isinstance(last_audio, str) or not Path(last_audio).is_dir():
            return
        audio_dir = Path(last_audio)

        last_engine = self.user_cfg.get("last_engine")
        last_proj_input = self.user_cfg.get("last_project_input_path")
        project: Optional[DetectedProject] = None

        if isinstance(last_engine, str) and isinstance(last_proj_input, str) and last_proj_input.strip():
            p = Path(last_proj_input)
            if last_engine == "gms2":
                project, _ = validate_gms2_path(p)
            elif last_engine == "godot":
                project, _ = validate_godot_path(p)
            elif last_engine == "unity":
                project, _ = validate_unity_path(p)
            elif last_engine == "unreal":
                project, _ = validate_unreal_path(p)

        if project is None:
            self._load_with_auto_project(audio_dir)
        else:
            self.load_project(audio_dir, project, save_cfg=False)

    def _load_with_auto_project(self, audio_dir: Path) -> None:
        matrix = scan_sound_folder(audio_dir)
        detected = detect_projects(audio_dir, matrix.project_config)
        project = detected[0] if detected else None
        self.load_project(audio_dir, project, pre_scanned=matrix, save_cfg=False)

    def load_project(
        self,
        audio_folder: Path,
        project: Optional[DetectedProject],
        pre_scanned: Optional[SoundMatrix] = None,
        project_input_path: Optional[Path] = None,
        save_cfg: bool = True,
    ) -> None:
        self.player.stop()
        self.tooltip.hide()

        matrix = pre_scanned if pre_scanned is not None else scan_sound_folder(audio_folder)
        self.matrix = matrix
        self.active_project = project
        self.unconfigured_ids = find_unconfigured_sounds(matrix, project)
        self.focused_row = None
        self.focused_cell = None

        if save_cfg:
            self.user_cfg["last_folder"] = str(audio_folder.resolve())
            if project is not None:
                self.user_cfg["last_engine"] = project.engine
                chosen_input = project_input_path or project.target_audio_dir or project.project_dir
                self.user_cfg["last_project_input_path"] = str(chosen_input.resolve())
            save_user_config(self.user_cfg)

        title_suffix = f"{project.label} | {audio_folder.name}" if project else audio_folder.name
        self.root.title(f"{__app_name__} — {title_suffix}")
        self._compute_id_col_width()
        self._render_table()
        self._update_status_bar()
        self._update_bottom_buttons()

    def _open_import_project_dialog(self) -> None:
        dlg = tk.Toplevel(self.root)
        dlg.title("导入项目 — SoundGrid")
        dlg.geometry("640x360")
        dlg.resizable(True, False)
        dlg.transient(self.root)
        dlg.grab_set()
        dlg.configure(bg=BG_WINDOW)

        # Reminder banner
        banner = tk.Frame(dlg, bg="#EFF6FF", highlightbackground="#BFDBFE", highlightthickness=1)
        banner.pack(fill="x", padx=14, pady=(14, 10))
        tk.Label(
            banner,
            text="提示：本软件配置最好配合 AI 执行。请选择音频素材目录、游戏项目（或其音频文件夹）路径，并勾选对应的开发软件。",
            bg="#EFF6FF",
            fg="#1E40AF",
            font=_ui_font(9),
            anchor="w",
            justify="left",
            wraplength=590,
            padx=10,
            pady=7,
        ).pack(fill="x")

        form = tk.Frame(dlg, bg=BG_WINDOW)
        form.pack(fill="x", padx=14, pady=4)
        form.grid_columnconfigure(1, weight=1)

        # Pre-fill with current or last used values
        init_audio = str(self.matrix.root_dir) if self.matrix else str(self.user_cfg.get("last_folder", ""))
        init_proj_path = ""
        init_engine = ""
        if self.active_project is not None:
            init_proj_path = str(self.active_project.target_audio_dir or self.active_project.project_dir)
            init_engine = self.active_project.engine
        else:
            last_eng = self.user_cfg.get("last_engine", "")
            last_inp = str(self.user_cfg.get("last_project_input_path", ""))
            if last_eng in ("gms2", "godot", "unity", "unreal"):
                init_engine = last_eng
                init_proj_path = last_inp

        audio_var = tk.StringVar(value=init_audio)
        proj_path_var = tk.StringVar(value=init_proj_path)
        engine_var = tk.StringVar(value=init_engine)  # "" | "gms2" | "godot"

        # Row 0: Audio assets folder
        tk.Label(form, text="音频素材文件夹*：", bg=BG_WINDOW, fg=TEXT_PRIMARY, font=_ui_font(9, bold=True)).grid(
            row=0, column=0, sticky="w", pady=(6, 2)
        )
        ttk.Entry(form, textvariable=audio_var).grid(row=0, column=1, sticky="ew", padx=(6, 6), pady=(6, 2))
        ttk.Button(
            form,
            text="浏览...",
            style="Secondary.TButton",
            command=lambda: _browse_dir(audio_var, "选择音频素材文件夹（含各版本子目录与描述）", _on_audio_chosen),
        ).grid(row=0, column=2, pady=(6, 2))

        audio_hint_lbl = tk.Label(
            form,
            text="存放 v0/v1/... 版本目录与 sound_manifest.json 的素材根目录",
            bg=BG_WINDOW,
            fg=TEXT_MUTED,
            font=_ui_font(8),
            anchor="w",
            justify="left",
            wraplength=460,
        )
        audio_hint_lbl.grid(row=1, column=1, columnspan=2, sticky="w", padx=6, pady=(0, 8))

        # Row 2: Single Project / Audio folder path
        tk.Label(form, text="导入项目路径*：", bg=BG_WINDOW, fg=TEXT_PRIMARY, font=_ui_font(9, bold=True)).grid(
            row=2, column=0, sticky="w", pady=(4, 2)
        )
        ttk.Entry(form, textvariable=proj_path_var).grid(row=2, column=1, sticky="ew", padx=(6, 6), pady=(4, 2))
        ttk.Button(
            form,
            text="浏览...",
            style="Secondary.TButton",
            command=lambda: _browse_dir(proj_path_var, "选择游戏项目根目录或项目的音频文件夹"),
        ).grid(row=2, column=2, pady=(4, 2))

        proj_hint_lbl = tk.Label(
            form,
            text="可填 GMS2/Godot 项目根目录，或直接填项目的音频文件夹路径",
            bg=BG_WINDOW,
            fg=TEXT_MUTED,
            font=_ui_font(8),
            anchor="w",
            justify="left",
            wraplength=460,
        )
        proj_hint_lbl.grid(row=3, column=1, columnspan=2, sticky="w", padx=6, pady=(0, 6))

        # Row 4: Mutually exclusive engine radio buttons directly below project path
        tk.Label(form, text="开发软件*：", bg=BG_WINDOW, fg=TEXT_PRIMARY, font=_ui_font(9, bold=True)).grid(
            row=4, column=0, sticky="w", pady=(2, 2)
        )
        radio_frame = tk.Frame(form, bg=BG_WINDOW)
        radio_frame.grid(row=4, column=1, columnspan=2, sticky="w", padx=6, pady=(2, 2))

        for eng_label, eng_val in (
            ("GameMaker Studio 2", "gms2"),
            ("Godot", "godot"),
            ("Unity", "unity"),
            ("Unreal Engine", "unreal"),
        ):
            tk.Radiobutton(
                radio_frame,
                text=eng_label,
                variable=engine_var,
                value=eng_val,
                bg=BG_WINDOW,
                activebackground=BG_WINDOW,
                fg=TEXT_PRIMARY,
                selectcolor=BG_CELL,
                font=_ui_font(9),
            ).pack(side="left", padx=(0, 14))

        engine_hint_lbl = tk.Label(
            form,
            text="",
            bg=BG_WINDOW,
            fg=ACCENT_RED,
            font=_ui_font(8),
            anchor="w",
            justify="left",
        )
        engine_hint_lbl.grid(row=5, column=1, columnspan=2, sticky="w", padx=6, pady=(0, 4))

        # Bottom action bar
        bar = tk.Frame(dlg, bg=BG_WINDOW)
        bar.pack(fill="x", padx=14, pady=(8, 14))

        close_warn_lbl = tk.Label(
            bar,
            text="",
            bg=BG_WINDOW,
            fg=ACCENT_RED,
            font=_ui_font(8, bold=True),
            anchor="w",
        )
        close_warn_lbl.pack(side="left", fill="x", expand=True, padx=(0, 8))

        def _browse_dir(var: tk.StringVar, title: str, on_selected=None) -> None:
            cur = var.get().strip()
            init_d = cur if cur and Path(cur).is_dir() else None
            chosen = filedialog.askdirectory(title=title, initialdir=init_d, parent=dlg)
            if chosen:
                var.set(chosen)
                if on_selected:
                    on_selected(Path(chosen))

        def _on_audio_chosen(audio_path: Path) -> None:
            if proj_path_var.get().strip():
                return
            nearby = detect_projects(audio_path)
            for cand in nearby:
                if cand.target_audio_dir is not None:
                    proj_path_var.set(str(cand.project_dir))
                    return

        def _validate_form() -> Tuple[bool, Optional[Path], Optional[DetectedProject], Optional[SoundMatrix]]:
            raw_audio = audio_var.get().strip()
            raw_proj = proj_path_var.get().strip()
            eng = engine_var.get().strip()

            ok_audio = False
            audio_path: Optional[Path] = None
            pre_matrix: Optional[SoundMatrix] = None
            if not raw_audio:
                audio_hint_lbl.config(text="✖ 请选择音频素材文件夹路径", fg=ACCENT_RED)
            else:
                cand_audio = Path(raw_audio).expanduser()
                if not cand_audio.is_dir():
                    audio_hint_lbl.config(text="✖ 音频素材文件夹不存在或不是有效目录", fg=ACCENT_RED)
                else:
                    ok_audio = True
                    audio_path = cand_audio
                    audio_hint_lbl.config(text="✓ 音频素材文件夹有效", fg=ACCENT_GREEN)

            ok_engine = eng in ("gms2", "godot", "unity", "unreal")
            if not ok_engine:
                engine_hint_lbl.config(text="✖ 请勾选开发软件类型（GMS2 / Godot / Unity / Unreal Engine）", fg=ACCENT_RED)
            else:
                engine_hint_lbl.config(text="", fg=TEXT_MUTED)

            ok_proj = False
            validated_proj: Optional[DetectedProject] = None
            if not raw_proj:
                proj_hint_lbl.config(text="✖ 请填写或浏览选择游戏项目路径（或项目的音频文件夹路径）", fg=ACCENT_RED)
            elif not ok_engine:
                proj_path_obj = Path(raw_proj).expanduser()
                if not proj_path_obj.is_dir():
                    proj_hint_lbl.config(text="✖ 所选项目路径不存在或不是有效目录", fg=ACCENT_RED)
                else:
                    proj_hint_lbl.config(text="请先在下方勾选开发软件类型以校验此路径", fg=ACCENT_AMBER)
            else:
                proj_path_obj = Path(raw_proj).expanduser()
                if ok_audio and audio_path is not None and eng in ("godot", "unity", "unreal"):
                    pre_matrix = scan_sound_folder(audio_path)
                cfg = pre_matrix.project_config if pre_matrix is not None else {}

                if eng == "gms2":
                    validated_proj, err = validate_gms2_path(proj_path_obj)
                elif eng == "godot":
                    validated_proj, err = validate_godot_path(
                        proj_path_obj,
                        manifest_target_dir=str(cfg.get("godot_target_dir") or ""),
                    )
                elif eng == "unity":
                    validated_proj, err = validate_unity_path(
                        proj_path_obj,
                        manifest_target_dir=str(cfg.get("unity_target_dir") or ""),
                    )
                else:
                    validated_proj, err = validate_unreal_path(
                        proj_path_obj,
                        manifest_target_dir=str(cfg.get("unreal_target_dir") or ""),
                    )

                if err is not None or validated_proj is None:
                    short_err = (err or "项目路径不合法").splitlines()[0]
                    proj_hint_lbl.config(text=f"✖ {short_err}", fg=ACCENT_RED)
                else:
                    ok_proj = True
                    target_name = validated_proj.target_audio_dir.name if validated_proj.target_audio_dir else ""
                    proj_hint_lbl.config(
                        text=f"✓ 已识别 {validated_proj.label}（音频目录: {target_name}）",
                        fg=ACCENT_GREEN,
                    )

            all_ok = ok_audio and ok_engine and ok_proj
            if all_ok:
                close_warn_lbl.config(text="")
            return all_ok, audio_path, validated_proj, pre_matrix

        def _on_field_change(*_args: object) -> None:
            _validate_form()

        audio_var.trace_add("write", _on_field_change)
        proj_path_var.trace_add("write", _on_field_change)
        engine_var.trace_add("write", _on_field_change)

        def _do_import() -> None:
            all_ok, audio_path, proj, pre_matrix = _validate_form()
            if not all_ok or audio_path is None or proj is None:
                close_warn_lbl.config(text="请先修正上方标红的不合法项")
                return
            self.load_project(
                audio_folder=audio_path,
                project=proj,
                pre_scanned=pre_matrix,
                project_input_path=Path(proj_path_var.get().strip()),
                save_cfg=True,
            )
            dlg.destroy()

        def _try_close() -> None:
            all_ok, _a, _p, _m = _validate_form()
            if not all_ok:
                close_warn_lbl.config(text="未勾选开发软件或路径不合法，无法关闭窗口")
                dlg.bell()
                return
            dlg.destroy()

        dlg.protocol("WM_DELETE_WINDOW", _try_close)

        ttk.Button(bar, text="导入项目", style="Primary.TButton", command=_do_import).pack(side="right")
        ttk.Button(bar, text="关闭", style="Secondary.TButton", command=_try_close).pack(side="right", padx=(0, 8))

        # Run initial validation so any missing engine selection or invalid path is immediately highlighted in red
        _validate_form()

    # ------------------------------------------------------------------
    # Table rendering
    # ------------------------------------------------------------------

    def _compute_id_col_width(self) -> None:
        if not self.matrix or not self.matrix.sound_ids:
            self.id_col_width = MIN_ID_COL_WIDTH
        else:
            max_chars = max(len(sid) for sid in self.matrix.sound_ids)
            extra_pad = 76 if self.unconfigured_ids else 38
            est = max_chars * 8 + extra_pad
            self.id_col_width = max(MIN_ID_COL_WIDTH, min(MAX_ID_COL_WIDTH, est))
        self.corner_canvas.config(width=self.id_col_width)
        self.row_header_canvas.config(width=self.id_col_width)

    def _draw_empty_state(self) -> None:
        for c in (self.corner_canvas, self.col_header_canvas, self.row_header_canvas, self.grid_canvas, self.note_canvas):
            c.delete("all")
        self.corner_canvas.create_text(
            12,
            HEADER_HEIGHT // 2,
            text=self.tr.t("col_sound_id"),
            anchor="w",
            fill=TEXT_SECONDARY,
            font=_ui_font(9, bold=True),
        )
        self.corner_canvas.create_line(0, HEADER_HEIGHT - 1, self.id_col_width, HEADER_HEIGHT - 1, fill=BORDER_HEADER)
        self.corner_canvas.create_line(self.id_col_width - 1, 0, self.id_col_width - 1, HEADER_HEIGHT, fill=BORDER_HEADER)

        self.grid_canvas.create_text(
            24,
            36,
            text=self.tr.t("empty_hint"),
            anchor="nw",
            fill=TEXT_MUTED,
            font=_ui_font(10),
        )

    def _truncate_note(self, note: str, max_px: Optional[int] = None) -> str:
        one_line = " ".join(note.strip().splitlines())
        if not one_line:
            return ""
        avail_px = max_px if max_px is not None else max(48, self.note_col_width - NOTE_ACTION_ZONE_WIDTH - 16)
        if self._note_font.measure(one_line) <= avail_px:
            return one_line
        ellipsis = "…"
        lo, hi = 1, len(one_line)
        best = one_line[0] + ellipsis
        while lo <= hi:
            mid = (lo + hi) // 2
            cand = one_line[:mid] + ellipsis
            if self._note_font.measure(cand) <= avail_px:
                best = cand
                lo = mid + 1
            else:
                hi = mid - 1
        return best

    def _on_table_resize(self, _event: tk.Event) -> None:
        self._update_note_col_width(redraw=True)

    def _update_note_col_width(self, redraw: bool = False) -> None:
        avail_w = self.table_frame.winfo_width()
        if avail_w <= 100:
            return
        versions_w = len(self.matrix.versions) * COL_WIDTH if (self.matrix and self.matrix.versions) else 0
        min_mid_w = max(versions_w, 120) if versions_w > 0 else 260
        spare = avail_w - self.id_col_width - min_mid_w - 20
        new_w = max(NOTE_COL_MIN_WIDTH, spare)
        if abs(new_w - self.note_col_width) >= 2:
            self.note_col_width = new_w
            self.note_header_frame.config(width=new_w)
            self.note_canvas.config(width=new_w)
            if redraw and self.matrix and self.matrix.sound_ids:
                self._render_notes_column()

    def _render_notes_column(self) -> None:
        self.note_canvas.delete("all")
        self._note_bg_ids.clear()
        self._note_text_ids.clear()
        self._note_action_ids.clear()
        if not self.matrix or not self.matrix.sound_ids:
            return

        total_h = len(self.matrix.sound_ids) * ROW_HEIGHT
        note_placeholder = self.tr.t("note_placeholder")
        w = self.note_col_width

        for row_idx, sid in enumerate(self.matrix.sound_ids):
            y0 = row_idx * ROW_HEIGHT
            y1 = y0 + ROW_HEIGHT
            raw_note = self.matrix.notes.get(sid, "").strip()
            has_undo = (not raw_note) and (sid in self._cleared_notes_undo)
            note_bg = "#FFFBEB" if raw_note else (BG_CELL if row_idx % 2 == 0 else BG_CELL_ALT)

            nb_id = self.note_canvas.create_rectangle(0, y0, w, y1, fill=note_bg, outline=BORDER_GRID)
            self._note_bg_ids[row_idx] = nb_id

            disp_note = self._truncate_note(raw_note) if raw_note else note_placeholder
            nt_id = self.note_canvas.create_text(
                10,
                (y0 + y1) // 2,
                text=disp_note,
                anchor="w",
                fill=ACCENT_AMBER if raw_note else TEXT_MUTED,
                font=self._note_font,
            )
            self._note_text_ids[row_idx] = nt_id

            action_symbol = ""
            action_color = TEXT_MUTED
            if raw_note:
                action_symbol = "×"
                action_color = TEXT_SECONDARY
            elif has_undo:
                action_symbol = "↶"
                action_color = ACCENT_BLUE

            act_id = self.note_canvas.create_text(
                w - 14,
                (y0 + y1) // 2,
                text=action_symbol,
                anchor="center",
                fill=action_color,
                font=_ui_font(10, bold=True),
            )
            self._note_action_ids[row_idx] = act_id

        self.note_canvas.create_line(0, 0, 0, total_h, fill=BORDER_HEADER)
        self.note_canvas.configure(scrollregion=(0, 0, w, total_h))
        self.note_canvas.yview_moveto(self.grid_canvas.yview()[0])

    def _render_table(self) -> None:
        for c in (self.corner_canvas, self.col_header_canvas, self.row_header_canvas, self.grid_canvas, self.note_canvas):
            c.delete("all")
        self._cell_rect_ids.clear()
        self._cell_text_ids.clear()
        self._row_bg_ids.clear()
        self._note_bg_ids.clear()
        self._note_text_ids.clear()
        self._note_action_ids.clear()

        if not self.matrix or not self.matrix.sound_ids or not self.matrix.versions:
            self._draw_empty_state()
            if self.matrix:
                self.grid_canvas.delete("all")
                self.grid_canvas.create_text(
                    24,
                    36,
                    text=self.tr.t("empty_no_audio"),
                    anchor="nw",
                    fill=TEXT_SECONDARY,
                    font=_ui_font(10),
                )
            return

        self._update_note_col_width(redraw=False)

        versions = self.matrix.versions
        sound_ids = self.matrix.sound_ids
        total_w = len(versions) * COL_WIDTH
        total_h = len(sound_ids) * ROW_HEIGHT

        # 1. Corner header
        self.corner_canvas.create_rectangle(0, 0, self.id_col_width, HEADER_HEIGHT, fill=BG_HEADER, outline="")
        self.corner_canvas.create_text(
            12,
            HEADER_HEIGHT // 2,
            text=f"{self.tr.t('col_sound_id')} ({len(sound_ids)})",
            anchor="w",
            fill=TEXT_PRIMARY,
            font=_ui_font(9, bold=True),
        )
        self.corner_canvas.create_line(0, HEADER_HEIGHT - 1, self.id_col_width, HEADER_HEIGHT - 1, fill=BORDER_HEADER)
        self.corner_canvas.create_line(self.id_col_width - 1, 0, self.id_col_width - 1, HEADER_HEIGHT, fill=BORDER_HEADER)

        # 2. Column headers (versions)
        for col_idx, ver in enumerate(versions):
            x0 = col_idx * COL_WIDTH
            x1 = x0 + COL_WIDTH
            self.col_header_canvas.create_rectangle(x0, 0, x1, HEADER_HEIGHT, fill=BG_HEADER, outline="")
            self.col_header_canvas.create_text(
                (x0 + x1) // 2,
                HEADER_HEIGHT // 2,
                text=ver.label,
                anchor="center",
                fill=TEXT_PRIMARY,
                font=_ui_font(9, bold=True),
            )
            self.col_header_canvas.create_line(x1 - 1, 0, x1 - 1, HEADER_HEIGHT, fill=BORDER_GRID)
        self.col_header_canvas.create_line(0, HEADER_HEIGHT - 1, total_w, HEADER_HEIGHT - 1, fill=BORDER_HEADER)
        self.col_header_canvas.configure(scrollregion=(0, 0, total_w, HEADER_HEIGHT))

        # 3. Row headers (sound IDs) + Main grid cells + Right frozen Notes column
        font_id = _ui_font(9)
        font_cell = _ui_font(10, bold=True)
        font_note = _ui_font(9)
        unconf_tag = self.tr.t("tag_unconfigured")
        note_placeholder = self.tr.t("note_placeholder")

        for row_idx, sid in enumerate(sound_ids):
            y0 = row_idx * ROW_HEIGHT
            y1 = y0 + ROW_HEIGHT
            row_bg = self._row_header_bg(row_idx)

            bg_id = self.row_header_canvas.create_rectangle(
                0, y0, self.id_col_width, y1, fill=row_bg, outline=""
            )
            self._row_bg_ids[row_idx] = bg_id

            meta = self.matrix.get_meta(sid)
            is_unconfigured = sid in self.unconfigured_ids
            self.row_header_canvas.create_text(
                12,
                (y0 + y1) // 2,
                text=sid,
                anchor="w",
                fill=ACCENT_AMBER if is_unconfigured else TEXT_PRIMARY,
                font=font_id,
            )
            right_x = self.id_col_width - 10
            if is_unconfigured:
                self.row_header_canvas.create_text(
                    right_x,
                    (y0 + y1) // 2,
                    text=unconf_tag,
                    anchor="e",
                    fill=ACCENT_AMBER,
                    font=_ui_font(8, bold=True),
                )
                right_x -= 44
            if meta.loop:
                self.row_header_canvas.create_text(
                    right_x,
                    (y0 + y1) // 2,
                    text="↻",
                    anchor="e",
                    fill=ACCENT_BLUE,
                    font=_ui_font(9, bold=True),
                )
            self.row_header_canvas.create_line(0, y1 - 1, self.id_col_width, y1 - 1, fill=BORDER_GRID)

            for col_idx, _ver in enumerate(versions):
                x0 = col_idx * COL_WIDTH
                x1 = x0 + COL_WIDTH
                fill_color, symbol, text_color = self._cell_visual(row_idx, col_idx)
                rect_id = self.grid_canvas.create_rectangle(
                    x0, y0, x1, y1, fill=fill_color, outline=BORDER_GRID
                )
                self._cell_rect_ids[(row_idx, col_idx)] = rect_id
                if symbol:
                    txt_id = self.grid_canvas.create_text(
                        (x0 + x1) // 2,
                        (y0 + y1) // 2,
                        text=symbol,
                        anchor="center",
                        fill=text_color,
                        font=font_cell,
                    )
                    self._cell_text_ids[(row_idx, col_idx)] = txt_id

        self.row_header_canvas.create_line(self.id_col_width - 1, 0, self.id_col_width - 1, total_h, fill=BORDER_HEADER)
        self.row_header_canvas.configure(scrollregion=(0, 0, self.id_col_width, total_h))
        self.grid_canvas.configure(scrollregion=(0, 0, total_w, total_h))
        self._render_notes_column()

    def _row_header_bg(self, row_idx: int) -> str:
        if self.hover_row == row_idx:
            return BG_HEADER_HOVER
        if self.focused_row == row_idx:
            return BG_HEADER_FOCUS
        return BG_HEADER if row_idx % 2 == 0 else "#F6F7F9"

    def _refresh_row_header_bg(self, row_idx: Optional[int]) -> None:
        if row_idx is None:
            return
        bg_id = self._row_bg_ids.get(row_idx)
        if bg_id is not None:
            self.row_header_canvas.itemconfigure(bg_id, fill=self._row_header_bg(row_idx))

    def _set_focus(self, row_idx: Optional[int], cell_key: Optional[Tuple[str, str]] = None) -> None:
        prev_row = self.focused_row
        self.focused_row = row_idx
        self.focused_cell = cell_key
        if prev_row != row_idx:
            self._refresh_row_header_bg(prev_row)
            self._refresh_row_header_bg(row_idx)
        self._update_bottom_buttons()

    def _cell_visual(self, row_idx: int, col_idx: int) -> Tuple[str, str, str]:
        assert self.matrix is not None
        sid = self.matrix.sound_ids[row_idx]
        ver_key = self.matrix.versions[col_idx].key
        has_file = self.matrix.get_file(sid, ver_key) is not None
        base_bg = BG_CELL if row_idx % 2 == 0 else BG_CELL_ALT

        if not has_file:
            return base_bg, "", TEXT_MUTED

        is_playing = self.playing_cell == (sid, ver_key)
        is_selected = self.matrix.selections.get(sid) == ver_key
        is_hover = self.hover_cell == (row_idx, col_idx)

        if is_playing:
            return BG_CELL_PLAYING, "♪", ACCENT_GREEN
        if is_selected:
            return BG_CELL_SELECTED, "●", ACCENT_BLUE
        if is_hover:
            return BG_CELL_HOVER, "▶", ACCENT_BLUE
        return base_bg, "○", TEXT_MUTED

    def _refresh_cell(self, row_idx: int, col_idx: int) -> None:
        if not self.matrix:
            return
        rect_id = self._cell_rect_ids.get((row_idx, col_idx))
        if rect_id is None:
            return
        fill_color, symbol, text_color = self._cell_visual(row_idx, col_idx)
        self.grid_canvas.itemconfigure(rect_id, fill=fill_color)

        txt_id = self._cell_text_ids.get((row_idx, col_idx))
        if symbol:
            if txt_id is None:
                x0 = col_idx * COL_WIDTH
                y0 = row_idx * ROW_HEIGHT
                txt_id = self.grid_canvas.create_text(
                    x0 + COL_WIDTH // 2,
                    y0 + ROW_HEIGHT // 2,
                    text=symbol,
                    anchor="center",
                    fill=text_color,
                    font=_ui_font(10, bold=True),
                )
                self._cell_text_ids[(row_idx, col_idx)] = txt_id
            else:
                self.grid_canvas.itemconfigure(txt_id, text=symbol, fill=text_color)
        elif txt_id is not None:
            self.grid_canvas.delete(txt_id)
            del self._cell_text_ids[(row_idx, col_idx)]

    def _refresh_row(self, row_idx: int) -> None:
        if not self.matrix:
            return
        for col_idx in range(len(self.matrix.versions)):
            self._refresh_cell(row_idx, col_idx)

    # ------------------------------------------------------------------
    # Mouse interactions & context menus
    # ------------------------------------------------------------------

    def _grid_coords_to_cell(self, event: tk.Event) -> Optional[Tuple[int, int]]:
        if not self.matrix:
            return None
        cx = self.grid_canvas.canvasx(event.x)
        cy = self.grid_canvas.canvasy(event.y)
        col_idx = int(cx // COL_WIDTH)
        row_idx = int(cy // ROW_HEIGHT)
        if 0 <= row_idx < len(self.matrix.sound_ids) and 0 <= col_idx < len(self.matrix.versions):
            return row_idx, col_idx
        return None

    def _on_grid_motion(self, event: tk.Event) -> None:
        new_cell = self._grid_coords_to_cell(event)
        if new_cell == self.hover_cell:
            return
        old_cell = self.hover_cell
        self.hover_cell = new_cell
        if old_cell is not None:
            self._refresh_cell(*old_cell)
        if new_cell is not None:
            self._refresh_cell(*new_cell)

    def _on_grid_leave(self, _event: tk.Event) -> None:
        if self.hover_cell is not None:
            old_cell = self.hover_cell
            self.hover_cell = None
            self._refresh_cell(*old_cell)

    def _select_and_play(self, row_idx: int, col_idx: int) -> None:
        if not self.matrix:
            return
        sid = self.matrix.sound_ids[row_idx]
        ver_key = self.matrix.versions[col_idx].key
        fpath = self.matrix.get_file(sid, ver_key)
        if fpath is None:
            return

        self.matrix.selections[sid] = ver_key
        try:
            save_selections(self.matrix)
        except Exception:
            pass
        self._set_focus(row_idx, (sid, ver_key))
        self._refresh_row(row_idx)
        self._update_status_bar()
        self._play_file(fpath, (sid, ver_key))

    def _on_grid_left_click(self, event: tk.Event) -> None:
        """Left click: audition AND select this version for the sound ID."""
        cell = self._grid_coords_to_cell(event)
        if cell is None or not self.matrix:
            return
        row_idx, col_idx = cell
        sid = self.matrix.sound_ids[row_idx]
        ver_key = self.matrix.versions[col_idx].key
        self._set_focus(row_idx, (sid, ver_key))
        if self.matrix.get_file(sid, ver_key) is not None:
            self._select_and_play(row_idx, col_idx)

    def _on_grid_right_click(self, event: tk.Event) -> None:
        """Right click on grid cell: context menu (audition / select / open version folder)."""
        cell = self._grid_coords_to_cell(event)
        if cell is None or not self.matrix:
            return
        row_idx, col_idx = cell
        sid = self.matrix.sound_ids[row_idx]
        ver = self.matrix.versions[col_idx]
        fpath = self.matrix.get_file(sid, ver.key)
        self._set_focus(row_idx, (sid, ver.key))

        menu = tk.Menu(self.root, tearoff=0)
        if fpath is not None:
            menu.add_command(label=f"仅试听 ({ver.label})", command=lambda: self._play_file(fpath, (sid, ver.key)))
            menu.add_command(label=f"选用并试听 ({ver.label})", command=lambda: self._select_and_play(row_idx, col_idx))
            menu.add_separator()
            menu.add_command(label=f"打开「{ver.label}」版本文件夹", command=lambda: self._reveal_path(fpath))
        else:
            menu.add_command(label=f"打开「{ver.label}」版本文件夹", command=lambda: self._reveal_path(ver.folder))

        sel_file = self.matrix.get_selected_file(sid)
        sel_ver = self.matrix.selections.get(sid)
        if sel_file is not None and sel_ver and sel_ver != ver.key:
            menu.add_command(
                label=f"打开当前已选版本文件夹 ({sel_ver})",
                command=lambda: self._reveal_path(sel_file),
            )

        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def _on_row_header_click(self, event: tk.Event) -> None:
        if not self.matrix or not self.matrix.sound_ids:
            return
        cy = self.row_header_canvas.canvasy(event.y)
        row_idx = int(cy // ROW_HEIGHT)
        if 0 <= row_idx < len(self.matrix.sound_ids):
            sid = self.matrix.sound_ids[row_idx]
            sel_ver = self.matrix.selections.get(sid)
            self._set_focus(row_idx, (sid, sel_ver) if sel_ver else None)

    def _on_row_header_right_click(self, event: tk.Event) -> None:
        if not self.matrix or not self.matrix.sound_ids:
            return
        cy = self.row_header_canvas.canvasy(event.y)
        row_idx = int(cy // ROW_HEIGHT)
        if not (0 <= row_idx < len(self.matrix.sound_ids)):
            return
        sid = self.matrix.sound_ids[row_idx]
        sel_ver = self.matrix.selections.get(sid)
        sel_file = self.matrix.get_selected_file(sid)
        self._set_focus(row_idx, (sid, sel_ver) if sel_ver else None)

        menu = tk.Menu(self.root, tearoff=0)
        if sel_file is not None and sel_ver:
            menu.add_command(
                label=f"打开已选版本文件夹 ({sel_ver})",
                command=lambda: self._reveal_path(sel_file),
            )
        else:
            menu.add_command(label="打开已选版本文件夹 (未选用)", state="disabled")

        avail_vers = [(v, self.matrix.get_file(sid, v.key)) for v in self.matrix.versions]
        avail_vers = [(v, p) for v, p in avail_vers if p is not None]
        if avail_vers:
            sub = tk.Menu(menu, tearoff=0)
            for v, p in avail_vers:
                assert p is not None
                sub.add_command(label=f"{v.key}", command=lambda path=p: self._reveal_path(path))
            menu.add_cascade(label="打开指定版本文件夹", menu=sub)

        menu.add_separator()
        menu.add_command(label="打开音频素材根目录", command=lambda: self._reveal_path(self.matrix.root_dir))

        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def _on_row_header_motion(self, event: tk.Event) -> None:
        if not self.matrix or not self.matrix.sound_ids:
            return
        cy = self.row_header_canvas.canvasy(event.y)
        row_idx = int(cy // ROW_HEIGHT)
        if not (0 <= row_idx < len(self.matrix.sound_ids)):
            self._on_row_header_leave(event)
            return

        if self.hover_row != row_idx:
            prev = self.hover_row
            self.hover_row = row_idx
            self._refresh_row_header_bg(prev)
            self._refresh_row_header_bg(row_idx)

        sid = self.matrix.sound_ids[row_idx]
        meta = self.matrix.get_meta(sid)
        tip = meta.format_tooltip()
        if sid in self.unconfigured_ids:
            tip = "⚠ 游戏代码/场景中尚未检测到此音效（待接入）\n" + tip
        self.tooltip.show(tip, event.x_root, event.y_root)

    def _on_row_header_leave(self, _event: tk.Event) -> None:
        prev = self.hover_row
        self.hover_row = None
        self._refresh_row_header_bg(prev)
        self.tooltip.hide()

    def _on_col_header_motion(self, event: tk.Event) -> None:
        if not self.matrix or not self.matrix.versions:
            return
        cx = self.col_header_canvas.canvasx(event.x)
        col_idx = int(cx // COL_WIDTH)
        if 0 <= col_idx < len(self.matrix.versions):
            ver = self.matrix.versions[col_idx]
            count = sum(1 for sid in self.matrix.sound_ids if self.matrix.get_file(sid, ver.key) is not None)
            tip = f"版本: {ver.key}\n包含音效: {count} / {len(self.matrix.sound_ids)}\n(左键批量选用 · 右键打开版本文件夹)"
            self.tooltip.show(tip, event.x_root, event.y_root)
        else:
            self.tooltip.hide()

    def _on_col_header_leave(self, _event: tk.Event) -> None:
        self.tooltip.hide()

    def _on_col_header_click(self, event: tk.Event) -> None:
        if not self.matrix or not self.matrix.versions:
            return
        cx = self.col_header_canvas.canvasx(event.x)
        col_idx = int(cx // COL_WIDTH)
        if 0 <= col_idx < len(self.matrix.versions):
            self._batch_select_version(col_idx)

    def _on_col_header_right_click(self, event: tk.Event) -> None:
        if not self.matrix or not self.matrix.versions:
            return
        cx = self.col_header_canvas.canvasx(event.x)
        col_idx = int(cx // COL_WIDTH)
        if not (0 <= col_idx < len(self.matrix.versions)):
            return
        ver = self.matrix.versions[col_idx]
        menu = tk.Menu(self.root, tearoff=0)
        menu.add_command(label=f"打开「{ver.key}」版本文件夹", command=lambda: self._reveal_path(ver.folder))
        menu.add_command(label=f"批量选用「{ver.key}」版本", command=lambda: self._batch_select_version(col_idx))
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def _batch_select_version(self, col_idx: int) -> None:
        if not self.matrix:
            return
        ver = self.matrix.versions[col_idx]
        available = [sid for sid in self.matrix.sound_ids if self.matrix.get_file(sid, ver.key) is not None]
        if not available:
            return
        if messagebox.askyesno(
            "批量选用版本",
            f"将所有包含「{ver.key}」版本的音效（共 {len(available)} 个）批量设为选用此版本？",
            parent=self.root,
        ):
            for sid in available:
                self.matrix.selections[sid] = ver.key
            try:
                save_selections(self.matrix)
            except Exception:
                pass
            self._render_table()
            self._update_status_bar()
            self._update_bottom_buttons()

    # ------------------------------------------------------------------
    # Open version folder helpers
    # ------------------------------------------------------------------

    def _reveal_path(self, target: Path) -> None:
        err = open_in_file_manager(target)
        if err:
            messagebox.showwarning("打开失败", err, parent=self.root)

    def _open_focused_version_folder(self) -> None:
        if not self.matrix:
            return

        # 1. If a specific cell was last clicked, reveal that file (or its version folder)
        if self.focused_cell is not None:
            sid, ver_key = self.focused_cell
            fpath = self.matrix.get_file(sid, ver_key)
            if fpath is not None:
                self._reveal_path(fpath)
                return
            ver_obj = next((v for v in self.matrix.versions if v.key == ver_key), None)
            if ver_obj is not None:
                self._reveal_path(ver_obj.folder)
                return

        # 2. If a row is focused and has a selected version, reveal that selected version
        if self.focused_row is not None and 0 <= self.focused_row < len(self.matrix.sound_ids):
            sid = self.matrix.sound_ids[self.focused_row]
            sel_file = self.matrix.get_selected_file(sid)
            if sel_file is not None:
                self._reveal_path(sel_file)
                return

        # 3. Fallback: open audio asset root folder
        self._reveal_path(self.matrix.root_dir)

    # ------------------------------------------------------------------
    # Audio playback & status updates
    # ------------------------------------------------------------------

    def _play_file(self, fpath: Path, cell_key: Tuple[str, str]) -> None:
        err = self.player.play(fpath, cell_key)
        if err == MISSING_OGG_DECODER_CODE:
            self._prompt_install_ogg_decoder(fpath, cell_key)
            return
        if err:
            messagebox.showwarning("试听提示", err, parent=self.root)

    def _prompt_install_ogg_decoder(self, fpath: Path, cell_key: Tuple[str, str]) -> None:
        ok = messagebox.askyesno(
            "需要 OGG 解码组件",
            "当前系统缺少 .ogg 音频解码播放器（未检测到内置 miniaudio 或系统 ffplay）。\n\n"
            "是否立即自动下载并安装轻量级解码插件（miniaudio，约 500KB）？\n"
            "安装完成后无需重启，软件将直接内置支持 .ogg 试听。",
            parent=self.root,
        )
        if not ok:
            return

        prog_dlg = tk.Toplevel(self.root)
        prog_dlg.title("正在安装 OGG 解码组件")
        prog_dlg.geometry("380x120")
        prog_dlg.resizable(False, False)
        prog_dlg.transient(self.root)
        prog_dlg.grab_set()
        prog_dlg.configure(bg=BG_WINDOW)

        tk.Label(
            prog_dlg,
            text="正在自动下载并配置 OGG 解码插件 (miniaudio)，请稍候...",
            bg=BG_WINDOW,
            fg=TEXT_PRIMARY,
            font=_ui_font(9),
        ).pack(padx=16, pady=(18, 10))

        bar = ttk.Progressbar(prog_dlg, mode="indeterminate", length=320)
        bar.pack(padx=16, pady=(0, 12))
        bar.start(12)

        def _worker() -> None:
            success, msg = install_miniaudio_decoder()

            def _finish() -> None:
                bar.stop()
                if prog_dlg.winfo_exists():
                    prog_dlg.destroy()
                if success:
                    messagebox.showinfo("安装成功", f"{msg}\n即将自动试听该 .ogg 音效。", parent=self.root)
                    retry_err = self.player.play(fpath, cell_key)
                    if retry_err:
                        messagebox.showwarning("试听提示", retry_err, parent=self.root)
                else:
                    messagebox.showerror("安装失败", msg, parent=self.root)

            self.root.after(0, _finish)

        threading.Thread(target=_worker, daemon=True).start()

    def _stop_audio(self) -> None:
        self.player.stop()

    def _on_audio_state_change(self, active_cell: Optional[Tuple[str, str]], error: Optional[str]) -> None:
        def _update_ui() -> None:
            prev = self.playing_cell
            self.playing_cell = active_cell
            self.btn_stop.config(state="normal" if active_cell is not None else "disabled")
            if self.matrix:
                for target in (prev, active_cell):
                    if target is None:
                        continue
                    sid, ver_key = target
                    try:
                        r = self.matrix.sound_ids.index(sid)
                        c = next(i for i, v in enumerate(self.matrix.versions) if v.key == ver_key)
                        self._refresh_cell(r, c)
                    except (ValueError, StopIteration):
                        pass
            self._update_status_bar(error_msg=error)

        try:
            self.root.after(0, _update_ui)
        except Exception:
            pass

    def _reload_current_folder(self) -> None:
        if not self.matrix:
            return
        root_dir = self.matrix.root_dir
        if not root_dir.is_dir():
            messagebox.showwarning("目录不存在", f"当前音频素材目录已不存在：\n{root_dir}", parent=self.root)
            return
        self.load_project(root_dir, self.active_project, save_cfg=False)

    def _open_merge_versions_dialog(self) -> None:
        if not self.matrix or not self.matrix.versions:
            return
        sel_cnt = self.matrix.selected_count()
        if sel_cnt == 0:
            messagebox.showinfo("提示", "当前没有已选中的音效素材可供合并。", parent=self.root)
            return

        dlg = tk.Toplevel(self.root)
        dlg.title(self.tr.t("merge_title"))
        dlg.geometry("500x430")
        dlg.transient(self.root)
        dlg.grab_set()
        dlg.configure(bg=BG_WINDOW)

        # Target merged version folder name
        top = tk.Frame(dlg, bg=BG_WINDOW)
        top.pack(fill="x", padx=14, pady=(14, 8))
        tk.Label(
            top,
            text=self.tr.t("merge_target_label"),
            bg=BG_WINDOW,
            fg=TEXT_PRIMARY,
            font=_ui_font(9, bold=True),
        ).pack(side="left")

        target_var = tk.StringVar(value="v0")
        ttk.Entry(top, textvariable=target_var, width=22).pack(side="left", padx=(8, 0), fill="x", expand=True)

        # Checkboxes for versions to keep
        tk.Label(
            dlg,
            text=self.tr.t("merge_keep_label"),
            bg=BG_WINDOW,
            fg=TEXT_SECONDARY,
            font=_ui_font(9),
            anchor="w",
        ).pack(fill="x", padx=14, pady=(4, 4))

        list_border = tk.Frame(dlg, bg=BORDER_HEADER, padx=1, pady=1)
        list_border.pack(fill="both", expand=True, padx=14, pady=(0, 8))

        list_canvas = tk.Canvas(list_border, bg=BG_CELL, highlightthickness=0, bd=0)
        list_scroll = ttk.Scrollbar(list_border, orient="vertical", command=list_canvas.yview)
        list_canvas.configure(yscrollcommand=list_scroll.set)
        list_scroll.pack(side="right", fill="y")
        list_canvas.pack(side="left", fill="both", expand=True)

        inner = tk.Frame(list_canvas, bg=BG_CELL)
        list_canvas.create_window((0, 0), window=inner, anchor="nw")

        keep_vars: Dict[str, tk.BooleanVar] = {}
        for ver in self.matrix.versions:
            v_cnt = sum(1 for sid in self.matrix.sound_ids if self.matrix.get_file(sid, ver.key) is not None)
            bvar = tk.BooleanVar(value=False)
            keep_vars[ver.key] = bvar
            cb = tk.Checkbutton(
                inner,
                text=f"{ver.key}  ({v_cnt} / {len(self.matrix.sound_ids)})",
                variable=bvar,
                bg=BG_CELL,
                activebackground=BG_CELL,
                fg=TEXT_PRIMARY,
                selectcolor=BG_CELL,
                font=_ui_font(9),
                anchor="w",
            )
            cb.pack(fill="x", padx=10, pady=3)

        inner.update_idletasks()
        list_canvas.configure(scrollregion=list_canvas.bbox("all"))

        summary_lbl = tk.Label(
            dlg,
            text="",
            bg="#FFFBEB",
            fg="#92400E",
            font=_ui_font(8),
            justify="left",
            anchor="w",
            wraplength=460,
            padx=10,
            pady=6,
            relief="solid",
            bd=1,
        )
        summary_lbl.pack(fill="x", padx=14, pady=(0, 8))

        def _update_summary(*_args: object) -> None:
            t_name = target_var.get().strip() or "(未填写)"
            kept = [k for k, v in keep_vars.items() if v.get()]
            deleted = [k for k, v in keep_vars.items() if not v.get()]
            kept_s = ", ".join(kept) if kept else "无"
            del_s = ", ".join(deleted) if deleted else "无"
            summary_lbl.config(
                text=f"合并 {sel_cnt} 个已选音效 → 「{t_name}」\n保留版本：{kept_s}\n将被删除：{del_s}"
            )

        target_var.trace_add("write", _update_summary)
        for bv in keep_vars.values():
            bv.trace_add("write", _update_summary)
        _update_summary()

        bar = tk.Frame(dlg, bg=BG_WINDOW)
        bar.pack(fill="x", padx=14, pady=(0, 12))

        def _do_merge() -> None:
            if not self.matrix:
                return
            t_name = target_var.get().strip()
            kept_set = {k for k, v in keep_vars.items() if v.get()}
            deleted_list = [k for k, v in keep_vars.items() if not v.get()]

            if not t_name or t_name.startswith(".") or any(ch in '/\\:*?"<>|' for ch in t_name):
                messagebox.showerror("版本名不合法", "请输入合法的合并后版本文件夹名（不含特殊符号）。", parent=dlg)
                return
            if t_name in kept_set:
                messagebox.showerror("名称冲突", f"合并目标名「{t_name}」不能与勾选保留的版本重名。", parent=dlg)
                return

            kept_str = ", ".join(sorted(kept_set)) if kept_set else "无"
            del_str = ", ".join(deleted_list) if deleted_list else "无"
            confirmed = messagebox.askyesno(
                self.tr.t("merge_confirm_title"),
                self.tr.t(
                    "merge_confirm_msg",
                    target=t_name,
                    merged=sel_cnt,
                    kept=kept_str,
                    deleted=del_str,
                ),
                icon="warning",
                parent=dlg,
            )
            if not confirmed:
                return

            self.player.stop()
            try:
                merged_n, kept_names, deleted_names = merge_sound_versions(self.matrix, t_name, kept_set)
                save_selections(self.matrix)
            except Exception as exc:
                messagebox.showerror("合并失败", str(exc), parent=dlg)
                return

            dlg.destroy()
            self._reload_current_folder()
            messagebox.showinfo(
                self.tr.t("merge_done_title"),
                self.tr.t(
                    "merge_done_msg",
                    merged=merged_n,
                    target=t_name,
                    kept=", ".join(kept_names) if kept_names else "无",
                    deleted=", ".join(deleted_names) if deleted_names else "无",
                ),
                parent=self.root,
            )

        ttk.Button(bar, text=self.tr.t("merge_confirm_btn"), style="Primary.TButton", command=_do_merge).pack(side="right")
        ttk.Button(bar, text=self.tr.t("btn_cancel"), style="Secondary.TButton", command=dlg.destroy).pack(side="right", padx=(0, 8))

    def _update_bottom_buttons(self) -> None:
        has_matrix = self.matrix is not None and bool(self.matrix.sound_ids)
        has_notes = bool(self.matrix and any(v.strip() for v in self.matrix.notes.values()))
        self.btn_open_ver_dir.config(state="normal" if self.matrix is not None else "disabled")
        self.btn_refresh.config(state="normal" if self.matrix is not None else "disabled")
        self.btn_merge.config(state="normal" if has_matrix else "disabled")
        self.btn_rework.config(state="normal" if has_matrix else "disabled")
        self.btn_apply.config(state="normal" if has_matrix else "disabled")
        self.btn_clear_all_notes.config(state="normal" if has_notes else "disabled")

    def _update_status_bar(self, error_msg: Optional[str] = None) -> None:
        if error_msg:
            self.status_var.set(f"提示: {error_msg}")
            return
        if not self.matrix:
            self.status_var.set(self.tr.t("status_empty"))
            return
        if self.active_project:
            target_info = self.active_project.target_audio_dir or self.active_project.project_dir
            proj_str = f"{self.active_project.label} ({target_info.name})"
        else:
            proj_str = "未导入项目路径"
        sel_cnt = self.matrix.selected_count()
        total_cnt = len(self.matrix.sound_ids)
        note_cnt = sum(1 for v in self.matrix.notes.values() if v.strip())
        note_str = f" · {self.tr.t('col_notes')}: {note_cnt}" if note_cnt > 0 else ""
        unconf_str = (
            f" · {self.tr.t('tag_unconfigured')}: {len(self.unconfigured_ids)}"
            if self.active_project and self.unconfigured_ids
            else ""
        )
        play_str = f" · ♪ {self.playing_cell[0]} [{self.playing_cell[1]}]" if self.playing_cell else ""
        manifest_str = "" if self.matrix.manifest_path else " · No sound_manifest.json"
        self.status_var.set(f"{sel_cnt}/{total_cnt} · {proj_str}{unconf_str}{note_str}{manifest_str}{play_str}")

    # ------------------------------------------------------------------
    # Right frozen Notes column & standalone Rework Request List
    # ------------------------------------------------------------------

    def _on_note_click(self, event: tk.Event) -> None:
        if not self.matrix or not self.matrix.sound_ids:
            return
        cy = self.note_canvas.canvasy(event.y)
        row_idx = int(cy // ROW_HEIGHT)
        if not (0 <= row_idx < len(self.matrix.sound_ids)):
            return

        sid = self.matrix.sound_ids[row_idx]
        in_action_zone = event.x >= (self.note_col_width - NOTE_ACTION_ZONE_WIDTH)
        raw_note = self.matrix.notes.get(sid, "").strip()

        if in_action_zone:
            if raw_note:
                # Instant inline clear without confirmation, keeping undo buffer
                self._cleared_notes_undo[sid] = raw_note
                self.matrix.notes.pop(sid, None)
                try:
                    save_selections(self.matrix)
                except Exception:
                    pass
                self._refresh_note_row(row_idx)
                self._update_bottom_buttons()
                self._update_status_bar()
                return
            if sid in self._cleared_notes_undo:
                # Instant restore of previously cleared note
                restored = self._cleared_notes_undo.pop(sid)
                self.matrix.notes[sid] = restored
                try:
                    save_selections(self.matrix)
                except Exception:
                    pass
                self._refresh_note_row(row_idx)
                self._update_bottom_buttons()
                self._update_status_bar()
                return

        self._open_note_editor(row_idx, event.x_root, event.y_root)

    def _on_note_motion(self, event: tk.Event) -> None:
        if not self.matrix or not self.matrix.sound_ids:
            return
        cy = self.note_canvas.canvasy(event.y)
        row_idx = int(cy // ROW_HEIGHT)
        if 0 <= row_idx < len(self.matrix.sound_ids):
            sid = self.matrix.sound_ids[row_idx]
            note = self.matrix.notes.get(sid, "").strip()
            in_action_zone = event.x >= (self.note_col_width - NOTE_ACTION_ZONE_WIDTH)
            if in_action_zone and note:
                self.tooltip.show(self.tr.t("btn_clear"), event.x_root, event.y_root)
                return
            if in_action_zone and (not note) and (sid in self._cleared_notes_undo):
                self.tooltip.show(f"↶ {self._cleared_notes_undo[sid]}", event.x_root, event.y_root)
                return
            if note:
                self.tooltip.show(f"{self.tr.t('tip_note_prefix')}{note}", event.x_root, event.y_root)
                return
        self.tooltip.hide()

    def _refresh_note_row(self, row_idx: int) -> None:
        if not self.matrix or not (0 <= row_idx < len(self.matrix.sound_ids)):
            return
        sid = self.matrix.sound_ids[row_idx]
        raw_note = self.matrix.notes.get(sid, "").strip()
        has_undo = (not raw_note) and (sid in self._cleared_notes_undo)
        note_bg = "#FFFBEB" if raw_note else (BG_CELL if row_idx % 2 == 0 else BG_CELL_ALT)
        disp_note = self._truncate_note(raw_note) if raw_note else self.tr.t("note_placeholder")
        if row_idx in self._note_bg_ids:
            self.note_canvas.itemconfigure(self._note_bg_ids[row_idx], fill=note_bg)
        if row_idx in self._note_text_ids:
            self.note_canvas.itemconfigure(
                self._note_text_ids[row_idx],
                text=disp_note,
                fill=ACCENT_AMBER if raw_note else TEXT_MUTED,
            )
        if row_idx in self._note_action_ids:
            if raw_note:
                self.note_canvas.itemconfigure(self._note_action_ids[row_idx], text="×", fill=TEXT_SECONDARY)
            elif has_undo:
                self.note_canvas.itemconfigure(self._note_action_ids[row_idx], text="↶", fill=ACCENT_BLUE)
            else:
                self.note_canvas.itemconfigure(self._note_action_ids[row_idx], text="", fill=TEXT_MUTED)

    def _open_note_editor(self, row_idx: int, screen_x: Optional[int] = None, screen_y: Optional[int] = None) -> None:
        if not self.matrix:
            return
        sid = self.matrix.sound_ids[row_idx]
        current_note = self.matrix.notes.get(sid, "")

        dlg = tk.Toplevel(self.root)
        dlg.title(self.tr.t("note_dialog_title", sid=sid))
        win_w, win_h = 420, 240
        if screen_x is not None and screen_y is not None:
            sw = self.root.winfo_screenwidth()
            sh = self.root.winfo_screenheight()
            px = max(8, min(screen_x - win_w + 40, sw - win_w - 12))
            py = max(8, min(screen_y + 6, sh - win_h - 44))
            dlg.geometry(f"{win_w}x{win_h}+{px}+{py}")
        else:
            dlg.geometry(f"{win_w}x{win_h}")
        dlg.transient(self.root)
        dlg.grab_set()
        dlg.configure(bg=BG_WINDOW)

        tk.Label(
            dlg,
            text=self.tr.t("note_dialog_prompt", sid=sid),
            bg=BG_WINDOW,
            fg=TEXT_PRIMARY,
            font=_ui_font(9, bold=True),
            anchor="w",
            justify="left",
            wraplength=390,
        ).pack(fill="x", padx=14, pady=(12, 6))

        txt = tk.Text(
            dlg,
            wrap="word",
            bg=BG_CELL,
            fg=TEXT_PRIMARY,
            font=_ui_font(9),
            relief="solid",
            bd=1,
            padx=8,
            pady=6,
            height=6,
        )
        txt.pack(fill="both", expand=True, padx=14, pady=(0, 8))
        txt.insert("1.0", current_note)
        txt.focus_set()

        bar = tk.Frame(dlg, bg=BG_WINDOW)
        bar.pack(fill="x", padx=14, pady=(0, 12))

        def _save_note() -> None:
            if not self.matrix:
                return
            val = txt.get("1.0", "end").strip()
            if val:
                self.matrix.notes[sid] = val
                # Modifying note clears the undo button
                self._cleared_notes_undo.pop(sid, None)
            else:
                if current_note.strip():
                    self._cleared_notes_undo[sid] = current_note.strip()
                self.matrix.notes.pop(sid, None)
            try:
                save_selections(self.matrix)
            except Exception:
                pass
            self._refresh_note_row(row_idx)
            self._update_bottom_buttons()
            self._update_status_bar()
            dlg.destroy()

        def _clear_note() -> None:
            if not self.matrix:
                return
            if current_note.strip():
                self._cleared_notes_undo[sid] = current_note.strip()
            self.matrix.notes.pop(sid, None)
            try:
                save_selections(self.matrix)
            except Exception:
                pass
            self._refresh_note_row(row_idx)
            self._update_bottom_buttons()
            self._update_status_bar()
            dlg.destroy()

        ttk.Button(bar, text=self.tr.t("btn_save"), style="Primary.TButton", command=_save_note).pack(side="right")
        ttk.Button(bar, text=self.tr.t("btn_cancel"), style="Secondary.TButton", command=dlg.destroy).pack(side="right", padx=(0, 6))
        ttk.Button(bar, text=self.tr.t("btn_clear"), style="Secondary.TButton", command=_clear_note).pack(side="left")

    def _clear_all_notes(self) -> None:
        if not self.matrix:
            return
        count = sum(1 for v in self.matrix.notes.values() if v.strip())
        if count == 0:
            return
        if not messagebox.askyesno(
            self.tr.t("clear_all_notes_title"),
            self.tr.t("clear_all_notes_confirm", count=count),
            parent=self.root,
        ):
            return
        self.matrix.notes.clear()
        self._cleared_notes_undo.clear()
        try:
            save_selections(self.matrix)
        except Exception:
            pass
        self._render_table()
        self._update_bottom_buttons()
        self._update_status_bar()

    def _open_rework_requests_dialog(self) -> None:
        if not self.matrix:
            return
        guide_text = build_rework_requests_guide(self.matrix)
        if not guide_text:
            messagebox.showinfo(
                self.tr.t("rework_empty_title"),
                self.tr.t("rework_empty_msg"),
                parent=self.root,
            )
            return
        count = sum(1 for v in self.matrix.notes.values() if v.strip())
        self._show_rework_requests_window(guide_text, count)

    def _show_rework_requests_window(self, guide_text: str, count: int) -> None:
        dlg = tk.Toplevel(self.root)
        dlg.title(self.tr.t("rework_dialog_title"))
        dlg.geometry("680x500")
        dlg.transient(self.root)
        dlg.configure(bg=BG_WINDOW)

        banner = tk.Frame(dlg, bg="#FEF2F2", highlightbackground="#FECACA", highlightthickness=1)
        banner.pack(fill="x", padx=14, pady=(14, 8))
        tk.Label(
            banner,
            text=self.tr.t("rework_dialog_banner", count=count),
            bg="#FEF2F2",
            fg="#991B1B",
            font=_ui_font(9),
            justify="left",
            anchor="w",
            wraplength=630,
            padx=10,
            pady=8,
        ).pack(fill="x")

        txt = tk.Text(
            dlg,
            wrap="word",
            bg=BG_CELL,
            fg=TEXT_PRIMARY,
            font=_ui_font(9),
            relief="solid",
            bd=1,
            padx=10,
            pady=8,
        )
        txt.pack(fill="both", expand=True, padx=14, pady=(0, 8))
        txt.insert("1.0", guide_text)
        txt.config(state="disabled")

        bar = tk.Frame(dlg, bg=BG_WINDOW)
        bar.pack(fill="x", padx=14, pady=(0, 12))

        def _copy() -> None:
            self.root.clipboard_clear()
            self.root.clipboard_append(guide_text)
            messagebox.showinfo(self.tr.t("copied_title"), self.tr.t("copied_msg"), parent=dlg)

        ttk.Button(bar, text=self.tr.t("btn_close"), style="Secondary.TButton", command=dlg.destroy).pack(side="right")
        ttk.Button(bar, text=self.tr.t("btn_copy"), style="Primary.TButton", command=_copy).pack(side="right", padx=(0, 8))

    # ------------------------------------------------------------------
    # Language switcher (14 languages, auto-detects OS, defaults to English)
    # ------------------------------------------------------------------

    def _open_language_dialog(self) -> None:
        dlg = tk.Toplevel(self.root)
        dlg.title(self.tr.t("lang_dialog_title"))
        dlg.geometry("360x420")
        dlg.resizable(False, False)
        dlg.transient(self.root)
        dlg.grab_set()
        dlg.configure(bg=BG_WINDOW)

        grid = tk.Frame(dlg, bg=BG_WINDOW)
        grid.pack(fill="both", expand=True, padx=14, pady=14)
        grid.grid_columnconfigure(0, weight=1)
        grid.grid_columnconfigure(1, weight=1)

        lang_var = tk.StringVar(value=self.tr.lang)
        for idx, (code, label) in enumerate(SUPPORTED_LANGUAGES):
            r, c = divmod(idx, 2)
            tk.Radiobutton(
                grid,
                text=label,
                variable=lang_var,
                value=code,
                bg=BG_WINDOW,
                activebackground=BG_WINDOW,
                fg=TEXT_PRIMARY,
                selectcolor=BG_CELL,
                font=_ui_font(9),
                anchor="w",
            ).grid(row=r, column=c, sticky="w", padx=6, pady=5)

        bar = tk.Frame(dlg, bg=BG_WINDOW)
        bar.pack(fill="x", padx=14, pady=(0, 12))

        def _apply_lang() -> None:
            self._apply_language(lang_var.get())
            dlg.destroy()

        ttk.Button(bar, text=self.tr.t("btn_save"), style="Primary.TButton", command=_apply_lang).pack(side="right")
        ttk.Button(bar, text=self.tr.t("btn_cancel"), style="Secondary.TButton", command=dlg.destroy).pack(side="right", padx=(0, 6))

    def _apply_language(self, lang_code: str) -> None:
        self.tr.set_lang(lang_code)
        self.user_cfg["language"] = self.tr.lang
        save_user_config(self.user_cfg)

        self.note_header_lbl.config(text=self.tr.t("col_notes"))
        self.btn_clear_all_notes.config(text=self.tr.t("btn_clear_all"))
        self.btn_lang.config(text=self.tr.t("btn_lang"))
        self.btn_stop.config(text=self.tr.t("btn_stop"))
        self.btn_open_ver_dir.config(text=self.tr.t("btn_open_dir"))
        self.btn_refresh.config(text=self.tr.t("btn_refresh"))
        self.btn_merge.config(text=self.tr.t("btn_merge"))
        self.btn_rework.config(text=self.tr.t("btn_rework"))
        self.btn_ai_guide.config(text=self.tr.t("btn_ai_guide"))
        self.btn_import.config(text=self.tr.t("btn_import"))
        self.btn_apply.config(text=self.tr.t("btn_apply"))
        self._render_table()
        self._update_status_bar()

    # ------------------------------------------------------------------
    # Auto-apply configuration dialog (uses imported project & engine)
    # ------------------------------------------------------------------

    def _open_apply_dialog(self) -> None:
        if not self.matrix:
            return
        if self.active_project is None:
            messagebox.showwarning("未指定项目路径", "请先点击「导入项目」指定有效的 GMS2 或 Godot 项目路径。", parent=self.root)
            self._open_import_project_dialog()
            return
        if self.matrix.selected_count() == 0:
            messagebox.showinfo("尚未选择版本", "请先在表格中点击选择至少一个音效版本。", parent=self.root)
            return

        proj = self.active_project
        plan = build_apply_plan(self.matrix, proj)

        dlg = tk.Toplevel(self.root)
        dlg.title("自动配置到项目")
        dlg.geometry("580x420")
        dlg.transient(self.root)
        dlg.grab_set()
        dlg.configure(bg=BG_WINDOW)

        top = tk.Frame(dlg, bg=BG_WINDOW)
        top.pack(fill="x", padx=14, pady=(14, 8))

        target_audio_str = str(proj.target_audio_dir or proj.project_dir)
        tk.Label(
            top,
            text=f"目标引擎：{proj.label}",
            bg=BG_WINDOW,
            fg=TEXT_PRIMARY,
            font=_ui_font(10, bold=True),
        ).pack(anchor="w")
        tk.Label(
            top,
            text=f"项目目录：{proj.project_dir}\n音频目标：{target_audio_str}",
            bg=BG_WINDOW,
            fg=TEXT_SECONDARY,
            font=_ui_font(9),
            justify="left",
        ).pack(anchor="w", pady=(3, 0))

        plan_text = tk.Text(
            dlg,
            height=13,
            bg=BG_CELL,
            fg=TEXT_PRIMARY,
            font=_ui_font(9),
            relief="solid",
            bd=1,
            padx=8,
            pady=6,
        )
        plan_text.pack(fill="both", expand=True, padx=14, pady=6)

        upd_items = [x for x in plan if x.action == "update"]
        cre_items = [x for x in plan if x.action == "create"]
        skip_items = [x for x in plan if x.action == "skip"]
        upd = len(upd_items)
        cre = len(cre_items)
        skp = len(skip_items)

        plan_text.insert("end", f"增量检测结果：更新 {upd} 个，新增 {cre} 个，跳过未变更 {skp} 个\n" + "-" * 58 + "\n")
        if upd == 0 and cre == 0:
            plan_text.insert("end", "所有已选音效与目标项目文件及时间戳/内容均一致，无需覆盖。\n")
        else:
            for item in cre_items + upd_items:
                tag = "更新" if item.action == "update" else "新增"
                plan_text.insert("end", f"[{tag}] {item.sound_id} ({item.version_key}) -> {item.target_file.name}  ({item.note})\n")
            if skp > 0:
                plan_text.insert("end", f"\n（其余 {skp} 个音效未发生任何变更，将自动跳过不覆盖）\n")
        plan_text.config(state="disabled")

        btn_bar = tk.Frame(dlg, bg=BG_WINDOW)
        btn_bar.pack(fill="x", padx=14, pady=(6, 12))

        def _do_apply() -> None:
            if self.matrix is None:
                return
            self.player.stop()
            res = apply_sound_set(self.matrix, proj)
            dlg.destroy()

            # Re-scan project code/scenes to check if any sounds are still not wired in game code
            self.unconfigured_ids = find_unconfigured_sounds(self.matrix, proj)
            self._render_table()
            self._update_status_bar()

            rework_guide = build_rework_requests_guide(self.matrix)
            rework_count = sum(1 for v in self.matrix.notes.values() if v.strip())

            if res.errors:
                summary = (
                    f"自动配置完成（存在部分错误）\n引擎: {proj.label}\n"
                    f"更新: {res.updated} 个，新增: {res.created} 个，跳过未变更: {res.skipped} 个"
                )
                if res.backup_path:
                    summary += f"\n项目文件备份: {res.backup_path.name}"
                summary += "\n\n发生错误:\n" + "\n".join(res.errors[:8])
                messagebox.showwarning("配置完成（存在错误）", summary, parent=self.root)
                if self.unconfigured_ids:
                    self._show_unconfigured_ai_dialog(proj, res.updated, res.created, res.skipped, sorted(self.unconfigured_ids))
                if rework_guide:
                    self._show_rework_requests_window(rework_guide, rework_count)
                return

            if not self.unconfigured_ids and not rework_guide:
                messagebox.showinfo(
                    self.tr.t("apply_all_ok_title"),
                    self.tr.t("apply_all_ok_msg", engine=proj.label, upd=res.updated, cre=res.created, skp=res.skipped),
                    parent=self.root,
                )
            else:
                # Strictly separate new-sound wiring guide and SFX rework request list
                if self.unconfigured_ids:
                    self._show_unconfigured_ai_dialog(proj, res.updated, res.created, res.skipped, sorted(self.unconfigured_ids))
                if rework_guide:
                    self._show_rework_requests_window(rework_guide, rework_count)

        def _reimport() -> None:
            dlg.destroy()
            self._open_import_project_dialog()

        btn_confirm = ttk.Button(
            btn_bar,
            text="确认执行增量配置",
            style="Primary.TButton",
            command=_do_apply,
            state="normal" if (upd > 0 or cre > 0) else "disabled",
        )
        btn_confirm.pack(side="right")
        if upd == 0 and cre == 0 and self.unconfigured_ids:
            ttk.Button(
                btn_bar,
                text="查看未接入音效 AI 指引",
                style="Primary.TButton",
                command=lambda: (
                    dlg.destroy(),
                    self._show_unconfigured_ai_dialog(proj, 0, 0, skp, sorted(self.unconfigured_ids)),
                ),
            ).pack(side="right", padx=(0, 8))
        ttk.Button(btn_bar, text="取消", style="Secondary.TButton", command=dlg.destroy).pack(side="right", padx=(0, 8))
        ttk.Button(btn_bar, text="重新选择项目路径", style="Secondary.TButton", command=_reimport).pack(side="left")

    def _show_unconfigured_ai_dialog(
        self,
        proj: DetectedProject,
        updated: int,
        created: int,
        skipped: int,
        unconfigured_list: List[str],
    ) -> None:
        if not self.matrix:
            return
        guide_text = build_ai_integration_guide(self.matrix, proj, unconfigured_list)

        dlg = tk.Toplevel(self.root)
        dlg.title("配置完成 — 发现游戏尚未接入的新音效")
        dlg.geometry("700x520")
        dlg.transient(self.root)
        dlg.configure(bg=BG_WINDOW)

        header = tk.Frame(dlg, bg="#FFFBEB", highlightbackground="#FDE68A", highlightthickness=1)
        header.pack(fill="x", padx=14, pady=(14, 8))
        tk.Label(
            header,
            text=(
                f"音频资源已自动配置完成（更新 {updated} 个，新增 {created} 个，跳过未变更 {skipped} 个）。\n"
                f"检测到以下 {len(unconfigured_list)} 个音效尚未在游戏代码/场景中调用（无法自动写入游戏逻辑）：\n"
                + "、".join(unconfigured_list)
            ),
            bg="#FFFBEB",
            fg="#92400E",
            font=_ui_font(9),
            justify="left",
            anchor="w",
            wraplength=650,
            padx=10,
            pady=8,
        ).pack(fill="x")

        tk.Label(
            dlg,
            text="可直接复制下方指引交给 AI，让 AI 自动把这些新音效接入游戏对应位置：",
            bg=BG_WINDOW,
            fg=TEXT_PRIMARY,
            font=_ui_font(9, bold=True),
        ).pack(anchor="w", padx=14, pady=(2, 4))

        txt = tk.Text(
            dlg,
            wrap="word",
            bg=BG_CELL,
            fg=TEXT_PRIMARY,
            font=_ui_font(9),
            relief="solid",
            bd=1,
            padx=10,
            pady=8,
        )
        txt.pack(fill="both", expand=True, padx=14, pady=(0, 8))
        txt.insert("1.0", guide_text)
        txt.config(state="disabled")

        bar = tk.Frame(dlg, bg=BG_WINDOW)
        bar.pack(fill="x", padx=14, pady=(0, 12))

        def _copy_guide() -> None:
            self.root.clipboard_clear()
            self.root.clipboard_append(guide_text)
            messagebox.showinfo("已复制", "新音效接入指引已复制到剪贴板，可直接粘贴发给 AI！", parent=dlg)

        ttk.Button(bar, text="关闭", style="Secondary.TButton", command=dlg.destroy).pack(side="right")
        ttk.Button(bar, text="一键复制指引给 AI", style="Primary.TButton", command=_copy_guide).pack(side="right", padx=(0, 8))

    # ------------------------------------------------------------------
    # First-launch flow & AI_GUIDE.md viewer
    # ------------------------------------------------------------------

    def _run_first_launch_flow(self) -> None:
        self.user_cfg["first_launch_shown"] = True
        save_user_config(self.user_cfg)
        messagebox.showinfo(
            self.tr.t("first_launch_title"),
            self.tr.t("first_launch_msg"),
            parent=self.root,
        )
        self._open_import_project_dialog()

    def _open_ai_guide_dialog(self) -> None:
        dlg = tk.Toplevel(self.root)
        dlg.title("AI 配置规则 — AI_GUIDE.md")
        dlg.geometry("700x520")
        dlg.transient(self.root)
        dlg.configure(bg=BG_WINDOW)

        content = (
            self.ai_guide_path.read_text(encoding="utf-8")
            if self.ai_guide_path.is_file()
            else "未找到内置 AI_GUIDE.md 文件。"
        )

        txt = tk.Text(
            dlg,
            wrap="word",
            bg=BG_CELL,
            fg=TEXT_PRIMARY,
            font=_ui_font(9),
            relief="solid",
            bd=1,
            padx=12,
            pady=10,
        )
        txt.pack(fill="both", expand=True, padx=12, pady=(12, 8))
        txt.insert("1.0", content)
        txt.config(state="disabled")

        bar = tk.Frame(dlg, bg=BG_WINDOW)
        bar.pack(fill="x", padx=12, pady=(0, 12))

        def _copy_guide_to_folder() -> None:
            if not self.matrix:
                messagebox.showinfo("提示", "请先导入项目加载音频素材文件夹。", parent=dlg)
                return
            dst = self.matrix.root_dir / "AI_GUIDE.md"
            try:
                dst.write_text(content, encoding="utf-8")
                messagebox.showinfo("已复制", f"已将 AI_GUIDE.md 复制到：\n{dst}", parent=dlg)
            except Exception as exc:
                messagebox.showerror("复制失败", str(exc), parent=dlg)

        def _copy_text() -> None:
            self.root.clipboard_clear()
            self.root.clipboard_append(content)
            messagebox.showinfo("已复制", "AI 规则全文已复制到剪贴板，可直接粘贴发给 AI。", parent=dlg)

        def _reveal_file() -> None:
            if not self.ai_guide_path.is_file():
                return
            if sys.platform == "win32":
                os.startfile(str(self.ai_guide_path))  # type: ignore[attr-defined]
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(self.ai_guide_path)])

        ttk.Button(bar, text="关闭", style="Secondary.TButton", command=dlg.destroy).pack(side="right")
        ttk.Button(bar, text="复制全文给 AI", style="Primary.TButton", command=_copy_text).pack(side="right", padx=(0, 6))
        ttk.Button(bar, text="导出到当前素材目录", style="Secondary.TButton", command=_copy_guide_to_folder).pack(side="right", padx=(0, 6))
        ttk.Button(bar, text="用系统编辑器打开", style="Secondary.TButton", command=_reveal_file).pack(side="right", padx=(0, 6))

    def _on_close(self) -> None:
        self.player.stop()
        self.tooltip.hide()
        self.root.destroy()

    def run(self) -> None:
        self.root.mainloop()
