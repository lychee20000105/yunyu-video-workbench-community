"""Regression checks for the short-video factory (subtitle QA, matching, drafts)."""

from __future__ import annotations

import json
import os
import shutil
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("YUNYU_LIBRARY_ROOT", str(Path(tempfile.mkdtemp(prefix="yunyu-sv-verify-"))))

from yunyu_shortvideo_factory.audio_effects import match_effects, scan_sound_effects
from yunyu_shortvideo_factory.jianying import build_draft, zip_draft
from yunyu_shortvideo_factory.material_match import plan_material_matches
from yunyu_shortvideo_factory.rough_cut import plan_rough_cut
from yunyu_shortvideo_factory.subtitles import plan_from_lines, plan_subtitles, assign_timeline, source_coverage, to_ass, to_srt

SAMPLE = (
    "很多人第一次来小城拍婚礼，最担心的不是价格，而是当天流程会不会乱。"
    "我们从早上接亲开始跟拍，一直记录到晚宴结束，中途不会打断你们，"
    "也不会让你们反复摆拍，成片会在七个工作日内交付。"
)


def check_subtitles() -> dict:
    plan = plan_subtitles(SAMPLE, min_chars=5, max_chars=15)
    assert plan.lines, "no subtitle lines"
    assert plan.coverage == 1.0, f"coverage {plan.coverage}"
    assert all(len(line.text) <= 18 for line in plan.lines)
    assert set(plan.style_counts) & {"01", "02", "03"}
    assign_timeline(plan, 36.0)
    assert abs(plan.lines[-1].end - 36.0) < 0.01
    srt = to_srt(plan)
    ass = to_ass(plan, font_size=68)
    assert " --> " in srt and "[Events]" in ass
    rewritten = plan_from_lines(SAMPLE, ["完全不同的文案", "第二行"])
    assert rewritten.coverage < 0.5, f"rewrite not detected: {rewritten.coverage}"
    assert rewritten.warnings
    return {"lines": len(plan.lines), "styles": plan.style_counts, "coverage": plan.coverage}


def check_materials() -> dict:
    categories = {
        "婚礼跟拍": ["C:/lib/wedding/a.mp4", "C:/lib/wedding/b.mp4"],
        "门店环境": ["C:/lib/store/a.mp4"],
        "团队出镜": ["C:/lib/team/a.mp4"],
    }
    result = plan_material_matches(["我们从早上接亲开始跟拍，一直记录到晚宴结束。"], categories)
    assert result["matches"][0]["category"] == "婚礼跟拍"
    assert result["matches"][0]["files"]
    return {"matched": len(result["matches"])}


def check_rough_cut() -> dict:
    segments = [
        {"text": "大家好，今天带大家看一下我们的工作室。", "start": 0.0, "end": 2.5},
        {"text": "嗯。", "start": 2.6, "end": 3.0},
        {"text": "我们从早上接亲开始跟拍。", "start": 3.2, "end": 6.0},
    ]
    plan = plan_rough_cut(segments, duration=6.0)
    assert plan["deleted_count"] == 1
    assert plan["kept_count"] == 2
    assert plan["subtitles"]
    assert plan["retained_seconds"] < plan["duration"]
    words = plan.get("words", [])
    assert words, "no word timeline"
    deleted = next((word["index"] for word in words if word["text"] == "嗯"), None)
    assert deleted is not None
    with_word_deletion = plan_rough_cut(
        [
            {"text": "欢迎来到云屿摄影工作室。", "start": 0.0, "end": 2.0},
            {"text": "我们从早上接亲开始跟拍，一直记录到晚宴结束。", "start": 2.0, "end": 6.0},
        ],
        duration=6.0,
        words=[
            {"text": "欢迎", "start": 0.0, "end": 0.5, "segment_index": 0},
            {"text": "来到", "start": 0.5, "end": 1.0, "segment_index": 0},
            {"text": "云屿", "start": 1.0, "end": 1.5, "segment_index": 0},
            {"text": "摄影", "start": 1.5, "end": 2.0, "segment_index": 0},
            {"text": "我们", "start": 2.0, "end": 2.5, "segment_index": 1},
            {"text": "从", "start": 2.5, "end": 2.7, "segment_index": 1},
            {"text": "早上", "start": 2.7, "end": 3.2, "segment_index": 1},
            {"text": "接亲", "start": 3.2, "end": 4.0, "segment_index": 1},
            {"text": "开始", "start": 4.0, "end": 4.5, "segment_index": 1},
            {"text": "跟拍", "start": 4.5, "end": 5.0, "segment_index": 1},
        ],
        delete_word_indices=[1],
    )
    assert with_word_deletion["deleted_word_count"] == 1
    assert with_word_deletion["retained_seconds"] < with_word_deletion["duration"]
    return {"kept": plan["kept_count"], "deleted": plan["deleted_count"], "word_cut": with_word_deletion["deleted_word_count"]}


def check_effects() -> dict:
    root = Path(tempfile.mkdtemp(prefix="yunyu-sfx-"))
    folder = root / "音效"
    folder.mkdir(parents=True)
    for name in ("转场.wav", "重点强调.mp3", "疑问.wav"):
        (folder / name).write_bytes(b"RIFF0000WAVEfmt ")
    library = scan_sound_effects(root)
    assert library["total"] == 3
    matches = match_effects(["这里是重点，一定要记住。", "为什么会这样？"], library, duration=12.0, line_times=[{"start": 0.0}, {"start": 6.0}])
    assert matches, "no effect matched"
    shutil.rmtree(root, ignore_errors=True)
    return {"matched": len(matches)}


def check_draft() -> dict:
    out = Path(tempfile.mkdtemp(prefix="yunyu-draft-"))
    try:
        plan = plan_subtitles(SAMPLE)
        assign_timeline(plan, 24.0)
        manifest = build_draft(name="回归测试草稿", subtitles=plan, audio_path=None, audio_duration=24.0, video_paths=[], output_dir=out, width=1080, height=1920)
        content = json.loads((out / "draft_content.json").read_text(encoding="utf-8"))
        assert content["canvas_config"] == {"height": 1920, "ratio": "original", "width": 1080}
        assert content["duration"] == 24_000_000
        text_track = next(track for track in content["tracks"] if track["type"] == "text")
        assert len(text_track["segments"]) == len(plan.lines)
        material = content["materials"]["texts"][0]
        assert json.loads(material["content"])["text"]
        assert (out / "draft_meta_info.json").is_file()
        assert (out / "install_draft.ps1").is_file()
        archive = zip_draft(out)
        assert archive.stat().st_size > 1000
        return {"segments": len(text_track["segments"]), "zip": archive.stat().st_size}
    finally:
        shutil.rmtree(out, ignore_errors=True)



def check_review_and_advanced() -> dict:
    import tempfile
    from fastapi.testclient import TestClient
    from yunyu_shortvideo_factory.app import app

    with tempfile.TemporaryDirectory(prefix="yunyu-review-") as raw:
        previous_library = os.environ.get("YUNYU_LIBRARY_ROOT")
        os.environ["YUNYU_LIBRARY_ROOT"] = raw
        client = TestClient(app)
        from yunyu_shortvideo_factory.projects import list_projects

        project_paths = list_projects()["paths"]
        material_dir = Path(project_paths["video_library_dir"]) / "包装"
        material_dir.mkdir(parents=True, exist_ok=True)
        project_root = Path(project_paths["output_dir"]) / "短视频工厂"
        overlay = material_dir / "透明包装.mp4"
        overlay.write_bytes(b"overlay-regression-test")
        draft = client.post(
            "/api/shortvideo/jianying/draft",
            json={
                "name": "审阅回归",
                "text": SAMPLE,
                "audio_duration": 20,
                "auto_match": False,
                "layout": "full",
                "watermark_text": "云屿摄影",
                "title_lines": ["婚礼跟拍"],
                "packaging_clips": [
                    {"asset_id": "透明包装.mp4", "start": 0, "duration": 10, "x": 0.12, "y": -0.08, "scale": 1.2, "alpha": 0.65}
                ],
            },
        )
        assert draft.status_code == 200, draft.text
        draft_id = draft.json()["draft_id"]
        draft_dir = project_root / "drafts" / draft_id
        plan_data = json.loads((draft_dir / "draft_plan.json").read_text(encoding="utf-8"))
        assert plan_data["packaging_clips"][0]["alpha"] == 0.65
        content_data = json.loads((draft_dir / "draft_content.json").read_text(encoding="utf-8"))
        packaging_track = next(track for track in content_data["tracks"] if track.get("name") == "包装层")
        packaging_segment = packaging_track["segments"][0]
        assert packaging_segment["clip"]["alpha"] == 0.65
        rejected = client.post(
            "/api/shortvideo/jianying/draft",
            json={
                "name": "越界测试", "text": "测试文案。", "audio_duration": 3, "auto_match": False,
                "packaging_clips": [{"path": str((Path(os.environ["YUNYU_LIBRARY_ROOT"]) / "outside.mp4").resolve()), "duration": 1}],
            },
        )
        assert rejected.status_code == 400 and "素材库" in rejected.text, rejected.text
        review = client.get(f"/api/shortvideo/review/{draft_id}")
        assert review.status_code == 200 and review.json()["draft_id"] == draft_id
        saved = client.post(
            f"/api/shortvideo/review/{draft_id}",
            json={"notes": "回归审阅", "status": "review", "snapshot_label": "v1"},
        )
        assert saved.status_code == 200 and saved.json()["versions"], saved.text
        assert client.post(f"/api/shortvideo/review/{draft_id}/snapshot", json={"label": "v2"}).status_code == 200
        assert client.get(f"/api/shortvideo/review/{draft_id}/diff?left=1&right=2").status_code == 200
        assert client.post(f"/api/shortvideo/review/{draft_id}/apply", json={}).status_code == 200
        aligned = client.post("/api/shortvideo/subtitles/align", json={"lines": ["第一行", "第二行"], "duration": 8})
        assert aligned.status_code == 200 and aligned.json()["lines"][1]["start"] > 0
        bilingual = client.post("/api/shortvideo/subtitles/bilingual", json={"lines": [{"text": "你好", "start": 0, "end": 1}], "translations": ["Hello"]})
        assert bilingual.status_code == 200 and "Hello" in bilingual.json()["srt"]
        batch = client.post(
            "/api/shortvideo/batch/drafts",
            json={"scripts": ["第一条测试文案内容。", "第二条测试文案内容。"], "duration": 5, "auto_match": False},
        )
        assert batch.status_code == 200 and batch.json()["completed"] == 2, batch.text
        if previous_library is None:
            os.environ.pop("YUNYU_LIBRARY_ROOT", None)
        else:
            os.environ["YUNYU_LIBRARY_ROOT"] = previous_library
        return {"review_versions": len(saved.json()["versions"]), "batch": batch.json()["completed"]}



def main() -> None:
    result = {
        "subtitles": check_subtitles(),
        "materials": check_materials(),
        "rough_cut": check_rough_cut(),
        "effects": check_effects(),
        "draft": check_draft(),
        "review": check_review_and_advanced(),
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    print("OK: short-video factory regression passed")


if __name__ == "__main__":
    main()