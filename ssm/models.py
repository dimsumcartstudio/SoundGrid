from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional


SUPPORTED_AUDIO_EXTS = (".wav", ".ogg", ".mp3", ".flac", ".aiff", ".m4a")


@dataclass
class SoundMeta:
    """Metadata describing a sound ID, typically authored with AI assistance."""

    sound_id: str
    scene: str = ""
    loop: bool = False
    category: str = ""
    description: str = ""
    volume: Optional[float] = None
    godot_path: str = ""
    gms2_name: str = ""
    unity_path: str = ""
    unreal_path: str = ""

    def format_tooltip(self) -> str:
        lines = [f"ID: {self.sound_id}"]
        if self.scene:
            lines.append(f"使用场景: {self.scene}")
        else:
            lines.append("使用场景: (未配置，建议配合 AI 补充)")
        lines.append(f"是否 Loop: {'是 (循环)' if self.loop else '否 (单次)'}")
        if self.category:
            lines.append(f"分类: {self.category}")
        if self.volume is not None:
            lines.append(f"建议音量: {self.volume:.2f}")
        if self.description:
            lines.append(f"说明: {self.description}")
        return "\n".join(lines)


@dataclass
class VersionInfo:
    """Represents one version folder (e.g. v0, v1, v2)."""

    key: str
    label: str
    folder: Path


@dataclass
class SoundMatrix:
    """2D matrix of sound_id -> version_key -> audio file path."""

    root_dir: Path
    versions: List[VersionInfo] = field(default_factory=list)
    sound_ids: List[str] = field(default_factory=list)
    # files[sound_id][version_key] = Path
    files: Dict[str, Dict[str, Path]] = field(default_factory=dict)
    # metadata[sound_id] = SoundMeta
    metadata: Dict[str, SoundMeta] = field(default_factory=dict)
    # selections[sound_id] = selected version_key
    selections: Dict[str, str] = field(default_factory=dict)
    # notes[sound_id] = user revision/rework note
    notes: Dict[str, str] = field(default_factory=dict)
    manifest_path: Optional[Path] = None
    # Optional engine hints from sound_manifest.json
    project_config: Dict[str, object] = field(default_factory=dict)

    def get_file(self, sound_id: str, version_key: str) -> Optional[Path]:
        return self.files.get(sound_id, {}).get(version_key)

    def get_meta(self, sound_id: str) -> SoundMeta:
        return self.metadata.get(sound_id, SoundMeta(sound_id=sound_id))

    def get_selected_file(self, sound_id: str) -> Optional[Path]:
        ver = self.selections.get(sound_id)
        if not ver:
            return None
        return self.get_file(sound_id, ver)

    def selected_count(self) -> int:
        count = 0
        for sid, ver in self.selections.items():
            if self.get_file(sid, ver) is not None:
                count += 1
        return count


@dataclass
class DetectedProject:
    """Detected or user-imported game engine project associated with the sound folder."""

    engine: str  # "gms2" | "godot" | "unity" | "unreal" | "unknown"
    project_dir: Path
    project_file: Optional[Path] = None
    display_name: str = ""
    target_audio_dir: Optional[Path] = None

    @property
    def label(self) -> str:
        name = self.display_name or self.project_dir.name
        if self.engine == "gms2":
            return f"GameMaker Studio 2 ({name})"
        if self.engine == "godot":
            return f"Godot ({name})"
        if self.engine == "unity":
            return f"Unity ({name})"
        if self.engine == "unreal":
            return f"Unreal Engine ({name})"
        return "未配置项目"


@dataclass
class ApplyPlanItem:
    """One planned file action when applying selected sound versions."""

    sound_id: str
    version_key: str
    source_file: Path
    target_file: Path
    action: str  # "update" | "create" | "skip"
    note: str = ""


@dataclass
class ApplyResult:
    """Execution summary after applying configuration to a game project."""

    engine: str
    project_dir: Path
    updated: int = 0
    created: int = 0
    skipped: int = 0
    errors: List[str] = field(default_factory=list)
    details: List[str] = field(default_factory=list)
    backup_path: Optional[Path] = None
