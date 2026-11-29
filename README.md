<div align="center">

# SoundGrid

**A cross-platform game audio version matrix, audition tool & incremental engine auto-configurator for AI-assisted workflows.**

[English](README.md) | [简体中文](README_zh.md)

[![Python](https://img.shields.io/badge/Python-3.9%2B-blue.svg)](#quick-start)
[![Platform](https://img.shields.io/badge/Platform-Windows%20%7C%20macOS-lightgrey.svg)](#quick-start)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

<img src="docs/preview.svg" alt="SoundGrid Preview" width="820"/>

</div>

---

## Why SoundGrid?

| Pain Point | SoundGrid Solution |
|---|---|
| Comparing dozens of AI/SFX iterations across `v0`, `v1`, `v2` folders | **Frozen 2D Matrix**: Sound IDs pinned left, versions pinned top, Notes pinned right |
| Overwriting unchanged files triggers full engine re-imports | **Incremental Diff**: Checks SHA-256, file size, `mtime`/`ctime`, and version snapshots |
| New SFX added to folders aren't wired into game code yet | **Unused Sound Detector**: Flags unreferenced IDs and generates a copy-ready AI prompt |
| Re-making bad SFX mixes up with new-sound wiring requests | **Inline Revision Notes**: Quick clear (`×`) / undo (`↶`) + standalone Rework Request List |

---

## Supported Game Engines

| Engine | Auto-Detection | Incremental Sync Behavior |
|---|---|---|
| **GameMaker Studio 2** | `*.yyp` or `sounds/` | Updates/creates `.yy` (`duration`, `sampleRate`, `volume`), backs up & registers `.yyp` |
| **Godot (3 & 4)** | `project.godot` or audio dir | Replaces/adds audio, syncs `.import` loop flags, exports `sound_set_config.json` |
| **Unity** | `Assets/` + `ProjectSettings/` | Replaces audio in-place while **preserving `.meta` GUIDs**, exports `sound_set_config.json` |
| **Unreal Engine (4 & 5)** | `*.uproject` or source dir | Syncs source audio + generates native UE Python batch importer `ssm_ue_import.py` |

---

## Key Controls

| Action | Result |
|---|---|
| **Left-click cell** | Audition & select that version (unselected IDs default to latest version) |
| **Right-click cell / ID / header** | Context menu: Play only, Select & play, Open version folder |
| **Hover Sound ID** | View usage scene, loop flag, category, and description (`sound_manifest.json`) |
| **Click right `Notes` column** | Add/edit revision notes at pointer; inline `×` clears instantly, `↶` restores |
| **Click `Merge`** | Combine selected sounds into one version folder, keep checked ones, delete rest |
| **Click `Lang` / `F5`** | Switch **14 languages** (auto-detects OS, defaults to English) / Refresh folder |

---

## Quick Start

Zero mandatory third-party dependencies (uses Python 3.9+ standard library & `tkinter`):

```bash
git clone https://github.com/<your-username>/SoundGrid.git
cd SoundGrid
python main.py
```

> **Audio Format Support**: Native `.wav` & `.mp3` on Windows/macOS. For `.ogg`, SoundGrid uses built-in `miniaudio` decoding (auto-prompts one-click install if missing) or `ffplay`.

## AI Workflow Rule

Share [`AI_GUIDE.md`](AI_GUIDE.md) with your AI assistant (Codex / Claude / Cursor / Antigravity) so it automatically organizes version folders and updates `sound_manifest.json` whenever new SFX versions are generated.
