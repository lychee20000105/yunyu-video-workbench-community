from pathlib import Path
import shutil

from yunyu_shortvideo_factory.paths import TMP_DIR, VIDEO_LIBRARY_DIR, VOICE_DIR, ensure_dirs
from yunyu_shortvideo_factory.asr import build_audio_timeline
from yunyu_shortvideo_factory.tts import save_voice_profile, synthesize
from yunyu_shortvideo_factory.video import render_video, run_ffmpeg, scan_categories


def ensure_test_materials() -> None:
    ensure_dirs()
    source_specs = {
        "客户互动": "0x2d6cdf",
        "门店环境": "0x0f766e",
        "拍摄花絮": "0xb45309",
        "学习进修": "0x7c3aed",
        "县城街道": "0x475569",
    }
    for category, color in source_specs.items():
        target_dir = VIDEO_LIBRARY_DIR / category
        target_dir.mkdir(parents=True, exist_ok=True)
        for index in range(6):
            target = target_dir / f"verify_test_{index}.mp4"
            if target.exists():
                continue
            run_ffmpeg([
                "-f",
                "lavfi",
                "-i",
                f"color=c={color}:s=1080x1920:d=8:r=30",
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                str(target),
            ])


def cleanup_test_artifacts() -> None:
    shutil.rmtree(VOICE_DIR / "verify_voxcpm", ignore_errors=True)
    for target in VIDEO_LIBRARY_DIR.rglob("verify_test_*.mp4"):
        target.unlink(missing_ok=True)


def main() -> None:
    try:
        ensure_test_materials()
        script = (
            "16岁辍学，18岁创业，20岁在小城开了摄影工作室。"
            "我是小云，做跟拍和肖像写真。"
            "客户支持我，我更要外出学习进修，把更好的技术带回家乡。"
        )

        ref_audio = TMP_DIR / "verify_reference.wav"
        synthesize("This is a short reference voice for testing.", ref_audio, "windows", "")
        save_voice_profile("verify_voxcpm", ref_audio.read_bytes(), "reference.wav", "This is a short reference voice for testing.")

        cloned_audio = TMP_DIR / "verify_voxcpm.wav"
        synthesize(script, cloned_audio, "voxcpm", "verify_voxcpm")
        if cloned_audio.stat().st_size <= 1024:
            raise RuntimeError("VoxCPM2 output is too small; voice cloning likely failed.")

        mixed_audio = TMP_DIR / "verify_mix_voice.wav"
        shutil.copy2(cloned_audio, mixed_audio)
        timeline = build_audio_timeline(mixed_audio, script, "funasr_timestamp")
        meta = render_video(
            script,
            mixed_audio,
            title="云屿摄影验证",
            brand="云屿摄影",
            hook_duration=4.0,
            hook_clip_duration=0.5,
            body_clip_min_duration=1.2,
            body_clip_max_duration=2.2,
            timeline_segments=timeline.segments,
            timeline_source=timeline.source,
            timeline_message=timeline.message,
        )
        hook_segments = [segment for segment in meta["segments"] if segment["clip_type"] == "hook"]
        if not hook_segments:
            raise RuntimeError("Opening hook did not produce fast-cut clips.")
        if any((segment["end"] - segment["start"]) > 0.55 for segment in hook_segments):
            raise RuntimeError("Opening hook clips are too slow.")
        if hook_segments[-1]["end"] >= 4.0:
            raise RuntimeError("Opening hook used the cap as a fixed duration instead of the voice timeline.")
        if meta["timeline_source"] != "funasr_timestamp":
            raise RuntimeError(f"Full pipeline did not use FunASR timeline: {meta['timeline_message']}")
        if meta.get("category_source") not in {"keyword", "llm_local", "llm_api", "llm_local_fallback", "llm_api_fallback"}:
            raise RuntimeError("Full pipeline did not report a valid material category source.")
        subtitles = meta.get("subtitle_segments", [])
        if not subtitles or "把更好的技术带回家乡" not in subtitles[-1].get("text", ""):
            raise RuntimeError(f"Final subtitle sentence is missing: {subtitles}")
        studio_matches = [
            item for item in subtitles
            if "摄影工作室" in item.get("text", "") and any(term in item.get("category", "") for term in ("门店", "工作室", "内景", "环境", "空间"))
        ]
        if not studio_matches:
            raise RuntimeError(f"Studio sentence did not match studio/store material category: {subtitles}")
        if not Path(meta["output"]).name[:8].isdigit() or not meta.get("summary"):
            raise RuntimeError(f"Output filename or summary is not normalized: {meta['output']}")
        source_videos = meta.get("source_videos", [])
        if len(source_videos) != len(set(source_videos)):
            raise RuntimeError(f"Full pipeline reused video sources: {source_videos}")
        current_categories = scan_categories()
        if meta.get("available_categories") != sorted(current_categories.keys()):
            raise RuntimeError("Metadata available categories do not match the current material scan.")
        if meta.get("material_file_count") != sum(len(paths) for paths in current_categories.values()):
            raise RuntimeError("Metadata material file count does not match the current material scan.")
        if any(segment["category"] and segment["category"] not in meta["available_categories"] for segment in meta["segments"]):
            raise RuntimeError(f"Rendered segment used a category outside the available scan: {meta['segments']}")
        print("OK")
        print(meta["output"])
        print(meta["duration"])
        print([segment["category"] for segment in meta["segments"]])
        print(meta["timeline_source"])
        print(meta["category_source"])
    finally:
        cleanup_test_artifacts()


if __name__ == "__main__":
    main()
