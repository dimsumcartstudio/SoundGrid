# SoundGrid — AI 配置规则手册 (`AI_GUIDE.md`)

> 本文件面向协助开发者整理音效与配置项目的 **AI 助手**（Codex / Claude / Antigravity / Cursor 等）。  
> 当用户要求你「按 SoundGrid 规范整理音频素材、生成描述或准备项目配置」时，请**严格遵守以下规则**。

---

## 1. 目录结构规范（如何分文件夹）

在音频素材根目录（用户在 SoundGrid 中打开的文件夹）下：

```text
<音频素材根目录>/
├── sound_manifest.json        # 音效元数据与项目配置（强烈建议由 AI 生成并维护）
├── v0/                        # 版本文件夹（简短命名）
│   ├── sdUiClick.wav
│   ├── sdBattleStart.wav
│   └── bgmMain.ogg
├── v1/                        # 另一套版本（缺失的音效无需放文件，表格会自动留空）
│   ├── sdUiClick.wav
│   └── bgmMain.ogg
└── v2/                        # 更多版本...
    └── sdUiClick.wav
```

### 版本文件夹命名规则
1. **每个子文件夹代表一个版本**，软件会自动扫描所有包含音频文件的子目录，并按自然顺序（`v0`, `v1`, `v2`, ..., `v10`）横向排列。
2. **版本名尽量简短**（推荐 2~6 字符，如 `v0`, `v1`, `v2`, `8bit`, `wood`），避免占用过多表头宽度，方便用户一次同屏对比更多版本。
3. 若原有文件夹名称较长（例如 `新版_木铜纸符_v2`），可在 `sound_manifest.json` 的 `version_labels` 中为其指定简短显示名（如 `"新版_木铜纸符_v2": "v2"`），无需强行重命名原目录。
4. 以下目录名会被自动忽略：以 `.` 开头的隐藏目录、`backup`、`backups`、`_backup`、`__pycache__`。

---

## 2. 音频文件与音效 ID 命名规则

1. **文件名（不含扩展名）= 音效 ID**。  
   例如 `v0/sdUiClick.wav` 和 `v1/sdUiClick.ogg` 会被自动识别为同一个音效 ID `sdUiClick` 的两个版本。
2. **支持格式**：`.wav`、`.ogg`、`.mp3`、`.flac`、`.aiff`、`.m4a`。  
   - **GameMaker Studio 2 推荐**：短音效用 `.wav`，长音乐可用 `.ogg`。
   - **Godot 推荐**：短音效用 `.wav`，循环 BGM / 长环境音用 `.ogg`。
3. **ID 命名约定**：
   - 仅使用英文字母、数字和下划线（如 `sdUiClick`、`sfx_coin_pickup`、`bgm_menu`），**避免中文与空格**，以便直接对应 GMS2 资源名与 Godot 资源路径。
   - **GMS2 项目**：建议音效 ID 直接与 GMS2 中的 Sound 资源名（`sounds/<ID>/<ID>.yy`）保持一致；若不一致，可在 `sound_manifest.json` 中通过 `gms2_name` 映射。
4. **版本缺失处理**：某个音效在某版本中没有制作时，**不要放空文件或占位文件**，直接留空即可，软件表格对应单元格会自动显示为空白。

---

## 3. `sound_manifest.json` 完整格式规范

在音频素材根目录创建 UTF-8 编码的 `sound_manifest.json`。  
当用户在软件中将鼠标悬停在左侧「音效 ID」栏时，软件会读取此文件并展示每个音效的描述词（使用场景、是否 Loop 等）。

### 标准结构模板

```json
{
  "version_labels": {
    "v0": "v0",
    "v1": "v1",
    "新版_木铜纸符_v2": "木铜v2"
  },
  "project": {
    "engine": "gms2",
    "project_dir": "../TetrisHero",
    "godot_target_dir": "audio/sfx",
    "godot_config_path": "audio/sound_set_config.json"
  },
  "sounds": {
    "sdUiClick": {
      "scene": "点击常规菜单按钮、确认弹窗时触发",
      "loop": false,
      "category": "UI",
      "volume": 0.9,
      "description": "清脆短促的木质/玉石轻击声，避免高频刺耳"
    },
    "bgmBattle": {
      "scene": "主关卡战斗界面持续播放的背景音乐",
      "loop": true,
      "category": "BGM",
      "volume": 0.7,
      "description": "中速轻快节奏，需支持无缝循环",
      "godot_path": "res://audio/bgm/bgmBattle.ogg"
    }
  }
}
```

### 字段说明

#### 顶层字段
| 字段 | 必填 | 说明 |
|---|---|---|
| `version_labels` | 否 | `{ "真实文件夹名": "简短表头名" }`，用于在表格顶栏显示简洁版本号 |
| `project` | 否 | 目标项目配置提示（不填时软件也会自动向上和同级扫描检测） |
| `sounds` | **是** | 音效 ID 到描述对象的字典（key 为音效 ID） |

#### `project` 字段（可选）
| 字段 | 说明 |
|---|---|
| `engine` | `"gms2"` 或 `"godot"`，存在多个项目时用于指定优先目标 |
| `project_dir` | 项目根目录路径（支持相对当前音频素材根目录的相对路径，如 `"../MyGame"`） |
| `godot_target_dir` | Godot 新增音效的默认导入目录（默认 `"audio/sfx"`） |
| `godot_config_path` | Godot 自动生成的音频映射表输出路径（默认 `"audio/sound_set_config.json"`） |

#### `sounds.<sound_id>` 字段
| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `scene` | string | **是** | **音效使用场景**（玩家什么时候、在哪个界面/动作触发该音效） |
| `loop` | boolean | **是** | **是否循环播放**（`true` = 循环 / `false` = 单次触发；Godot 自动配置会据此同步 `.import` 循环设置） |
| `category` | string | 推荐 | 分类，如 `"UI"`、`"SFX"`、`"BGM"`、`"Ambient"`、`"Combo"` |
| `description` | string | 推荐 | 音色风格、时长预期、听感要求等补充描述词 |
| `volume` | number | 否 | 建议默认音量 `0.0 ~ 1.0`（GMS2 自动配置会同步写入 `.yy` 的 `volume`） |
| `gms2_name` | string | 否 | 若 GMS2 中资源名与 `sound_id` 不同，可在此显式映射 |
| `godot_path` | string | 否 | 指定该音效在 Godot 项目中的固定目标路径（如 `"res://audio/bgm/bgmMain.ogg"`） |

---

## 4. 自动配置引擎适配规则

### GameMaker Studio 2 (GMS2)
- **自动检测**：识别目录中的 `*.yyp` 文件。
- **已有音效**：定位 `<project_dir>/sounds/<gms2_name>/<gms2_name>.yy`，替换音频文件，自动更新 `.yy` 中的 `soundFile`、`duration`、`sampleRate`（以及 manifest 指定的 `volume`），保留原有 `audioGroupId`、`parent`、`compression` 等设置。
- **新增音效**：自动创建 `sounds/<gms2_name>/` 目录与标准 v2 `.yy` 文件，**先备份 `.yyp` 为 `.yyp.ssm.bak`**，再安全注册到 `.yyp` 的 `resources` 列表。
- **注意**：配置完成后，若 GMS2 IDE 已打开，请重新加载项目或重新打开工程以确保刷新缓存。

### Godot (Godot 3 / Godot 4)
- **自动检测**：识别目录中的 `project.godot` 文件。
- **路径决策优先级**：
  1. `sounds.<id>.godot_path` 显式指定路径；
  2. 项目中已存在的同名音频文件（原地替换，不破坏现有引用）；
  3. 回退到 `project.godot_target_dir`（默认 `audio/sfx/`）。
- **Loop 自动同步**：若目标音频已有 `.import` 文件，自动按 `loop` 字段更新 `edit/loop_mode`（Godot 4 WAV）/ `edit/loop`（Godot 3 WAV）/ `loop`（OGG/MP3）。
- **配置清单导出**：自动生成 `res://audio/sound_set_config.json`，包含每个音效 ID 对应的 `path`、`loop`、`volume`、`version`，便于 Godot 代码统一加载。

### Unity
- **自动检测**：识别同时包含 `Assets/` 与 `ProjectSettings/` 的项目根目录（或 `Assets/` 下的音频子目录）。
- **无损保留 GUID**：原地替换已有同名音频时不破坏 `.meta` 文件（扩展名变更时自动迁移 `.meta`），确保 Scene / Prefab 引用不断裂。
- **配置清单导出**：生成 `sound_set_config.json`，记录 `asset_path`、`loop`、`volume`、`scene`、`version`。

### Unreal Engine (UE4 / UE5)
- **自动检测**：识别包含 `*.uproject` 的项目根目录（或项目内的音频源目录如 `AudioSource/`、`Content/Audio/`）。
- **源音频增量同步 + 原生 Python 导入脚本**：不直接篡改二进制 `.uasset`，而是将选定版本增量同步到项目音频源目录，并自动生成 UE 编辑器原生 Python 导入脚本 `ssm_ue_import.py`（利用 `unreal.AssetImportTask` 批量导入/覆盖 `SoundWave` 并同步 `looping` 与 `volume` 属性）。
- **UE 内一键执行**：在 Unreal Editor 的 Output Log 执行 `py "<音频源目录>/ssm_ue_import.py"` 即可完成资产导入与保存。

---

## 5. 给 AI 助手的标准执行步骤

当你帮用户配置 SoundGrid 素材目录，或**生成新的音效版本**时，请严格按以下顺序操作：
1. **盘点项目现有音效**：读取用户游戏项目中的音效调用代码或已有音频列表，确定所有标准 `sound_id`。
2. **整理版本目录**：按 `v0`, `v1`, `v2` 等简短命名分好版本文件夹，把同一音效的不同版本重命名为相同的 `<sound_id>.<ext>` 放入对应版本目录。
3. **生成并持续更新 `sound_manifest.json`（重要）**：
   - 为每一个 `sound_id` 准确填写 `scene`（使用场景）、`loop`（是否循环）、`category`、`description`，并在 `project` 中填入检测到的引擎与相对路径。
   - **每次生成新的 SFX / BGM 版本，或新增/调整任何音效文件时，必须主动同步更新素材文件夹下的 `sound_manifest.json`**（补充新音效条目、更新 `version_labels`、修订变动音效的 `scene`/`loop`/`description`），方便 SoundGrid 及时更新展示信息。
4. **交付给用户试听**：告知用户打开 **SoundGrid**，加载该素材目录，悬停 ID 核对场景，点击表格试听并选定各音效版本，最后点击右下角「自动配置到项目」一键生效。
