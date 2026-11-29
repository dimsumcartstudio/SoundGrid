from __future__ import annotations

import importlib
import shutil
import subprocess
import sys
import tempfile
import threading
import wave
from pathlib import Path
from typing import Callable, Optional, Tuple


MISSING_OGG_DECODER_CODE = "__MISSING_OGG_DECODER__"


def _find_ffplay() -> Optional[str]:
    in_path = shutil.which("ffplay")
    if in_path:
        return in_path
    exe_name = "ffplay.exe" if sys.platform == "win32" else "ffplay"
    local_bin = Path.home() / ".sound_set_master" / "bin" / exe_name
    if local_bin.is_file():
        return str(local_bin)
    return None


def _has_miniaudio() -> bool:
    try:
        importlib.import_module("miniaudio")
        return True
    except ImportError:
        return False


def install_miniaudio_decoder() -> Tuple[bool, str]:
    """Install lightweight cross-platform `miniaudio` decoder for OGG/FLAC/MP3 without restarting."""
    base_cmd = [sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "miniaudio"]
    kwargs: dict = {
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "text": True,
    }
    if sys.platform == "win32":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)

    try:
        proc = subprocess.run(base_cmd, timeout=180, **kwargs)
        if proc.returncode != 0:
            # Retry with --user in case global site-packages is read-only
            proc = subprocess.run([*base_cmd[:5], "--user", "miniaudio"], timeout=180, **kwargs)
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or "").strip()
            return False, f"自动安装解码组件失败：\n{err[-400:]}"

        importlib.invalidate_caches()
        if not _has_miniaudio():
            # Ensure user site-packages is on sys.path if --user was used in a fresh environment
            import site

            user_site = site.getusersitepackages()
            if user_site and user_site not in sys.path:
                sys.path.append(user_site)
            importlib.invalidate_caches()

        if _has_miniaudio():
            return True, "OGG 解码组件安装成功！"
        return False, "安装已完成但当前进程未能加载 miniaudio，请重启软件后重试。"
    except Exception as exc:
        return False, f"安装过程发生异常：{exc}"


class AudioPlayer:
    """Cross-platform audio preview player for Windows and macOS."""

    def __init__(self, on_state_change: Optional[Callable[[Optional[Tuple[str, str]], Optional[str]], None]] = None) -> None:
        self._lock = threading.Lock()
        self._proc: Optional[subprocess.Popen] = None
        self._timer: Optional[threading.Timer] = None
        self._mci_active = False
        self._winsound_active = False
        self._temp_wav: Optional[Path] = None
        self._play_token = 0
        self._current_cell: Optional[Tuple[str, str]] = None
        self._on_state_change = on_state_change

    @property
    def current_cell(self) -> Optional[Tuple[str, str]]:
        with self._lock:
            return self._current_cell

    def stop(self) -> None:
        with self._lock:
            self._play_token += 1
            self._stop_locked()
            changed = self._current_cell is not None
            self._current_cell = None
        if changed and self._on_state_change:
            self._on_state_change(None, None)

    def _stop_locked(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None

        if self._proc is not None:
            try:
                self._proc.terminate()
                self._proc.wait(timeout=0.5)
            except Exception:
                try:
                    self._proc.kill()
                except Exception:
                    pass
            self._proc = None

        if self._winsound_active and sys.platform == "win32":
            try:
                import winsound

                winsound.PlaySound(None, winsound.SND_PURGE)
            except Exception:
                pass
            self._winsound_active = False

        if self._mci_active and sys.platform == "win32":
            self._mci_command("stop ssm_audio")
            self._mci_command("close ssm_audio")
            self._mci_active = False

        if self._temp_wav is not None:
            try:
                if self._temp_wav.is_file():
                    self._temp_wav.unlink()
            except Exception:
                pass
            self._temp_wav = None

    def play(self, file_path: Path, cell_key: Tuple[str, str]) -> Optional[str]:
        """Play audio file asynchronously. Returns error string (or MISSING_OGG_DECODER_CODE), or None on success."""
        if not file_path.is_file():
            return f"音频文件不存在: {file_path}"

        with self._lock:
            self._play_token += 1
            token = self._play_token
            self._stop_locked()
            self._current_cell = cell_key

        ext = file_path.suffix.lower()
        error: Optional[str] = None

        if ext == ".ogg":
            error = self._play_ogg(file_path, token)
        elif sys.platform == "darwin":
            error = self._play_macos(file_path, ext, token)
        elif sys.platform == "win32":
            error = self._play_windows(file_path, ext, token)
        else:
            error = self._play_unix(file_path, token)

        if error is not None:
            with self._lock:
                if self._play_token == token:
                    self._current_cell = None
            if self._on_state_change:
                notify_err = None if error == MISSING_OGG_DECODER_CODE else error
                self._on_state_change(None, notify_err)
            return error

        if self._on_state_change:
            self._on_state_change(cell_key, None)
        return None

    def _finish_if_current(self, token: int) -> None:
        with self._lock:
            if self._play_token != token:
                return
            self._stop_locked()
            self._current_cell = None
        if self._on_state_change:
            self._on_state_change(None, None)

    def _spawn_process(self, cmd: list[str], token: int) -> Optional[str]:
        kwargs: dict = {
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
        }
        if sys.platform == "win32":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            proc = subprocess.Popen(cmd, **kwargs)
        except Exception as exc:
            return f"无法启动音频播放进程: {exc}"

        with self._lock:
            if self._play_token != token:
                try:
                    proc.terminate()
                except Exception:
                    pass
                return None
            self._proc = proc

        def _watch() -> None:
            try:
                proc.wait()
            except Exception:
                pass
            self._finish_if_current(token)

        threading.Thread(target=_watch, daemon=True).start()
        return None

    def _play_ogg(self, file_path: Path, token: int) -> Optional[str]:
        # 1. Built-in Python decoder (miniaudio) -> read bytes in Python to avoid C fopen Unicode path issues (err -7)
        if _has_miniaudio():
            try:
                import miniaudio

                raw_bytes = file_path.read_bytes()
                decoded = miniaudio.decode(raw_bytes)
                fd, tmp_name = tempfile.mkstemp(prefix="ssm_ogg_", suffix=".wav")
                tmp_wav = Path(tmp_name)
                try:
                    import os

                    os.close(fd)
                except Exception:
                    pass
                with wave.open(str(tmp_wav), "wb") as wf:
                    wf.setnchannels(decoded.nchannels)
                    wf.setsampwidth(decoded.sample_width)
                    wf.setframerate(decoded.sample_rate)
                    wf.writeframes(decoded.samples.tobytes())

                with self._lock:
                    if self._play_token != token:
                        tmp_wav.unlink(missing_ok=True)
                        return None
                    self._temp_wav = tmp_wav

                if sys.platform == "darwin":
                    return self._play_macos(tmp_wav, ".wav", token)
                if sys.platform == "win32":
                    return self._play_windows(tmp_wav, ".wav", token)
                return self._play_unix(tmp_wav, token)
            except Exception as exc:
                ffplay_bin = _find_ffplay()
                if ffplay_bin:
                    return self._spawn_process(
                        [ffplay_bin, "-nodisp", "-autoexit", "-loglevel", "quiet", str(file_path)],
                        token,
                    )
                return f"OGG 解码播放失败: {exc}"

        # 2. Fallback to ffplay if installed
        ffplay_bin = _find_ffplay()
        if ffplay_bin:
            return self._spawn_process([ffplay_bin, "-nodisp", "-autoexit", "-loglevel", "quiet", str(file_path)], token)

        # 3. Neither miniaudio nor ffplay available -> let UI prompt user to auto-install
        return MISSING_OGG_DECODER_CODE

    def _play_macos(self, file_path: Path, ext: str, token: int) -> Optional[str]:
        if ext != ".ogg" and shutil.which("afplay"):
            return self._spawn_process(["afplay", str(file_path)], token)
        ffplay_bin = _find_ffplay()
        if ffplay_bin:
            return self._spawn_process([ffplay_bin, "-nodisp", "-autoexit", "-loglevel", "quiet", str(file_path)], token)
        if shutil.which("afplay"):
            return self._spawn_process(["afplay", str(file_path)], token)
        return "macOS 未找到 afplay 或 ffplay，无法试听该格式"

    def _play_windows(self, file_path: Path, ext: str, token: int) -> Optional[str]:
        if ext == ".wav":
            try:
                import winsound

                winsound.PlaySound(str(file_path), winsound.SND_FILENAME | winsound.SND_ASYNC)
                with self._lock:
                    if self._play_token != token:
                        return None
                    self._winsound_active = True
                    dur = self._get_wav_duration(file_path)
                    if dur is not None:
                        timer = threading.Timer(dur + 0.12, self._finish_if_current, args=(token,))
                        timer.daemon = True
                        timer.start()
                        self._timer = timer
                return None
            except Exception as exc:
                return f"WAV 播放失败: {exc}"

        if ext in (".mp3", ".m4a"):
            escaped = str(file_path).replace('"', '""')
            if self._mci_command(f'open "{escaped}" alias ssm_audio') == 0:
                if self._mci_command("play ssm_audio") == 0:
                    with self._lock:
                        if self._play_token == token:
                            self._mci_active = True
                    return None
                self._mci_command("close ssm_audio")

        ffplay_bin = _find_ffplay()
        if ffplay_bin:
            return self._spawn_process([ffplay_bin, "-nodisp", "-autoexit", "-loglevel", "quiet", str(file_path)], token)

        return f"当前系统试听 {ext} 格式需要安装 ffplay（WAV / MP3 原生支持）"

    def _play_unix(self, file_path: Path, token: int) -> Optional[str]:
        ffplay_bin = _find_ffplay()
        if ffplay_bin:
            return self._spawn_process([ffplay_bin, "-nodisp", "-autoexit", "-loglevel", "quiet", str(file_path)], token)
        if shutil.which("aplay") and file_path.suffix.lower() == ".wav":
            return self._spawn_process(["aplay", "-q", str(file_path)], token)
        return "未找到可用的音频播放器（请安装 ffplay）"

    @staticmethod
    def _mci_command(command: str) -> int:
        try:
            import ctypes

            return int(ctypes.windll.winmm.mciSendStringW(command, None, 0, None))
        except Exception:
            return -1

    @staticmethod
    def _get_wav_duration(file_path: Path) -> Optional[float]:
        try:
            with wave.open(str(file_path), "rb") as wf:
                frames = wf.getnframes()
                rate = wf.getframerate()
                if rate > 0:
                    return frames / float(rate)
        except Exception:
            return None
        return None
