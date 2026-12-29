import { useEffect, useRef, useState } from 'react';
import { motion } from 'motion/react';
import {
  CheckCircle,
  FileAudio,
  GearSix,
  Headphones,
  Microphone,
  Pause,
  Play,
  SlidersHorizontal,
  Sparkle,
  Star,
  Stop,
  Trash,
  UploadSimple,
  Waveform,
} from '@phosphor-icons/react';
import { api, voiceReferenceUrl } from '../api';
import type {
  BootstrapResponse,
  VoicePreviewResult,
  VoiceProfile,
  VoiceProvider,
} from '../types';

const IDLE_WAVEFORM_BARS = [
  0.22, 0.34, 0.48, 0.36, 0.62, 0.74, 0.52, 0.38, 0.66, 0.84, 0.58, 0.42, 0.48, 0.72,
  0.54, 0.32, 0.46, 0.76, 0.64, 0.42, 0.3, 0.56, 0.68, 0.44, 0.34, 0.26, 0.32, 0.2,
];

interface VoiceWorkspaceProps {
  bootstrap: BootstrapResponse;
  defaultVoiceId: string;
  onSelectDefaultVoice: (voiceId: string) => void;
  onRefreshBootstrap: () => Promise<void>;
  onOpenVoiceSettings: () => void;
  onToast: (msg: string) => void;
}

const TELEPROMPTERS = [
  {
    title: '凌晨跟拍 · 温柔纪实',
    text: '凌晨四点半出发的时候，整条街还亮着橘黄色的路灯。每次按下快门，我都希望十年后新人再翻开这段画面，依然能闻到那天清晨的花香。',
  },
  {
    title: '客户交付 · 真诚口碑',
    text: '刚把上周那场草坪婚礼的成片发给新娘，不到三分钟微信就弹出好几条长消息。干摄影这行最踏实的瞬间，就是被真正信任。',
  },
  {
    title: '外出进修 · 成长随笔',
    text: '拉着器材箱坐上清晨第一班高铁去听大师课，笔记记了满满半本。拍得越久越明白，好镜头不是靠堆设备，而是靠眼里的光。',
  },
];

const PROVIDERS: Array<{ id: VoiceProvider; label: string; hint: string }> = [
  { id: 'mlx_qwen3', label: '本地免费 Qwen3-TTS (MLX)', hint: 'Apple Silicon 零费用离线克隆' },
  { id: 'aliyun_bailian', label: '阿里云百炼 (Qwen-TTS / CosyVoice)', hint: '高自然度中文口播' },
  { id: 'minimax', label: 'MiniMax Speech-02 HD', hint: '情感细腻、气口饱满' },
  { id: 'fish_audio', label: 'Fish Audio S3 Pro', hint: '多情绪极速克隆' },
  { id: 'doubao', label: '豆包语音 2.0', hint: '短视频爆款语感' },
  { id: 'custom_endpoint', label: '自定义第三方 API 端点', hint: 'GPT-SoVITS / OpenAI 兼容' },
];

export function VoiceWorkspace({
  bootstrap,
  defaultVoiceId,
  onSelectDefaultVoice,
  onRefreshBootstrap,
  onOpenVoiceSettings,
  onToast,
}: VoiceWorkspaceProps) {
  const [mode, setMode] = useState<'mic' | 'upload'>('mic');
  const [promptIdx, setPromptIdx] = useState(0);
  const [voiceName, setVoiceName] = useState('主理人原声');
  const [provider, setProvider] = useState<VoiceProvider>('mlx_qwen3');
  const [endpointId, setEndpointId] = useState<string>('');
  const [refText, setRefText] = useState('');
  const [creating, setCreating] = useState(false);

  // Mic recording + device selection + Motion #6 60fps AnalyserNode breathing acoustic ring
  const [audioInputs, setAudioInputs] = useState<MediaDeviceInfo[]>([]);
  const [selectedMicId, setSelectedMicId] = useState<string>('');
  const [recording, setRecording] = useState(false);
  const [recordSec, setRecordSec] = useState(0);
  const [recordedBlob, setRecordedBlob] = useState<Blob | null>(null);
  const [recordedUrl, setRecordedUrl] = useState<string | null>(null);
  const [uploadedFile, setUploadedFile] = useState<File | null>(null);
  const [micLevel, setMicLevel] = useState(0);

  const mounted = useRef(false);
  const generation = useRef(0);
  const streamRef = useRef<MediaStream | null>(null);
  const urls = useRef(new Set<string>());
  const mediaRecorderRef = useRef<MediaRecorder | null>(null);
  const audioCtxRef = useRef<AudioContext | null>(null);
  const rafRef = useRef<number | null>(null);
  const timerRef = useRef<number | null>(null);
  const chunksRef = useRef<Blob[]>([]);
  const ringCanvasRef = useRef<HTMLCanvasElement | null>(null);

  // Right pane: Multi-engine blind-listening PK arena
  const [pkText, setPkText] = useState(
    '凌晨四点半装车出发，只为把新娘最温柔的那一秒稳稳留下来。',
  );
  const [pkSelected, setPkSelected] = useState<Set<string>>(() => {
    return new Set(bootstrap.voices.slice(0, 3).map((v) => v.id));
  });
  const [pkResults, setPkResults] = useState<Record<string, VoicePreviewResult>>({});
  const [pkLoadingIds, setPkLoadingIds] = useState<Set<string>>(new Set());
  const [playingVoiceId, setPlayingVoiceId] = useState<string | null>(null);
  const [playingRefVoiceId, setPlayingRefVoiceId] = useState<string | null>(null);
  const [spectrumBars, setSpectrumBars] = useState<number[]>(() => IDLE_WAVEFORM_BARS);
  const audioPlayerRef = useRef<HTMLAudioElement | null>(null);

  useEffect(() => {
    const loadAudioInputs = async () => {
      if (!navigator.mediaDevices?.enumerateDevices) return;
      try {
        const devices = await navigator.mediaDevices.enumerateDevices();
        if (mounted.current) setAudioInputs(devices.filter((d) => d.kind === 'audioinput'));
      } catch {
        // ignore if permission restricted
      }
    };
    void loadAudioInputs();
    navigator.mediaDevices?.addEventListener?.('devicechange', loadAudioInputs);
    return () => {
      navigator.mediaDevices?.removeEventListener?.('devicechange', loadAudioInputs);
    };
  }, []);

  useEffect(() => {
    if (pkSelected.size === 0 && bootstrap.voices.length > 0) {
      setPkSelected(new Set(bootstrap.voices.slice(0, 3).map((v) => v.id)));
    }
  }, [bootstrap.voices, pkSelected.size]);

  // Draw 60fps acoustic breathing ring when recording
  const stopAudioMonitor = () => {
    if (rafRef.current !== null) {
      cancelAnimationFrame(rafRef.current);
      rafRef.current = null;
    }
    if (timerRef.current !== null) {
      window.clearInterval(timerRef.current);
      timerRef.current = null;
    }
    if (audioCtxRef.current) {
      void audioCtxRef.current.close().catch(() => undefined);
      audioCtxRef.current = null;
    }
    streamRef.current?.getTracks().forEach((track) => track.stop());
    streamRef.current = null;
    if (mounted.current) setMicLevel(0);
  };

  const cancelRecording = () => {
    ++generation.current;
    const recorder = mediaRecorderRef.current;
    mediaRecorderRef.current = null;
    if (recorder) {
      recorder.ondataavailable = recorder.onstop = recorder.onerror = null;
      if (recorder.state !== 'inactive') {
        try { recorder.stop(); } catch { /* release the stream independently */ }
      }
    }
    stopAudioMonitor();
    if (mounted.current) setRecording(false);
  };

  const releasePlayer = () => {
    const player = audioPlayerRef.current;
    if (!player) return;
    player.onended = player.onerror = null;
    player.pause();
    player.removeAttribute('src');
    audioPlayerRef.current = null;
  };

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      cancelRecording();
      releasePlayer();
      urls.current.forEach((url) => URL.revokeObjectURL(url));
      urls.current.clear();
    };
  }, []);

  // Animate spectrum bars smoothly when playing a PK or reference audio card
  useEffect(() => {
    if (!playingVoiceId && !playingRefVoiceId) {
      setSpectrumBars(IDLE_WAVEFORM_BARS);
      return;
    }
    const id = window.setInterval(() => {
      setSpectrumBars(
        Array.from({ length: 28 }, (_, idx) => {
          const wave = Math.sin(Date.now() / 130 + idx * 0.55) * 0.34 + 0.52;
          return Math.max(0.16, Math.min(1, wave + (Math.random() - 0.5) * 0.24));
        }),
      );
    }, 90);
    return () => window.clearInterval(id);
  }, [playingVoiceId, playingRefVoiceId]);

  const startRecording = async () => {
    cancelRecording();
    const ticket = generation.current;
    setRecording(true);
    try {
      const audioConstraint: MediaTrackConstraints | boolean = selectedMicId
        ? { deviceId: { exact: selectedMicId } }
        : true;
      const stream = await navigator.mediaDevices.getUserMedia({ audio: audioConstraint });
      if (!mounted.current || ticket !== generation.current) {
        stream.getTracks().forEach((track) => track.stop());
        return;
      }
      streamRef.current = stream;
      // Refresh device list now that mic permission is granted so hardware names appear
      if (navigator.mediaDevices?.enumerateDevices) {
        void navigator.mediaDevices
          .enumerateDevices()
          .then((list) => ticket === generation.current && setAudioInputs(list.filter((d) => d.kind === 'audioinput')))
          .catch(() => undefined);
      }
      const ctx = new AudioContext();
      audioCtxRef.current = ctx;
      const source = ctx.createMediaStreamSource(stream);
      const analyser = ctx.createAnalyser();
      analyser.fftSize = 128;
      source.connect(analyser);

      const data = new Uint8Array(analyser.frequencyBinCount);
      const draw = () => {
        analyser.getByteFrequencyData(data);
        let sum = 0;
        for (let i = 0; i < data.length; i++) sum += data[i];
        const avg = sum / (data.length * 255);
        setMicLevel(avg);

        const canvas = ringCanvasRef.current;
        if (canvas) {
          const c2d = canvas.getContext('2d');
          if (c2d) {
            c2d.clearRect(0, 0, canvas.width, canvas.height);
            const cx = canvas.width / 2;
            const cy = canvas.height / 2;
            const baseR = 40;
            c2d.strokeStyle = '#B88346';
            c2d.lineWidth = 2;
            c2d.beginPath();
            const pts = 36;
            for (let i = 0; i <= pts; i++) {
              const angle = (i / pts) * Math.PI * 2;
              const bin = data[i % data.length] / 255;
              const r = baseR + 6 + bin * 22;
              const x = cx + Math.cos(angle) * r;
              const y = cy + Math.sin(angle) * r;
              if (i === 0) c2d.moveTo(x, y);
              else c2d.lineTo(x, y);
            }
            c2d.closePath();
            c2d.stroke();
          }
        }
        rafRef.current = requestAnimationFrame(draw);
      };
      draw();

      chunksRef.current = [];
      const recorder = new MediaRecorder(stream);
      mediaRecorderRef.current = recorder;
      recorder.ondataavailable = (ev) => {
        if (ev.data.size > 0) chunksRef.current.push(ev.data);
      };
      recorder.onerror = () => {
        cancelRecording();
        onToast('录音中断，已释放麦克风');
      };
      recorder.onstop = () => {
        if (ticket !== generation.current || !mounted.current) return;
        mediaRecorderRef.current = null;
        setRecording(false);
        const blob = new Blob(chunksRef.current, { type: recorder.mimeType || 'audio/webm' });
        if (recordedUrl) URL.revokeObjectURL(recordedUrl);
        setRecordedBlob(blob);
        const url = URL.createObjectURL(blob);
        urls.current.add(url);
        setRecordedUrl(url);
        if (!refText.trim()) setRefText(TELEPROMPTERS[promptIdx].text);
        stopAudioMonitor();
      };

      recorder.start();
      setRecording(true);
      setRecordSec(0);
      timerRef.current = window.setInterval(() => {
        setRecordSec((s) => s + 1);
      }, 1000);
    } catch (err) {
      if (ticket !== generation.current) return;
      cancelRecording();
      onToast(`无法开启麦克风：${err instanceof Error ? err.message : '请检查系统权限'}`);
    }
  };

  const stopRecording = () => {
    const recorder = mediaRecorderRef.current;
    if (!recorder) return cancelRecording();
    try {
      if (recorder.state !== 'inactive') recorder.stop();
      stopAudioMonitor();
      setRecording(false);
    } catch {
      cancelRecording();
    }
  };

  const handleCreateVoice = async () => {
    if (!voiceName.trim()) {
      onToast('请给新音色起个名字');
      return;
    }
    const referenceFile = mode === 'mic' ? recordedBlob : uploadedFile;
    if (provider === 'mlx_qwen3' && !referenceFile) {
      onToast('本地 Qwen3-TTS 克隆需要先录制 10 秒人声或拖入参考音视频');
      return;
    }
    if (provider === 'custom_endpoint' && !endpointId) {
      onToast('请先选择一个自定义第三方 API 端点');
      return;
    }
    setCreating(true);
    try {
      const created = await api.createVoice({
        name: voiceName.trim(),
        provider,
        ref_text: refText.trim() || undefined,
        endpoint_id: provider === 'custom_endpoint' ? endpointId : undefined,
        referenceFile,
        referenceName:
          mode === 'mic' ? 'mic_recording.webm' : uploadedFile?.name || 'reference.wav',
      });
      await onRefreshBootstrap();
      onSelectDefaultVoice(created.id);
      setPkSelected((prev) => new Set([...prev, created.id]));
      onToast(`声音档案「${created.name}」已创建并设为默认配音音色`);
    } catch (err) {
      onToast(`创建音色失败：${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setCreating(false);
    }
  };

  const runPkCompare = async (ids?: string[]) => {
    const targetIds = ids || Array.from(pkSelected);
    if (targetIds.length === 0) {
      onToast('请先勾选至少 1 个音色参与对比试听');
      return;
    }
    setPkLoadingIds(new Set(targetIds));
    await Promise.all(
      targetIds.map(async (voiceId) => {
        try {
          const result = await api.previewVoice(voiceId, pkText.trim());
          if (!mounted.current) return URL.revokeObjectURL(result.blobUrl);
          urls.current.add(result.blobUrl);
          setPkResults((prev) => {
            if (prev[voiceId]) URL.revokeObjectURL(prev[voiceId].blobUrl);
            return { ...prev, [voiceId]: result };
          });
        } catch (err) {
          if (mounted.current) onToast(`试听生成失败：${err instanceof Error ? err.message : String(err)}`);
        } finally {
          if (mounted.current) setPkLoadingIds((prev) => {
            const next = new Set(prev);
            next.delete(voiceId);
            return next;
          });
        }
      }),
    );
  };

  const togglePlayPreview = (voiceId: string) => {
    const preview = pkResults[voiceId];
    if (!preview) {
      void runPkCompare([voiceId]);
      return;
    }
    if (playingVoiceId === voiceId && audioPlayerRef.current) {
      audioPlayerRef.current.pause();
      setPlayingVoiceId(null);
      return;
    }
    releasePlayer();
    setPlayingRefVoiceId(null);
    const audio = new Audio(preview.blobUrl);
    audioPlayerRef.current = audio;
    setPlayingVoiceId(voiceId);
    audio.onended = () => setPlayingVoiceId(null);
    audio.onerror = () => setPlayingVoiceId(null);
    void audio.play();
  };

  const togglePlayReference = (voice: VoiceProfile) => {
    if (!voice.has_reference) return;
    if (playingRefVoiceId === voice.id && audioPlayerRef.current) {
      audioPlayerRef.current.pause();
      setPlayingRefVoiceId(null);
      return;
    }
    releasePlayer();
    setPlayingVoiceId(null);
    const audio = new Audio(voiceReferenceUrl(voice.id));
    audioPlayerRef.current = audio;
    setPlayingRefVoiceId(voice.id);
    audio.onended = () => setPlayingRefVoiceId(null);
    audio.onerror = () => {
      setPlayingRefVoiceId(null);
      onToast('该音色暂无本地参考原声可播放');
    };
    void audio.play().catch(() => { if (mounted.current) setPlayingRefVoiceId(null); });
  };

  const providerLabel = (p: VoiceProvider) =>
    PROVIDERS.find((item) => item.id === p)?.label || p;

  return (
    <div className="voice-layout" data-testid="voice-workspace">
      {/* Left Half: Clone New Voice */}
      <section className="voice-pane voice-pane-left">
        <div style={{ display: 'flex', alignItems: 'baseline', justifyContent: 'space-between' }}>
          <div>
            <h2 className="font-serif" style={{ fontSize: 22, margin: '0 0 4px' }}>
              新建克隆声音
            </h2>
            <p style={{ margin: 0, fontSize: 12.5, color: 'var(--ink-secondary)' }}>
              10 秒清声即可复刻呼吸感与语调，支持本地零成本 MLX 与多云端引擎
            </p>
          </div>
          <div style={{ display: 'flex', gap: 6 }}>
            <button
              type="button"
              className={`btn btn-sm ${mode === 'mic' ? 'btn-primary' : ''}`}
              onClick={() => setMode('mic')}
            >
              <Microphone size={13} /> 麦克风直录
            </button>
            <button
              type="button"
              className={`btn btn-sm ${mode === 'upload' ? 'btn-primary' : ''}`}
              onClick={() => { cancelRecording(); setMode('upload'); }}
            >
              <UploadSimple size={13} /> 拖入音视频
            </button>
          </div>
        </div>

        <div className="editorial-card" style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
          {mode === 'mic' ? (
            <>
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
                <span style={{ fontSize: 12, fontWeight: 600, color: 'var(--accent-amber-strong)' }}>
                  提词器 · {TELEPROMPTERS[promptIdx].title}
                </span>
                <div style={{ display: 'flex', gap: 5 }}>
                  {TELEPROMPTERS.map((t, i) => (
                    <button
                      key={t.title}
                      type="button"
                      className={`btn btn-sm ${promptIdx === i ? 'btn-soft-amber' : 'btn-ghost'}`}
                      style={{ height: 24, padding: '0 8px', fontSize: 11 }}
                      onClick={() => setPromptIdx(i)}
                    >
                      段 {i + 1}
                    </button>
                  ))}
                </div>
              </div>

              <div className="teleprompter-box">「{TELEPROMPTERS[promptIdx].text}」</div>

              <div
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'space-between',
                  gap: 10,
                  flexWrap: 'wrap',
                }}
              >
                <label
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    gap: 8,
                    fontSize: 12,
                    color: 'var(--ink-secondary)',
                    flex: '1 1 210px',
                  }}
                >
                  <Microphone size={14} color="var(--accent-amber)" />
                  <select
                    className="select"
                    style={{ padding: '4px 8px', fontSize: 12 }}
                    value={selectedMicId}
                    onChange={(e) => setSelectedMicId(e.target.value)}
                    disabled={recording}
                    aria-label="选择输入麦克风设备"
                    data-testid="select-mic-device"
                  >
                    <option value="">默认系统麦克风</option>
                    {audioInputs.map((d, idx) => (
                      <option key={d.deviceId || idx} value={d.deviceId}>
                        {d.label || `麦克风设备 ${idx + 1}`}
                      </option>
                    ))}
                  </select>
                </label>
                <span className="badge badge-amber font-mono" style={{ fontSize: 11 }}>
                  最佳时长：8～15 秒清晰干声
                </span>
              </div>

              {/* Motion #6: Breathing acoustic wave ring around mic button */}
              <div className="mic-stage">
                <div className="mic-ring-wrap">
                  <canvas
                    ref={ringCanvasRef}
                    width={132}
                    height={132}
                    style={{ position: 'absolute', inset: 0, pointerEvents: 'none' }}
                  />
                  <motion.div
                    style={{
                      position: 'absolute',
                      inset: 14,
                      borderRadius: '50%',
                      border: '1.5px solid var(--accent-amber)',
                      pointerEvents: 'none',
                    }}
                    animate={
                      recording
                        ? {
                            scale: [1, 1.15 + micLevel * 0.45, 1],
                            opacity: [0.65, 0.25, 0.65],
                          }
                        : { scale: [1, 1.06, 1], opacity: [0.35, 0.14, 0.35] }
                    }
                    transition={{
                      duration: recording ? 0.9 : 2.6,
                      repeat: Infinity,
                      ease: 'easeInOut',
                    }}
                  />
                  <motion.div
                    style={{
                      position: 'absolute',
                      inset: 2,
                      borderRadius: '50%',
                      border: '1px solid var(--accent-amber)',
                      pointerEvents: 'none',
                    }}
                    animate={
                      recording
                        ? { scale: [1, 1.24 + micLevel * 0.5, 1], opacity: [0.45, 0.08, 0.45] }
                        : { scale: 1, opacity: 0.12 }
                    }
                    transition={{ duration: 1.2, repeat: Infinity, ease: 'easeInOut' }}
                  />

                  <button
                    type="button"
                    className="mic-record-btn"
                    data-recording={recording}
                    onClick={() => (recording ? stopRecording() : void startRecording())}
                    title={recording ? '停止录音' : '开始录制 10 秒人声'}
                    data-testid="btn-mic-record"
                  >
                    {recording ? <Stop size={26} weight="fill" /> : <Microphone size={28} weight="duotone" />}
                  </button>
                </div>

                <div
                  className="font-mono"
                  style={{
                    fontSize: 12.5,
                    color: recording
                      ? recordSec >= 8
                        ? 'var(--status-ok)'
                        : 'var(--status-danger)'
                      : 'var(--ink-secondary)',
                  }}
                >
                  {recording
                    ? `正在收音 ${String(recordSec).padStart(2, '0')}s · ${
                        recordSec < 8
                          ? '继续朗读，建议满 8～15 秒'
                          : recordSec <= 15
                            ? '时长已达标，自然读完本句即可停止'
                            : '已足够清晰，点击停止即可克隆'
                      }`
                    : recordedBlob
                      ? `已录制清晰干声（${recordSec || 10}s），可直接试听或克隆`
                      : '点击麦克风按钮，照上方提词器自然朗读 8～15 秒'}
                </div>

                {recordedUrl && <audio src={recordedUrl} controls style={{ height: 32, width: '100%' }} />}
              </div>
            </>
          ) : (
            <label
              style={{
                border: '1.5px dashed var(--border-strong)',
                borderRadius: 14,
                padding: '28px 20px',
                display: 'flex',
                flexDirection: 'column',
                alignItems: 'center',
                gap: 8,
                cursor: 'pointer',
                background: 'var(--bg-subtle)',
              }}
              onDragOver={(e) => e.preventDefault()}
              onDrop={(e) => {
                e.preventDefault();
                const file = e.dataTransfer.files?.[0];
                if (file) setUploadedFile(file);
              }}
            >
              <FileAudio size={34} weight="duotone" color="var(--accent-amber)" />
              <div style={{ fontWeight: 600 }}>
                {uploadedFile ? uploadedFile.name : '拖入过往口播视频或录音（MP4 / MOV / WAV / M4A）'}
              </div>
              <div style={{ fontSize: 12, color: 'var(--ink-secondary)' }}>
                后端自动剥离干净人声并通过 mlx-whisper 自动转写参考台词
              </div>
              <input
                type="file"
                accept="audio/*,video/*"
                style={{ display: 'none' }}
                onChange={(e) => {
                  const file = e.target.files?.[0];
                  if (file) setUploadedFile(file);
                }}
              />
            </label>
          )}

          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1.2fr', gap: 10 }}>
            <label style={{ fontSize: 12 }}>
              声音档案名称
              <input
                className="input"
                style={{ marginTop: 4 }}
                value={voiceName}
                onChange={(e) => setVoiceName(e.target.value)}
                placeholder="如：主理人温暖口播"
              />
            </label>
            <label style={{ fontSize: 12 }}>
              克隆引擎
              <select
                className="select"
                style={{ marginTop: 4 }}
                value={provider}
                onChange={(e) => setProvider(e.target.value as VoiceProvider)}
              >
                {PROVIDERS.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.label}
                  </option>
                ))}
              </select>
            </label>
          </div>

          {provider === 'custom_endpoint' && (
            <label style={{ fontSize: 12 }}>
              选择已保存的自定义第三方 API 端点
              <select
                className="select"
                style={{ marginTop: 4 }}
                value={endpointId}
                onChange={(e) => setEndpointId(e.target.value)}
              >
                <option value="">请选择端点…</option>
                {bootstrap.voice_endpoints.map((ep) => (
                  <option key={ep.id} value={ep.id}>
                    {ep.name} ({ep.protocol})
                  </option>
                ))}
              </select>
            </label>
          )}

          <label style={{ fontSize: 12 }}>
            参考干声台词（留空则由后端 mlx-whisper 自动转写）
            <textarea
              className="textarea"
              rows={2}
              style={{ marginTop: 4 }}
              value={refText}
              onChange={(e) => setRefText(e.target.value)}
              placeholder="可选：填写与参考音频一致的文字，能进一步提升克隆咬字精度"
            />
          </label>

          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 10 }}>
            <button
              type="button"
              className="btn btn-ghost btn-sm"
              onClick={onOpenVoiceSettings}
            >
              <GearSix size={14} /> + 配置云端密钥 / 自定义第三方克隆 API
            </button>
            <button
              type="button"
              className="btn btn-primary"
              disabled={creating}
              onClick={() => void handleCreateVoice()}
            >
              <Sparkle size={14} weight="fill" />
              {creating ? '正在克隆建档…' : '创建声音档案'}
            </button>
          </div>
        </div>
      </section>

      {/* Right Half: Saved Voice Gallery & Multi-Engine Blind-Listening PK Arena */}
      <section className="voice-pane">
        <div style={{ display: 'flex', alignItems: 'baseline', justifyContent: 'space-between' }}>
          <div>
            <h2 className="font-serif" style={{ fontSize: 22, margin: '0 0 4px' }}>
              同句多引擎盲听 PK 台
            </h2>
            <p style={{ margin: 0, fontSize: 12.5, color: 'var(--ink-secondary)' }}>
              勾选 2~4 个不同引擎克隆的音色，用同一句口播并排对比呼吸感与相似度
            </p>
          </div>
          <span className="badge badge-amber font-mono">{bootstrap.voices.length} 个音色</span>
        </div>

        <div className="editorial-card" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
          <label style={{ fontSize: 12, fontWeight: 600 }}>测试对比台词</label>
          <textarea
            className="textarea"
            rows={2}
            value={pkText}
            onChange={(e) => setPkText(e.target.value)}
            placeholder="输入任意一句婚礼跟拍或随笔台词…"
          />
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
            <span style={{ fontSize: 12, color: 'var(--ink-muted)' }}>
              已勾选 <strong className="font-mono">{pkSelected.size}</strong> 个参与盲听对比
            </span>
            <button
              type="button"
              className="btn btn-amber btn-sm"
              disabled={pkLoadingIds.size > 0 || pkSelected.size === 0}
              onClick={() => void runPkCompare()}
              data-testid="btn-run-voice-pk"
            >
              <SlidersHorizontal size={14} />
              {pkLoadingIds.size > 0 ? '正在并行合成对比…' : '并排生成对比试听'}
            </button>
          </div>
        </div>

        <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
          {bootstrap.voices.length === 0 ? (
            <div className="editorial-card" style={{ textAlign: 'center', padding: 36, color: 'var(--ink-muted)' }}>
              <Waveform size={32} weight="duotone" color="var(--accent-amber)" />
              <div style={{ marginTop: 8 }}>还没有克隆音色，请在左侧录制 10 秒声音创建第一个音色</div>
            </div>
          ) : (
            bootstrap.voices.map((voice: VoiceProfile) => {
              const checked = pkSelected.has(voice.id);
              const isDefault = defaultVoiceId === voice.id;
              const preview = pkResults[voice.id];
              const isLoading = pkLoadingIds.has(voice.id);
              const isPlaying = playingVoiceId === voice.id;
              const isPlayingRef = playingRefVoiceId === voice.id;
              const isAnyPlaying = isPlaying || isPlayingRef;

              return (
                <motion.div
                  key={voice.id}
                  layout
                  className="pk-card"
                  data-playing={isAnyPlaying}
                  data-testid={`voice-card-${voice.id}`}
                >
                  <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 10 }}>
                    <label style={{ display: 'flex', alignItems: 'center', gap: 10, cursor: 'pointer', minWidth: 0, flex: 1 }}>
                      <input
                        type="checkbox"
                        checked={checked}
                        onChange={() => {
                          setPkSelected((prev) => {
                            const next = new Set(prev);
                            if (next.has(voice.id)) next.delete(voice.id);
                            else next.add(voice.id);
                            return next;
                          });
                        }}
                      />
                      <div style={{ minWidth: 0 }}>
                        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                          <strong style={{ fontSize: 14.5 }}>{voice.name}</strong>
                          {isDefault && (
                            <span className="badge badge-ok" style={{ fontSize: 10.5 }}>
                              <CheckCircle size={11} weight="fill" /> 默认配音音色
                            </span>
                          )}
                        </div>
                        <div
                          style={{
                            fontSize: 11.5,
                            color: 'var(--ink-muted)',
                            marginTop: 2,
                            whiteSpace: 'nowrap',
                            overflow: 'hidden',
                            textOverflow: 'ellipsis',
                          }}
                          title={`${providerLabel(voice.provider)}${voice.model_name ? ` · ${voice.model_name}` : ''}`}
                        >
                          {providerLabel(voice.provider)}
                          {voice.model_name ? ` · ${voice.model_name}` : ''}
                        </div>
                      </div>
                    </label>

                    <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap', justifyContent: 'flex-end' }}>
                      {voice.has_reference && (
                        <button
                          type="button"
                          className={`btn btn-sm ${isPlayingRef ? 'btn-amber' : ''}`}
                          onClick={() => togglePlayReference(voice)}
                          title="播放建档时的本地参考原声，与克隆结果 A/B 对比"
                          data-testid={`btn-play-ref-${voice.id}`}
                        >
                          {isPlayingRef ? <Pause size={13} weight="fill" /> : <Headphones size={13} />}
                          <span>{isPlayingRef ? '停原声' : '听参考原声'}</span>
                        </button>
                      )}

                      <button
                        type="button"
                        className={`btn btn-sm ${isPlaying ? 'btn-amber' : 'btn-soft-amber'}`}
                        disabled={isLoading}
                        onClick={() => togglePlayPreview(voice.id)}
                      >
                        {isPlaying ? <Pause size={13} weight="fill" /> : <Play size={13} weight="fill" />}
                        <span>{isLoading ? '合成中…' : isPlaying ? '暂停' : preview ? '试听克隆' : '生成试听'}</span>
                      </button>

                      {!isDefault && (
                        <button
                          type="button"
                          className="btn btn-sm"
                          onClick={() => {
                            onSelectDefaultVoice(voice.id);
                            onToast(`已将「${voice.name}」设为默认混剪配音音色`);
                          }}
                        >
                          <Star size={13} /> 设为默认
                        </button>
                      )}

                      <button
                        type="button"
                        className="btn btn-sm btn-ghost"
                        title="归档音色，保留参考录音和旧工程配音能力"
                        onClick={async () => {
                          try {
                            await api.deleteVoice(voice.id);
                            releasePlayer();
                            setPlayingRefVoiceId(null);
                            setPlayingVoiceId(null);
                            setPkSelected((prev) => new Set([...prev].filter((id) => id !== voice.id)));
                            await onRefreshBootstrap();
                            onToast(`已归档「${voice.name}」，原工程仍可重配`);
                          } catch (err) { onToast(String(err)); }
                        }}
                      >
                        <Trash size={13} />
                      </button>
                    </div>
                  </div>

                  {/* Motion #6: Live spectrum bars or calm organic waveform silhouette when idle */}
                  <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
                    <div
                      className="pk-spectrum"
                      style={{ flex: 1, alignItems: 'center' }}
                    >
                      {(preview?.peaks?.length ? preview.peaks.slice(0, 28) : IDLE_WAVEFORM_BARS).map(
                        (peak, idx) => {
                          const h = isAnyPlaying
                            ? Math.max(18, Math.round((spectrumBars[idx % spectrumBars.length] || 0.35) * 100))
                            : Math.max(16, Math.round((peak || 0.25) * 86));
                          return (
                            <motion.span
                              key={idx}
                              className="pk-spectrum-bar"
                              style={{
                                background: isPlayingRef
                                  ? 'var(--ink-secondary)'
                                  : preview || isPlaying
                                    ? 'var(--accent-amber)'
                                    : 'var(--border-strong)',
                              }}
                              animate={{
                                height: `${h}%`,
                                opacity: isAnyPlaying ? 1 : preview ? 0.68 : 0.55,
                              }}
                              transition={{ duration: 0.12 }}
                            />
                          );
                        },
                      )}
                    </div>
                    <span className="font-mono" style={{ fontSize: 11, color: 'var(--ink-muted)' }}>
                      {isPlayingRef
                        ? '正在播放参考原声'
                        : preview
                          ? `${preview.duration.toFixed(2)}s · 24kHz`
                          : '点击试听生成声纹'}
                    </span>
                  </div>
                </motion.div>
              );
            })
          )}
        </div>
      </section>
    </div>
  );
}
