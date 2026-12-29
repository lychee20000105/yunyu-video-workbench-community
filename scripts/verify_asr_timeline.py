from pathlib import Path
import shutil

from yunyu_shortvideo_factory.asr import build_audio_timeline
from yunyu_shortvideo_factory.paths import TMP_DIR, VOICE_DIR
from yunyu_shortvideo_factory.tts import save_voice_profile, synthesize


def main() -> None:
    script = (
        "\u5ba2\u6237\u652f\u6301\u6211\uff0c"
        "\u6211\u8981\u5916\u51fa\u5b66\u4e60\u8fdb\u4fee\uff0c"
        "\u628a\u66f4\u597d\u7684\u6280\u672f\u5e26\u56de\u5bb6\u4e61\u3002"
    )
    profile_name = "verify_asr_voxcpm"
    try:
        ref_audio = TMP_DIR / "verify_asr_reference.wav"
        if not ref_audio.exists():
            synthesize("This is a short reference voice for testing.", ref_audio, "windows", "")
        save_voice_profile(profile_name, ref_audio.read_bytes(), "reference.wav", "This is a short reference voice for testing.")

        audio_path = TMP_DIR / "verify_asr_chinese.wav"
        synthesize(script, audio_path, "voxcpm", profile_name)
        if not Path(audio_path).exists() or Path(audio_path).stat().st_size <= 1024:
            raise RuntimeError("VoxCPM2 did not create a usable ASR verification audio.")

        timeline = build_audio_timeline(audio_path, script, "funasr_timestamp")
        if timeline.source != "funasr_timestamp":
            raise RuntimeError(timeline.message or "FunASR timeline alignment did not run.")
        if len(timeline.segments) < 3:
            raise RuntimeError("FunASR timeline was not split into enough script phrases.")
        if any(segment.end <= segment.start for segment in timeline.segments):
            raise RuntimeError("FunASR timeline contains invalid segment timing.")

        print("OK")
        print(timeline.source)
        print(timeline.message)
        for segment in timeline.segments:
            print(f"{segment.start:.2f}-{segment.end:.2f} {segment.category} {segment.text}")
    finally:
        shutil.rmtree(VOICE_DIR / profile_name, ignore_errors=True)


if __name__ == "__main__":
    main()
