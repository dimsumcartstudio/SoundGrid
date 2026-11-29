from __future__ import annotations

import json
import struct
import tempfile
import unittest
import wave
from pathlib import Path

from unittest import mock

from ssm.audio_player import MISSING_OGG_DECODER_CODE, AudioPlayer
from ssm.engine_applier import (
    apply_sound_set,
    build_ai_integration_guide,
    build_apply_plan,
    build_rework_requests_guide,
    merge_sound_versions,
)
from ssm.i18n import SUPPORTED_LANGUAGES, Translator, normalize_lang_code
from ssm.engine_detector import (
    detect_projects,
    find_unconfigured_sounds,
    validate_gms2_path,
    validate_godot_path,
    validate_unity_path,
    validate_unreal_path,
)
from ssm.scanner import save_selections, scan_sound_folder


def _write_dummy_wav(path: Path, duration_sec: float = 0.25, sample_rate: int = 44100) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    n_frames = int(duration_sec * sample_rate)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(struct.pack("<h", 0) * n_frames)


class SoundSetMasterCoreTests(unittest.TestCase):
    def test_scan_matrix_missing_versions_and_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "audio_pack"
            _write_dummy_wav(root / "v0" / "sdClick.wav")
            _write_dummy_wav(root / "v0" / "bgmMain.wav")
            _write_dummy_wav(root / "v1" / "sdClick.wav")
            # bgmMain intentionally missing in v1

            manifest = {
                "version_labels": {"v0": "v0", "v1": "v1"},
                "sounds": {
                    "sdClick": {"scene": "按钮点击", "loop": False, "category": "UI"},
                    "bgmMain": {"scene": "主界面音乐", "loop": True, "category": "BGM", "volume": 0.75},
                },
            }
            (root / "sound_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")

            matrix = scan_sound_folder(root)
            self.assertEqual([v.key for v in matrix.versions], ["v0", "v1"])
            self.assertEqual(matrix.sound_ids, ["bgmMain", "sdClick"])
            self.assertIsNotNone(matrix.get_file("sdClick", "v1"))
            self.assertIsNone(matrix.get_file("bgmMain", "v1"))
            self.assertTrue(matrix.get_meta("bgmMain").loop)
            self.assertIn("主界面音乐", matrix.get_meta("bgmMain").format_tooltip())

            # Unselected sounds default to their latest available version
            # sdClick exists in v0 and v1 -> defaults to v1; bgmMain exists only in v0 -> defaults to v0
            self.assertEqual(matrix.selections, {"sdClick": "v1", "bgmMain": "v0"})

            # Persist explicit user override
            matrix.selections["sdClick"] = "v0"
            save_selections(matrix)

            reloaded = scan_sound_folder(root)
            self.assertEqual(reloaded.selections, {"sdClick": "v0", "bgmMain": "v0"})

    def test_gms2_detect_and_apply(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            gms_dir = ws / "MyGame"
            (gms_dir / "sounds" / "sdClick").mkdir(parents=True)
            _write_dummy_wav(gms_dir / "sounds" / "sdClick" / "sdClick.wav", duration_sec=0.1)

            existing_yy = (
                "{\n"
                '  "$GMSound":"v2",\n'
                '  "%Name":"sdClick",\n'
                '  "duration":0.1,\n'
                '  "name":"sdClick",\n'
                '  "sampleRate":44100,\n'
                '  "soundFile":"sdClick.wav",\n'
                '  "volume":1.0,\n'
                "}"
            )
            (gms_dir / "sounds" / "sdClick" / "sdClick.yy").write_text(existing_yy, encoding="utf-8")

            yyp_content = (
                "{\n"
                '  "$GMProject":"v1",\n'
                '  "name":"MyGame",\n'
                '  "resources":[\n'
                '    {"id":{"name":"sdClick","path":"sounds/sdClick/sdClick.yy",},},\n'
                "  ],\n"
                "}\n"
            )
            (gms_dir / "MyGame.yyp").write_text(yyp_content, encoding="utf-8")

            audio_root = ws / "音效"
            _write_dummy_wav(audio_root / "v1" / "sdClick.wav", duration_sec=0.5, sample_rate=48000)
            _write_dummy_wav(audio_root / "v1" / "sdNewWin.wav", duration_sec=0.3, sample_rate=48000)

            matrix = scan_sound_folder(audio_root)
            matrix.selections["sdClick"] = "v1"
            matrix.selections["sdNewWin"] = "v1"

            projects = detect_projects(audio_root)
            self.assertTrue(any(p.engine == "gms2" and p.project_dir == gms_dir.resolve() for p in projects))
            gms_proj = next(p for p in projects if p.engine == "gms2")

            plan = build_apply_plan(matrix, gms_proj)
            self.assertEqual(len(plan), 2)

            res = apply_sound_set(matrix, gms_proj)
            self.assertEqual(res.updated, 1)
            self.assertEqual(res.created, 1)
            self.assertEqual(res.errors, [])
            self.assertIsNotNone(res.backup_path)
            self.assertTrue(res.backup_path.is_file())

            # Verify existing .yy updated duration & sampleRate
            upd_yy = (gms_dir / "sounds" / "sdClick" / "sdClick.yy").read_text(encoding="utf-8")
            self.assertIn('"sampleRate":48000', upd_yy)
            self.assertIn('"duration":0.5', upd_yy)

            # Verify new sound created & registered in .yyp
            self.assertTrue((gms_dir / "sounds" / "sdNewWin" / "sdNewWin.yy").is_file())
            self.assertTrue((gms_dir / "sounds" / "sdNewWin" / "sdNewWin.wav").is_file())
            yyp_after = (gms_dir / "MyGame.yyp").read_text(encoding="utf-8")
            self.assertIn("sounds/sdNewWin/sdNewWin.yy", yyp_after)

    def test_godot_detect_and_apply(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            gd_dir = ws / "GodotGame"
            (gd_dir / "audio" / "bgm").mkdir(parents=True)
            (gd_dir / "project.godot").write_text('[application]\nconfig/name="DemoGodot"\n', encoding="utf-8")
            _write_dummy_wav(gd_dir / "audio" / "bgm" / "bgmMain.wav", duration_sec=0.2)
            (gd_dir / "audio" / "bgm" / "bgmMain.wav.import").write_text(
                "[params]\nedit/loop_mode=0\n",
                encoding="utf-8",
            )

            audio_root = ws / "audio_versions"
            _write_dummy_wav(audio_root / "v0" / "bgmMain.wav", duration_sec=0.4)
            _write_dummy_wav(audio_root / "v0" / "sdJump.wav", duration_sec=0.15)
            manifest = {
                "sounds": {
                    "bgmMain": {"scene": "主背景音", "loop": True},
                    "sdJump": {"scene": "跳跃", "loop": False},
                }
            }
            (audio_root / "sound_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")

            matrix = scan_sound_folder(audio_root)
            matrix.selections["bgmMain"] = "v0"
            matrix.selections["sdJump"] = "v0"

            projects = detect_projects(audio_root)
            gd_proj = next(p for p in projects if p.engine == "godot")
            self.assertEqual(gd_proj.display_name, "DemoGodot")

            res = apply_sound_set(matrix, gd_proj)
            self.assertEqual(res.updated, 1)
            self.assertEqual(res.created, 1)
            self.assertEqual(res.errors, [])

            # Verify .import loop synced to 1
            imp_text = (gd_dir / "audio" / "bgm" / "bgmMain.wav.import").read_text(encoding="utf-8")
            self.assertIn("edit/loop_mode=1", imp_text)

            # Verify new audio placed in detected Godot audio dir and config JSON written
            self.assertTrue((gd_dir / "audio" / "sdJump.wav").is_file())
            cfg_json = json.loads((gd_dir / "audio" / "sound_set_config.json").read_text(encoding="utf-8"))
            self.assertTrue(cfg_json["sounds"]["bgmMain"]["loop"])
            self.assertFalse(cfg_json["sounds"]["sdJump"]["loop"])

    def test_validate_gms2_and_godot_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)

            # 1. GMS2 project missing sounds folder -> must error
            gms_bad = ws / "GmsNoSounds"
            gms_bad.mkdir()
            (gms_bad / "GmsNoSounds.yyp").write_text('{"resources":[]}', encoding="utf-8")
            proj, err = validate_gms2_path(gms_bad)
            self.assertIsNone(proj)
            self.assertIsNotNone(err)
            self.assertIn("sounds", err)

            # 2. GMS2 valid root & direct sounds folder selection
            (gms_bad / "sounds").mkdir()
            proj_root, err_root = validate_gms2_path(gms_bad)
            self.assertIsNone(err_root)
            self.assertIsNotNone(proj_root)
            self.assertEqual(proj_root.engine, "gms2")
            self.assertEqual(proj_root.target_audio_dir, (gms_bad / "sounds").resolve())

            proj_direct, err_direct = validate_gms2_path(gms_bad / "sounds")
            self.assertIsNone(err_direct)
            self.assertIsNotNone(proj_direct)
            self.assertEqual(proj_direct.project_dir, gms_bad.resolve())
            self.assertEqual(proj_direct.target_audio_dir, (gms_bad / "sounds").resolve())

            # 3. Godot project missing audio folder -> must error
            gd_bad = ws / "GodotNoAudio"
            gd_bad.mkdir()
            (gd_bad / "project.godot").write_text('[application]\nconfig/name="EmptyGD"\n', encoding="utf-8")
            gproj, gerr = validate_godot_path(gd_bad)
            self.assertIsNone(gproj)
            self.assertIsNotNone(gerr)

            # 4. Godot direct audio folder selection -> succeeds and targets that folder
            custom_audio = gd_bad / "custom_sfx"
            custom_audio.mkdir()
            gproj_dir, gerr_dir = validate_godot_path(custom_audio)
            self.assertIsNone(gerr_dir)
            self.assertIsNotNone(gproj_dir)
            self.assertEqual(gproj_dir.engine, "godot")
            self.assertEqual(gproj_dir.project_dir, gd_bad.resolve())
            self.assertEqual(gproj_dir.target_audio_dir, custom_audio.resolve())

            # 5. Apply to Godot using direct target_audio_dir writes into custom_sfx
            audio_root = ws / "pack"
            _write_dummy_wav(audio_root / "v0" / "sdHit.wav")
            matrix = scan_sound_folder(audio_root)
            matrix.selections["sdHit"] = "v0"
            res = apply_sound_set(matrix, gproj_dir)
            self.assertEqual(res.created, 1)
            self.assertTrue((custom_audio / "sdHit.wav").is_file())

    def test_ogg_missing_decoder_returns_prompt_code(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ogg_file = Path(tmp) / "test.ogg"
            ogg_file.write_bytes(b"OggS\x00\x02")
            player = AudioPlayer()
            with mock.patch("ssm.audio_player._has_miniaudio", return_value=False), mock.patch(
                "ssm.audio_player._find_ffplay", return_value=None
            ):
                err = player.play(ogg_file, ("test", "v0"))
                self.assertEqual(err, MISSING_OGG_DECODER_CODE)

    def test_ogg_uses_decode_bytes_for_unicode_paths(self) -> None:
        import array
        import sys
        import types

        with tempfile.TemporaryDirectory() as tmp:
            ogg_file = Path(tmp) / "中文路径" / "bgmBattle.ogg"
            ogg_file.parent.mkdir(parents=True)
            ogg_file.write_bytes(b"OggS_FAKE_BYTES")

            fake_decoded = types.SimpleNamespace(
                nchannels=1,
                sample_width=2,
                sample_rate=44100,
                samples=array.array("h", [0] * 100),
            )
            decode_mock = mock.Mock(return_value=fake_decoded)
            fake_miniaudio = types.SimpleNamespace(decode=decode_mock)

            player = AudioPlayer()
            with mock.patch.dict(sys.modules, {"miniaudio": fake_miniaudio}), mock.patch(
                "ssm.audio_player._has_miniaudio", return_value=True
            ), mock.patch.object(player, "_play_windows", return_value=None), mock.patch.object(
                player, "_play_macos", return_value=None
            ), mock.patch.object(player, "_play_unix", return_value=None):
                err = player.play(ogg_file, ("bgmBattle", "v3"))
                self.assertIsNone(err)
                decode_mock.assert_called_once_with(b"OggS_FAKE_BYTES")
            player.stop()

    def test_find_unconfigured_sounds_and_ai_guide(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            # GMS2 project with sdClick used in GML, sdBrandNew unused
            gms_dir = ws / "GmsProj"
            (gms_dir / "sounds" / "sdClick").mkdir(parents=True)
            (gms_dir / "scripts" / "ScrTest").mkdir(parents=True)
            (gms_dir / "GmsProj.yyp").write_text('{"resources":[]}', encoding="utf-8")
            (gms_dir / "scripts" / "ScrTest" / "ScrTest.gml").write_text(
                "function play_ui() { audio_play_sound(sdClick, 1, false); }\n",
                encoding="utf-8",
            )

            audio_root = ws / "audio"
            _write_dummy_wav(audio_root / "v0" / "sdClick.wav")
            _write_dummy_wav(audio_root / "v0" / "sdBrandNew.wav")
            manifest = {
                "sounds": {
                    "sdClick": {"scene": "按钮点击", "loop": False},
                    "sdBrandNew": {"scene": "通关宝箱开启", "loop": False, "category": "Reward"},
                }
            }
            (audio_root / "sound_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")

            matrix = scan_sound_folder(audio_root)
            proj, err = validate_gms2_path(gms_dir)
            self.assertIsNone(err)
            self.assertIsNotNone(proj)

            unconf = find_unconfigured_sounds(matrix, proj)
            self.assertEqual(unconf, {"sdBrandNew"})

            guide = build_ai_integration_guide(matrix, proj, sorted(unconf))
            self.assertIn("sdBrandNew", guide)
            self.assertIn("通关宝箱开启", guide)
            self.assertNotIn("sdClick", guide)

            # Once game script calls sdBrandNew, unconfigured set becomes empty
            (gms_dir / "scripts" / "ScrTest" / "ScrTest.gml").write_text(
                "audio_play_sound(sdClick, 1, false);\naudio_play_sound(sdBrandNew, 1, false);\n",
                encoding="utf-8",
            )
            self.assertEqual(find_unconfigured_sounds(matrix, proj), set())

    def test_incremental_apply_skips_unchanged_and_detects_mtime_and_edits(self) -> None:
        import os

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            gms_dir = ws / "GmsInc"
            (gms_dir / "sounds").mkdir(parents=True)
            (gms_dir / "GmsInc.yyp").write_text('{\n  "resources":[\n  ],\n}\n', encoding="utf-8")

            audio_root = ws / "audio"
            v0_click = audio_root / "v0" / "sdClick.wav"
            v0_pop = audio_root / "v0" / "sdPop.wav"
            _write_dummy_wav(v0_click, duration_sec=0.2)
            _write_dummy_wav(v0_pop, duration_sec=0.2)

            matrix = scan_sound_folder(audio_root)
            proj, err = validate_gms2_path(gms_dir)
            self.assertIsNone(err)
            self.assertIsNotNone(proj)

            # 1. First apply creates both
            res1 = apply_sound_set(matrix, proj)
            self.assertEqual((res1.created, res1.updated, res1.skipped), (2, 0, 0))

            # 2. Second apply with no changes skips both (does not overwrite)
            res2 = apply_sound_set(matrix, proj)
            self.assertEqual((res2.created, res2.updated, res2.skipped), (0, 0, 2))

            # 3. Touch mtime of sdClick without changing bytes -> must be detected as changed
            st = v0_click.stat()
            os.utime(v0_click, (st.st_atime, st.st_mtime + 10.0))
            plan_after_touch = {p.sound_id: p for p in build_apply_plan(matrix, proj)}
            self.assertEqual(plan_after_touch["sdClick"].action, "update")
            self.assertEqual(plan_after_touch["sdPop"].action, "skip")

            res3 = apply_sound_set(matrix, proj)
            self.assertEqual((res3.created, res3.updated, res3.skipped), (0, 1, 1))

            # 4. In-place tweak of sdPop audio content with identical byte size -> must be detected
            pop_bytes = bytearray(v0_pop.read_bytes())
            pop_bytes[-1] ^= 0x01
            v0_pop.write_bytes(bytes(pop_bytes))
            plan_after_tweak = {p.sound_id: p for p in build_apply_plan(matrix, proj)}
            self.assertEqual(plan_after_tweak["sdPop"].action, "update")
            self.assertEqual(plan_after_tweak["sdClick"].action, "skip")

            res4 = apply_sound_set(matrix, proj)
            self.assertEqual((res4.created, res4.updated, res4.skipped), (0, 1, 1))

    def test_unity_validate_incremental_apply_and_meta_preserve(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            unity_dir = ws / "MyUnityGame"
            (unity_dir / "ProjectSettings").mkdir(parents=True)
            (unity_dir / "Assets" / "Audio" / "SFX").mkdir(parents=True)
            (unity_dir / "Assets" / "Scripts").mkdir(parents=True)
            (unity_dir / "Assets" / "Scripts" / "AudioMgr.cs").write_text(
                'public class AudioMgr { string s = "sdClick"; }\n',
                encoding="utf-8",
            )
            old_audio = unity_dir / "Assets" / "Audio" / "SFX" / "sdClick.wav"
            _write_dummy_wav(old_audio, duration_sec=0.1)
            meta_file = unity_dir / "Assets" / "Audio" / "SFX" / "sdClick.wav.meta"
            meta_file.write_text("fileFormatVersion: 2\nguid: 1234567890abcdef\n", encoding="utf-8")

            audio_root = ws / "pack"
            _write_dummy_wav(audio_root / "v0" / "sdClick.wav", duration_sec=0.25)
            _write_dummy_wav(audio_root / "v0" / "sdNew.wav", duration_sec=0.2)

            proj, err = validate_unity_path(unity_dir)
            self.assertIsNone(err)
            self.assertIsNotNone(proj)
            self.assertEqual(proj.engine, "unity")

            matrix = scan_sound_folder(audio_root)
            unconf = find_unconfigured_sounds(matrix, proj)
            self.assertEqual(unconf, {"sdNew"})

            res = apply_sound_set(matrix, proj)
            self.assertEqual((res.updated, res.created, res.skipped), (1, 1, 0))
            self.assertEqual(res.errors, [])
            # .meta GUID preserved untouched
            self.assertIn("1234567890abcdef", meta_file.read_text(encoding="utf-8"))
            self.assertTrue((unity_dir / "Assets" / "Audio" / "SFX" / "sdNew.wav").is_file())
            self.assertTrue((unity_dir / "Assets" / "Audio" / "SFX" / "sound_set_config.json").is_file())

            # Second run skips both
            res2 = apply_sound_set(matrix, proj)
            self.assertEqual((res2.updated, res2.created, res2.skipped), (0, 0, 2))

    def test_revision_notes_persistence_and_standalone_rework_guide(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "pack"
            _write_dummy_wav(root / "v0" / "sdClick.wav")
            _write_dummy_wav(root / "v0" / "sdBoom.wav")

            matrix = scan_sound_folder(root)
            self.assertEqual(build_rework_requests_guide(matrix), "")

            matrix.notes["sdBoom"] = "低频不够震撼，需要增加金属回响和更强冲击感"
            save_selections(matrix)

            reloaded = scan_sound_folder(root)
            self.assertEqual(reloaded.notes, {"sdBoom": "低频不够震撼，需要增加金属回响和更强冲击感"})

            guide = build_rework_requests_guide(reloaded)
            self.assertIn("sdBoom", guide)
            self.assertIn("低频不够震撼", guide)
            self.assertNotIn("sdClick", guide)

            # Clear all notes
            reloaded.notes.clear()
            save_selections(reloaded)
            reloaded2 = scan_sound_folder(root)
            self.assertEqual(reloaded2.notes, {})
            self.assertEqual(build_rework_requests_guide(reloaded2), "")

    def test_i18n_14_languages_and_english_fallback(self) -> None:
        self.assertEqual(len(SUPPORTED_LANGUAGES), 14)
        self.assertEqual(normalize_lang_code("zh_CN.UTF-8"), "zh_CN")
        self.assertEqual(normalize_lang_code("zh-Hant-TW"), "zh_TW")
        self.assertEqual(normalize_lang_code("ja_JP"), "ja")
        self.assertEqual(normalize_lang_code("ko-KR"), "ko")
        self.assertEqual(normalize_lang_code("vi_VN"), "vi")
        self.assertEqual(normalize_lang_code("th_TH"), "th")
        self.assertEqual(normalize_lang_code("ar_SA"), "ar")
        self.assertEqual(normalize_lang_code("id_ID"), "id")
        self.assertEqual(normalize_lang_code("unknown_XX"), "en")

        for code, _label in SUPPORTED_LANGUAGES:
            tr = Translator(code)
            self.assertTrue(bool(tr.t("btn_apply")))
            self.assertTrue(bool(tr.t("col_notes")))

    def test_merge_sound_versions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "pack"
            _write_dummy_wav(root / "v0" / "sdClick.wav", duration_sec=0.1)
            _write_dummy_wav(root / "v0" / "sdJump.wav", duration_sec=0.15)
            _write_dummy_wav(root / "v1" / "sdClick.wav", duration_sec=0.25)
            _write_dummy_wav(root / "v2" / "sdJump.wav", duration_sec=0.35)

            matrix = scan_sound_folder(root)
            # Pick v1 for sdClick, v0 for sdJump
            matrix.selections["sdClick"] = "v1"
            matrix.selections["sdJump"] = "v0"
            matrix.notes["sdJump"] = "保留注释测试"

            # Merge into "v0" while keeping "v2", deleting old "v0" and "v1"
            merged_n, kept, deleted = merge_sound_versions(matrix, "v0", keep_versions={"v2"})
            save_selections(matrix)

            self.assertEqual(merged_n, 2)
            self.assertEqual(kept, ["v2"])
            self.assertEqual(set(deleted), {"v0", "v1"})
            self.assertTrue((root / "v0" / "sdClick.wav").is_file())
            self.assertTrue((root / "v0" / "sdJump.wav").is_file())
            self.assertTrue((root / "v2" / "sdJump.wav").is_file())
            self.assertFalse((root / "v1").exists())

            reloaded = scan_sound_folder(root)
            self.assertEqual([v.key for v in reloaded.versions], ["v0", "v2"])
            self.assertEqual(reloaded.selections, {"sdClick": "v0", "sdJump": "v0"})
            self.assertEqual(reloaded.notes, {"sdJump": "保留注释测试"})

            # Name collision with kept version must raise ValueError
            with self.assertRaises(ValueError):
                merge_sound_versions(reloaded, "v2", keep_versions={"v2"})

    def test_adaptive_schedule_rules(self) -> None:
        import importlib.util
        from datetime import datetime, timedelta, timezone

        spec = importlib.util.spec_from_file_location(
            "adaptive_schedule",
            Path(__file__).resolve().parent.parent / ".github" / "scripts" / "adaptive_schedule.py",
        )
        mod = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(mod)

        # 1. Single-digit star change -> interval x2 (30 -> 60)
        iv1, _ = mod.compute_next_interval(prev_stars=2, curr_stars=5, current_interval_days=30)
        self.assertEqual(iv1, 60)

        # 2. Star count jumps a digit (10 -> 100, digit_diff = 1) -> interval / 2 (60 -> 30)
        iv2, _ = mod.compute_next_interval(prev_stars=10, curr_stars=100, current_interval_days=60)
        self.assertEqual(iv2, 30)

        # 3. Same digit tier with >= 10 growth (120 -> 150) -> gradually recovers toward 30 (e.g. 60 -> 45)
        iv3, _ = mod.compute_next_interval(prev_stars=120, curr_stars=150, current_interval_days=60)
        self.assertEqual(iv3, 45)

        # 4. Not due yet -> should_run=False
        now = datetime(2026, 12, 1, 2, 0, tzinfo=timezone.utc)
        st = {
            "prev_stars": 5,
            "interval_days": 30,
            "next_check_at": (now + timedelta(days=10)).isoformat(),
        }
        res_skip = mod.evaluate_schedule(st, curr_stars=6, now_utc=now)
        self.assertFalse(res_skip["should_run"])

    def test_unreal_validate_incremental_apply_and_import_script(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            ue_dir = ws / "MyUEGame"
            (ue_dir / "AudioSource").mkdir(parents=True)
            (ue_dir / "Content" / "Audio").mkdir(parents=True)
            (ue_dir / "MyUEGame.uproject").write_text('{"FileVersion": 3}\n', encoding="utf-8")
            (ue_dir / "Content" / "Audio" / "sdClick.uasset").write_bytes(b"FAKE_UASSET")

            audio_root = ws / "pack"
            _write_dummy_wav(audio_root / "v0" / "sdClick.wav", duration_sec=0.2)
            _write_dummy_wav(audio_root / "v0" / "bgmLoop.wav", duration_sec=0.3)
            manifest = {
                "sounds": {
                    "sdClick": {"scene": "UI点击", "loop": False},
                    "bgmLoop": {"scene": "主场景循环", "loop": True, "volume": 0.8},
                }
            }
            (audio_root / "sound_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")

            proj, err = validate_unreal_path(ue_dir)
            self.assertIsNone(err)
            self.assertIsNotNone(proj)
            self.assertEqual(proj.engine, "unreal")

            matrix = scan_sound_folder(audio_root)
            self.assertEqual(find_unconfigured_sounds(matrix, proj), {"bgmLoop"})

            res = apply_sound_set(matrix, proj)
            self.assertEqual((res.created, res.updated, res.skipped), (2, 0, 0))
            self.assertEqual(res.errors, [])

            ue_script = ue_dir / "AudioSource" / "ssm_ue_import.py"
            self.assertTrue(ue_script.is_file())
            script_text = ue_script.read_text(encoding="utf-8")
            self.assertIn("unreal.AssetImportTask", script_text)
            self.assertIn("bgmLoop", script_text)

            # Second run skips both
            res2 = apply_sound_set(matrix, proj)
            self.assertEqual((res2.created, res2.updated, res2.skipped), (0, 0, 2))


if __name__ == "__main__":
    unittest.main()
