<div align="center">

# SoundGrid

**跨平台游戏音频版本对比矩阵与增量引擎自动配置工具 — 专为 AI 辅助独立游戏音频工作流打造。**

[English](README.md) | [简体中文](README_zh.md)

[![Python](https://img.shields.io/badge/Python-3.9%2B-blue.svg)](#快速开始)
[![Platform](https://img.shields.io/badge/Platform-Windows%20%7C%20macOS-lightgrey.svg)](#快速开始)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

<img src="docs/preview.svg" alt="SoundGrid 界面预览" width="820"/>

</div>

---

## 为什么选择 SoundGrid？

| 常见痛点 | SoundGrid 解决方案 |
|---|---|
| `v0` / `v1` / `v2` 多版本音效来回试听对比效率低 | **冻结行列矩阵**：左侧固定音效 ID，顶部固定版本号，右侧固定修改注释 |
| 每次配置全量覆盖导致引擎重复导入、耗时且污染 Git | **增量变更检测**：综合比对 SHA-256、大小、修改/创建时间与版本快照，仅更新变化项 |
| 素材库新增了音效但游戏代码里还没写调用 | **未接入音效检测**：自动标出游戏代码未引用的 ID，并生成一键复制给 AI 的接入指引 |
| 音效重做需求与新音效接入混在一起容易出错 | **独立修改注释栏**：支持行内秒清 `×` 与防误删复原 `↶`，独立生成重置需求表 |

---

## 支持的游戏引擎

| 引擎 | 自动识别标志 | 增量同步行为 |
|---|---|---|
| **GameMaker Studio 2** | `*.yyp` 或 `sounds/` | 更新/新建 `.yy`（写入 `duration`、`sampleRate`、`volume`），自动备份并注册 `.yyp` |
| **Godot (3 & 4)** | `project.godot` 或音频目录 | 原地替换/新增音频，自动同步 `.import` 循环设置，输出 `sound_set_config.json` |
| **Unity** | `Assets/` + `ProjectSettings/` | 原地替换并**保留 `.meta` GUID** 不破坏场景引用，输出 `sound_set_config.json` |
| **Unreal Engine (4 & 5)** | `*.uproject` 或音频源目录 | 增量同步源音频并生成 UE 原生 Python 导入脚本 `ssm_ue_import.py` |

---

## 核心操作速查

| 操作 | 效果 |
|---|---|
| **左键单击单元格** | 试听并选用该版本（未选过的音效默认自动使用最新版） |
| **右键单击单元格 / ID / 列头** | 右键菜单：仅试听、选用并试听、在资源管理器/Finder 打开对应版本文件夹 |
| **鼠标悬停左侧音效 ID** | 浮动展示使用场景、是否 Loop、分类与描述（来自 `sound_manifest.json`） |
| **点击右侧 `修改注释` 栏** | 在鼠标位置弹出多行输入框；行内 `×` 免确认秒清，`↶` 一键复原误删 |
| **点击 `合并版本`** | 将当前已选音效合并到一个目录，保留勾选的其他版本并删除其余版本（含二次确认） |
| **点击 `语言` / `F5`** | 支持 **14 种语言**（首次自动适配系统语言，默认英语）/ 热刷新目录 |

---

## 快速开始

零强制第三方依赖（基于 Python 3.9+ 标准库与 `tkinter`）：

```bash
git clone https://github.com/<your-username>/SoundGrid.git
cd SoundGrid
python main.py
```

> **格式说明**：Windows / macOS 原生支持 `.wav` 与 `.mp3`；`.ogg` 通过内置 `miniaudio` 解码（缺失时软件内弹窗支持一键自动安装）或 `ffplay` 播放。

## AI 协作规范

将 [`AI_GUIDE.md`](AI_GUIDE.md) 提供给你的 AI 助手（Codex / Claude / Cursor / Antigravity），即可让 AI 在生成新版本音效时主动按规范分目录并同步更新 `sound_manifest.json`。
