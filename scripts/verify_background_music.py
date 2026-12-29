import math
import shutil
import wave
from pathlib import Path

from yunyu_shortvideo_factory.paths import OUTPUT_DIR, TMP_DIR
from yunyu_shortvideo_factory.video import ScriptSegment, prepare_final_audio, render_video, run_ffmpeg


def main() -> None:
    work_dir = TMP_DIR / "verify_background_music"
    shutil.rmtree(work_dir, ignore_errors=True)
    work_dir.mkdir(parents=True, exist_ok=True)
    rendered_output: Path | None = None
    rendered_metadata: Path | None = None
    try:
        duration = 4.0
        voice = work_dir / "voice_440.wav"
        music = work_dir / "music_880.wav"
        mixed = work_dir / "decoded_mix.wav"
        final_video = work_dir / "final_video.mp4"
        decoded_video_mix = work_dir / "decoded_video_mix.wav"
        render_clip = work_dir / "render_clip.mp4"
        decoded_render_mix = work_dir / "decoded_render_mix.wav"
        run_ffmpeg([
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=440:sample_rate=48000:duration={duration}",
            "-filter:a",
            "volume=0.7",
            str(voice),
        ])
        run_ffmpeg([
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=880:sample_rate=48000:duration={duration}",
            "-filter:a",
            "volume=0.7",
            str(music),
        ])
        final_audio = prepare_final_audio(
            voice,
            work_dir,
            duration,
            voice_volume=1.0,
            music_path=music,
            music_volume=0.45,
            auto_audio_mix=True,
        )
        run_ffmpeg([
            "-i",
            str(final_audio),
            "-ac",
            "1",
            "-ar",
            "48000",
            "-c:a",
            "pcm_s16le",
            str(mixed),
        ])
        voice_energy = tone_energy(mixed, 440)
        music_energy = tone_energy(mixed, 880)
        ratio = assert_music_ratio(voice_energy, music_energy, "mixed audio")
        run_ffmpeg([
            "-f",
            "lavfi",
            "-i",
            f"color=c=black:s=1080x1920:d={duration}:r=30",
            "-i",
            str(final_audio),
            "-map",
            "0:v:0",
            "-map",
            "1:a:0",
            "-t",
            f"{duration:.2f}",
            "-c:v",
            "libx264",
            "-c:a",
            "aac",
            "-pix_fmt",
            "yuv420p",
            str(final_video),
        ])
        run_ffmpeg([
            "-i",
            str(final_video),
            "-vn",
            "-ac",
            "1",
            "-ar",
            "48000",
            "-c:a",
            "pcm_s16le",
            str(decoded_video_mix),
        ])
        video_voice_energy = tone_energy(decoded_video_mix, 440)
        video_music_energy = tone_energy(decoded_video_mix, 880)
        video_ratio = assert_music_ratio(video_voice_energy, video_music_energy, "final video")
        run_ffmpeg([
            "-f",
            "lavfi",
            "-i",
            f"color=c=0x0f766e:s=1080x1920:d={duration + 1}:r=30",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(render_clip),
        ])
        meta = render_video(
            "render video background music check",
            voice,
            title="Yunyu BGM Verify",
            brand="Yunyu",
            hook_duration=0.0,
            body_clip_min_duration=duration,
            body_clip_max_duration=duration,
            timeline_segments=[ScriptSegment("render video background music check", 0.0, duration, "verify_music")],
            music_path=music,
            music_volume=0.45,
            auto_audio_mix=True,
            outro_padding=0.0,
            watermark_text="",
            material_categories={"verify_music": [str(render_clip)]},
        )
        if meta.get("music_mix_status") != "mixed" or not meta.get("music"):
            raise RuntimeError(f"render_video did not report mixed background music: {meta.get('music_mix_status')} {meta.get('music')}")
        rendered_output = Path(str(meta["output"]))
        rendered_metadata = OUTPUT_DIR / f"{rendered_output.stem}.json"
        run_ffmpeg([
            "-i",
            str(meta["output"]),
            "-vn",
            "-ac",
            "1",
            "-ar",
            "48000",
            "-c:a",
            "pcm_s16le",
            str(decoded_render_mix),
        ])
        render_voice_energy = tone_energy(decoded_render_mix, 440)
        render_music_energy = tone_energy(decoded_render_mix, 880)
        render_ratio = assert_music_ratio(render_voice_energy, render_music_energy, "rendered mixed video")
        print("OK")
        print(f"mixed_audio={final_audio}")
        print(f"music_to_voice_ratio={ratio:.4f}")
        print(f"final_video={final_video}")
        print(f"final_video_music_to_voice_ratio={video_ratio:.4f}")
        print(f"rendered_video={meta['output']}")
        print(f"rendered_video_music_to_voice_ratio={render_ratio:.4f}")
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)
        for path in (rendered_output, rendered_metadata):
            if path:
                path.unlink(missing_ok=True)


def tone_energy(path: Path, frequency: float) -> float:
    with wave.open(str(path), "rb") as audio:
        if audio.getnchannels() != 1:
            raise RuntimeError("Expected mono WAV for tone analysis.")
        sample_rate = audio.getframerate()
        frames = audio.readframes(audio.getnframes())
    sample_count = len(frames) // 2
    if not sample_count:
        return 0.0
    step = 2.0 * math.pi * frequency / sample_rate
    real = 0.0
    imag = 0.0
    for index in range(sample_count):
        sample = int.from_bytes(frames[index * 2:index * 2 + 2], "little", signed=True) / 32768.0
        angle = step * index
        real += sample * math.cos(angle)
        imag -= sample * math.sin(angle)
    return math.sqrt(real * real + imag * imag) / sample_count


def assert_music_ratio(voice_energy: float, music_energy: float, label: str) -> float:
    if voice_energy <= 0:
        raise RuntimeError(f"Voice tone is missing from the {label}.")
    ratio = music_energy / voice_energy
    if ratio < 0.08:
        raise RuntimeError(f"Background music is too weak in the {label}: ratio={ratio:.4f}")
    if ratio > 1.2:
        raise RuntimeError(f"Background music is too loud in the {label}: ratio={ratio:.4f}")
    return ratio


if __name__ == "__main__":
    main()
