from __future__ import annotations

from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple
import re

from .models import SUPPORTED_AUDIO_EXTS, DetectedProject, SoundMatrix


SKIP_DIRS = {
    ".git",
    ".godot",
    ".vscode",
    ".idea",
    "__pycache__",
    "node_modules",
    "backup",
    "backups",
    "SoundSetMaster",
}

COMMON_GODOT_AUDIO_REL_DIRS = (
    "audio/sfx",
    "audio",
    "sounds",
    "sfx",
    "assets/audio/sfx",
    "assets/audio",
    "assets/sounds",
    "res/audio",
)

COMMON_UNITY_AUDIO_REL_DIRS = (
    "Assets/Audio/SFX",
    "Assets/Audio",
    "Assets/Sounds",
    "Assets/SFX",
    "Assets/Resources/Audio",
    "Assets/Resources/Sounds",
)

COMMON_UNREAL_AUDIO_REL_DIRS = (
    "AudioSource",
    "RawAssets/Audio",
    "SourceAudio",
    "Content/Audio/SFX",
    "Content/Audio",
    "Content/Sounds",
)


def detect_project_in_dir(directory: Path) -> Optional[DetectedProject]:
    """Check if a single directory is a GMS2, Godot, Unity, or Unreal project root."""
    if not directory.is_dir():
        return None

    godot_file = directory / "project.godot"
    if godot_file.is_file():
        audio_dir = _find_godot_audio_dir(directory)
        return DetectedProject(
            engine="godot",
            project_dir=directory.resolve(),
            project_file=godot_file.resolve(),
            display_name=_read_godot_project_name(godot_file) or directory.name,
            target_audio_dir=audio_dir,
        )

    yyp_files = sorted(directory.glob("*.yyp"))
    if yyp_files:
        yyp = yyp_files[0]
        sounds_dir = directory / "sounds"
        return DetectedProject(
            engine="gms2",
            project_dir=directory.resolve(),
            project_file=yyp.resolve(),
            display_name=yyp.stem,
            target_audio_dir=sounds_dir.resolve() if sounds_dir.is_dir() else None,
        )

    if (directory / "Assets").is_dir() and (directory / "ProjectSettings").is_dir():
        audio_dir = _find_unity_audio_dir(directory)
        ver_file = directory / "ProjectSettings" / "ProjectVersion.txt"
        return DetectedProject(
            engine="unity",
            project_dir=directory.resolve(),
            project_file=ver_file.resolve() if ver_file.is_file() else None,
            display_name=directory.name,
            target_audio_dir=audio_dir,
        )

    uproj_files = sorted(directory.glob("*.uproject"))
    if uproj_files:
        uproj = uproj_files[0]
        audio_dir = _find_unreal_audio_dir(directory)
        return DetectedProject(
            engine="unreal",
            project_dir=directory.resolve(),
            project_file=uproj.resolve(),
            display_name=uproj.stem,
            target_audio_dir=audio_dir,
        )

    return None


def _read_godot_project_name(godot_file: Path) -> str:
    try:
        for line in godot_file.read_text(encoding="utf-8-sig", errors="ignore").splitlines():
            s = line.strip()
            if s.startswith("config/name="):
                val = s.split("=", 1)[1].strip().strip('"').strip("'")
                if val:
                    return val
    except Exception:
        pass
    return ""


def _find_godot_audio_dir(project_dir: Path, manifest_target_dir: str = "") -> Optional[Path]:
    """Find an existing audio folder inside a Godot project root."""
    if manifest_target_dir:
        rel = manifest_target_dir.strip()
        if rel.startswith("res://"):
            rel = rel[6:]
        cand = (project_dir / rel).resolve()
        if cand.is_dir():
            return cand

    for rel in COMMON_GODOT_AUDIO_REL_DIRS:
        cand = (project_dir / rel).resolve()
        if cand.is_dir():
            return cand

    # Fallback: check if any non-hidden directory inside the project already contains audio files
    skip = {".godot", ".git", "addons", ".import"}
    for p in project_dir.rglob("*"):
        if any(part in skip for part in p.parts):
            continue
        if p.is_file() and p.suffix.lower() in SUPPORTED_AUDIO_EXTS:
            return p.parent.resolve()

    return None


def validate_gms2_path(raw_path: Path) -> Tuple[Optional[DetectedProject], Optional[str]]:
    """Validate a user-supplied GMS2 project root OR direct GMS2 sounds folder.

    Returns (DetectedProject, None) on success, or (None, error_message) on failure.
    """
    try:
        path = raw_path.expanduser().resolve()
    except Exception:
        return None, "GameMaker Studio 2 路径无效。"

    if not path.is_dir():
        return None, f"GameMaker Studio 2 路径不存在或不是文件夹：\n{path}"

    # Case 1: User selected GMS2 project root (contains *.yyp)
    yyp_files = sorted(path.glob("*.yyp"))
    if yyp_files:
        sounds_dir = path / "sounds"
        if not sounds_dir.is_dir():
            return (
                None,
                f"在所选 GameMaker Studio 2 项目路径下未找到 sounds 音频文件夹：\n{path}\n\n"
                "请确认项目包含 sounds 目录，或直接选择项目的 sounds 文件夹路径。",
            )
        yyp = yyp_files[0]
        return (
            DetectedProject(
                engine="gms2",
                project_dir=path,
                project_file=yyp.resolve(),
                display_name=yyp.stem,
                target_audio_dir=sounds_dir.resolve(),
            ),
            None,
        )

    # Case 2: User directly selected the GMS2 sounds folder (parent has *.yyp)
    parent = path.parent
    parent_yyps = sorted(parent.glob("*.yyp")) if parent != path else []
    if parent_yyps and path.name.lower() == "sounds":
        yyp = parent_yyps[0]
        return (
            DetectedProject(
                engine="gms2",
                project_dir=parent.resolve(),
                project_file=yyp.resolve(),
                display_name=yyp.stem,
                target_audio_dir=path,
            ),
            None,
        )

    # Also allow selecting a GMS2 sounds folder directly even if .yyp is not adjacent,
    # ONLY if it visibly contains GMS2 sound resource folders (*.yy)
    has_gms_sound_yy = any(
        child.is_dir() and (child / f"{child.name}.yy").is_file()
        for child in path.iterdir()
        if child.is_dir()
    )
    if has_gms_sound_yy:
        yyp = parent_yyps[0].resolve() if parent_yyps else None
        proj_dir = parent.resolve() if parent_yyps else path.parent.resolve()
        return (
            DetectedProject(
                engine="gms2",
                project_dir=proj_dir,
                project_file=yyp,
                display_name=yyp.stem if yyp else proj_dir.name,
                target_audio_dir=path,
            ),
            None,
        )

    return (
        None,
        f"所选路径既不是有效的 GameMaker Studio 2 项目目录（缺少 *.yyp），"
        f"也不是有效的 GMS2 音频文件夹（sounds）：\n{path}",
    )


def validate_godot_path(
    raw_path: Path,
    manifest_target_dir: str = "",
) -> Tuple[Optional[DetectedProject], Optional[str]]:
    """Validate a user-supplied Godot project root OR direct Godot audio folder.

    Returns (DetectedProject, None) on success, or (None, error_message) on failure.
    """
    try:
        path = raw_path.expanduser().resolve()
    except Exception:
        return None, "Godot 路径无效。"

    if not path.is_dir():
        return None, f"Godot 路径不存在或不是文件夹：\n{path}"

    # Case 1: User selected Godot project root (contains project.godot)
    godot_file = path / "project.godot"
    if godot_file.is_file():
        audio_dir = _find_godot_audio_dir(path, manifest_target_dir=manifest_target_dir)
        if audio_dir is None:
            return (
                None,
                f"在所选 Godot 项目路径下未找到音频文件夹（如 audio/、sounds/、sfx/ 或已有音频目录）：\n{path}\n\n"
                "请直接选择该 Godot 项目中的目标音频文件夹路径，或先在项目内创建音频目录。",
            )
        return (
            DetectedProject(
                engine="godot",
                project_dir=path,
                project_file=godot_file.resolve(),
                display_name=_read_godot_project_name(godot_file) or path.name,
                target_audio_dir=audio_dir,
            ),
            None,
        )

    # Case 2: User directly selected an audio folder inside a Godot project (ancestor has project.godot)
    cur = path.parent
    for _ in range(6):
        gf = cur / "project.godot"
        if gf.is_file():
            return (
                DetectedProject(
                    engine="godot",
                    project_dir=cur.resolve(),
                    project_file=gf.resolve(),
                    display_name=_read_godot_project_name(gf) or cur.name,
                    target_audio_dir=path,
                ),
                None,
            )
        if cur.parent == cur:
            break
        cur = cur.parent

    return (
        None,
        f"所选路径既不是 Godot 项目根目录（缺少 project.godot），"
        f"也不在任何 Godot 项目目录内：\n{path}",
    )


def detect_projects(
    sound_root_dir: Path,
    project_config: Optional[Dict[str, object]] = None,
    max_up_levels: int = 3,
) -> List[DetectedProject]:
    """Auto-detect nearby GMS2 / Godot projects from the opened sound asset directory."""
    sound_root_dir = sound_root_dir.resolve()
    found: List[DetectedProject] = []
    seen_dirs: Set[Path] = set()

    def _try_add(candidate_dir: Path) -> None:
        try:
            resolved = candidate_dir.resolve()
        except Exception:
            return
        if resolved in seen_dirs:
            return
        proj = detect_project_in_dir(resolved)
        if proj is not None:
            seen_dirs.add(resolved)
            found.append(proj)

    if project_config and isinstance(project_config.get("project_dir"), str):
        raw_dir = project_config["project_dir"].strip()
        if raw_dir:
            hint_path = Path(raw_dir)
            if not hint_path.is_absolute():
                hint_path = (sound_root_dir / hint_path).resolve()
            _try_add(hint_path)

    cur = sound_root_dir
    for _ in range(max_up_levels + 1):
        _try_add(cur)
        try:
            children = sorted(
                [c for c in cur.iterdir() if c.is_dir() and not c.name.startswith(".") and c.name not in SKIP_DIRS],
                key=lambda p: p.name.lower(),
            )
        except Exception:
            children = []
        for child in children:
            if child.resolve() == sound_root_dir:
                continue
            _try_add(child)

        if cur.parent == cur:
            break
        cur = cur.parent

    if project_config and isinstance(project_config.get("engine"), str):
        preferred = project_config["engine"].strip().lower()
        if preferred in ("gms2", "godot", "unity", "unreal"):
            found.sort(key=lambda p: 0 if p.engine == preferred else 1)

    return found


def _find_unity_audio_dir(project_dir: Path, manifest_target_dir: str = "") -> Optional[Path]:
    if manifest_target_dir:
        cand = (project_dir / manifest_target_dir.strip()).resolve()
        if cand.is_dir():
            return cand

    for rel in COMMON_UNITY_AUDIO_REL_DIRS:
        cand = (project_dir / rel).resolve()
        if cand.is_dir():
            return cand

    assets_dir = project_dir / "Assets"
    if assets_dir.is_dir():
        for p in assets_dir.rglob("*"):
            if p.is_file() and p.suffix.lower() in SUPPORTED_AUDIO_EXTS:
                return p.parent.resolve()
    return None


def _find_unreal_audio_dir(project_dir: Path, manifest_target_dir: str = "") -> Optional[Path]:
    if manifest_target_dir:
        cand = (project_dir / manifest_target_dir.strip()).resolve()
        if cand.is_dir():
            return cand

    for rel in COMMON_UNREAL_AUDIO_REL_DIRS:
        cand = (project_dir / rel).resolve()
        if cand.is_dir():
            return cand

    skip = {"Intermediate", "Saved", "Binaries", "DerivedDataCache", ".git"}
    for p in project_dir.rglob("*"):
        if any(part in skip for part in p.parts):
            continue
        if p.is_file() and p.suffix.lower() in SUPPORTED_AUDIO_EXTS:
            return p.parent.resolve()
    return None


def validate_unity_path(
    raw_path: Path,
    manifest_target_dir: str = "",
) -> Tuple[Optional[DetectedProject], Optional[str]]:
    """Validate a Unity project root (contains Assets/ & ProjectSettings/) OR direct audio folder inside Assets/."""
    try:
        path = raw_path.expanduser().resolve()
    except Exception:
        return None, "Unity 路径无效。"

    if not path.is_dir():
        return None, f"Unity 路径不存在或不是文件夹：\n{path}"

    # Case 1: Unity project root
    if (path / "Assets").is_dir() and (path / "ProjectSettings").is_dir():
        audio_dir = _find_unity_audio_dir(path, manifest_target_dir=manifest_target_dir)
        if audio_dir is None:
            return (
                None,
                f"在所选 Unity 项目路径下未找到音频文件夹（如 Assets/Audio/、Assets/Sounds/）：\n{path}\n\n"
                "请直接选择 Assets 下的目标音频文件夹，或先创建音频目录。",
            )
        ver_file = path / "ProjectSettings" / "ProjectVersion.txt"
        return (
            DetectedProject(
                engine="unity",
                project_dir=path,
                project_file=ver_file.resolve() if ver_file.is_file() else None,
                display_name=path.name,
                target_audio_dir=audio_dir,
            ),
            None,
        )

    # Case 2: User directly selected an audio folder inside a Unity project's Assets/
    cur = path.parent
    for _ in range(8):
        if (cur / "Assets").is_dir() and (cur / "ProjectSettings").is_dir():
            try:
                path.relative_to((cur / "Assets").resolve())
            except ValueError:
                return None, f"所选 Unity 音频目录必须位于 Assets 文件夹内：\n{path}"
            ver_file = cur / "ProjectSettings" / "ProjectVersion.txt"
            return (
                DetectedProject(
                    engine="unity",
                    project_dir=cur.resolve(),
                    project_file=ver_file.resolve() if ver_file.is_file() else None,
                    display_name=cur.name,
                    target_audio_dir=path,
                ),
                None,
            )
        if cur.parent == cur:
            break
        cur = cur.parent

    return (
        None,
        f"所选路径既不是 Unity 项目根目录（需含 Assets 与 ProjectSettings），"
        f"也不在任何 Unity 项目的 Assets 目录内：\n{path}",
    )


def validate_unreal_path(
    raw_path: Path,
    manifest_target_dir: str = "",
) -> Tuple[Optional[DetectedProject], Optional[str]]:
    """Validate an Unreal Engine project root (*.uproject) OR direct audio source folder inside the project."""
    try:
        path = raw_path.expanduser().resolve()
    except Exception:
        return None, "Unreal Engine 路径无效。"

    if not path.is_dir():
        return None, f"Unreal Engine 路径不存在或不是文件夹：\n{path}"

    # Case 1: Unreal project root (*.uproject)
    uproj_files = sorted(path.glob("*.uproject"))
    if uproj_files:
        uproj = uproj_files[0]
        audio_dir = _find_unreal_audio_dir(path, manifest_target_dir=manifest_target_dir)
        if audio_dir is None:
            return (
                None,
                f"在所选 Unreal 项目下未找到音频文件夹（如 AudioSource/、Content/Audio/）：\n{path}\n\n"
                "请直接选择项目内的音频源文件夹路径，或先创建 AudioSource / Content/Audio 目录。",
            )
        return (
            DetectedProject(
                engine="unreal",
                project_dir=path,
                project_file=uproj.resolve(),
                display_name=uproj.stem,
                target_audio_dir=audio_dir,
            ),
            None,
        )

    # Case 2: User directly selected an audio folder inside an Unreal project
    cur = path.parent
    for _ in range(8):
        uprojs = sorted(cur.glob("*.uproject"))
        if uprojs:
            uproj = uprojs[0]
            return (
                DetectedProject(
                    engine="unreal",
                    project_dir=cur.resolve(),
                    project_file=uproj.resolve(),
                    display_name=uproj.stem,
                    target_audio_dir=path,
                ),
                None,
            )
        if cur.parent == cur:
            break
        cur = cur.parent

    return (
        None,
        f"所选路径既不是 Unreal 项目根目录（缺少 *.uproject），"
        f"也不在任何 Unreal 项目目录内：\n{path}",
    )


def find_unconfigured_sounds(matrix: SoundMatrix, project: Optional[DetectedProject]) -> Set[str]:
    """Detect sound IDs from the matrix that are not yet referenced in game code/scenes."""
    if project is None or not matrix.sound_ids:
        return set()

    # Build token -> sound_ids mapping
    token_to_sids: Dict[str, Set[str]] = {}
    for sid in matrix.sound_ids:
        meta = matrix.get_meta(sid)
        tokens = {sid}
        if meta.gms2_name:
            tokens.add(meta.gms2_name)
        for p_attr in (meta.godot_path, meta.unity_path, meta.unreal_path):
            if p_attr:
                stem = Path(p_attr).stem
                if stem:
                    tokens.add(stem)
        for tok in tokens:
            if tok:
                token_to_sids.setdefault(tok, set()).add(sid)

    if not token_to_sids:
        return set()

    sorted_tokens = sorted(token_to_sids.keys(), key=len, reverse=True)
    pattern = re.compile(r"(?<![A-Za-z0-9_])(" + "|".join(re.escape(t) for t in sorted_tokens) + r")(?![A-Za-z0-9_])")

    referenced_sids: Set[str] = set()
    scan_files: List[Path] = []

    if project.engine == "gms2":
        for sub in ("scripts", "objects", "rooms", "timelines", "datafiles"):
            sub_dir = project.project_dir / sub
            if sub_dir.is_dir():
                for p in sub_dir.rglob("*"):
                    if p.is_file() and p.suffix.lower() in (".gml", ".csv", ".json"):
                        scan_files.append(p)
    elif project.engine == "godot":
        skip = {".godot", ".git", "addons", ".import"}
        for p in project.project_dir.rglob("*"):
            if any(part in skip for part in p.parts):
                continue
            if p.is_file() and p.suffix.lower() in (".gd", ".cs", ".tscn", ".tres"):
                scan_files.append(p)
    elif project.engine == "unity":
        assets_dir = project.project_dir / "Assets"
        if assets_dir.is_dir():
            for p in assets_dir.rglob("*"):
                if p.is_file() and p.suffix.lower() in (".cs", ".unity", ".prefab", ".asset"):
                    scan_files.append(p)
    elif project.engine == "unreal":
        # Scan C++ Source and Config files for sound references
        for sub in ("Source", "Config"):
            sub_dir = project.project_dir / sub
            if sub_dir.is_dir():
                for p in sub_dir.rglob("*"):
                    if p.is_file() and p.suffix.lower() in (".cpp", ".h", ".hpp", ".ini"):
                        scan_files.append(p)
        # Also consider existing imported .uasset SoundWave assets in Content/ as configured
        content_dir = project.project_dir / "Content"
        if content_dir.is_dir():
            for p in content_dir.rglob("*.uasset"):
                if p.stem in token_to_sids:
                    referenced_sids.update(token_to_sids[p.stem])
    else:
        return set()

    for fpath in scan_files:
        if len(referenced_sids) == len(matrix.sound_ids):
            break
        try:
            text = fpath.read_text(encoding="utf-8-sig", errors="ignore")
        except Exception:
            continue
        for match in pattern.finditer(text):
            matched_tok = match.group(1)
            referenced_sids.update(token_to_sids.get(matched_tok, ()))

    return {sid for sid in matrix.sound_ids if sid not in referenced_sids}
