from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from .models import SUPPORTED_AUDIO_EXTS, SoundMatrix, SoundMeta, VersionInfo


MANIFEST_FILENAME = "sound_manifest.json"
SELECTION_FILENAME = ".sound_set_selection.json"
IGNORED_DIR_NAMES = {".git", "__pycache__", ".idea", ".vscode", "backup", "backups", "_backup"}


def _natural_sort_key(text: str) -> List[object]:
    parts = re.split(r"(\d+)", text.lower())
    return [int(p) if p.isdigit() else p for p in parts]


def _compact_version_label(folder_name: str, custom_labels: Dict[str, str]) -> str:
    """Return a concise column header label for a version folder."""
    if folder_name in custom_labels and custom_labels[folder_name].strip():
        return custom_labels[folder_name].strip()
    # Keep short names as-is (e.g. v0, v1, v2, 8bit)
    if len(folder_name) <= 10:
        return folder_name
    # If folder name ends with _v2 / -v2 / v2, prefer concise display if very long
    return folder_name[:9] + "…"


def _load_manifest(root_dir: Path) -> Tuple[Optional[Path], Dict[str, SoundMeta], Dict[str, str], Dict[str, object]]:
    manifest_path = root_dir / MANIFEST_FILENAME
    if not manifest_path.is_file():
        return None, {}, {}, {}

    try:
        raw = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    except Exception:
        return manifest_path, {}, {}, {}

    meta_map: Dict[str, SoundMeta] = {}
    version_labels: Dict[str, str] = {}
    project_cfg: Dict[str, object] = {}

    if isinstance(raw, dict):
        if isinstance(raw.get("version_labels"), dict):
            for k, v in raw["version_labels"].items():
                if isinstance(k, str) and isinstance(v, str):
                    version_labels[k] = v

        if isinstance(raw.get("project"), dict):
            project_cfg = dict(raw["project"])

        sounds_node = raw.get("sounds", {})
        if isinstance(sounds_node, dict):
            for sid, item in sounds_node.items():
                if not isinstance(sid, str) or not isinstance(item, dict):
                    continue
                meta_map[sid] = _parse_sound_meta(sid, item)
        elif isinstance(sounds_node, list):
            for item in sounds_node:
                if not isinstance(item, dict):
                    continue
                sid = str(item.get("id", "")).strip()
                if sid:
                    meta_map[sid] = _parse_sound_meta(sid, item)

    return manifest_path, meta_map, version_labels, project_cfg


def _parse_sound_meta(sound_id: str, item: Dict[str, object]) -> SoundMeta:
    vol_raw = item.get("volume")
    volume: Optional[float] = None
    if isinstance(vol_raw, (int, float)):
        volume = float(vol_raw)
    return SoundMeta(
        sound_id=sound_id,
        scene=str(item.get("scene") or item.get("usage") or "").strip(),
        loop=bool(item.get("loop", False)),
        category=str(item.get("category") or "").strip(),
        description=str(item.get("description") or item.get("desc") or "").strip(),
        volume=volume,
        godot_path=str(item.get("godot_path") or "").strip(),
        gms2_name=str(item.get("gms2_name") or "").strip(),
        unity_path=str(item.get("unity_path") or "").strip(),
        unreal_path=str(item.get("unreal_path") or "").strip(),
    )


def _load_selections_and_notes(root_dir: Path) -> Tuple[Dict[str, str], Dict[str, str]]:
    sel_path = root_dir / SELECTION_FILENAME
    if not sel_path.is_file():
        return {}, {}
    try:
        raw = json.loads(sel_path.read_text(encoding="utf-8-sig"))
        if isinstance(raw, dict):
            selections_raw = raw.get("selections", raw if "notes" not in raw else {})
            notes_raw = raw.get("notes", {})
            selections = (
                {str(k): str(v) for k, v in selections_raw.items() if isinstance(k, str) and isinstance(v, str)}
                if isinstance(selections_raw, dict)
                else {}
            )
            notes = (
                {
                    str(k): str(v).strip()
                    for k, v in notes_raw.items()
                    if isinstance(k, str) and isinstance(v, str) and v.strip()
                }
                if isinstance(notes_raw, dict)
                else {}
            )
            return selections, notes
    except Exception:
        pass
    return {}, {}


def save_selections(matrix: SoundMatrix) -> Path:
    sel_path = matrix.root_dir / SELECTION_FILENAME
    clean_notes = {k: v.strip() for k, v in sorted(matrix.notes.items()) if isinstance(v, str) and v.strip()}
    payload = {
        "selections": dict(sorted(matrix.selections.items())),
        "notes": clean_notes,
    }
    sel_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return sel_path


def _collect_audio_files_in_version(version_dir: Path) -> Dict[str, Path]:
    """Collect sound_id -> Path inside one version folder (non-recursive first, then nested)."""
    found: Dict[str, Path] = {}
    # Priority by extension order in SUPPORTED_AUDIO_EXTS
    ext_rank = {ext: idx for idx, ext in enumerate(SUPPORTED_AUDIO_EXTS)}

    candidates: List[Path] = []
    for p in version_dir.rglob("*"):
        if p.is_file() and p.suffix.lower() in ext_rank:
            candidates.append(p)

    # Prefer shallower files, then preferred extension rank
    candidates.sort(key=lambda p: (len(p.relative_to(version_dir).parts), ext_rank[p.suffix.lower()], p.name.lower()))
    for p in candidates:
        sound_id = p.stem
        if sound_id not in found:
            found[sound_id] = p
    return found


def scan_sound_folder(root_dir: Path) -> SoundMatrix:
    """Scan a sound asset directory containing version subfolders."""
    root_dir = root_dir.resolve()
    manifest_path, meta_map, custom_labels, project_cfg = _load_manifest(root_dir)
    saved_selections, saved_notes = _load_selections_and_notes(root_dir)

    versions: List[VersionInfo] = []
    files_by_id: Dict[str, Dict[str, Path]] = {}

    subdirs = [
        d for d in root_dir.iterdir()
        if d.is_dir() and not d.name.startswith(".") and d.name.lower() not in IGNORED_DIR_NAMES
    ]
    subdirs.sort(key=lambda d: _natural_sort_key(d.name))

    for d in subdirs:
        audio_map = _collect_audio_files_in_version(d)
        if not audio_map:
            continue
        ver_key = d.name
        ver_label = _compact_version_label(ver_key, custom_labels)
        versions.append(VersionInfo(key=ver_key, label=ver_label, folder=d))
        for sid, fpath in audio_map.items():
            files_by_id.setdefault(sid, {})[ver_key] = fpath

    # Also support root-level audio files as a "default" version if no version subfolders had audio
    if not versions:
        root_audio = {}
        for p in sorted(root_dir.iterdir(), key=lambda x: x.name.lower()):
            if p.is_file() and p.suffix.lower() in SUPPORTED_AUDIO_EXTS:
                if p.stem not in root_audio:
                    root_audio[p.stem] = p
        if root_audio:
            versions.append(VersionInfo(key="v0", label="v0", folder=root_dir))
            for sid, fpath in root_audio.items():
                files_by_id.setdefault(sid, {})["v0"] = fpath

    # Include IDs declared in manifest even if missing from some/all folders
    all_ids = set(files_by_id.keys()) | set(meta_map.keys())
    sound_ids = sorted(all_ids, key=_natural_sort_key)

    # Restore valid selections; if a sound has no saved selection, default to its latest available version
    valid_selections: Dict[str, str] = {}
    for sid in sound_ids:
        saved_ver = saved_selections.get(sid)
        if saved_ver and sid in files_by_id and saved_ver in files_by_id[sid]:
            valid_selections[sid] = saved_ver
            continue
        # versions is sorted ascending by natural version order, so reversed() picks the latest version
        for ver in reversed(versions):
            if sid in files_by_id and ver.key in files_by_id[sid]:
                valid_selections[sid] = ver.key
                break

    valid_notes = {sid: saved_notes[sid] for sid in sound_ids if sid in saved_notes and saved_notes[sid].strip()}

    return SoundMatrix(
        root_dir=root_dir,
        versions=versions,
        sound_ids=sound_ids,
        files=files_by_id,
        metadata=meta_map,
        selections=valid_selections,
        notes=valid_notes,
        manifest_path=manifest_path,
        project_config=project_cfg,
    )
