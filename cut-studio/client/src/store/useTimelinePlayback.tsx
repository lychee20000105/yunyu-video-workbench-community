import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import {liveSource, remapTime} from './multi';
import {scope} from './scope';
import { apiUrl, beatAudioUrl, bgmAudioUrl, diagnoseMediaError, projectDialogueAudioUrl } from '../api';
import type { TimelineSpec } from '../types';

export function useTimelinePlayback(timeline: TimelineSpec | null, onToast: (message: string) => void) {
  const [currentTime, setCurrentTime] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [activeBeatId, setActiveBeatId] = useState<string | null>(
    timeline?.beats[0]?.beat_id ?? null,
  );
  const talkingHead = liveSource(timeline);
  const source = talkingHead ? timeline?.aroll_source : null;
  const dialogueAudioKey = useMemo(() => timeline?.dialogue_key ? [timeline.project_id,timeline.dialogue_key].join('/') : source
    ? JSON.stringify([timeline?.project_id, source.clip_id, source.audio_stream_index, timeline?.keep_spans])
    : null, [timeline?.dialogue_key, timeline?.project_id, source?.clip_id, source?.audio_stream_index, timeline?.keep_spans]);
  const latestDialogueUrl = talkingHead && timeline
    ? timeline.dialogue_url ? apiUrl(timeline.dialogue_url) : projectDialogueAudioUrl(timeline.project_id, timeline.revision)
    : null;
  // Even on the same DOM node changing src restarts playback. Pin the URL to the edit that changed the audio.
  const dialogueSource = useMemo(() => {
    if (!latestDialogueUrl || !timeline) return null;
    const url=new URL(latestDialogueUrl);
    const key=crypto.randomUUID();
    if (scope.id && url.searchParams.has('revision')) url.searchParams.set('playback', key);
    return {url:url.href, revision:timeline.revision, key};
  }, [dialogueAudioKey]);
  useLayoutEffect(() => {
    if (dialogueSource && timeline) {
      window.yunyuDesktop?.setDialogueRevision(timeline.project_id, dialogueSource.revision, timeline.revision, dialogueSource.key,scope.epoch);
      return ()=>window.yunyuDesktop?.setDialogueRevision('',0,0,'',scope.epoch);
    }
  }, [dialogueSource, timeline?.project_id, timeline?.revision]);
  const dialogueRef = useRef<HTMLAudioElement>(null);
  const loaded=useRef<number>(0);
  const stopAt = useRef<number | null>(null);
  const [seekVersion, setSeekVersion] = useState(0);
  const [hiddenPackaging, setHiddenPackaging] = useState(false);
  const [bgmPreview, setBgmPreview] = useState<number | null>(null);
  const [buffering, setBuffering] = useState(false);
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const bgmAudioRef = useRef<HTMLAudioElement | null>(null);
  const bgmTrackNameRef = useRef<string | null>(null);
  const playingBeatRef = useRef<string | null>(null);
  const rafRef = useRef<number | null>(null);
  const lastFrameRef = useRef<number>(0);

  useEffect(() => {
    setPlaying(false);
    setCurrentTime(0);
    setHiddenPackaging(false);
    setBgmPreview(null);
  }, [timeline?.project_id]);

  const seek = useCallback((seconds: number, until?: number) => {
    const time = Math.max(0, Math.min(seconds, timeline?.duration ?? 0));
    stopAt.current = until ?? null;
    if (dialogueRef.current) dialogueRef.current.currentTime = time;
    playingBeatRef.current = null;
    setCurrentTime(time);
    setSeekVersion(v => v + 1);
    if (until != null) setPlaying(true);
  }, [timeline?.duration]);

  const togglePlay = useCallback(() => {
    if (dialogueRef.current?.ended) seek(0);
    stopAt.current = null;
    setPlaying(p => !p);
  }, [seek]);

  const lastSpec = useRef(timeline);
  useLayoutEffect(() => {
    const previous=lastSpec.current;
    lastSpec.current=timeline;
    stopAt.current = null;
    setBuffering(false);
    if (!dialogueAudioKey) return;
    setPlaying(false);
    setCurrentTime(t => remapTime(previous,timeline,t));
  }, [dialogueAudioKey]);

  useEffect(() => {
    if (!playing || !timeline) {
      audioRef.current?.pause();
      dialogueRef.current?.pause();
      bgmAudioRef.current?.pause();
      playingBeatRef.current = null;
      return;
    }
    if (dialogueAudioKey) {
      const audio = dialogueRef.current;
      if (!audio) return;
      let active = true;
      let frame: number;
      const tick = () => {
        if (!active) return;
        // Keep the last requested seek until the new revision has a real clock.
        if (audio.readyState === 0) {
          frame = requestAnimationFrame(tick);
          return;
        }
        const end = stopAt.current;
        if (end !== null && audio.currentTime >= end) {
          audio.pause();
          audio.currentTime = end;
          stopAt.current = null;
          setCurrentTime(end);
          setPlaying(false);
          return;
        }
        setCurrentTime(audio.currentTime);
        frame = requestAnimationFrame(tick);
      };
      if (audio.error) {
        audio.load();
        audio.currentTime = currentTime;
      }
      const url = audio.src;
      void audio.play().catch(err => {
        if (!active || audio.src !== url) return;
        setPlaying(false);
        if (!audio.error) onToast(`原声播放失败，${String(err)}`);
      });
      frame = requestAnimationFrame(tick);
      return () => { active = false; cancelAnimationFrame(frame); audio.pause(); };
    }

    // Legacy beat projects have intentional gaps between independent WAVs.
    lastFrameRef.current = performance.now();
    const tick = (now: number) => {
      const dt = Math.min(0.1, (now - lastFrameRef.current) / 1000);
      lastFrameRef.current = now;
      setCurrentTime(prev => prev + dt);
      rafRef.current = requestAnimationFrame(tick);
    };
    rafRef.current = requestAnimationFrame(tick);
    return () => { if (rafRef.current !== null) cancelAnimationFrame(rafRef.current); };
  }, [playing, timeline?.project_id, dialogueAudioKey, onToast]);

  useEffect(() => {
    if (playing && timeline && !dialogueAudioKey && currentTime >= timeline.duration) {
      setPlaying(false);
      setCurrentTime(0);
    }
  }, [playing, currentTime, timeline, dialogueAudioKey]);

  // Synchronize second <audio> for live BGM mix + auto-ducking (35% while voiceover plays)
  useEffect(() => {
    if (!playing || !timeline?.bgm_file || buffering || hiddenPackaging) {
      if (bgmAudioRef.current) bgmAudioRef.current.pause();
      return;
    }
    const bgmName = timeline.bgm_file;
    if (!bgmAudioRef.current || bgmTrackNameRef.current !== bgmName) {
      if (bgmAudioRef.current) bgmAudioRef.current.pause();
      const bgmAudio = new Audio(bgmAudioUrl(bgmName));
      bgmAudio.loop = true;
      bgmAudioRef.current = bgmAudio;
      bgmTrackNameRef.current = bgmName;
      const syncStart = () => {
        if (Number.isFinite(bgmAudio.duration) && bgmAudio.duration > 0) {
          bgmAudio.currentTime = currentTime % bgmAudio.duration;
        }
      };
      bgmAudio.addEventListener('loadedmetadata', syncStart, { once: true });
    }
    const bgmAudio = bgmAudioRef.current;
    const activeBeat = timeline.beats.find(
      (b) => currentTime >= b.start_sec && currentTime < b.start_sec + b.duration,
    );
    const voiceSpeaking = talkingHead || Boolean(
      activeBeat && currentTime - activeBeat.start_sec < activeBeat.audio_duration,
    );
    const baseVol = Math.max(0, Math.min(1, bgmPreview ?? timeline.bgm_volume));
    const targetVol = timeline.bgm_ducking && voiceSpeaking ? baseVol * 0.35 : baseVol;
    bgmAudio.volume = Math.max(0, Math.min(1, targetVol));
    if (talkingHead && Number.isFinite(bgmAudio.duration) && bgmAudio.duration > 0 &&
        Math.abs(bgmAudio.currentTime - currentTime % bgmAudio.duration) > 0.08) {
      bgmAudio.currentTime = currentTime % bgmAudio.duration;
    }
    if (bgmAudio.paused) {
      if (Number.isFinite(bgmAudio.duration) && bgmAudio.duration > 0) {
        bgmAudio.currentTime = currentTime % bgmAudio.duration;
      }
      void bgmAudio.play().catch(() => undefined);
    }
  }, [playing, talkingHead, hiddenPackaging, buffering, bgmPreview, timeline?.bgm_file, timeline?.bgm_volume, timeline?.bgm_ducking, timeline?.beats, currentTime]);

  useEffect(() => {
    return () => {
      if (audioRef.current) audioRef.current.pause();
      if (bgmAudioRef.current) bgmAudioRef.current.pause();
    };
  }, []);

  // Trigger corresponding beat audio WAV whenever playhead enters a beat during playback
  useEffect(() => {
    if (!timeline || talkingHead) return;
    const beat = timeline.beats.find(
      (b) => currentTime >= b.start_sec && currentTime < b.start_sec + b.duration,
    );
    if (beat && beat.beat_id !== activeBeatId) {
      setActiveBeatId(beat.beat_id);
    }
    if (!playing || !beat) return;
    const key = beat.beat_id + ':' + timeline.revision;
    if (playingBeatRef.current !== key) {
      playingBeatRef.current = key;
      if (audioRef.current) audioRef.current.pause();
      const audio = new Audio(beatAudioUrl(timeline.project_id, beat.beat_id, timeline.revision));
      audioRef.current = audio;
      const offsetInBeat = Math.max(0, currentTime - beat.start_sec);
      if (offsetInBeat < beat.audio_duration) {
        audio.currentTime = offsetInBeat;
        void audio.play().catch(() => undefined);
      }
    }
  }, [currentTime, playing, timeline, activeBeatId, talkingHead, seekVersion]);

  const dialogue = dialogueSource && <audio
        key={dialogueAudioKey}
        ref={dialogueRef}
        data-testid="dialogue-audio"
        preload="auto"
        onLoadStart={()=>{loaded.current=performance.now();}}
        onLoadedData={()=>performance.measure('yunyu.dialogue.decode',{start:loaded.current,end:performance.now()})}
        src={dialogueSource.url}
        onLoadedMetadata={e => {
          if (Number.isFinite(e.currentTarget.duration)) {
            e.currentTarget.currentTime = Math.min(currentTime, e.currentTarget.duration);
          }
        }}
        onWaiting={() => setBuffering(true)}
        onSeeking={() => setBuffering(true)}
        onSeeked={() => setBuffering(false)}
        onCanPlay={() => setBuffering(false)}
        onPlaying={() => setBuffering(false)}
        onEnded={() => { setPlaying(false); seek(0); }}
        onError={e => {
          const audio = e.currentTarget;
          // A later range request can get 409 after a non-audio edit. Retry with the current revision.
          if (latestDialogueUrl && audio.getAttribute('src') !== latestDialogueUrl) {
            audio.src = latestDialogueUrl;
            audio.currentTime = currentTime;
            if (playing) void audio.play().catch(err => {
              if (dialogueRef.current === audio && err.name !== 'AbortError') setPlaying(false);
            });
            return;
          }
          setPlaying(false);
          void diagnoseMediaError(audio.src).then(message => {
            if (dialogueRef.current === audio) onToast(message);
          });
        }}
      />;
  return {
    talkingHead, dialogue, playing, buffering, togglePlay, seek, seekVersion, currentTime,
    setPlaying, hiddenPackaging, setHiddenPackaging, activeBeatId, setActiveBeatId, bgmPreview, setBgmPreview,
  };
}
