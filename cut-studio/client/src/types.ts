export type ThemeMode = 'gallery-light' | 'darkroom';

export type WorkspaceTab = 'library' | 'copy' | 'voice' | 'cut' | 'canvas';

export type MediaRole = 'aroll_video' | 'broll_video' | 'kenburns_photo' | 'overlay_sticker';

export type SubtitleThemeId =
  | 'classic'
  | 'blackgold'
  | 'warm'
  | 'cyan'
  | 'pink'
  | 'green'
  | 'red'
  | 'mono';

export type SubtitleStyleCode = '01' | '02' | '03';

export type TransitionKind = 'cut' | 'dissolve' | 'smoothleft' | 'smoothup' | 'fadeblack';

export type FramingMode = 'smart_crop' | 'blur_pad';

export type CameraMotion = 'none' | 'gentle_push' | 'kenburns_in' | 'kenburns_out' | 'punch_in';

export type WidgetKind =
  | 'sticker_image'
  | 'time_location_badge'
  | 'key_stat_callout'
  | 'chapter_headline';

export type WidgetAnimation = 'pop_card' | 'fan_stack' | 'slide_up' | 'type_pill';

export type WidgetSfx = 'pop' | 'ding' | 'whoosh' | 'shutter' | 'none';

export type VoiceProvider =
  | 'mlx_qwen3'
  | 'aliyun_bailian'
  | 'minimax'
  | 'fish_audio'
  | 'doubao'
  | 'custom_endpoint'
  | 'edge_preset';

export type VoiceProtocol = 'custom_openai' | 'custom_sovits' | 'custom_http';

export type LlmProtocol = 'openai_compatible' | 'gemini_native' | 'anthropic';

interface EndpointSummary<Protocol> {
  id: string;
  name: string;
  protocol: Protocol;
  base_url: string;
  model_name: string;
  created_at: string;
  has_api_key: boolean;
}

export type LlmRegion = 'cn' | 'overseas' | 'local';
export type LlmEndpoint = EndpointSummary<LlmProtocol> & { region?: LlmRegion };

export interface LlmEndpointForm {
  region?: LlmRegion;
  protocol: LlmProtocol;
  base_url: string;
  model_name?: string;
  api_key?: string;
}

export type LlmEndpointProbe =
  | { endpoint_id: string; endpoint?: never }
  | { endpoint: LlmEndpointForm; endpoint_id?: never };

export interface CopyConfig {
  persona: string;
  default_endpoint_id: string;
  custom_banned_words: string;
  link_parser: { base_url: string; has_api_key: boolean };
}

export type CopyMode = 'polish' | 'expand' | 'clone';
export type CopyPlatform = 'douyin' | 'channels' | 'xiaohongshu';
export type CopyStyle = 'story' | 'tips' | 'pain_contrast';
export type CopyTargetSec = 30 | 45 | 60 | 90;

export interface CopyHook {
  style: '反差悬念' | '结果前置' | '痛点共鸣';
  text: string;
}

export interface CopyBeat {
  id: string;
  role: string;
  text: string;
  visual_hint: string;
}

export interface BannedWordHit {
  word: string;
  category: string;
  suggestion: string;
  beat_index: number;
  /** Half-open Unicode code-point range within the original beat. */
  start: number;
  end: number;
}

export interface CopyDiagnostics {
  char_count: number;
  estimated_sec: number;
  target_sec: CopyTargetSec;
  hook_char_count: number;
  hook_too_long: boolean;
  duration_status: 'short' | 'ok' | 'long';
  banned_hits: BannedWordHit[];
}

interface CopyContent {
  title: string;
  hooks: CopyHook[];
  selected_hook_index: number;
  beats: CopyBeat[];
  hashtags: string[];
  viral_notes: string;
  structure_breakdown: string;
}

export interface CopyGenerateResult extends CopyContent {
  needs_user_story: boolean;
  clean_script: string;
  diagnostics: CopyDiagnostics;
  model_used: string;
  latency_ms: number;
}

interface CopyOptions {
  mode: CopyMode;
  platform: CopyPlatform;
  style: CopyStyle;
  target_sec: CopyTargetSec;
}

export interface CopyGenerateRequest extends Partial<CopyOptions> {
  endpoint_id?: string | null;
  action?: 'generate' | 'hooks_only' | 'rewrite_beat';
  use_library_context?: boolean;
  source_text?: string;
  reference_text?: string;
  extra_instruction?: string;
  existing_result?: CopyContent | null;
  beat_index?: number | null;
}

export type CopyCheckRequest = {
  target_sec?: CopyTargetSec;
  apply_replacements?: boolean;
} & (
  | { text: string; beats?: never }
  | { beats: Array<CopyBeat | string>; text?: never }
);

export interface CopyDraft extends CopyOptions {
  id: string;
  title: string;
  source_text: string;
  reference_text: string;
  reference_url: string;
  result: Partial<CopyGenerateResult>;
  selected_hook_index: number;
  endpoint_id: string | null;
  updated_at: string;
}

export interface ConcatInfo {
  installed: boolean;
  version?: string | null;
  app_path?: string | null;
  [key: string]: unknown;
}

export interface HealthResponse {
  canvas_schema?: 1 | null;
  ok: boolean;
  version: string;
  arch: string;
  videotoolbox: boolean;
  ffmpeg_version?: string | null;
  ffprobe_version?: string | null;
  nonfree_warning?: boolean;
  concat: ConcatInfo;
}

export interface PublicConfig {
  copy: CopyConfig;
  vlm: {
    provider: 'local' | 'openai_compatible';
    base_url: string;
    model: string;
    has_api_key: boolean;
  };
  providers: Record<'aliyun_bailian' | 'minimax' | 'fish_audio' | 'doubao', { base_url: string; has_api_key: boolean }>;
}

export interface TaxonomyTag {
  name: string;
  aliases: string[];
}

export interface TaxonomyDomain {
  id: string;
  label: string;
  builtin?: boolean;
  keywords?: string[];
  tags: TaxonomyTag[];
}

export interface SubtitleTheme {
  label: string;
  '01': string;
  '02': string;
  '03': string;
}

export interface MediaRoot {
  id: string;
  label: string;
  path: string;
  enabled: boolean;
  allow_api: boolean;
  online: boolean;
  default_domain?: string | null;
  default_tags?: string[];
  unmatched_policy?: 'include' | 'pending';
  pending_count?: number;
  clip_count?: number;
}

export type TriageAction = 'include' | 'exclude' | 'pending';

export type TriageEntryType = 'dir' | 'file';

export type TriageUnmatchedPolicy = 'include' | 'pending';

export type TriageDeleteMode = 'macos_trash' | 'quarantine';

export interface TriageVolume {
  fs_type: string;
  is_local: boolean;
  trash_supported: boolean;
  recommended_delete_mode: TriageDeleteMode;
}

export interface TriageSummary {
  directories: number;
  files: number;
  include: number;
  exclude: number;
  pending: number;
}

export interface TriageSession {
  identity: string;
  session_id: string;
  root_id: string | null;
  path: string;
  label: string;
  default_domain: string | null;
  default_tags: string[];
  unmatched_policy: TriageUnmatchedPolicy;
  volume: TriageVolume;
  summary: TriageSummary;
}

export interface TriageRuleInput {
  rel_path: string;
  entry_type: TriageEntryType;
  action: TriageAction;
  domain_group?: string | null;
  tags?: string[];
}

export interface TriageRule extends TriageRuleInput {
  id: string;
  root_id: string;
  updated_at: string;
}

export interface TriageEntry {
  rel_path: string;
  name: string;
  entry_type: TriageEntryType;
  media_type: 'image' | 'video' | null;
  media_count: number;
  media_count_capped: boolean;
  is_container: boolean;
  action: TriageAction;
  confidence: string;
  reason: string;
  suggested_domain: string | null;
  suggested_domain_label: string | null;
  rule: TriageRule | null;
  in_use_by_projects: string[];
}

export interface TriageEntries {
  rel_path: string;
  auto_expanded_path: string | null;
  entries: TriageEntry[];
}

export interface TriageSample {
  rel_path: string;
  name: string;
  media_type: 'image' | 'video';
  thumb_url: string;
  stream_url: string;
}

export interface TriageCommitPayload {
  label?: string | null;
  default_domain?: string | null;
  default_tags?: string[];
  unmatched_policy: TriageUnmatchedPolicy;
  rules: TriageRuleInput[];
  auto_scan: boolean;
}

export interface TriageCommitResult {
  root_id: string;
  job_id: string | null;
}

export interface TriageMovedItem {
  rel_path: string;
  destination: string | null;
}

export interface TriageBlockedItem {
  rel_path: string;
  in_use_by_projects: string[];
}

export interface TriageFailedItem {
  rel_path: string;
  error: string;
}

export interface TriageTrashResult {
  moved: TriageMovedItem[];
  blocked: TriageBlockedItem[];
  failed: TriageFailedItem[];
}

export interface TriageRevealResult {
  path: string;
}

export interface TagDetail {
  tag: string;
  source: string;
  state: 'auto' | 'confirmed' | 'rejected';
}

export interface AudioStream {
  index: number;
  audio_stream_index: number;
  codec: string;
  channels: number;
  sample_rate: number;
  start_pts_sec: number;
  av_offset_sec: number;
  duration: number | null;
}

export interface ClipConsent {
  event_id: string | null;
  publish_consent: 'unknown' | 'approved' | 'denied';
  contains_minor: boolean;
  minor_guardian_consent: 'na' | 'unknown' | 'approved';
  redacted_asset_hash: string | null;
}

export interface ClipItem extends ClipConsent {
  file_event_id?: string | null;
  avg_fps?: number | null;
  r_fps?: number | null;
  is_vfr?: boolean | null;
  start_pts_sec?: number | null;
  color_transfer?: string | null;
  manual_hidden?: boolean;
  is_hdr?: boolean | null;
  audio_streams?: AudioStream[] | null;
  id: string;
  file_id: string;
  root_id: string;
  path: string;
  relative_path: string;
  event: string;
  media_type: 'video' | 'image';
  media_role: MediaRole;
  media_role_source: string;
  in_sec: number;
  out_sec: number;
  caption: string;
  ocr_text: string;
  open_tags: string[];
  tags: string[];
  tag_details: TagDetail[];
  domain_group: string;
  subject_x: number;
  usable: boolean;
  duration: number;
  width: number;
  height: number;
  fps: number;
  shot_at: string | null;
  online: boolean;
  score?: number;
}

export interface ReviewCandidate {
  clip_id: string;
  tag: string;
  score: number;
  caption: string;
  ocr_text: string;
  media_role: MediaRole;
  domain_group: string;
}

export type VoiceEndpoint = EndpointSummary<VoiceProtocol>;

export interface VoiceEndpointForm extends Pick<VoiceEndpoint, 'name' | 'protocol' | 'base_url' | 'model_name'> {
  api_key: string;
  config?: Record<string, unknown>;
}

export interface VoiceProfile {
  id: string;
  name: string;
  provider: VoiceProvider;
  endpoint_id: string | null;
  model_name: string;
  ref_text: string;
  external_voice_id: string | null;
  created_at: string;
  has_reference: boolean;
}

export interface BootstrapResponse {
  config: PublicConfig;
  taxonomy: TaxonomyDomain[];
  subtitle_themes: Record<SubtitleThemeId, SubtitleTheme>;
  voices: VoiceProfile[];
  voice_endpoints: VoiceEndpoint[];
  llm_endpoints: LlmEndpoint[];
  bgm: string[];
  roots: MediaRoot[];
  review_counts: Record<string, number>;
}

export interface TransitionSpec {
  kind: TransitionKind;
  duration: number;
  sfx: 'whoosh' | 'none';
}

export interface VisualCut {
  cut_id: string;
  clip_id: string;
  source_in: number;
  duration: number;
  framing: FramingMode;
  camera_motion: CameraMotion;
  transition_out: TransitionSpec;
}

export interface MotionWidget {
  start_word_id?: string | null;
  source_id?: string | null;
  src_in?: number | null;
  widget_id: string;
  kind: WidgetKind;
  clip_id: string | null;
  clip_ids: string[];
  primary_text: string;
  secondary_text: string;
  animation: WidgetAnimation;
  start_offset: number;
  duration: number | null;
  scale: number;
  x_percent: number;
  y_percent: number;
  tilt_deg: number;
  sfx: WidgetSfx;
}

export interface BeatCandidate {
  clip_id: string;
  caption: string;
  media_role: MediaRole;
  source_in: number;
  source_out: number;
  score: number;
}

export interface ArollSourceRef {
  clip_id: string;
  audio_stream_index: number;
  source_fps: number;
  is_vfr: boolean;
  start_pts_sec: number;
  av_offset_sec: number;
  color_transfer: string;
  is_hdr: boolean;
  duration: number;
}

export interface SourceInstance extends ArollSourceRef {
  source_id: string;
  file_id: string;
  filename: string;
  content_hash: string;
  single_speaker: boolean;
  transcription_status: 'ready'|'no_speech'|'unavailable';
  failure_reason?: string | null;
  retryable: boolean;
  gain_db: number;
  stream_index: number;
}
export interface SourceInterval {
  source_id?: string | null;
  src_in: number;
  src_out: number;
}

export interface WordToken extends SourceInterval {
  readonly emphasis?: boolean;
  word_id: string;
  asr_text: string;
  display_text: string;
  confidence: number;
  protected_flags: string[];
}

export interface KeepSpan extends SourceInterval {
  span_id: string;
  fade_ms: number;
}

export interface BrollCover {
  source_id?: string | null;
  cover_id: string;
  clip_id: string;
  broll_src_in: number;
  anchor_kind: 'semantic_words' | 'cut_boundary';
  start_word_id?: string | null;
  end_word_id?: string | null;
  src_in?: number | null;
  src_out?: number | null;
  cut_boundary_id?: string | null;
  offset_before_cut?: number;
  duration?: number | null;
  framing: FramingMode;
  camera_motion: CameraMotion;
  audio_policy: 'mute';
}

export interface UserLock {
  source_id?: string | null;
  lock_id: string;
  target_kind: 'word' | 'keep_span' | 'cover' | 'cut_boundary' | 'widget';
  target_id: string;
}

export interface CutBoundary {
  out_sample?: number | null;
  left_source_id?: string;
  right_source_id?: string;
  cut_boundary_id: string;
  left_src_out: number;
  right_src_in: number;
  out_f: number;
}

interface FrameRange {
  out_start_f: number;
  out_end_f: number;
}

export type MappedWord = WordToken & FrameRange;

export interface CompiledVisualSegment extends FrameRange {
  source_id?: string | null;
  track: 'aroll' | 'broll';
  clip_id: string;
  src_in: number;
  duration: number;
  camera_motion: CameraMotion;
  framing: FramingMode;
  span_id: string | null;
  cover_id: string | null;
}

export interface TalkingHeadCreate {
  title: string;
  aroll_clip_id: string;
  audio_stream_index?: number;
  reference_script?: string | null;
  event_id?: string | null;
}

export interface PlanRequest {
  base_revision: number;
  endpoint_id?: string | null;
  single_speaker?: boolean;
}

export interface WordRange {
  start_word_id: string;
  end_word_id: string;
}

export type PlanSuggestion =
  | (SourceInterval & { kind: 'silence'; keep_sec: number })
  | (WordRange & { kind: 'retake' })
  | (WordRange & { kind: 'broll'; clip_id: string; duration: number; broll_src_in: number; anchor_kind: 'semantic_words' });

export type NumberWarning = WordRange & { kind: 'number_conflict'; evidence_hash?: string; options?: string[] };
export interface Confirmation extends WordRange { evidence_hash:string; value:string }
export interface Intent {
  widgets?: MotionWidget[];
  number_confirmations?: Confirmation[];
  emphasis_ranges?: WordRange[];
  mix_preset?: 'original'|'broadcast';
}
export interface MultiCreate {
  title:string;
  aroll_sources:{clip_id:string; audio_stream_index:number; single_speaker:boolean}[];
  event_id:string|null;
  reference_script:string|null;
  allow_workspace_broll:boolean;
  allow_duplicate_sources:boolean;
  auto_trim_silences:boolean;
  async:true;
}


export interface PlanResult {
  project_id: string;
  base_revision: number;
  mode: 'local' | 'llm';
  suggestions: PlanSuggestion[];
  warnings: NumberWarning[];
  fallback_reason: 'no_transcript' | 'unavailable' | 'limit' | 'invalid_response' | null;
}

export interface WidgetPreview {
  widget_id: string;
  canvas_width: number;
  canvas_height: number;
  start_f: number | null;
  end_f: number | null;
  png_url: string;
  baked_tilt_and_shadow: true;
}

export interface TimelineBeat {
  words: WordToken[];
  widget_candidates: MotionWidget[];
  audio_version: string | null;
  beat_id: string;
  text: string;
  subtitle_style: SubtitleStyleCode;
  audio_url: string;
  audio_duration: number;
  waveform_peaks: number[];
  pause_after: number;
  intent_tags: string[];
  aroll_clip: VisualCut | null;
  cuts: VisualCut[];
  widgets: MotionWidget[];
  candidates: BeatCandidate[];
  start_sec: number;
  duration: number;
}

export interface TimelineSpec extends Intent {
  history_group_id?: string;
  timeline_version?: number;
  aroll_sources?: SourceInstance[];
  dialogue_key?: string;
  allow_workspace_broll?: boolean;
  auto_trim_silences?: boolean;
  caption_pages?: (FrameRange & {word_ids:string[]; text:string; scale:number})[];
  widget_windows?: (FrameRange & {widget_id:string})[];
  event_id: string | null;
  aroll_source: ArollSourceRef | null;
  transcription_status: 'ready' | 'no_speech' | 'unavailable' | null;
  reference_script: string | null;
  words: WordToken[];
  keep_spans: KeepSpan[];
  covers: Array<BrollCover & { readonly orphaned: boolean }>;
  user_locks: UserLock[];
  readonly dialogue_url: string | null;
  readonly mapped_words: MappedWord[];
  readonly cut_boundaries: CutBoundary[];
  readonly render_segments: CompiledVisualSegment[];
  revision: number;
  project_id: string;
  base_mode: 'voice_beats' | 'talking_head_aroll';
  title: string;
  voice_profile_id: string;
  beats: TimelineBeat[];
  bgm_file: string | null;
  bgm_volume: number;
  bgm_ducking: boolean;
  subtitle_theme: SubtitleThemeId;
  subtitle_font_size: number;
  subtitle_y_percent: number;
  duration: number;
}

export interface ProjectSummary {
  revision: number;
  id: string;
  title: string;
  updated_at: string;
  rendered: boolean | number;
}

export interface BeatPatch {
  audio_version?: string | null;
  words?: WordToken[];
  beat_id: string;
  text?: string;
  pause_after?: number;
  subtitle_style?: SubtitleStyleCode;
  aroll_clip?: VisualCut | null;
  cuts?: VisualCut[];
  widgets?: MotionWidget[];
}

export interface ProjectPatch extends Intent {
  source_order?: string[];
  base_revision?: number;
  event_id?: string | null;
  keep_spans?: KeepSpan[];
  covers?: BrollCover[];
  words?: Pick<WordToken, 'word_id' | 'display_text'>[];
  user_locks?: UserLock[];
  voice_profile_id?: string;
  title?: string;
  base_mode?: 'voice_beats' | 'talking_head_aroll';
  beats?: BeatPatch[];
  beat_order?: string[];
  bgm_file?: string | null;
  bgm_volume?: number;
  bgm_ducking?: boolean;
  subtitle_theme?: SubtitleThemeId;
  subtitle_font_size?: number;
  subtitle_y_percent?: number;
}

export type StorageTarget = 'proxies' | 'media_cache' | 'temp_and_orphans' | 'models';

export type RevealFolder = 'data' | 'models' | 'bgm' | 'projects';

export interface StorageCategory {
  label: string;
  bytes: number;
  file_count: number;
  cleanable: boolean;
}

export interface StorageStatus {
  data_dir: string;
  disk_total_bytes: number;
  disk_free_bytes: number;
  categories: Record<StorageTarget | 'projects', StorageCategory>;
}

export interface StorageClearResult {
  freed_bytes: number;
  storage: StorageStatus;
}

export interface BgmUploadResponse {
  name: string;
  bgm: string[];
}

export interface ImportedFilesResponse {
  root: MediaRoot;
  clips: ClipItem[];
}

export interface ElectronCacheClearResult {
  beforeBytes: number;
  afterBytes: number;
  freedBytes: number;
}

export interface DowngradeEntry {
  clip_id: string;
  operation: 'HDR_TO_SDR_BT709' | 'VFR_TO_CFR_30';
  color_transfer?: string;
}

export interface RenderResult extends Record<string, unknown> {
  downgrade_report?: DowngradeEntry[];
}

export interface JobSnapshot<T = Record<string, unknown>> {
  id: string;
  kind: string;
  status: 'queued' | 'running' | 'paused' | 'succeeded' | 'failed' | 'cancelled';
  progress:
    | number
    | {
        current?: number;
        total?: number;
        percent?: number;
        stage?: string;
        message?: string;
        detail?: string;
        [key: string]: unknown;
      }
    | null;
  result: T | null;
  error: string | null;
  event_id?: number;
}

export interface VoicePreviewResult {
  blobUrl: string;
  duration: number;
  sampleRate: number;
  peaks: number[];
}

export interface BackendStatusInfo {
  url: string;
  ready: boolean;
  spawnedByMe: boolean;
  error?: string;
}

export interface YunyuDesktopBridge {
  backendUrl: string;
  bindWorkspace: (workspace: string, epoch: string) => boolean;
  downloadOutput: (project: string, revision: number, epoch: string) => Promise<'completed'|'cancelled'|'interrupted'>;
  setDialogueRevision: (project: string, first: number, latest: number, key: string, epoch: string) => void;
  reconnect: () => Promise<void>;
  preference: (key: string, value?: string | null) => { value: string | null; error?: string };
  isElectron: boolean;
  platform: string;
  appVersion: string;
  getPathForFile: (file: File) => string;
  getBackendStatus: () => Promise<BackendStatusInfo>;
  onBackendStatus: (listener: (status: BackendStatusInfo) => void) => () => void;
  openExternal: (url: string) => Promise<void>;
  pickFolder?: () => Promise<string | null>;
  getElectronCacheSize?: () => Promise<number>;
  clearElectronCache?: () => Promise<ElectronCacheClearResult>;
}

declare global {
  interface Window {
    flushStudio?: () => Promise<boolean>;
    yunyuDesktop?: YunyuDesktopBridge;
  }
}
