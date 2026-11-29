from __future__ import annotations

import hashlib
import json
import re
import shutil
import uuid
import wave
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from .models import (
    SUPPORTED_AUDIO_EXTS,
    ApplyPlanItem,
    ApplyResult,
    DetectedProject,
    SoundMatrix,
    SoundMeta,
)


APPLIED_STATE_FILENAME = ".sound_set_applied.json"


def _strip_trailing_commas(text: str) -> str:
    """Convert GMS2 trailing-comma JSON into standard JSON for parsing."""
    return re.sub(r",(\s*[}\]])", r"\1", text)


def _read_wav_info(file_path: Path) -> Tuple[Optional[float], Optional[int]]:
    if file_path.suffix.lower() != ".wav":
        return None, None
    try:
        with wave.open(str(file_path), "rb") as wf:
            frames = wf.getnframes()
            rate = wf.getframerate()
            duration = round(frames / float(rate), 6) if rate > 0 else None
            return duration, rate
    except Exception:
        return None, None


def _file_sha256(file_path: Path) -> str:
    h = hashlib.sha256()
    with file_path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _file_fingerprint(file_path: Path) -> Dict[str, Any]:
    st = file_path.stat()
    # On macOS st_birthtime is creation time; on Windows st_ctime_ns is creation time.
    ctime_ns = getattr(st, "st_birthtime_ns", None)
    if ctime_ns is None:
        birth = getattr(st, "st_birthtime", None)
        ctime_ns = int(birth * 1_000_000_000) if birth is not None else st.st_ctime_ns
    return {
        "size": st.st_size,
        "mtime_ns": st.st_mtime_ns,
        "ctime_ns": ctime_ns,
        "sha256": _file_sha256(file_path),
    }


def _project_snapshot_key(project: DetectedProject) -> str:
    target_dir = (project.target_audio_dir or project.project_dir).resolve()
    return f"{project.engine}::{project.project_dir.resolve()}::{target_dir}"


def _load_applied_snapshots(root_dir: Path, project: DetectedProject) -> Dict[str, Dict[str, Any]]:
    state_path = root_dir / APPLIED_STATE_FILENAME
    if not state_path.is_file():
        return {}
    try:
        raw = json.loads(state_path.read_text(encoding="utf-8-sig"))
        if isinstance(raw, dict):
            projects = raw.get("projects", {})
            if isinstance(projects, dict):
                snap = projects.get(_project_snapshot_key(project), {})
                if isinstance(snap, dict):
                    return snap
    except Exception:
        pass
    return {}


def _save_applied_snapshots(root_dir: Path, project: DetectedProject, snapshots: Dict[str, Dict[str, Any]]) -> None:
    state_path = root_dir / APPLIED_STATE_FILENAME
    data: Dict[str, Any] = {"projects": {}}
    if state_path.is_file():
        try:
            loaded = json.loads(state_path.read_text(encoding="utf-8-sig"))
            if isinstance(loaded, dict) and isinstance(loaded.get("projects"), dict):
                data = loaded
        except Exception:
            pass
    data["projects"][_project_snapshot_key(project)] = snapshots
    state_path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _gms2_yy_needs_meta_update(yy_path: Path, target_filename: str, meta: SoundMeta) -> Optional[str]:
    try:
        text = yy_path.read_text(encoding="utf-8-sig")
    except Exception:
        return ".yy 读取失败，需更新"
    sf_match = re.search(r'"soundFile"\s*:\s*"([^"]*)"', text)
    if not sf_match or sf_match.group(1) != target_filename:
        return ".yy 音频文件名不一致"
    if meta.volume is not None:
        vol_match = re.search(r'"volume"\s*:\s*([0-9.eE+-]+)', text)
        if vol_match:
            try:
                if abs(float(vol_match.group(1)) - meta.volume) > 1e-4:
                    return "音量配置变更"
            except ValueError:
                return "音量配置变更"
    return None


def _godot_import_needs_loop_update(audio_file: Path, meta: SoundMeta) -> bool:
    import_file = Path(str(audio_file) + ".import")
    if not import_file.is_file():
        return False
    try:
        text = import_file.read_text(encoding="utf-8-sig", errors="ignore")
    except Exception:
        return False
    ext = audio_file.suffix.lower()
    if ext == ".wav":
        m = re.search(r"^edit/loop_mode=(.+)$", text, flags=re.MULTILINE)
        if m:
            expected = "1" if meta.loop else "0"
            return m.group(1).strip() != expected
        m2 = re.search(r"^edit/loop=(.+)$", text, flags=re.MULTILINE)
        if m2:
            expected = "true" if meta.loop else "false"
            return m2.group(1).strip().lower() != expected
    elif ext in (".ogg", ".mp3"):
        m = re.search(r"^loop=(.+)$", text, flags=re.MULTILINE)
        if m:
            expected = "true" if meta.loop else "false"
            return m.group(1).strip().lower() != expected
    return False


def _detect_change_reason(
    src: Path,
    target: Path,
    ver_key: str,
    meta: SoundMeta,
    prev_snap: Optional[Dict[str, Any]],
    engine: str,
    yy_path: Optional[Path] = None,
) -> Optional[str]:
    """Return a human-readable change reason if target must be updated, or None to skip."""
    if not target.is_file():
        return "目标格式或文件变更"

    src_fp = _file_fingerprint(src)
    tgt_stat = target.stat()

    # 1. Compare actual source vs target file size & content hash
    if src_fp["size"] != tgt_stat.st_size:
        return "音频文件大小与项目不一致"
    if src_fp["sha256"] != _file_sha256(target):
        return "音频内容与项目不一致"

    # 2. Compare against last applied snapshot (catches version switch, mtime/ctime edits, metadata edits)
    if prev_snap is not None:
        if prev_snap.get("version") != ver_key:
            return f"切换版本 ({prev_snap.get('version')} -> {ver_key})"
        if prev_snap.get("size") != src_fp["size"] or prev_snap.get("sha256") != src_fp["sha256"]:
            return "素材文件内容已修改"
        if prev_snap.get("mtime_ns") != src_fp["mtime_ns"] or prev_snap.get("ctime_ns") != src_fp["ctime_ns"]:
            return "素材修改/创建时间已变更"
        if engine == "godot" and bool(prev_snap.get("loop", False)) != meta.loop:
            return "Loop 配置变更"
        if engine == "gms2" and meta.volume is not None and prev_snap.get("volume") != meta.volume:
            return "音量配置变更"

    # 3. Check engine-specific sidecar metadata drift
    if engine == "gms2" and yy_path is not None and yy_path.is_file():
        yy_reason = _gms2_yy_needs_meta_update(yy_path, target.name, meta)
        if yy_reason:
            return yy_reason
    elif engine == "godot":
        if _godot_import_needs_loop_update(target, meta):
            return "Godot .import Loop 配置变更"

    return None


# ---------------------------------------------------------------------------
# Plan generation (dry-run incremental diff preview before writing anything)
# ---------------------------------------------------------------------------

def build_apply_plan(matrix: SoundMatrix, project: DetectedProject) -> List[ApplyPlanItem]:
    if project.engine == "gms2":
        return _build_gms2_plan(matrix, project)
    if project.engine == "godot":
        return _build_godot_plan(matrix, project)
    if project.engine == "unity":
        return _build_unity_plan(matrix, project)
    if project.engine == "unreal":
        return _build_unreal_plan(matrix, project)
    return []


def _build_gms2_plan(matrix: SoundMatrix, project: DetectedProject) -> List[ApplyPlanItem]:
    plan: List[ApplyPlanItem] = []
    sounds_root = project.target_audio_dir if project.target_audio_dir else (project.project_dir / "sounds")
    snapshots = _load_applied_snapshots(matrix.root_dir, project)

    for sid in matrix.sound_ids:
        ver_key = matrix.selections.get(sid)
        if not ver_key:
            continue
        src = matrix.get_file(sid, ver_key)
        if src is None or not src.is_file():
            continue
        meta = matrix.get_meta(sid)
        gms_name = meta.gms2_name or sid
        snd_dir = sounds_root / gms_name
        yy_path = snd_dir / f"{gms_name}.yy"
        target_audio = snd_dir / f"{gms_name}{src.suffix.lower()}"

        if yy_path.is_file():
            reason = _detect_change_reason(
                src=src,
                target=target_audio,
                ver_key=ver_key,
                meta=meta,
                prev_snap=snapshots.get(sid),
                engine="gms2",
                yy_path=yy_path,
            )
            if reason is None:
                plan.append(
                    ApplyPlanItem(
                        sound_id=sid,
                        version_key=ver_key,
                        source_file=src,
                        target_file=target_audio,
                        action="skip",
                        note="未变更，跳过",
                    )
                )
            else:
                plan.append(
                    ApplyPlanItem(
                        sound_id=sid,
                        version_key=ver_key,
                        source_file=src,
                        target_file=target_audio,
                        action="update",
                        note=reason,
                    )
                )
        else:
            plan.append(
                ApplyPlanItem(
                    sound_id=sid,
                    version_key=ver_key,
                    source_file=src,
                    target_file=target_audio,
                    action="create",
                    note="新建 GMS2 音效资源并注册到 .yyp",
                )
            )
    return plan


def _index_existing_godot_audio(project_dir: Path) -> Dict[str, Path]:
    """Find existing audio files in a Godot project keyed by stem (sound_id)."""
    existing: Dict[str, Path] = {}
    skip = {".godot", ".git", "addons", ".import"}
    for p in project_dir.rglob("*"):
        if any(part in skip for part in p.parts):
            continue
        if p.is_file() and p.suffix.lower() in SUPPORTED_AUDIO_EXTS:
            if p.stem not in existing:
                existing[p.stem] = p
    return existing


def _build_godot_plan(matrix: SoundMatrix, project: DetectedProject) -> List[ApplyPlanItem]:
    plan: List[ApplyPlanItem] = []
    existing_map = _index_existing_godot_audio(project.project_dir)
    snapshots = _load_applied_snapshots(matrix.root_dir, project)

    if project.target_audio_dir is not None:
        default_target_dir = project.target_audio_dir.resolve()
    else:
        default_rel_dir = str(matrix.project_config.get("godot_target_dir") or "audio/sfx").strip()
        if default_rel_dir.startswith("res://"):
            default_rel_dir = default_rel_dir[6:]
        default_target_dir = (project.project_dir / default_rel_dir).resolve()

    for sid in matrix.sound_ids:
        ver_key = matrix.selections.get(sid)
        if not ver_key:
            continue
        src = matrix.get_file(sid, ver_key)
        if src is None or not src.is_file():
            continue
        meta = matrix.get_meta(sid)
        ext = src.suffix.lower()

        if meta.godot_path:
            rel = meta.godot_path.strip()
            if rel.startswith("res://"):
                rel = rel[6:]
            target_path = (project.project_dir / rel).resolve()
            if target_path.suffix.lower() != ext:
                target_path = target_path.with_suffix(ext)
        elif sid in existing_map:
            target_path = existing_map[sid].with_suffix(ext)
        else:
            target_path = default_target_dir / f"{sid}{ext}"

        exists_before = target_path.is_file() or sid in existing_map
        loop_tag = "Loop=开" if meta.loop else "Loop=关"

        if exists_before:
            reason = _detect_change_reason(
                src=src,
                target=target_path,
                ver_key=ver_key,
                meta=meta,
                prev_snap=snapshots.get(sid),
                engine="godot",
            )
            if reason is None:
                plan.append(
                    ApplyPlanItem(
                        sound_id=sid,
                        version_key=ver_key,
                        source_file=src,
                        target_file=target_path,
                        action="skip",
                        note="未变更，跳过",
                    )
                )
            else:
                plan.append(
                    ApplyPlanItem(
                        sound_id=sid,
                        version_key=ver_key,
                        source_file=src,
                        target_file=target_path,
                        action="update",
                        note=f"{reason} ({loop_tag})",
                    )
                )
        else:
            plan.append(
                ApplyPlanItem(
                    sound_id=sid,
                    version_key=ver_key,
                    source_file=src,
                    target_file=target_path,
                    action="create",
                    note=f"新增音频文件 ({loop_tag})",
                )
            )
    return plan


def _index_existing_audio_in_dir(search_root: Path, skip_parts: set[str]) -> Dict[str, Path]:
    existing: Dict[str, Path] = {}
    if not search_root.is_dir():
        return existing
    for p in search_root.rglob("*"):
        if any(part in skip_parts for part in p.parts):
            continue
        if p.is_file() and p.suffix.lower() in SUPPORTED_AUDIO_EXTS:
            if p.stem not in existing:
                existing[p.stem] = p
    return existing


def _build_unity_plan(matrix: SoundMatrix, project: DetectedProject) -> List[ApplyPlanItem]:
    plan: List[ApplyPlanItem] = []
    existing_map = _index_existing_audio_in_dir(project.project_dir / "Assets", {".git"})
    snapshots = _load_applied_snapshots(matrix.root_dir, project)

    if project.target_audio_dir is not None:
        default_target_dir = project.target_audio_dir.resolve()
    else:
        default_rel = str(matrix.project_config.get("unity_target_dir") or "Assets/Audio/SFX").strip()
        default_target_dir = (project.project_dir / default_rel).resolve()

    for sid in matrix.sound_ids:
        ver_key = matrix.selections.get(sid)
        if not ver_key:
            continue
        src = matrix.get_file(sid, ver_key)
        if src is None or not src.is_file():
            continue
        meta = matrix.get_meta(sid)
        ext = src.suffix.lower()

        if meta.unity_path:
            target_path = (project.project_dir / meta.unity_path.strip()).resolve()
            if target_path.suffix.lower() != ext:
                target_path = target_path.with_suffix(ext)
        elif sid in existing_map:
            target_path = existing_map[sid].with_suffix(ext)
        else:
            target_path = default_target_dir / f"{sid}{ext}"

        exists_before = target_path.is_file() or sid in existing_map
        if exists_before:
            reason = _detect_change_reason(
                src=src,
                target=target_path,
                ver_key=ver_key,
                meta=meta,
                prev_snap=snapshots.get(sid),
                engine="unity",
            )
            if reason is None:
                plan.append(ApplyPlanItem(sid, ver_key, src, target_path, "skip", "未变更，跳过"))
            else:
                plan.append(ApplyPlanItem(sid, ver_key, src, target_path, "update", f"{reason} (保留 .meta GUID)"))
        else:
            plan.append(ApplyPlanItem(sid, ver_key, src, target_path, "create", "新增 Unity 音频资源"))
    return plan


def _build_unreal_plan(matrix: SoundMatrix, project: DetectedProject) -> List[ApplyPlanItem]:
    plan: List[ApplyPlanItem] = []
    default_target_dir = (
        project.target_audio_dir.resolve()
        if project.target_audio_dir is not None
        else (project.project_dir / str(matrix.project_config.get("unreal_target_dir") or "AudioSource").strip()).resolve()
    )
    existing_map = _index_existing_audio_in_dir(
        default_target_dir,
        {"Intermediate", "Saved", "Binaries", "DerivedDataCache", ".git"},
    )
    snapshots = _load_applied_snapshots(matrix.root_dir, project)

    for sid in matrix.sound_ids:
        ver_key = matrix.selections.get(sid)
        if not ver_key:
            continue
        src = matrix.get_file(sid, ver_key)
        if src is None or not src.is_file():
            continue
        meta = matrix.get_meta(sid)
        ext = src.suffix.lower()

        if meta.unreal_path:
            target_path = (project.project_dir / meta.unreal_path.strip()).resolve()
            if target_path.suffix.lower() != ext:
                target_path = target_path.with_suffix(ext)
        elif sid in existing_map:
            target_path = existing_map[sid].with_suffix(ext)
        else:
            target_path = default_target_dir / f"{sid}{ext}"

        exists_before = target_path.is_file() or sid in existing_map
        if exists_before:
            reason = _detect_change_reason(
                src=src,
                target=target_path,
                ver_key=ver_key,
                meta=meta,
                prev_snap=snapshots.get(sid),
                engine="unreal",
            )
            if reason is None:
                plan.append(ApplyPlanItem(sid, ver_key, src, target_path, "skip", "未变更，跳过"))
            else:
                plan.append(ApplyPlanItem(sid, ver_key, src, target_path, "update", f"{reason} (同步源音频 + UE 导入脚本)"))
        else:
            plan.append(ApplyPlanItem(sid, ver_key, src, target_path, "create", "新增源音频 + 生成 UE 导入脚本"))
    return plan


# ---------------------------------------------------------------------------
# Apply execution (incremental: skips unchanged items)
# ---------------------------------------------------------------------------

def apply_sound_set(matrix: SoundMatrix, project: DetectedProject) -> ApplyResult:
    if project.engine == "gms2":
        return _apply_gms2(matrix, project)
    if project.engine == "godot":
        return _apply_godot(matrix, project)
    if project.engine == "unity":
        return _apply_unity(matrix, project)
    if project.engine == "unreal":
        return _apply_unreal(matrix, project)
    res = ApplyResult(engine=project.engine, project_dir=project.project_dir)
    res.errors.append("不支持的引擎类型，请先选择 GMS2 / Godot / Unity / Unreal Engine 项目。")
    return res


def _build_snapshot_record(item: ApplyPlanItem, meta: SoundMeta) -> Dict[str, Any]:
    fp = _file_fingerprint(item.source_file)
    return {
        "version": item.version_key,
        "source_name": item.source_file.name,
        "target_name": item.target_file.name,
        "size": fp["size"],
        "mtime_ns": fp["mtime_ns"],
        "ctime_ns": fp["ctime_ns"],
        "sha256": fp["sha256"],
        "loop": meta.loop,
        "volume": meta.volume,
    }


def _apply_gms2(matrix: SoundMatrix, project: DetectedProject) -> ApplyResult:
    result = ApplyResult(engine="gms2", project_dir=project.project_dir)
    plan = build_apply_plan(matrix, project)
    if not plan:
        return result

    snapshots = _load_applied_snapshots(matrix.root_dir, project)
    yyp_path = project.project_file
    if yyp_path is None or not yyp_path.is_file():
        yyp_candidates = sorted(project.project_dir.glob("*.yyp"))
        yyp_path = yyp_candidates[0] if yyp_candidates else None

    new_yyp_entries: List[Tuple[str, str]] = []

    for item in plan:
        meta = matrix.get_meta(item.sound_id)
        if item.action == "skip":
            result.skipped += 1
            if item.sound_id not in snapshots:
                snapshots[item.sound_id] = _build_snapshot_record(item, meta)
            continue

        gms_name = meta.gms2_name or item.sound_id
        snd_dir = item.target_file.parent
        yy_path = snd_dir / f"{gms_name}.yy"

        try:
            snd_dir.mkdir(parents=True, exist_ok=True)

            # Remove stale audio files with different extensions in the same sound resource folder
            for old_file in snd_dir.iterdir():
                if old_file.is_file() and old_file.suffix.lower() in SUPPORTED_AUDIO_EXTS and old_file != item.target_file:
                    old_file.unlink()

            shutil.copy2(item.source_file, item.target_file)
            duration, sample_rate = _read_wav_info(item.target_file)

            if item.action == "update" and yy_path.is_file():
                _update_gms2_yy(
                    yy_path=yy_path,
                    sound_filename=item.target_file.name,
                    duration=duration,
                    sample_rate=sample_rate,
                    volume=meta.volume,
                )
                result.updated += 1
                result.details.append(f"[更新] {gms_name} <- {item.version_key}/{item.source_file.name} ({item.note})")
            else:
                _create_gms2_yy(
                    yy_path=yy_path,
                    gms_name=gms_name,
                    sound_filename=item.target_file.name,
                    duration=duration,
                    sample_rate=sample_rate,
                    volume=meta.volume,
                )
                new_yyp_entries.append((gms_name, f"sounds/{gms_name}/{gms_name}.yy"))
                result.created += 1
                result.details.append(f"[新增] {gms_name} <- {item.version_key}/{item.source_file.name}")

            snapshots[item.sound_id] = _build_snapshot_record(item, meta)
        except Exception as exc:
            result.errors.append(f"{item.sound_id}: {exc}")

    if new_yyp_entries and yyp_path is not None and yyp_path.is_file():
        try:
            backup = _register_sounds_in_yyp(yyp_path, new_yyp_entries)
            result.backup_path = backup
        except Exception as exc:
            result.errors.append(f"更新 .yyp 失败: {exc}")

    try:
        _save_applied_snapshots(matrix.root_dir, project, snapshots)
    except Exception:
        pass

    return result


def _update_gms2_yy(
    yy_path: Path,
    sound_filename: str,
    duration: Optional[float],
    sample_rate: Optional[int],
    volume: Optional[float],
) -> None:
    text = yy_path.read_text(encoding="utf-8-sig")

    def _replace_field(src: str, key: str, replacement_value: str) -> str:
        pattern = rf'("{re.escape(key)}"\s*:\s*)([^,\r\n}}]+)'
        return re.sub(pattern, rf"\g<1>{replacement_value}", src, count=1)

    text = _replace_field(text, "soundFile", json.dumps(sound_filename))
    if duration is not None:
        text = _replace_field(text, "duration", f"{duration:g}")
    if sample_rate is not None:
        text = _replace_field(text, "sampleRate", str(sample_rate))
    if volume is not None:
        text = _replace_field(text, "volume", f"{volume:g}")

    yy_path.write_text(text, encoding="utf-8")


def _create_gms2_yy(
    yy_path: Path,
    gms_name: str,
    sound_filename: str,
    duration: Optional[float],
    sample_rate: Optional[int],
    volume: Optional[float],
) -> None:
    dur_val = duration if duration is not None else 0.0
    rate_val = sample_rate if sample_rate is not None else 44100
    vol_val = volume if volume is not None else 1.0
    content = (
        "{\n"
        '  "$GMSound":"v2",\n'
        f'  "%Name":{json.dumps(gms_name)},\n'
        '  "audioGroupId":{\n'
        '    "name":"audiogroup_default",\n'
        '    "path":"audiogroups/audiogroup_default",\n'
        "  },\n"
        '  "bitDepth":1,\n'
        '  "channelFormat":0,\n'
        '  "compression":0,\n'
        '  "compressionQuality":4,\n'
        '  "conversionMode":0,\n'
        f'  "duration":{dur_val:g},\n'
        '  "exportDir":"",\n'
        f'  "name":{json.dumps(gms_name)},\n'
        '  "parent":{\n'
        '    "name":"Sounds",\n'
        '    "path":"folders/Sounds.yy",\n'
        "  },\n"
        '  "preload":false,\n'
        '  "resourceType":"GMSound",\n'
        '  "resourceVersion":"2.0",\n'
        f'  "sampleRate":{rate_val},\n'
        f'  "soundFile":{json.dumps(sound_filename)},\n'
        f'  "volume":{vol_val:g},\n'
        "}"
    )
    yy_path.write_text(content, encoding="utf-8")


def _register_sounds_in_yyp(yyp_path: Path, entries: List[Tuple[str, str]]) -> Path:
    """Safely insert missing sound resources into GMS2 .yyp after creating a backup."""
    backup_path = yyp_path.with_suffix(yyp_path.suffix + ".ssm.bak")
    shutil.copy2(yyp_path, backup_path)

    text = yyp_path.read_text(encoding="utf-8-sig")
    to_add: List[str] = []
    for name, rel_path in entries:
        if f'"path":"{rel_path}"' in text or f'"path": "{rel_path}"' in text:
            continue
        snippet = f'    {{"id":{{"name":{json.dumps(name)},"path":{json.dumps(rel_path)},}},}},'
        to_add.append(snippet)

    if not to_add:
        return backup_path

    match = re.search(r'("resources"\s*:\s*\[\r?\n)', text)
    if not match:
        raise ValueError("无法在 .yyp 中定位 resources 数组")

    insert_block = "\n".join(to_add) + "\n"
    new_text = text[: match.end()] + insert_block + text[match.end() :]
    yyp_path.write_text(new_text, encoding="utf-8")
    return backup_path


def _apply_godot(matrix: SoundMatrix, project: DetectedProject) -> ApplyResult:
    result = ApplyResult(engine="godot", project_dir=project.project_dir)
    plan = build_apply_plan(matrix, project)
    if not plan:
        return result

    snapshots = _load_applied_snapshots(matrix.root_dir, project)
    existing_map = _index_existing_godot_audio(project.project_dir)
    manifest_export: Dict[str, Dict[str, object]] = {}

    for item in plan:
        meta = matrix.get_meta(item.sound_id)
        rel_res = "res://" + item.target_file.resolve().relative_to(project.project_dir.resolve()).as_posix()
        manifest_export[item.sound_id] = {
            "path": rel_res,
            "version": item.version_key,
            "loop": meta.loop,
            "scene": meta.scene,
            "category": meta.category,
            "volume": meta.volume if meta.volume is not None else 1.0,
        }

        if item.action == "skip":
            result.skipped += 1
            if item.sound_id not in snapshots:
                snapshots[item.sound_id] = _build_snapshot_record(item, meta)
            continue

        try:
            item.target_file.parent.mkdir(parents=True, exist_ok=True)

            # If replacing an existing sound whose extension changed, clean up old file
            old_existing = existing_map.get(item.sound_id)
            if old_existing and old_existing.is_file() and old_existing.resolve() != item.target_file.resolve():
                old_existing.unlink()

            shutil.copy2(item.source_file, item.target_file)
            _sync_godot_import_loop(item.target_file, meta)

            if item.action == "update":
                result.updated += 1
                result.details.append(f"[更新] {item.sound_id} -> {rel_res} ({item.version_key}: {item.note})")
            else:
                result.created += 1
                result.details.append(f"[新增] {item.sound_id} -> {rel_res} ({item.version_key})")

            snapshots[item.sound_id] = _build_snapshot_record(item, meta)
        except Exception as exc:
            result.errors.append(f"{item.sound_id}: {exc}")

    # Only rewrite Godot mapping JSON if something actually changed or the file doesn't exist yet
    cfg_rel = str(matrix.project_config.get("godot_config_path") or "audio/sound_set_config.json").strip()
    if cfg_rel.startswith("res://"):
        cfg_rel = cfg_rel[6:]
    cfg_path = (project.project_dir / cfg_rel).resolve()
    if result.updated > 0 or result.created > 0 or not cfg_path.is_file():
        try:
            cfg_path.parent.mkdir(parents=True, exist_ok=True)
            cfg_path.write_text(
                json.dumps({"sounds": manifest_export}, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            result.details.append(f"[配置] 已更新 Godot 音频映射: res://{cfg_path.relative_to(project.project_dir.resolve()).as_posix()}")
        except Exception as exc:
            result.errors.append(f"写入 Godot 音频映射失败: {exc}")

    try:
        _save_applied_snapshots(matrix.root_dir, project, snapshots)
    except Exception:
        pass

    return result


def _sync_godot_import_loop(audio_file: Path, meta: SoundMeta) -> None:
    """If Godot .import sidecar exists, synchronize its loop setting with SoundMeta.loop."""
    import_file = Path(str(audio_file) + ".import")
    if not import_file.is_file():
        return

    text = import_file.read_text(encoding="utf-8-sig", errors="ignore")
    ext = audio_file.suffix.lower()

    if ext == ".wav":
        if re.search(r"^edit/loop_mode=", text, flags=re.MULTILINE):
            loop_val = "1" if meta.loop else "0"
            text = re.sub(r"^edit/loop_mode=.*$", f"edit/loop_mode={loop_val}", text, flags=re.MULTILINE)
        elif re.search(r"^edit/loop=", text, flags=re.MULTILINE):
            loop_val = "true" if meta.loop else "false"
            text = re.sub(r"^edit/loop=.*$", f"edit/loop={loop_val}", text, flags=re.MULTILINE)
    elif ext in (".ogg", ".mp3"):
        loop_val = "true" if meta.loop else "false"
        if re.search(r"^loop=", text, flags=re.MULTILINE):
            text = re.sub(r"^loop=.*$", f"loop={loop_val}", text, flags=re.MULTILINE)

    import_file.write_text(text, encoding="utf-8")


def _apply_unity(matrix: SoundMatrix, project: DetectedProject) -> ApplyResult:
    result = ApplyResult(engine="unity", project_dir=project.project_dir)
    plan = build_apply_plan(matrix, project)
    if not plan:
        return result

    snapshots = _load_applied_snapshots(matrix.root_dir, project)
    existing_map = _index_existing_audio_in_dir(project.project_dir / "Assets", {".git"})
    manifest_export: Dict[str, Dict[str, object]] = {}

    for item in plan:
        meta = matrix.get_meta(item.sound_id)
        try:
            rel_asset = item.target_file.resolve().relative_to(project.project_dir.resolve()).as_posix()
        except ValueError:
            rel_asset = item.target_file.name
        manifest_export[item.sound_id] = {
            "asset_path": rel_asset,
            "version": item.version_key,
            "loop": meta.loop,
            "scene": meta.scene,
            "category": meta.category,
            "volume": meta.volume if meta.volume is not None else 1.0,
        }

        if item.action == "skip":
            result.skipped += 1
            if item.sound_id not in snapshots:
                snapshots[item.sound_id] = _build_snapshot_record(item, meta)
            continue

        try:
            item.target_file.parent.mkdir(parents=True, exist_ok=True)
            old_existing = existing_map.get(item.sound_id)
            if old_existing and old_existing.is_file() and old_existing.resolve() != item.target_file.resolve():
                # Preserve Unity GUID by migrating the existing .meta sidecar if extension changed
                old_meta = Path(str(old_existing) + ".meta")
                new_meta = Path(str(item.target_file) + ".meta")
                if old_meta.is_file() and not new_meta.is_file():
                    old_meta.rename(new_meta)
                old_existing.unlink()

            shutil.copy2(item.source_file, item.target_file)

            if item.action == "update":
                result.updated += 1
                result.details.append(f"[更新] {item.sound_id} -> {rel_asset} ({item.version_key})")
            else:
                result.created += 1
                result.details.append(f"[新增] {item.sound_id} -> {rel_asset} ({item.version_key})")

            snapshots[item.sound_id] = _build_snapshot_record(item, meta)
        except Exception as exc:
            result.errors.append(f"{item.sound_id}: {exc}")

    cfg_dir = project.target_audio_dir or (project.project_dir / "Assets" / "Audio")
    cfg_path = cfg_dir / "sound_set_config.json"
    if result.updated > 0 or result.created > 0 or not cfg_path.is_file():
        try:
            cfg_path.parent.mkdir(parents=True, exist_ok=True)
            cfg_path.write_text(
                json.dumps({"sounds": manifest_export}, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            result.details.append(f"[配置] 已更新 Unity 音频映射: {cfg_path.name}")
        except Exception as exc:
            result.errors.append(f"写入 Unity 音频映射失败: {exc}")

    try:
        _save_applied_snapshots(matrix.root_dir, project, snapshots)
    except Exception:
        pass

    return result


def _apply_unreal(matrix: SoundMatrix, project: DetectedProject) -> ApplyResult:
    result = ApplyResult(engine="unreal", project_dir=project.project_dir)
    plan = build_apply_plan(matrix, project)
    if not plan:
        return result

    snapshots = _load_applied_snapshots(matrix.root_dir, project)
    target_root = project.target_audio_dir or (project.project_dir / "AudioSource")
    existing_map = _index_existing_audio_in_dir(
        target_root,
        {"Intermediate", "Saved", "Binaries", "DerivedDataCache", ".git"},
    )
    ue_content_dest = str(matrix.project_config.get("unreal_content_path") or "/Game/Audio/SFX").strip()
    if not ue_content_dest.startswith("/Game"):
        ue_content_dest = "/Game/" + ue_content_dest.lstrip("/")

    manifest_export: Dict[str, Dict[str, object]] = {}
    changed_tasks: List[Dict[str, object]] = []

    for item in plan:
        meta = matrix.get_meta(item.sound_id)
        vol = meta.volume if meta.volume is not None else 1.0
        manifest_export[item.sound_id] = {
            "source_file": str(item.target_file.resolve()),
            "ue_asset_path": f"{ue_content_dest.rstrip('/')}/{item.sound_id}",
            "version": item.version_key,
            "loop": meta.loop,
            "scene": meta.scene,
            "category": meta.category,
            "volume": vol,
        }

        if item.action == "skip":
            result.skipped += 1
            if item.sound_id not in snapshots:
                snapshots[item.sound_id] = _build_snapshot_record(item, meta)
            continue

        try:
            item.target_file.parent.mkdir(parents=True, exist_ok=True)
            old_existing = existing_map.get(item.sound_id)
            if old_existing and old_existing.is_file() and old_existing.resolve() != item.target_file.resolve():
                old_existing.unlink()

            shutil.copy2(item.source_file, item.target_file)
            changed_tasks.append(
                {
                    "sound_id": item.sound_id,
                    "filename": str(item.target_file.resolve()),
                    "destination_path": ue_content_dest,
                    "loop": meta.loop,
                    "volume": vol,
                }
            )

            if item.action == "update":
                result.updated += 1
                result.details.append(f"[更新] {item.sound_id} -> {item.target_file.name} ({item.version_key})")
            else:
                result.created += 1
                result.details.append(f"[新增] {item.sound_id} -> {item.target_file.name} ({item.version_key})")

            snapshots[item.sound_id] = _build_snapshot_record(item, meta)
        except Exception as exc:
            result.errors.append(f"{item.sound_id}: {exc}")

    cfg_path = target_root / "sound_set_config.json"
    ue_script_path = target_root / "ssm_ue_import.py"
    if result.updated > 0 or result.created > 0 or not cfg_path.is_file():
        try:
            target_root.mkdir(parents=True, exist_ok=True)
            cfg_path.write_text(
                json.dumps({"sounds": manifest_export}, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            _write_unreal_import_script(ue_script_path, changed_tasks)
            result.details.append(f"[UE导入脚本] 已生成: {ue_script_path}")
        except Exception as exc:
            result.errors.append(f"写入 Unreal 音频配置/导入脚本失败: {exc}")

    try:
        _save_applied_snapshots(matrix.root_dir, project, snapshots)
    except Exception:
        pass

    return result


def _write_unreal_import_script(script_path: Path, tasks: List[Dict[str, object]]) -> None:
    """Generate a native Unreal Engine Editor Python script to import/update SoundWave .uasset files."""
    payload = json.dumps(tasks, ensure_ascii=False, indent=2)
    code = (
        '"""Auto-generated by SoundGrid.\n'
        'Run inside Unreal Engine Editor Output Log:\n'
        f'    py "{script_path.as_posix()}"\n'
        '"""\n'
        "import unreal\n\n"
        f"TASKS = {payload}\n\n"
        "def run_import():\n"
        "    asset_tools = unreal.AssetToolsHelpers.get_asset_tools()\n"
        "    import_tasks = []\n"
        "    for item in TASKS:\n"
        "        task = unreal.AssetImportTask()\n"
        "        task.filename = item['filename']\n"
        "        task.destination_path = item['destination_path']\n"
        "        task.destination_name = item['sound_id']\n"
        "        task.replace_existing = True\n"
        "        task.automated = True\n"
        "        task.save = True\n"
        "        import_tasks.append(task)\n"
        "    if import_tasks:\n"
        "        asset_tools.import_asset_tasks(import_tasks)\n"
        "    for item in TASKS:\n"
        "        asset_path = f\"{item['destination_path'].rstrip('/')}/{item['sound_id']}\"\n"
        "        asset = unreal.EditorAssetLibrary.load_asset(asset_path)\n"
        "        if isinstance(asset, unreal.SoundWave):\n"
        "            asset.set_editor_property('looping', bool(item['loop']))\n"
        "            asset.set_editor_property('volume', float(item['volume']))\n"
        "            unreal.EditorAssetLibrary.save_loaded_asset(asset)\n"
        "    unreal.log(f'[SoundSetMaster] Imported/updated {len(TASKS)} sound assets.')\n\n"
        "if __name__ == '__main__':\n"
        "    run_import()\n"
    )
    script_path.write_text(code, encoding="utf-8")


def build_ai_integration_guide(
    matrix: SoundMatrix,
    project: DetectedProject,
    unconfigured_ids: List[str],
) -> str:
    """Generate a copy-ready prompt for an AI assistant to wire unconfigured sound IDs into game code."""
    lines: List[str] = []
    if project.engine == "gms2":
        engine_hint = "GameMaker Studio 2 (GMS2)"
        asset_note = (
            "以上新音效的资源文件与 `.yy` / `.yyp` 注册已通过 SoundGrid 自动配置到项目中。"
            "请检索项目现有音效播放封装（如 `PlaySFX` 或 `audio_play_sound`），在对应事件/脚本中接入播放调用。"
        )
    elif project.engine == "godot":
        engine_hint = "Godot"
        asset_note = (
            "以上新音效的音频文件及 `sound_set_config.json` 映射已通过 SoundGrid 自动同步到项目中。"
            "请在对应的脚本或场景（`.gd` / `.tscn`）中按项目现有音频管理方式接入播放调用。"
        )
    elif project.engine == "unity":
        engine_hint = "Unity"
        asset_note = (
            "以上新音效的音频文件及 `sound_set_config.json` 已同步到 Unity `Assets` 目录中（保留现有 `.meta` GUID）。"
            "请在对应的 C# 脚本或 Prefab/Scene 中通过 `AudioSource` / 项目现有音频管理器接入播放调用。"
        )
    else:
        engine_hint = "Unreal Engine"
        asset_note = (
            "以上新音效的源音频、映射配置及 `ssm_ue_import.py` 导入脚本已生成到项目音频源目录。"
            "请先在 UE 编辑器中运行 `ssm_ue_import.py` 生成/更新 `SoundWave` 资产，再在对应 C++ / 蓝图逻辑中接入播放调用。"
        )

    lines.append(f"请帮我在 {engine_hint} 项目中接入以下尚未在游戏代码里配置的新音效：")
    lines.append(f"- 项目路径：`{project.project_dir}`")
    if project.target_audio_dir:
        lines.append(f"- 音频目录：`{project.target_audio_dir}`")
    lines.append("")
    lines.append(f"### 待接入的新音效清单（共 {len(unconfigured_ids)} 个）")

    for sid in unconfigured_ids:
        meta = matrix.get_meta(sid)
        sel_ver = matrix.selections.get(sid, "未选")
        loop_str = "是 (Loop)" if meta.loop else "否 (单次)"
        scene_str = meta.scene or "（暂未填写，请结合项目上下文与音效 ID 命名判断触发时机）"
        extra = []
        if meta.category:
            extra.append(f"分类: {meta.category}")
        if meta.volume is not None:
            extra.append(f"建议音量: {meta.volume:g}")
        if meta.description:
            extra.append(f"说明: {meta.description}")
        extra_str = f" | {'；'.join(extra)}" if extra else ""
        lines.append(f"- `{sid}`（已选版本: {sel_ver} | 循环: {loop_str} | 使用场景: {scene_str}{extra_str}）")

    lines.append("")
    lines.append("### 要求")
    lines.append(f"1. {asset_note}")
    lines.append("2. 严格遵循每个音效的「循环 (Loop)」与「使用场景」设置，不要遗漏。")
    lines.append("3. 接入完成后列出每个音效实际修改的文件路径和触发位置。")
    return "\n".join(lines)


def build_rework_requests_guide(matrix: SoundMatrix) -> str:
    """Generate a standalone SFX rework/reset request list from per-sound revision notes.

    Intentionally kept separate from new-sound game-wiring prompts so users do not accidentally
    regenerate extra assets if they forget to clear old notes.
    """
    noted_ids = [sid for sid in matrix.sound_ids if matrix.notes.get(sid, "").strip()]
    if not noted_ids:
        return ""

    lines: List[str] = [
        f"请帮我重新制作/生成以下 {len(noted_ids)} 个音效的新版本素材（当前已有版本均不合适）：",
        f"- 音频素材根目录：`{matrix.root_dir}`",
        "",
        "### 音效重置 / 重做需求表",
    ]
    for sid in noted_ids:
        meta = matrix.get_meta(sid)
        note = matrix.notes[sid].strip().replace("\r\n", "\n")
        existing_vers = [v.key for v in matrix.versions if matrix.get_file(sid, v.key) is not None]
        ver_str = ", ".join(existing_vers) if existing_vers else "无"
        loop_str = "是 (Loop)" if meta.loop else "否 (单次)"
        scene_str = meta.scene or "（未填写使用场景）"
        lines.append(f"- `{sid}`")
        lines.append(f"  - 已有版本: {ver_str} | 是否循环: {loop_str} | 使用场景: {scene_str}")
        if meta.description:
            lines.append(f"  - 原描述: {meta.description}")
        lines.append(f"  - **修改/重做需求**: {note}")

    lines.append("")
    lines.append("### 交付要求")
    lines.append("1. 请按 SoundGrid 规范将新生成的音效放入新的版本子文件夹（如新建下一版本号目录），文件名保持与音效 ID 一致。")
    lines.append("2. 生成完成后，主动更新素材根目录的 `sound_manifest.json` 描述信息。")
    return "\n".join(lines)


INVALID_DIR_CHARS = set('/\\:*?"<>|')


def merge_sound_versions(
    matrix: SoundMatrix,
    target_version_name: str,
    keep_versions: Set[str],
) -> Tuple[int, List[str], List[str]]:
    """Merge all currently selected audio files into one version folder, keeping checked versions
    and deleting all remaining unchecked version folders safely (copy-first, then delete & rename).

    Returns (merged_file_count, kept_version_names, deleted_version_names).
    """
    target_name = target_version_name.strip()
    if not target_name or target_name.startswith(".") or any(ch in INVALID_DIR_CHARS for ch in target_name):
        raise ValueError("目标版本名不合法（不能为空、不能以点开头或包含路径特殊字符）。")

    if target_name in keep_versions:
        raise ValueError(f"目标版本名「{target_name}」与勾选保留的版本重名，请换一个名称或取消保留该版本。")

    selected_items: List[Tuple[str, Path]] = []
    for sid in matrix.sound_ids:
        fpath = matrix.get_selected_file(sid)
        if fpath is not None and fpath.is_file():
            selected_items.append((sid, fpath))

    if not selected_items:
        raise ValueError("当前没有已选中的音效素材可供合并。")

    root = matrix.root_dir
    tmp_dir = root / f".ssm_merge_tmp_{uuid.uuid4().hex[:8]}"
    tmp_dir.mkdir(parents=True, exist_ok=False)

    try:
        # Step 1: Copy all selected files into temporary staging directory first (non-destructive)
        for sid, src in selected_items:
            dst = tmp_dir / f"{sid}{src.suffix.lower()}"
            shutil.copy2(src, dst)

        # Step 2: Delete unchecked version folders
        kept_names: List[str] = []
        deleted_names: List[str] = []
        for ver in matrix.versions:
            if ver.key in keep_versions:
                kept_names.append(ver.key)
                continue
            # Only delete actual version subdirectories (never delete root itself)
            if ver.folder.resolve() != root.resolve() and ver.folder.is_dir():
                shutil.rmtree(ver.folder)
                deleted_names.append(ver.key)

        # Step 3: Move staging dir into final target version name
        final_dir = root / target_name
        if final_dir.exists():
            shutil.rmtree(final_dir)
        tmp_dir.rename(final_dir)

        # Step 4: Update selections in memory so caller/save_selections points to merged version
        for sid, _src in selected_items:
            matrix.selections[sid] = target_name

        return len(selected_items), kept_names, deleted_names
    except Exception:
        if tmp_dir.is_dir():
            shutil.rmtree(tmp_dir, ignore_errors=True)
        raise
