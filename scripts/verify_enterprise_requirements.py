import re
import shutil

from yunyu_shortvideo_factory.asr import _segments_from_alignment, _script_chars
from yunyu_shortvideo_factory.app import _constrain_segments_to_current_categories
from yunyu_shortvideo_factory.llm import _guard_labels
from yunyu_shortvideo_factory.paths import VIDEO_LIBRARY_DIR
from yunyu_shortvideo_factory.video import (
    ScriptSegment,
    build_clip_plan,
    build_output_filename,
    make_ass,
    normalize_subtitle_segments,
    pick_category,
    scan_categories,
)


def test_opening_uses_voice_timeline() -> None:
    segments = [
        ScriptSegment("16岁辍学", 0.0, 0.8, "门店环境"),
        ScriptSegment("20岁开了300平摄影工作室", 0.8, 1.8, "门店环境"),
        ScriptSegment("后来才外出学习进修", 1.8, 4.9, "学习进修"),
        ScriptSegment("把技术带回家乡", 4.9, 7.0, "县城街道"),
    ]
    plan = build_clip_plan(
        segments,
        total_duration=7.0,
        hook_duration=4.0,
        hook_clip_duration=0.5,
        body_clip_min_duration=1.2,
        body_clip_max_duration=1.2,
        available_categories=["门店环境", "学习进修", "县城街道"],
    )
    hook_segments = [segment for segment in plan if segment.clip_type == "hook"]
    assert hook_segments, "opening hook segments missing"
    assert hook_segments[-1].end < 4.0, "opening used the fixed cap as a hard duration"
    assert all(segment.end - segment.start <= 0.51 for segment in hook_segments), "opening clips are not fast-cut"
    studio_hook = [segment for segment in hook_segments if segment.start >= 0.8]
    assert studio_hook and all(segment.category == "门店环境" for segment in studio_hook), studio_hook


def test_studio_text_prefers_studio_scene() -> None:
    clean_segments = [{"index": 0, "text": "20岁在小地方开了一个300平摄影工作室"}]
    categories = ["学习进修", "门店环境", "客户互动", "拍摄花絮", "县城街道"]
    guarded = _guard_labels(clean_segments, categories, {0: ["学习进修", "拍摄花絮"]})
    assert guarded[0][0] == "门店环境", guarded
    assert "学习进修" != guarded[0][0]


def test_self_intro_does_not_match_employee_scene() -> None:
    categories = ["老板员工出镜", "门店内景", "客户互动"]
    picked = pick_category("我是小云，做跟拍和肖像写真", categories)
    assert picked != "老板员工出镜", picked
    guarded = _guard_labels([{"index": 0, "text": "我是小云"}], ["老板员工出镜", "拍摄过程", "摄影师操作"], {0: ["老板员工出镜"]})
    assert guarded[0][0] != "老板员工出镜", guarded
    team = pick_category("今天介绍一下我们团队和员工", categories)
    assert team == "老板员工出镜", team


def test_incomplete_asr_keeps_final_script_sentence() -> None:
    script = "第一句开场。第二句工作室。第三句最后不能丢。"
    chars = _script_chars("第一句开场第二句工作室")
    aligned = [(i * 0.12, i * 0.12 + 0.1) for i in range(len(chars))]
    segments = _segments_from_alignment(script, chars, aligned, total_duration=5.0)
    texts = [segment.text for segment in segments]
    assert "第三句最后不能丢" in texts, texts
    subtitles = normalize_subtitle_segments(segments, 5.0)
    assert subtitles[-1].text == "第三句最后不能丢"
    assert abs(subtitles[-1].end - 5.0) < 0.01


def test_output_filename_summary_format() -> None:
    filename = build_output_filename("县城创业故事很长", "abcdef1234")
    assert re.match(r"^\d{8}_\d{6}_[0-9A-Za-z\u4e00-\u9fff]{1,6}_[0-9a-f]{6}\.mp4$", filename), filename
    summary = filename.split("_")[2]
    assert len(summary) <= 6


def test_single_watermark_and_subtitle_layout() -> None:
    ass = make_ass(
        [ScriptSegment("字幕尽量保持一排", 0, 2, "门店内景")],
        2.35,
        watermark_text="云屿摄影",
        watermark_position="top_right",
        subtitle_font_size=72,
        subtitle_margin_v=280,
    )
    assert "Style: Title" not in ass
    assert "Style: Brand" not in ass
    assert ass.count("云屿摄影") == 1
    assert "Style: Subtitle,Microsoft YaHei,72" in ass
    assert ",280,1" in ass
    assert r"\N" not in ass


def test_empty_material_folder_is_not_available_label() -> None:
    empty_dir = VIDEO_LIBRARY_DIR / "_verify_empty_category"
    try:
        empty_dir.mkdir(parents=True, exist_ok=True)
        categories = scan_categories()
        assert "_verify_empty_category" not in categories, categories
    finally:
        shutil.rmtree(empty_dir, ignore_errors=True)


def test_stale_segment_categories_are_constrained_to_current_scan() -> None:
    segments = [
        ScriptSegment("客户到店以后先沟通需求", 0, 2, "模型臆造分类", fallback_categories=["不存在", "门店内景"]),
        ScriptSegment("完全无关键词", 2, 4, "旧配置分类", fallback_categories=["也不存在"]),
    ]
    available = ["客户沟通", "门店内景"]
    _constrain_segments_to_current_categories(segments, available)
    for segment in segments:
        assert segment.category in available, segment
        assert all(category in available for category in segment.fallback_categories), segment


def main() -> None:
    test_opening_uses_voice_timeline()
    test_studio_text_prefers_studio_scene()
    test_self_intro_does_not_match_employee_scene()
    test_incomplete_asr_keeps_final_script_sentence()
    test_output_filename_summary_format()
    test_single_watermark_and_subtitle_layout()
    test_empty_material_folder_is_not_available_label()
    test_stale_segment_categories_are_constrained_to_current_scan()
    print("OK")


if __name__ == "__main__":
    main()
