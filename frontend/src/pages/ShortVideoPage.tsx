import { useEffect, useMemo, useRef, useState } from "react";
import {
  ArrowRight, Subtitles, CheckCircle, DownloadSimple, FilmSlate, MagicWand, MagnifyingGlass,
  Scissors, Sparkle, UploadSimple, VideoCamera, WarningCircle, XCircle,
} from "@phosphor-icons/react";
import { get, post, shortVideoEventStream } from "../api";
import { AsyncButton, EmptyState, Skeleton, useToast } from "../components/ui";

type TabId = "subtitle" | "match" | "draft" | "roughcut" | "review" | "news" | "cover" | "pexels" | "benchmark";
type SubtitleLine = { text: string; start: number; end: number; style: string; theme?: string };
type Plan = { lines: SubtitleLine[]; coverage: number; line_count: number; style_counts: Record<string, number>; warnings: string[]; min_chars: number; max_chars: number };
type MatchRow = { line: string; category: string; files: string[]; score: number; reason: string; alternatives: { category: string; score: number }[] };
type AudioItem = { name: string; source: "output" | "music"; label: string; download_url: string; updated_at?: string };
type DraftRow = { draft_id: string; name: string; created_at: string; duration?: number; subtitle_count?: number; video_segment_count?: number };
type RoughSegment = { index: number; text: string; start: number; end: number; duration: number; keep: boolean; reason: string };
type RoughWord = { index: number; text: string; start: number; end: number; duration: number; segment_index: number; keep: boolean; reason: string; synthetic?: boolean };
type ReviewProject = { draft_id: string; name: string; status: string; tags: string[]; notes: string; checklist: Record<string, boolean>; versions: { version: number; label: string; created_at: string }[]; plan?: any; manifest?: any };
type VisualCategory = { name: string; count: number; tags?: string[] };
type RoughPlan = { duration: number; segments: RoughSegment[]; words?: RoughWord[]; keeps: any[]; cuts: any[]; subtitles: SubtitleLine[]; retained_seconds: number; removed_seconds: number; compression_ratio: number; kept_count: number; deleted_count: number; deleted_word_count?: number; word_count?: number };
type PexelsItem = { id: number; duration: number; width: number; height: number; url: string; image: string; author: string; download_url: string; quality?: string };

const TABS: { id: TabId; label: string; icon: typeof Subtitles }[] = [
  { id: "subtitle", label: "字幕工坊", icon: Subtitles },
  { id: "match", label: "素材匹配", icon: Sparkle },
  { id: "draft", label: "剪映草稿", icon: FilmSlate },
  { id: "roughcut", label: "口播粗剪", icon: Scissors },
  { id: "review", label: "审阅台", icon: CheckCircle },
  { id: "news", label: "新闻视频", icon: FilmSlate },
  { id: "cover", label: "封面标题", icon: WarningCircle },
  { id: "pexels", label: "在线素材", icon: MagnifyingGlass },
  { id: "benchmark", label: "对标拆解", icon: Sparkle },
];

const PRESETS = [
  { key: "balanced", label: "均衡 5-15 字" },
  { key: "large", label: "大字 4-11 字" },
  { key: "dense", label: "信息流 6-18 字" },
];

const SAMPLE = "很多人第一次来小城拍婚礼，最担心的不是价格，而是当天流程会不会乱。我们从早上接亲开始跟拍，一直记录到晚宴结束，中途不会打断你们，也不会让你们反复摆拍，成片会在七个工作日内交付。";

export function ShortVideoPage({ accountId, isAdmin }: { accountId: string; isAdmin?: boolean }) {
  const { notify } = useToast();
  const [tab, setTab] = useState<TabId>("subtitle");
  const [loading, setLoading] = useState(true);
  const [overview, setOverview] = useState<any>({ categories: [], drafts: [], subtitle_presets: {} });
  const [audio, setAudio] = useState<AudioItem[]>([]);
  const [drafts, setDrafts] = useState<DraftRow[]>([]);

  const [text, setText] = useState("");
  const [preset, setPreset] = useState("balanced");
  const [minChars, setMinChars] = useState(5);
  const [maxChars, setMaxChars] = useState(15);
  const [duration, setDuration] = useState(36);
  const [fontSize, setFontSize] = useState(68);
  const [plan, setPlan] = useState<Plan | null>(null);
  const [srt, setSrt] = useState("");
  const [ass, setAss] = useState("");
  const [subtitleBusy, setSubtitleBusy] = useState("");
  const [coverageMessage, setCoverageMessage] = useState("");

  const [matches, setMatches] = useState<MatchRow[]>([]);
  const [matchBusy, setMatchBusy] = useState(false);
  const [selectedCategories, setSelectedCategories] = useState<string[]>([]);

  const [draftName, setDraftName] = useState("");
  const [audioName, setAudioName] = useState("");
  const [theme, setTheme] = useState("classic");
  const [themeList, setThemeList] = useState<any[]>([]);
  const [subtitleTemplates, setSubtitleTemplates] = useState<any[]>([]);
  const [composeTemplates, setComposeTemplates] = useState<any[]>([]);
  const [titleText, setTitleText] = useState("");
  const [editDraftId, setEditDraftId] = useState("");
  const [editLines, setEditLines] = useState("");
  const [draftEditBusy, setDraftEditBusy] = useState("");
  const [draftSegments, setDraftSegments] = useState<any[]>([]);
  const [replaceCategory, setReplaceCategory] = useState("");
  const [replaceTarget, setReplaceTarget] = useState("");
  const [autoMatch, setAutoMatch] = useState(true);
  const [addEffects, setAddEffects] = useState(false);
  const [draftBusy, setDraftBusy] = useState(false);
  const [draftResult, setDraftResult] = useState<any>(null);
  const [pipelineJob, setPipelineJob] = useState<any>(null);
  const [pipelineResult, setPipelineResult] = useState<any>(null);
  const [pipelineBusy, setPipelineBusy] = useState(false);

  const [deletedWordIndices, setDeletedWordIndices] = useState<number[]>([]);
  const [reviewDraftId, setReviewDraftId] = useState("");
  const [reviewProject, setReviewProject] = useState<ReviewProject | null>(null);
  const [reviewBusy, setReviewBusy] = useState("");
  const [reviewVersionLabel, setReviewVersionLabel] = useState("");
  const [reviewDiff, setReviewDiff] = useState<any>(null);
  const [visualCategories, setVisualCategories] = useState<VisualCategory[]>([]);
  const [visualAssets, setVisualAssets] = useState<any[]>([]);
  const [visualBusy, setVisualBusy] = useState(false);
  const [tagMatchRows, setTagMatchRows] = useState<any[]>([]);
  const [bilingualText, setBilingualText] = useState("");
  const [alignLines, setAlignLines] = useState("");
  const [heatmapUrl, setHeatmapUrl] = useState("");
  const [layoutPreset, setLayoutPreset] = useState("full");
  const [watermarkText, setWatermarkText] = useState("云屿摄影");
  const [pipEnabled, setPipEnabled] = useState(false);
  const [pipSource, setPipSource] = useState("");
  const [packagingEnabled, setPackagingEnabled] = useState(false);
  const [packagingSource, setPackagingSource] = useState("");
  const [packagingOpacity, setPackagingOpacity] = useState(100);
  const [musics, setMusics] = useState<any[]>([]);
  const [backgroundMusic, setBackgroundMusic] = useState("");
  const [batchScripts, setBatchScripts] = useState("");
  const [batchBusy, setBatchBusy] = useState(false);
  const [batchResults, setBatchResults] = useState<any[]>([]);
  const [roughFile2, setRoughFile2] = useState<File | null>(null);
  const [roughFileId, setRoughFileId] = useState("");
  const [roughFile, setRoughFile] = useState<File | null>(null);
  const [roughJob, setRoughJob] = useState<any>(null);
  const [roughPlan, setRoughPlan] = useState<RoughPlan | null>(null);
  const [roughSource, setRoughSource] = useState("");
  const [roughBusy, setRoughBusy] = useState("");
  const [roughDraft, setRoughDraft] = useState<any>(null);
  const pollRef = useRef<number | null>(null);
  const streamRef = useRef<EventSource | null>(null);

  const [coverImageCategory, setCoverImageCategory] = useState("");
  const [coverTitles, setCoverTitles] = useState("");
  const [coverBusy, setCoverBusy] = useState(false);
  const [coverResult, setCoverResult] = useState<any>(null);
  const [ttsEngine, setTtsEngine] = useState("windows");
  const [ttsProfile, setTtsProfile] = useState("");
  const [ttsBusy, setTtsBusy] = useState(false);
  const [ttsJob, setTtsJob] = useState<any>(null);
  const [newsTitle, setNewsTitle] = useState("");
  const [newsBody, setNewsBody] = useState("");
  const [newsCategory, setNewsCategory] = useState("");
  const [newsJob, setNewsJob] = useState<any>(null);
  const [newsBusy, setNewsBusy] = useState("");
  const [newsResult, setNewsResult] = useState<any>(null);
  const [benchmarkText, setBenchmarkText] = useState("");
  const [benchmarkResult, setBenchmarkResult] = useState("");
  const [benchmarkBusy, setBenchmarkBusy] = useState(false);

  const [query, setQuery] = useState("city night");
  const [pexelsItems, setPexelsItems] = useState<PexelsItem[]>([]);
  const [pexelsBusy, setPexelsBusy] = useState("");

  const accountQuery = accountId ? "?account_id=" + encodeURIComponent(accountId) : "";

  const watchShortJob = (
    jobId: string,
    onProgress: (job: any, event: string) => void,
    onTerminal: (job: any, event: string) => void,
  ) => {
    if (streamRef.current) streamRef.current.close();
    const stream = shortVideoEventStream(jobId, 0, accountId);
    streamRef.current = stream;
    const consume = (event: MessageEvent, name: string) => {
      let data: any = {};
      try { data = JSON.parse(event.data || "{}"); } catch { return; }
      const job = {
        id: jobId,
        status: data.status || (name === "job.completed" ? "completed" : name === "job.failed" ? "failed" : "running"),
        progress: Number(data.progress || 0), message: data.message || "", result: data.result || null, error: data.error || "",
      };
      onProgress(job, name);
      if (["job.completed", "job.failed"].includes(name)) {
        stream.close();
        if (streamRef.current === stream) streamRef.current = null;
        onTerminal(job, name);
      }
    };
    ["job.queued", "job.started", "job.progress", "job.completed", "job.failed"].forEach((name) => {
      stream.addEventListener(name, (event) => consume(event as MessageEvent, name));
    });
    stream.onerror = () => {
      // EventSource reconnects by itself and replays from Last-Event-ID.
      // A transient network interruption should not make the job fail.
    };
    return stream;
  };

  const loadOverview = async () => {
    setLoading(true);
    try {
      const [data, audioData, themeData, templateData] = await Promise.all([
        get<any>("/api/shortvideo/overview" + accountQuery),
        get<any>("/api/shortvideo/audio" + accountQuery),
        get<any>("/api/shortvideo/themes"),
        get<any>("/api/templates"),
      ]);
      setOverview(data || {});
      setDrafts(data?.drafts || []);
      setAudio(audioData?.items || []);
      setMusics((audioData?.items || []).filter((item: any) => item.source === "music"));
      setThemeList(themeData?.items || []);
      try {
        const visual = await get<any>("/api/shortvideo/visual-tags" + accountQuery);
        setVisualCategories(visual?.categories || []);
        setVisualAssets(visual?.assets || []);
      } catch {}
      const templates = Array.isArray(templateData) ? templateData : [];
      setSubtitleTemplates(templates.filter((item: any) => item.type === "subtitle"));
      setComposeTemplates(templates.filter((item: any) => item.type === "compose"));
    } catch (error: any) {
      notify(error.message || "短视频工厂加载失败", "error");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadOverview();
    return () => {
      if (pollRef.current) window.clearInterval(pollRef.current);
      if (streamRef.current) streamRef.current.close();
    };
  }, [accountId]);

  const applyPreset = (key: string) => {
    setPreset(key);
    const row = (overview?.subtitle_presets || {})[key];
    if (row) { setMinChars(row.min_chars); setMaxChars(row.max_chars); }
  };

  const planLocal = async () => {
    if (!text.trim()) { notify("请先粘贴口播文案", "error"); return; }
    setSubtitleBusy("local");
    setCoverageMessage("");
    try {
      const result = await post<any>("/api/shortvideo/subtitles/plan", { text, min_chars: minChars, max_chars: maxChars, duration_seconds: duration });
      setPlan(result.plan); setSrt(result.srt); setAss(result.ass);
      setCoverageMessage(result.plan.coverage >= 0.98 ? "原文完整，可以进入草稿。" : "覆盖率偏低，请检查是否改写了原文。");
      notify("字幕拆分完成");
    } catch (error: any) { notify(error.message, "error"); }
    finally { setSubtitleBusy(""); }
  };

  const planAI = async () => {
    if (!text.trim()) { notify("请先粘贴口播文案", "error"); return; }
    setSubtitleBusy("ai");
    setCoverageMessage("");
    try {
      const result = await post<any>("/api/shortvideo/subtitles/ai-plan", { text, min_chars: minChars, max_chars: maxChars, duration_seconds: duration });
      setPlan(result.plan); setSrt(result.srt); setAss(result.ass);
      setCoverageMessage(result.retry_hint || "AI 分行完成，原文覆盖率 " + (result.plan.coverage * 100).toFixed(0) + "%。");
      notify(result.coverage_ok ? "AI 分行完成" : "AI 分行有改动，请检查覆盖率", result.coverage_ok ? "success" : "info");
    } catch (error: any) { notify(error.message, "error"); }
    finally { setSubtitleBusy(""); }
  };

  const copy = async (value: string, label: string) => {
    if (!value) { notify("还没有" + label, "error"); return; }
    try { await navigator.clipboard.writeText(value); notify(label + "已复制"); }
    catch { notify("复制失败，请手动选择文本", "error"); }
  };

  const downloadText = (value: string, filename: string, type = "text/plain") => {
    if (!value) return;
    const blob = new Blob([value], { type: type + ";charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url; link.download = filename; link.click();
    URL.revokeObjectURL(url);
  };

  const currentLines = () => plan?.lines?.map((line) => line.text) || text.split(/[。！？\n]/).map((line) => line.trim()).filter(Boolean);

  const runMatch = async () => {
    const lines = currentLines();
    if (!lines.length) { notify("请先在字幕工坊生成字幕，或粘贴文案", "error"); return; }
    setMatchBusy(true);
    try {
      const result = await post<any>("/api/shortvideo/materials/match", { lines, account_id: accountId });
      setMatches(result.matches || []);
      notify("已匹配 " + (result.matches?.filter((item: MatchRow) => item.files?.length).length || 0) + " 行");
    } catch (error: any) { notify(error.message, "error"); }
    finally { setMatchBusy(false); }
  };

  const toggleCategory = (name: string) => {
    setSelectedCategories((current) => current.includes(name) ? current.filter((item) => item !== name) : [...current, name]);
  };

  const buildDraft = async () => {
    if (!plan?.lines?.length) { notify("请先生成字幕", "error"); return; }
    setDraftBusy(true);
    setDraftResult(null);
    try {
      const result = await post<any>("/api/shortvideo/jianying/draft", {
        account_id: accountId,
        name: draftName.trim() || "云屿草稿-" + new Date().toLocaleDateString("zh-CN"),
        text,
        lines: plan.lines.map((line) => line.text),
        audio_name: audioName,
        audio_source: audio.find((item) => item.name === audioName)?.source || "output",
        audio_duration: duration,
        categories: selectedCategories,
        auto_match: autoMatch,
        add_sound_effects: addEffects,
        font_size: fontSize,
        theme,
        title_lines: titleText.split(/\n/).map((line) => line.trim()).filter(Boolean),
        min_chars: minChars,
        max_chars: maxChars,
        layout: layoutPreset,
        watermark_text: watermarkText,
        background_music_name: backgroundMusic,
        pip_clips: pipEnabled && pipSource ? [{ asset_id: pipSource, start: 0.5, duration: 3, x: 0.34, y: -0.34, scale: 0.34 }] : [],
        packaging_clips: packagingEnabled && packagingSource ? [{ asset_id: packagingSource, start: 0, duration, x: 0, y: 0, scale: 1, alpha: packagingOpacity / 100 }] : [],
      });
      setDraftResult(result);
      await loadOverview();
      notify("剪映草稿已生成");
    } catch (error: any) { notify(error.message, "error"); }
    finally { setDraftBusy(false); }
  };


  const loadVisualTags = async () => {
    setVisualBusy(true);
    try {
      const result = await get<any>("/api/shortvideo/visual-tags" + accountQuery);
      setVisualCategories(result?.categories || []);
      setVisualAssets(result?.assets || []);
      notify("视觉标签已刷新");
    } catch (error: any) { notify(error.message, "error"); }
    finally { setVisualBusy(false); }
  };

  const rebuildVisualTags = async () => {
    setVisualBusy(true);
    try {
      const result = await post<any>("/api/shortvideo/visual-tags/rebuild", { account_id: accountId });
      setVisualCategories(result?.categories || []);
      setVisualAssets(result?.assets || []);
      notify("视觉标签索引已重建");
    } catch (error: any) { notify(error.message, "error"); }
    finally { setVisualBusy(false); }
  };

  const runTagMatch = async () => {
    const lines = currentLines();
    if (!lines.length) { notify("请先生成字幕或粘贴文案", "error"); return; }
    setVisualBusy(true);
    try {
      const result = await post<any>("/api/shortvideo/materials/tag-match", { lines, account_id: accountId });
      setTagMatchRows(result?.matches || []);
      notify("视觉标签匹配完成");
    } catch (error: any) { notify(error.message, "error"); }
    finally { setVisualBusy(false); }
  };

  const openReview = async (draftId: string) => {
    setReviewBusy("load");
    try {
      const result = await get<any>("/api/shortvideo/review/" + draftId + accountQuery);
      setReviewDraftId(draftId);
      setReviewProject(result);
      setAlignLines((result?.plan?.subtitles || []).map((row: any) => row.text).join("\n"));
      setBilingualText((result?.plan?.subtitles || []).map((row: any) => row.text).join("\n"));
      notify("审阅草稿已打开");
    } catch (error: any) { notify(error.message, "error"); }
    finally { setReviewBusy(""); }
  };

  const saveReview = async (snapshot = false) => {
    if (!reviewDraftId || !reviewProject) return;
    setReviewBusy(snapshot ? "snapshot" : "save");
    try {
      const payload = {
        account_id: accountId,
        name: reviewProject.name,
        status: reviewProject.status,
        tags: reviewProject.tags,
        notes: reviewProject.notes,
        checklist: reviewProject.checklist,
        snapshot_label: snapshot ? (reviewVersionLabel.trim() || "审阅保存") : "",
      };
      const result = await post<any>("/api/shortvideo/review/" + reviewDraftId, payload);
      setReviewProject(result);
      if (snapshot) setReviewVersionLabel("");
      notify(snapshot ? "版本已保存" : "审阅状态已保存");
    } catch (error: any) { notify(error.message, "error"); }
    finally { setReviewBusy(""); }
  };

  const restoreReviewVersion = async (version: number) => {
    if (!reviewDraftId) return;
    setReviewBusy("restore");
    try {
      await post<any>("/api/shortvideo/review/" + reviewDraftId + "/restore", { account_id: accountId, version });
      await openReview(reviewDraftId);
      notify("已恢复到版本 " + version);
    } catch (error: any) { notify(error.message, "error"); }
    finally { setReviewBusy(""); }
  };

  const addPipClip = async () => {
    if (!reviewDraftId || !pipSource) { notify("请选择人物小窗素材", "error"); return; }
    setReviewBusy("pip");
    try {
      await post<any>("/api/shortvideo/review/" + reviewDraftId + "/pip", { account_id: accountId, path: pipSource, start: 0.5, duration: 3, y: 0.0, scale: 0.34 });
      notify("人物小窗已加入，点重建草稿后生效");
    } catch (error: any) { notify(error.message, "error"); }
    finally { setReviewBusy(""); }
  };

  const addPackagingClip = async () => {
    if (!reviewDraftId || !packagingSource) { notify("请选择包装层素材", "error"); return; }
    setReviewBusy("packaging");
    try {
      await post<any>("/api/shortvideo/review/" + reviewDraftId + "/packaging", {
        account_id: accountId, asset_id: packagingSource, start: 0, duration: Math.max(0.3, reviewProject?.plan?.duration || duration),
        x: 0, y: 0, scale: 1, alpha: packagingOpacity / 100,
      });
      notify("包装层已加入，点重建草稿后生效");
    } catch (error: any) { notify(error.message, "error"); }
    finally { setReviewBusy(""); }
  };

  const applyReviewDraft = async () => {
    if (!reviewDraftId) return;
    setReviewBusy("apply");
    try {
      const result = await post<any>("/api/shortvideo/review/" + reviewDraftId + "/apply", { account_id: accountId });
      notify("草稿已重建，请重新下载 ZIP");
      setDraftResult({ ...result, install_note: "审阅修改已写回草稿，请重新下载 ZIP。" });
    } catch (error: any) { notify(error.message, "error"); }
    finally { setReviewBusy(""); }
  };

  const diffReviewVersions = async (left: number, right: number) => {
    if (!reviewDraftId) return;
    setReviewBusy("diff");
    try {
      const result = await get<any>("/api/shortvideo/review/" + reviewDraftId + "/diff?left=" + left + "&right=" + right + accountQuery);
      setReviewDiff(result);
    } catch (error: any) { notify(error.message, "error"); }
    finally { setReviewBusy(""); }
  };

  const applyAlignment = async () => {
    const lines = alignLines.split(/\n/).map((line) => line.trim()).filter(Boolean);
    if (!lines.length) { notify("字幕不能为空", "error"); return; }
    setReviewBusy("align");
    try {
      const result = await post<any>("/api/shortvideo/subtitles/align", { lines, duration });
      setAlignLines(result.lines.map((row: any) => row.text).join("\n"));
      notify(result.mode === "manual" ? "已有时间码，无需重排" : "已按字数重排字幕时间");
    } catch (error: any) { notify(error.message, "error"); }
    finally { setReviewBusy(""); }
  };

  const buildBilingual = async () => {
    const lines = (reviewProject?.plan?.subtitles || []).map((row: any) => row.text);
    const translations = bilingualText.split(/\n/).map((line) => line.trim()).filter(Boolean);
    if (!lines.length) { notify("请先打开一个草稿", "error"); return; }
    setReviewBusy("bilingual");
    try {
      const result = await post<any>("/api/shortvideo/subtitles/bilingual", { lines, translations });
      const blob = new Blob([result.srt], { type: "text/plain;charset=utf-8" });
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a"); link.href = url; link.download = "bilingual.srt"; link.click(); URL.revokeObjectURL(url);
      notify("双语 SRT 已生成");
    } catch (error: any) { notify(error.message, "error"); }
    finally { setReviewBusy(""); }
  };

  const buildBatchDrafts = async () => {
    const scripts = batchScripts.split(/\n\s*\n/).map((line) => line.trim()).filter(Boolean);
    if (!scripts.length) { notify("请每条文案用空行分隔", "error"); return; }
    setBatchBusy(true); setBatchResults([]);
    try {
      const result = await post<any>("/api/shortvideo/batch/drafts", {
        account_id: accountId, scripts, name: draftName || "云屿批量视频",
        duration, font_size: fontSize, theme, layout: layoutPreset,
        watermark_text: watermarkText, categories: selectedCategories, auto_match: autoMatch,
        title_lines: titleText.split(/\n/).map((line) => line.trim()).filter(Boolean),
      });
      setBatchResults(result.results || []);
      await loadOverview();
      notify("批量草稿完成 " + result.completed + "/" + result.total);
    } catch (error: any) { notify(error.message, "error"); }
    finally { setBatchBusy(false); }
  };

  const toggleWord = (index: number) => {
    setDeletedWordIndices((current) => current.includes(index) ? current.filter((item) => item !== index) : [...current, index]);
  };

  const startRough = async () => {
    if (!roughFile) { notify("请先选择口播视频或音频", "error"); return; }
    setRoughBusy("upload");
    setRoughPlan(null); setRoughDraft(null); setRoughJob(null);
    try {
      const form = new FormData();
      form.set("file", roughFile);
      form.set("account_id", accountId);
      const result = await post<any>("/api/shortvideo/roughcut/transcribe", form);
      setRoughJob(result.job);
      setRoughSource(result.source_id);
      watchShortJob(result.job.id, (job) => setRoughJob(job), (job) => {
        if (job.status === "completed") {
          setRoughPlan(job.result); setRoughBusy("");
          notify("口播识别完成");
        } else {
          setRoughBusy(""); notify(job.error || "识别失败", "error");
        }
      });
    } catch (error: any) { setRoughBusy(""); notify(error.message, "error"); }
  };

  const toggleKeep = (index: number) => {
    setRoughPlan((current) => current ? { ...current, segments: current.segments.map((row) => row.index === index ? { ...row, keep: !row.keep } : row) } : current);
  };

  const roughOverrides = () => {
    const overrides: Record<string, boolean> = {};
    (roughPlan?.segments || []).forEach((row) => { if (!row.keep) overrides[String(row.index)] = false; });
    return overrides;
  };

  const replanRough = async () => {
    if (!roughPlan) return;
    setRoughBusy("plan");
    try {
      const result = await post<any>("/api/shortvideo/roughcut/plan", { segments: roughPlan.segments, duration: roughPlan.duration, keep_overrides: roughOverrides(), words: roughPlan.words || [], delete_word_indices: deletedWordIndices });
      setRoughPlan(result);
      notify("粗剪时间轴已更新");
    } catch (error: any) { notify(error.message, "error"); }
    finally { setRoughBusy(""); }
  };

  const buildRoughDraft = async () => {
    if (!roughPlan || !roughSource) return;
    setRoughBusy("draft");
    try {
      const result = await post<any>("/api/shortvideo/roughcut/draft", {
        account_id: accountId,
        source_id: roughSource,
        segments: roughPlan.segments,
        duration: roughPlan.duration,
        keep_overrides: roughOverrides(),
        name: draftName.trim() || "云屿口播粗剪",
        font_size: fontSize,
      });
      setRoughDraft(result);
      await loadOverview();
      notify("口播粗剪草稿已生成");
    } catch (error: any) { notify(error.message, "error"); }
    finally { setRoughBusy(""); }
  };

  const searchPexels = async () => {
    if (!query.trim()) return;
    setPexelsBusy("search");
    try {
      const result = await post<any>("/api/shortvideo/pexels/search", { query, per_page: 12 });
      setPexelsItems(result.items || []);
      notify("找到 " + (result.items?.length || 0) + " 条竖屏素材");
    } catch (error: any) { notify(error.message, "error"); }
    finally { setPexelsBusy(""); }
  };

  const downloadPexels = async (item: PexelsItem) => {
    setPexelsBusy("download-" + item.id);
    try {
      await post<any>("/api/shortvideo/pexels/download", { item: { ...item, query }, category: "Pexels素材", account_id: accountId });
      await loadOverview();
      notify("素材已下载到素材库 / Pexels素材");
    } catch (error: any) { notify(error.message, "error"); }
    finally { setPexelsBusy(""); }
  };



  const applySubtitleTemplate = (id: string) => {
    const item = subtitleTemplates.find((row) => row.id === id);
    if (!item) return;
    const payload = item.payload || {};
    if (payload.theme) setTheme(payload.theme);
    if (payload.min_chars) setMinChars(Number(payload.min_chars));
    if (payload.max_chars) setMaxChars(Number(payload.max_chars));
    if (payload.font_size) setFontSize(Number(payload.font_size));
    notify("已套用字幕模板：" + item.name);
  };

  const applyComposeTemplate = (id: string) => {
    const item = composeTemplates.find((row) => row.id === id);
    if (!item) return;
    const payload = item.payload || {};
    if (payload.theme) setTheme(payload.theme);
    if (payload.font_size) setFontSize(Number(payload.font_size));
    if (payload.voice_engine) setTtsEngine(payload.voice_engine);
    if (payload.voice_profile) setTtsProfile(payload.voice_profile);
    if (typeof payload.auto_match === "boolean") setAutoMatch(payload.auto_match);
    if (typeof payload.add_sound_effects === "boolean") setAddEffects(payload.add_sound_effects);
    if (Array.isArray(payload.title_lines) && payload.title_lines.length) setTitleText(payload.title_lines.join("\n"));
    notify("已套用成片方案：" + item.name);
  };

  const loadDraftEditor = async (draftId: string) => {
    setEditDraftId(draftId);
    setDraftEditBusy("load");
    try {
      const result = await get<any>("/api/shortvideo/jianying/draft/" + draftId + accountQuery);
      setEditLines((result.plan?.subtitles || []).map((item: any) => item.text).join("\n"));
      const segmentData = await get<any>("/api/shortvideo/jianying/draft/" + draftId + "/segments" + accountQuery);
      setDraftSegments(segmentData?.segments || []);
    } catch (error: any) { notify(error.message, "error"); }
    finally { setDraftEditBusy(""); }
  };

  const saveDraftSubtitles = async () => {
    if (!editDraftId) return;
    const lines = editLines.split(/\n/).map((line) => line.trim()).filter(Boolean);
    if (!lines.length) { notify("字幕不能为空", "error"); return; }
    setDraftEditBusy("save");
    try {
      await post<any>("/api/shortvideo/jianying/draft/" + editDraftId + "/subtitles", { lines, account_id: accountId });
      notify("草稿字幕已更新，请重新下载 ZIP");
    } catch (error: any) { notify(error.message, "error"); }
    finally { setDraftEditBusy(""); }
  };

  const rematchDraft = async () => {
    if (!editDraftId) return;
    setDraftEditBusy("rematch");
    try {
      await post<any>("/api/shortvideo/jianying/draft/" + editDraftId + "/rematch", { account_id: accountId, categories: selectedCategories });
      notify("草稿素材已重新匹配");
    } catch (error: any) { notify(error.message, "error"); }
    finally { setDraftEditBusy(""); }
  };

  const startNews = async () => {
    if (!newsTitle.trim() || !newsBody.trim()) { notify("请填写标题和正文", "error"); return; }
    if (!newsCategory) { notify("请选择图片素材分类", "error"); return; }
    setNewsBusy("start"); setNewsResult(null); setNewsJob(null);
    try {
      const result = await post<any>("/api/shortvideo/news/draft", {
        account_id: accountId, title: newsTitle, body: newsBody, category: newsCategory,
        duration: duration, theme, font_size: fontSize,
        name: "新闻视频-" + newsTitle.slice(0, 20),
      });
      setNewsJob(result.job);
      watchShortJob(result.job.id, (job) => setNewsJob(job), async (job) => {
        if (job.status === "completed") {
          setNewsResult(job.result); setNewsBusy("");
          await loadOverview(); notify("新闻视频草稿已生成");
        } else {
          setNewsBusy(""); notify(job.error || "新闻视频生成失败", "error");
        }
      });
    } catch (error: any) { setNewsBusy(""); notify(error.message, "error"); }
  };

  const runBenchmark = async () => {
    if (!benchmarkText.trim()) { notify("请粘贴对标文案", "error"); return; }
    setBenchmarkBusy(true);
    try {
      const result = await post<any>("/api/shortvideo/benchmark/analyze", { content: benchmarkText });
      setBenchmarkResult(result.result || "");
      notify("对标拆解完成");
    } catch (error: any) { notify(error.message, "error"); }
    finally { setBenchmarkBusy(false); }
  };


  const buildCover = async () => {
    const titles = coverTitles.split(/\n/).map((line) => line.trim()).filter(Boolean);
    if (!titles.length) { notify("请填写封面标题", "error"); return; }
    if (!coverImageCategory) { notify("请选择图片素材分类", "error"); return; }
    setCoverBusy(true); setCoverResult(null);
    try {
      const result = await post<any>("/api/shortvideo/cover/draft", {
        account_id: accountId, category: coverImageCategory, title_lines: titles,
        theme, title_font_size: 96, duration: 3,
        name: "封面-" + titles[0].slice(0, 20),
      });
      setCoverResult(result);
      await loadOverview();
      notify("封面草稿已生成");
    } catch (error: any) { notify(error.message, "error"); }
    finally { setCoverBusy(false); }
  };

  const runTts = async () => {
    if (!text.trim()) { notify("请先在字幕工坊粘贴文案", "error"); return; }
    setTtsBusy(true); setTtsJob(null);
    try {
      const result = await post<any>("/api/shortvideo/tts", { account_id: accountId, text, engine: ttsEngine, profile: ttsProfile });
      setTtsJob(result.job);
      watchShortJob(result.job.id, (job) => setTtsJob(job), async (job) => {
        if (job.status === "completed") {
          setTtsBusy(false);
          await loadOverview(); notify("配音已生成，可在剪映草稿页选择");
        } else {
          setTtsBusy(false); notify(job.error || "配音失败", "error");
        }
      });
    } catch (error: any) { setTtsBusy(false); notify(error.message, "error"); }
  };


  const replaceSegment = async (segmentId: string) => {
    if (!editDraftId) return;
    if (!replaceCategory && !replaceTarget) { notify("请选择替换分类", "error"); return; }
    setDraftEditBusy("replace");
    try {
      await post<any>("/api/shortvideo/jianying/draft/" + editDraftId + "/segments/" + segmentId + "/replace", { account_id: accountId, category: replaceCategory, video_path: replaceTarget });
      const segmentData = await get<any>("/api/shortvideo/jianying/draft/" + editDraftId + "/segments" + accountQuery);
      setDraftSegments(segmentData?.segments || []);
      notify("片段已替换，请重新下载 ZIP");
    } catch (error: any) { notify(error.message, "error"); }
    finally { setDraftEditBusy(""); }
  };

  const extractBenchmark = async () => {
    if (!roughFile) { notify("请选择一个对标视频或音频文件", "error"); return; }
    setBenchmarkBusy(true);
    try {
      const form = new FormData(); form.set("file", roughFile); form.set("account_id", accountId);
      const result = await post<any>("/api/shortvideo/benchmark/extract", form);
      setBenchmarkBusy(false);
      watchShortJob(result.job.id, () => undefined, (job) => {
        if (job.status === "completed") {
          setBenchmarkText(job.result?.text || ""); notify("对标文案已提取");
        } else {
          notify(job.error || "提取失败", "error");
        }
      });
    } catch (error: any) { setBenchmarkBusy(false); notify(error.message, "error"); }
  };


  const runPipeline = async () => {
    if (!plan?.lines?.length) { notify("请先在字幕工坊生成字幕", "error"); return; }
    if (!text.trim()) { notify("文案不能为空", "error"); return; }
    setPipelineBusy(true); setPipelineResult(null); setPipelineJob(null);
    try {
      const result = await post<any>("/api/shortvideo/pipeline", {
        account_id: accountId,
        name: draftName.trim() || "云屿一键成片-" + new Date().toLocaleDateString("zh-CN"),
        text,
        voice_engine: ttsEngine,
        voice_profile: ttsProfile,
        theme,
        title_lines: titleText.split(/\n/).map((line) => line.trim()).filter(Boolean),
        categories: selectedCategories,
        auto_match: autoMatch,
        add_sound_effects: addEffects,
        font_size: fontSize,
      });
      setPipelineJob(result.job);
      watchShortJob(result.job.id, (job) => setPipelineJob(job), async (job) => {
        if (job.status === "completed") {
          setPipelineResult(job.result); setPipelineBusy(false);
          await loadOverview(); notify("一键成片完成");
        } else {
          setPipelineBusy(false); notify(job.error || "一键成片失败", "error");
        }
      });
    } catch (error: any) { setPipelineBusy(false); notify(error.message, "error"); }
  };

  const activeDrafts = drafts.length ? drafts : (overview?.drafts || []);
  const totalMaterial = overview?.material_total || 0;
  const categoryRows = overview?.categories || [];
  const imageRows = overview?.image_categories || [];

  if (loading) return <div className="shortvideo-page"><Skeleton lines={8} /><Skeleton lines={6} /></div>;

  return <div className="shortvideo-page">
    <header className="shortvideo-header panel">
      <div>
        <span className="eyebrow">短视频工厂</span>
        <h2>字幕、素材、剪映草稿一条线</h2>
        <p>{(overview?.project_name || "当前项目") + " · 素材 " + totalMaterial + " 条 · 草稿 " + activeDrafts.length + " 个 · 音效 " + (overview?.sound_effects?.total || 0) + " 条"}</p>
      </div>
      <div className="shortvideo-tabs segmented" role="tablist">
        {TABS.map(({ id, label, icon: Icon }) => <button key={id} role="tab" aria-selected={tab === id} className={tab === id ? "active" : ""} onClick={() => setTab(id)}><Icon />{label}</button>)}
      </div>
    </header>

    {tab === "subtitle" && <section className="shortvideo-grid">
      <div className="panel shortvideo-card">
        <div className="section-head"><div><h3>口播文案</h3><p>只拆句，不改写。系统会做逐字覆盖率质检。</p></div><button className="button tiny" onClick={() => setText(SAMPLE)}>填入示例</button></div>
        <label className="field"><span>原始文案</span><textarea className="sv-script" value={text} onChange={(event) => setText(event.target.value)} placeholder="粘贴一条完整口播文案，例如婚礼跟拍的介绍……" /></label>
        <div className="sv-row">
          <label className="field"><span>字幕规格</span><select value={preset} onChange={(event) => applyPreset(event.target.value)}>{PRESETS.map((item) => <option key={item.key} value={item.key}>{item.label}</option>)}</select></label>
          <label className="field"><span>最少字数</span><input type="number" min={2} max={30} value={minChars} onChange={(event) => setMinChars(Number(event.target.value))} /></label>
          <label className="field"><span>最多字数</span><input type="number" min={4} max={40} value={maxChars} onChange={(event) => setMaxChars(Number(event.target.value))} /></label>
          <label className="field"><span>音频时长（秒）</span><input type="number" min={1} max={1800} value={duration} onChange={(event) => setDuration(Number(event.target.value))} /></label>
        </div>
        <div className="sv-actions">
          <AsyncButton className="button primary" busy={subtitleBusy === "local"} onClick={planLocal}><Subtitles />本地拆分</AsyncButton>
          <AsyncButton className="button" busy={subtitleBusy === "ai"} onClick={planAI}><MagicWand />AI 分行 + 质检</AsyncButton>
          <button className="button subtle" disabled={!plan} onClick={() => { setTab("match"); if (!matches.length) runMatch(); }}>去匹配素材<ArrowRight /></button>
        </div>
        <div className="sv-row">
          <label className="field"><span>字幕模板（可选）</span><select onChange={(event) => applySubtitleTemplate(event.target.value)} defaultValue=""><option value="">选择保存过的字幕样式</option>{subtitleTemplates.map((item: any) => <option key={item.id} value={item.id}>{item.name}</option>)}</select></label>
        </div>
        <p className="field-hint">AI 分行会调用已配置的模型；覆盖率低于 98% 会明确提示，不会假装成功。</p>
      </div>

      <div className="panel shortvideo-card">
        <div className="section-head"><div><h3>字幕质检</h3><p>三级样式：01 默认 / 02 强调 / 03 关键词。</p></div>{plan && <span className={"state-tag " + (plan.coverage >= 0.98 ? "published" : "draft")}>{plan.coverage >= 0.98 ? "原文完整" : "覆盖 " + (plan.coverage * 100).toFixed(0) + "%"}</span>}</div>
        {!plan ? <EmptyState icon={<Subtitles />} title="还没有字幕" description="先在左侧粘贴文案并拆分，结果会显示在这里。" compact /> : <>
          <div className="sv-stats">
            <span><b>{plan.line_count}</b>行字幕</span>
            <span><b>{(plan.coverage * 100).toFixed(0)}%</b>原文覆盖</span>
            <span><b>{plan.style_counts["02"] || 0}</b>行强调</span>
            <span><b>{plan.style_counts["03"] || 0}</b>行关键词</span>
          </div>
          {coverageMessage && <p className={"sv-note " + (plan.coverage >= 0.98 ? "ok" : "warn")}>{plan.coverage >= 0.98 ? <CheckCircle /> : <WarningCircle />}{coverageMessage}</p>}
          <div className="sv-lines">{plan.lines.map((line, index) => <article key={index} className={"sv-line style-" + line.style}><span className="sv-index">{String(index + 1).padStart(2, "0")}</span><div><strong>{line.text}</strong><small>{line.start.toFixed(2)}s - {line.end.toFixed(2)}s · {line.theme}</small></div><i>{line.style}</i></article>)}</div>
          <div className="sv-actions">
            <button className="button tiny" onClick={() => copy(srt, "SRT")}>复制 SRT</button>
            <button className="button tiny" onClick={() => copy(ass, "ASS")}>复制 ASS</button>
            <button className="button tiny" onClick={() => downloadText(srt, "subtitles.srt", "application/x-subrip")}>下载 SRT</button>
            <button className="button tiny" onClick={() => downloadText(ass, "subtitles.ass")}>下载 ASS</button>
          </div>
        </>}
      </div>
    </section>}

    {tab === "match" && <section className="panel shortvideo-card">
      <div className="section-head"><div><h3>素材智能匹配</h3><p>按每行字幕匹配本地素材分类，匹配结果会进入剪映草稿。</p></div><AsyncButton className="button primary" busy={matchBusy} onClick={runMatch}><Sparkle />重新匹配</AsyncButton></div>
      {!matches.length ? <EmptyState icon={<Sparkle />} title="还没有匹配结果" description="先在字幕工坊生成字幕，然后点“重新匹配”。" compact /> : <div className="sv-table">
        <div className="sv-table-head"><span>字幕</span><span>匹配分类</span><span>文件</span><span>原因</span></div>
        {matches.map((row, index) => <div className="sv-table-row" key={index}>
          <span>{row.line}</span>
          <span><b>{row.category || "未匹配"}</b>{row.alternatives?.length ? <small>备选：{row.alternatives.slice(0, 2).map((item) => item.category).join(" / ")}</small> : null}</span>
          <span>{row.files?.length || 0} 条{row.files?.[0] ? <small>{row.files[0]}</small> : null}</span>
          <span>{row.reason}</span>
        </div>)}
      </div>}
      <div className="section-divider" />
      <div className="section-head compact"><div><h3>限定素材分类</h3><p>不选则自动匹配全库；选中后草稿只使用这些分类。</p></div><span className="field-hint">已选 {selectedCategories.length} 个</span></div>
      <div className="sv-chips">{categoryRows.map((row: any) => <button key={row.name} className={"sv-chip " + (selectedCategories.includes(row.name) ? "active" : "")} onClick={() => toggleCategory(row.name)}>{row.name}<i>{row.count}</i></button>)}</div>
    </section>}

    {tab === "draft" && <section className="shortvideo-grid">
      <div className="panel shortvideo-card">
        <div className="section-head"><div><h3>生成剪映草稿</h3><p>下载 ZIP，运行 install_draft.ps1 即可在剪映里打开。</p></div></div>
        <label className="field"><span>草稿名称</span><input value={draftName} onChange={(event) => setDraftName(event.target.value)} placeholder="例如：婚礼跟拍-口播01" /></label>
        <div className="sv-row">
          <label className="field"><span>配音音频</span><select value={audioName} onChange={(event) => setAudioName(event.target.value)}><option value="">不添加音频</option>{audio.map((item) => <option key={item.source + "-" + item.name} value={item.name}>{item.label}</option>)}</select></label>
          <label className="field"><span>字幕主题</span><select value={theme} onChange={(event) => setTheme(event.target.value)}>{themeList.map((item: any) => <option key={item.key} value={item.key}>{item.label}</option>)}</select></label>
          <label className="field"><span>字幕字号</span><input type="number" min={40} max={120} value={fontSize} onChange={(event) => setFontSize(Number(event.target.value))} /></label>
        </div>
        <label className="field"><span>片头标题（每行一条，最多 3 条）</span><textarea value={titleText} onChange={(event) => setTitleText(event.target.value)} placeholder="例如：小城婚礼跟拍&#10;真实记录不摆拍" /></label>
        <label className="field"><span>成片方案（可选）</span><select onChange={(event) => applyComposeTemplate(event.target.value)} defaultValue=""><option value="">选择保存过的成片方案</option>{composeTemplates.map((item: any) => <option key={item.id} value={item.id}>{item.name}</option>)}</select></label>
        <div className="sv-row">
          <label className="field"><span>版式</span><select value={layoutPreset} onChange={(event) => setLayoutPreset(event.target.value)}><option value="full">字幕全屏</option><option value="lower">底部两行</option><option value="news">新闻标题</option><option value="cover">封面大字</option><option value="pip">人物小窗</option></select></label>
          <label className="field"><span>背景音乐（音乐库）</span><select value={backgroundMusic} onChange={(event) => setBackgroundMusic(event.target.value)}><option value="">不添加</option>{audio.filter((item) => item.source === "music").map((item) => <option key={item.name} value={item.name}>{item.name}</option>)}</select></label>
          <label className="field"><span>水印</span><input value={watermarkText} onChange={(event) => setWatermarkText(event.target.value)} placeholder="留空不加水印" /></label>
        </div>
        <div className="sv-row">
          <label className="field"><span>人物小窗（可选）</span><div className="sv-toggle-row"><label><input type="checkbox" checked={pipEnabled} onChange={(event) => setPipEnabled(event.target.checked)} />叠加人物小窗</label></div><select value={pipSource} onChange={(event) => setPipSource(event.target.value)} disabled={!pipEnabled}><option value="">选择素材</option>{visualAssets.filter((row: any) => row.kind === "video").map((row: any) => <option key={row.asset_id || row.path} value={row.asset_id || row.path}>{row.name}</option>)}</select></label>
          <label className="field"><span>包装层（透明视频或图片）</span><div className="sv-toggle-row"><label><input type="checkbox" checked={packagingEnabled} onChange={(event) => setPackagingEnabled(event.target.checked)} />叠加包装素材</label></div><select value={packagingSource} onChange={(event) => setPackagingSource(event.target.value)} disabled={!packagingEnabled}><option value="">选择素材</option>{visualAssets.map((row: any) => <option key={row.asset_id || row.path} value={row.asset_id || row.path}>{row.name}</option>)}</select></label>
          <label className="field"><span>包装透明度</span><input type="number" min={0} max={100} value={packagingOpacity} onChange={(event) => setPackagingOpacity(Number(event.target.value))} disabled={!packagingEnabled} /></label>
        </div>
        <label className="field"><span>使用素材分类（可多选）</span><div className="sv-chips compact">{categoryRows.map((row: any) => <button type="button" key={row.name} className={"sv-chip " + (selectedCategories.includes(row.name) ? "active" : "")} onClick={() => toggleCategory(row.name)}>{row.name}<i>{row.count}</i></button>)}</div></label>
        <div className="sv-toggle-row">
          <label><input type="checkbox" checked={autoMatch} onChange={(event) => setAutoMatch(event.target.checked)} />按字幕自动匹配素材</label>
          <label><input type="checkbox" checked={addEffects} onChange={(event) => setAddEffects(event.target.checked)} />自动加入本地音效</label>
        </div>
        <AsyncButton className="button primary" busy={draftBusy} onClick={buildDraft} disabled={!plan}><FilmSlate />生成草稿</AsyncButton>

        <div className="section-divider" />
        <div className="section-head compact"><div><h3>一键成片</h3><p>自动配音、字幕质检、素材匹配并生成草稿。</p></div></div>
        <div className="sv-row">
          <label className="field"><span>配音引擎</span><select value={ttsEngine} onChange={(event) => setTtsEngine(event.target.value)}><option value="windows">Windows 系统语音</option><option value="voxcpm">VoxCPM2 本地克隆</option><option value="doubao">豆包云端复刻</option></select></label>
          <label className="field"><span>声音配置（可选）</span><input value={ttsProfile} onChange={(event) => setTtsProfile(event.target.value)} placeholder="声音名称" /></label>
        </div>
        <AsyncButton className="button primary" busy={pipelineBusy || (Boolean(pipelineJob) && ["queued", "running"].includes(pipelineJob.status))} busyLabel={pipelineJob?.message || "正在一键成片"} onClick={runPipeline} disabled={!plan}><Sparkle />一键配音 + 成片</AsyncButton>
        {pipelineJob && <div className="sv-progress"><span style={{ width: (pipelineJob.progress || 0) + "%" }} /><small>{pipelineJob.message} {pipelineJob.progress || 0}%</small></div>}
        {pipelineResult && <div className="sv-result"><CheckCircle /><div><strong>{pipelineResult.manifest?.name}</strong><p>{pipelineResult.subtitle_count} 行字幕 · 已生成配音</p></div><a className="button primary" href={pipelineResult.download_url}><DownloadSimple />下载 ZIP</a></div>}

        {!plan && <p className="field-hint">先到字幕工坊生成一版字幕，才能生成草稿。</p>}
        {draftResult && <div className="sv-result">
          <CheckCircle /><div><strong>{draftResult.manifest?.name}</strong><p>{draftResult.manifest?.subtitle_count} 行字幕 · {draftResult.manifest?.video_segment_count} 个画面 · {draftResult.manifest?.duration}s</p><small>{draftResult.install_note}</small></div>
          <a className="button primary" href={draftResult.download_url}><DownloadSimple />下载 ZIP</a>
        </div>}
      </div>
      <div className="panel shortvideo-card">
        <div className="section-head"><div><h3>最近草稿</h3><p>服务器保留最近生成的草稿，可直接重新下载。</p></div><button className="button tiny" onClick={loadOverview}>刷新</button></div>
        {!activeDrafts.length ? <EmptyState icon={<FilmSlate />} title="还没有草稿" description="生成第一版草稿后，这里会出现历史记录。" compact /> : <div className="sv-draft-list">{activeDrafts.map((item: DraftRow) => <article key={item.draft_id}><span><FilmSlate /></span><div><strong>{item.name}</strong><small>{item.created_at} · {item.subtitle_count || 0} 行字幕 · {item.video_segment_count || 0} 个画面</small><div className="sv-actions"><button className="button tiny" onClick={() => loadDraftEditor(item.draft_id)}>编辑字幕</button><button className="button tiny" onClick={() => { setTab("review"); openReview(item.draft_id); }}>审阅</button><a className="button tiny" href={"/api/shortvideo/jianying/draft/" + item.draft_id + "/download" + accountQuery}><DownloadSimple />下载</a></div></div></article>)}</div>}
        {editDraftId && <div className="sv-editor"><div className="section-head compact"><div><h3>编辑草稿字幕</h3><p>每行一条，数量和原草稿一致；保存后重新下载 ZIP。</p></div><span className="field-hint">{editDraftId.slice(0, 8)}</span></div><textarea value={editLines} onChange={(event) => setEditLines(event.target.value)} /><div className="sv-actions"><AsyncButton className="button primary" busy={draftEditBusy === "save"} onClick={saveDraftSubtitles}>保存字幕</AsyncButton><AsyncButton className="button" busy={draftEditBusy === "rematch"} onClick={rematchDraft}>重新匹配素材</AsyncButton><button className="button" onClick={() => setEditDraftId("")}>关闭</button></div>
          <div className="section-divider" />
          <div className="section-head compact"><div><h3>片段替换</h3><p>逐个镜头换素材，替换后重新下载 ZIP。</p></div><select value={replaceCategory} onChange={(event) => setReplaceCategory(event.target.value)}><option value="">选择分类</option>{categoryRows.map((row: any) => <option key={row.name} value={row.name}>{row.name}</option>)}</select></div>
          <div className="sv-segments">{draftSegments.map((row: any) => <div key={row.segment_id} className="sv-segment"><span><FilmSlate /></span><div><strong>{row.name}</strong><small>{row.start.toFixed(2)}s · {row.duration.toFixed(2)}s</small></div><button className="button tiny" disabled={draftEditBusy === "replace"} onClick={() => replaceSegment(row.segment_id)}>替换</button></div>)}</div>
        </div>}
      </div>
    </section>}

    {tab === "roughcut" && <section className="shortvideo-grid">
      <div className="panel shortvideo-card">
        <div className="section-head"><div><h3>口播粗剪</h3><p>上传口播视频，自动识别语句、删语气词和静音，生成剪映草稿。</p></div></div>
        <label className="field file-field"><span>口播视频或音频</span><input type="file" accept="video/*,audio/*" onChange={(event) => setRoughFile(event.target.files?.[0] || null)} /><small>{roughFile ? roughFile.name : "支持 mp4 / mov / wav / mp3，上传后自动识别。"}</small></label>
        <AsyncButton className="button primary" busy={roughBusy === "upload" || (Boolean(roughJob) && ["queued", "running"].includes(roughJob.status))} busyLabel={roughJob?.message || "正在识别"} onClick={startRough}><UploadSimple />上传并识别</AsyncButton>
        {roughJob && <div className="sv-progress"><span style={{ width: (roughJob.progress || 0) + "%" }} /><small>{roughJob.message} {roughJob.progress || 0}%</small></div>}
        {roughPlan && <><div className="sv-stats"><span><b>{roughPlan.kept_count}</b>保留句</span><span><b>{roughPlan.deleted_count}</b>删除句</span><span><b>{roughPlan.retained_seconds}s</b>保留时长</span><span><b>{Math.round(roughPlan.compression_ratio * 100)}%</b>压缩率</span></div><div className="sv-actions"><button className="button" onClick={replanRough} disabled={roughBusy === "plan"}>重算时间轴</button><AsyncButton className="button primary" busy={roughBusy === "draft"} onClick={buildRoughDraft}><FilmSlate />生成粗剪草稿</AsyncButton></div>{roughDraft && <a className="button subtle" href={roughDraft.download_url}><DownloadSimple />下载粗剪草稿</a>}</>}
      </div>
      <div className="panel shortvideo-card">
        <div className="section-head"><div><h3>逐句审核</h3><p>取消勾选即从成片删除；再点“重算时间轴”。</p></div>{roughPlan && <span className="state-tag published">{roughPlan.duration}s</span>}</div>
        {!roughPlan ? <EmptyState icon={<Scissors />} title="等待口播识别" description="上传视频后，这里会列出每一句、时间码和删除原因。" compact /> : <div className="sv-segments">{roughPlan.segments.map((row) => <button key={row.index} className={"sv-segment " + (row.keep ? "" : "removed")} onClick={() => toggleKeep(row.index)}><span>{row.keep ? <CheckCircle /> : <XCircle />}</span><div><strong>{row.text}</strong><small>{row.start.toFixed(2)}s - {row.end.toFixed(2)}s{row.reason ? " · " + row.reason : ""}</small></div></button>)}</div>}
        {roughPlan && Boolean((roughPlan.words || []).length) && <div className="sv-word-panel"><div className="section-head compact"><div><h3>词级删除</h3><p>点掉语气词或口误，只从时间轴扣掉这个词。</p></div><span className="field-hint">已删 {deletedWordIndices.length} 词</span></div><div className="sv-word-grid">{(roughPlan.words || []).map((word) => <button key={word.index} className={"sv-word " + (word.keep && !deletedWordIndices.includes(word.index) ? "" : "removed")} onClick={() => toggleWord(word.index)} title={word.start.toFixed(2) + "s - " + word.end.toFixed(2) + "s"}>{word.text}</button>)}</div></div>}
      </div>
    </section>}


    {tab === "review" && <section className="shortvideo-grid">
      <div className="panel shortvideo-card">
        <div className="section-head"><div><h3>审阅台</h3><p>逐句审字幕、逐词标记、逐版本保存；修改前先留档。</p></div><span className={"state-tag " + (reviewProject?.status === "approved" ? "published" : "draft")}>{reviewProject?.status || "未打开"}</span></div>
        {!reviewProject ? <><div className="sv-actions"><select value={reviewDraftId} onChange={(event) => setReviewDraftId(event.target.value)}><option value="">选择草稿</option>{activeDrafts.map((item: DraftRow) => <option key={item.draft_id} value={item.draft_id}>{item.name}</option>)}</select><AsyncButton className="button primary" busy={reviewBusy === "load"} onClick={() => openReview(reviewDraftId)}>打开审阅</AsyncButton></div><EmptyState icon={<CheckCircle />} title="选择一版草稿开始审阅" description="可以保存审阅状态、查看版本差异并恢复历史版本。" compact /></> : <>
          <div className="sv-row"><label className="field"><span>审阅名称</span><input value={reviewProject.name} onChange={(event) => setReviewProject({ ...reviewProject, name: event.target.value })} /></label><label className="field"><span>状态</span><select value={reviewProject.status} onChange={(event) => setReviewProject({ ...reviewProject, status: event.target.value })}><option value="draft">草稿</option><option value="review">审阅中</option><option value="approved">已通过</option><option value="published">已发布</option><option value="archived">归档</option></select></label></div>
          <label className="field"><span>审阅备注</span><textarea value={reviewProject.notes} onChange={(event) => setReviewProject({ ...reviewProject, notes: event.target.value })} placeholder="记录客户反馈、待改点和版本原因" /></label>
          <div className="sv-check-grid">{Object.entries(reviewProject.checklist || {}).map(([key, value]) => <label key={key} className="sv-check"><input type="checkbox" checked={Boolean(value)} onChange={() => setReviewProject({ ...reviewProject, checklist: { ...reviewProject.checklist, [key]: !value } })} />{({ facts_checked: "事实核对", names_checked: "姓名核对", client_approved: "客户确认", audio_checked: "声音检查", publish_ready: "可发布" } as Record<string,string>)[key] || key}</label>)}</div>
          <div className="sv-actions"><AsyncButton className="button primary" busy={reviewBusy === "save"} onClick={() => saveReview(false)}>保存审阅</AsyncButton><AsyncButton className="button" busy={reviewBusy === "apply"} onClick={applyReviewDraft}>重建草稿</AsyncButton><input value={reviewVersionLabel} onChange={(event) => setReviewVersionLabel(event.target.value)} placeholder="版本说明" /><AsyncButton className="button" busy={reviewBusy === "snapshot"} onClick={() => saveReview(true)}>保存版本</AsyncButton></div>
          <div className="section-divider" />
          <div className="section-head compact"><div><h3>字幕人工对齐</h3><p>每行一条；有原时间码就保留，没有则按时长和字数估算。</p></div></div>
          <textarea value={alignLines} onChange={(event) => setAlignLines(event.target.value)} className="sv-editor-text" />
          <div className="sv-actions"><AsyncButton className="button" busy={reviewBusy === "align"} onClick={applyAlignment}>按时长重排</AsyncButton></div>
          <div className="section-divider" />
          <div className="section-head compact"><div><h3>双语字幕</h3><p>译文按行对应，导出双语 SRT。</p></div></div>
          <textarea value={bilingualText} onChange={(event) => setBilingualText(event.target.value)} className="sv-editor-text" placeholder="逐行粘贴译文" />
          <AsyncButton className="button" busy={reviewBusy === "bilingual"} onClick={buildBilingual}>导出双语 SRT</AsyncButton>
          <div className="section-divider" />
          <div className="section-head compact"><div><h3>人物小窗素材</h3><p>从素材库选一段人物视频，叠加在主画面右下方。</p></div></div>
          <div className="sv-actions"><select value={pipSource} onChange={(event) => setPipSource(event.target.value)}><option value="">选择素材</option>{visualAssets.filter((row: any) => row.kind === "video").map((row: any) => <option key={row.asset_id || row.path} value={row.asset_id || row.path}>{row.name}</option>)}</select><AsyncButton className="button" busy={reviewBusy === "pip"} onClick={addPipClip}>加入小窗</AsyncButton></div>
          <div className="section-divider" />
          <div className="section-head compact"><div><h3>包装层素材</h3><p>透明视频、边框或图片铺在主画面之上；只接受当前项目素材库。</p></div></div>
          <div className="sv-actions"><select value={packagingSource} onChange={(event) => setPackagingSource(event.target.value)}><option value="">选择素材</option>{visualAssets.map((row: any) => <option key={row.asset_id || row.path} value={row.asset_id || row.path}>{row.name}</option>)}</select><label className="field compact-field"><span>透明度 {packagingOpacity}%</span><input type="range" min={0} max={100} value={packagingOpacity} onChange={(event) => setPackagingOpacity(Number(event.target.value))} /></label><AsyncButton className="button" busy={reviewBusy === "packaging"} onClick={addPackagingClip}>加入包装层</AsyncButton></div>
        </>}
      </div>
      <div className="panel shortvideo-card">
        <div className="section-head"><div><h3>版本与差异</h3><p>恢复历史版本前会自动备份当前状态。</p></div></div>
        {!reviewProject?.versions?.length ? <EmptyState icon={<CheckCircle />} title="还没有版本" description="保存一次版本后，这里会显示可恢复的历史。" compact /> : <div className="sv-version-list">{reviewProject.versions.map((item) => <article key={item.version}><div><strong>v{item.version} · {item.label}</strong><small>{item.created_at}</small></div><div className="sv-actions"><button className="button tiny" onClick={() => restoreReviewVersion(item.version)} disabled={reviewBusy === "restore"}>恢复</button></div></article>)}</div>}
        {reviewProject?.versions && reviewProject.versions.length > 1 && <div className="sv-actions"><button className="button tiny" onClick={() => diffReviewVersions(reviewProject.versions[1].version, reviewProject.versions[0].version)} disabled={reviewBusy === "diff"}>比较最近两版</button></div>}
        {reviewDiff && <div className="sv-diff"><strong>字幕变更 {reviewDiff.subtitle_changes?.length || 0} 处</strong>{(reviewDiff.subtitle_changes || []).map((row: any, index: number) => <p key={index}><b>{row.op}</b>：{(row.left || []).join(" / ") || "无"} → {(row.right || []).join(" / ") || "无"}</p>)}</div>}
      </div>
    </section>}

    {tab === "news" && <section className="shortvideo-grid">
      <div className="panel shortvideo-card">
        <div className="section-head"><div><h3>新闻视频</h3><p>图片推镜 + 标题 + 正文口播字幕，生成剪映草稿。</p></div></div>
        <label className="field"><span>新闻标题</span><input value={newsTitle} onChange={(event) => setNewsTitle(event.target.value)} placeholder="一条能被记住的新闻标题" /></label>
        <label className="field"><span>正文 / 口播稿</span><textarea className="sv-script" value={newsBody} onChange={(event) => setNewsBody(event.target.value)} placeholder="粘贴新闻正文，系统会自动拆成字幕。" /></label>
        <div className="sv-row">
          <label className="field"><span>图片素材分类</span><select value={newsCategory} onChange={(event) => setNewsCategory(event.target.value)}><option value="">请选择（仅图片分类可用）</option>{imageRows.map((row: any) => <option key={row.name} value={row.name}>{row.name}（{row.count}）</option>)}</select></label>
          <label className="field"><span>成片时长（秒）</span><input type="number" min={3} max={300} value={duration} onChange={(event) => setDuration(Number(event.target.value))} /></label>
        </div>
        <AsyncButton className="button primary" busy={newsBusy === "start" || (Boolean(newsJob) && ["queued", "running"].includes(newsJob.status))} busyLabel={newsJob?.message || "正在生成"} onClick={startNews}><FilmSlate />生成新闻视频草稿</AsyncButton>
        {newsJob && <div className="sv-progress"><span style={{ width: (newsJob.progress || 0) + "%" }} /><small>{newsJob.message} {newsJob.progress || 0}%</small></div>}
        {newsResult && <div className="sv-result"><CheckCircle /><div><strong>{newsResult.manifest?.name}</strong><p>{newsResult.manifest?.subtitle_count} 行字幕 · {newsResult.manifest?.video_segment_count} 个画面</p></div><a className="button primary" href={newsResult.download_url}><DownloadSimple />下载 ZIP</a></div>}
      </div>
      <div className="panel shortvideo-card">
        <div className="section-head"><div><h3>新闻视频要点</h3><p>适合本地资讯、活动通稿、品牌动态。</p></div></div>
        <ul className="sv-tips">
          <li>图片素材分类里至少要有 1 张 jpg / png / webp 图片。</li>
          <li>每张图片会自动做缓慢推镜，避免 PPT 感。</li>
          <li>标题会独立成片头标题轨，正文进入底部字幕轨。</li>
          <li>生成后可到剪映里继续替换图片、调整节奏。</li>
        </ul>
      </div>
    </section>}


    {tab === "cover" && <section className="shortvideo-grid">
      <div className="panel shortvideo-card">
        <div className="section-head"><div><h3>封面标题</h3><p>一张图片 + 1-3 行大标题，生成可编辑的封面草稿。</p></div></div>
        <label className="field"><span>图片素材分类</span><select value={coverImageCategory} onChange={(event) => setCoverImageCategory(event.target.value)}><option value="">请选择</option>{imageRows.map((row: any) => <option key={row.name} value={row.name}>{row.name}（{row.count}）</option>)}</select></label>
        <label className="field"><span>封面标题（每行一条，最多 3 条）</span><textarea value={coverTitles} onChange={(event) => setCoverTitles(event.target.value)} placeholder="小城婚礼跟拍&#10;真实记录不摆拍" /></label>
        <AsyncButton className="button primary" busy={coverBusy} onClick={buildCover}><FilmSlate />生成封面草稿</AsyncButton>
        {coverResult && <div className="sv-result"><CheckCircle /><div><strong>{coverResult.manifest?.name}</strong><p>3 秒封面草稿</p></div><a className="button primary" href={coverResult.download_url}><DownloadSimple />下载 ZIP</a></div>}
      </div>
      <div className="panel shortvideo-card">
        <div className="section-head"><div><h3>短视频配音</h3><p>直接复用字幕工坊里的文案，生成后会自动出现在草稿音频下拉框。</p></div></div>
        <div className="sv-row">
          <label className="field"><span>配音引擎</span><select value={ttsEngine} onChange={(event) => setTtsEngine(event.target.value)}><option value="windows">Windows 系统语音</option><option value="voxcpm">VoxCPM2 本地克隆</option><option value="doubao">豆包云端复刻</option></select></label>
          <label className="field"><span>声音配置（可选）</span><input value={ttsProfile} onChange={(event) => setTtsProfile(event.target.value)} placeholder="声音名称" /></label>
        </div>
        <AsyncButton className="button primary" busy={ttsBusy || (Boolean(ttsJob) && ["queued", "running"].includes(ttsJob.status))} busyLabel={ttsJob?.message || "正在生成"} onClick={runTts}><Sparkle />生成配音</AsyncButton>
        {ttsJob && <div className="sv-progress"><span style={{ width: (ttsJob.progress || 0) + "%" }} /><small>{ttsJob.message} {ttsJob.progress || 0}%</small></div>}
        {ttsJob?.result?.download_url && <a className="button subtle" href={ttsJob.result.download_url}><DownloadSimple />试听 / 下载配音</a>}
      </div>
    </section>}

    {tab === "pexels" && <section className="panel shortvideo-card">
      <div className="section-head"><div><h3>Pexels 竖屏素材</h3><p>{overview?.pexels?.configured ? "已配置，可搜索并下载到本地素材库。" : "未配置 Pexels API Key，可在设置页由管理员填写。"}</p></div></div>
      <div className="sv-search"><input value={query} onChange={(event) => setQuery(event.target.value)} placeholder="例如：wedding ceremony / city night / bakery" onKeyDown={(event) => { if (event.key === "Enter") searchPexels(); }} /><AsyncButton className="button primary" busy={pexelsBusy === "search"} onClick={searchPexels}><MagnifyingGlass />搜索</AsyncButton></div>
      {!pexelsItems.length ? <EmptyState icon={<VideoCamera />} title="还没有搜索结果" description="输入英文关键词更容易命中 Pexels 素材。" compact /> : <div className="sv-pexels">{pexelsItems.map((item) => <article key={item.id}><div className="sv-pexels-cover" style={{ backgroundImage: "url(" + item.image + ")" }}><span>{item.duration}s</span></div><div><strong>{item.width}x{item.height}</strong><small>{item.author || "Pexels"}{item.quality ? " · " + item.quality : ""}</small></div><div className="sv-actions">{isAdmin ? <AsyncButton className="button tiny primary" busy={pexelsBusy === "download-" + item.id} onClick={() => downloadPexels(item)}><DownloadSimple />下载</AsyncButton> : <a className="button tiny" href={item.url} target="_blank" rel="noreferrer">查看</a>}</div></article>)}</div>}
    </section>}

    {tab === "benchmark" && <section className="shortvideo-grid">
      <div className="panel shortvideo-card">
        <div className="section-head"><div><h3>对标文案拆解</h3><p>拆钩子、结构、情绪和可复用方法，不复制原文。</p></div></div>
        <label className="field"><span>对标文案</span><textarea className="sv-script" value={benchmarkText} onChange={(event) => setBenchmarkText(event.target.value)} placeholder="粘贴 1-3 条对标视频文案" /></label>
        <div className="sv-actions"><label className="button"><UploadSimple />选择对标视频<input type="file" accept="video/*,audio/*" hidden onChange={(event) => setRoughFile(event.target.files?.[0] || null)} /></label><AsyncButton className="button" busy={benchmarkBusy} onClick={extractBenchmark}>自动提取文案</AsyncButton><AsyncButton className="button primary" busy={benchmarkBusy} onClick={runBenchmark}><Sparkle />开始拆解</AsyncButton></div>
      </div>
      <div className="panel shortvideo-card">
        <div className="section-head"><div><h3>拆解结果</h3><p>可把方法迁移到云屿摄影或本地商家内容。</p></div></div>
        {!benchmarkResult ? <EmptyState icon={<Sparkle />} title="还没有拆解结果" description="粘贴对标文案后点击开始拆解。" compact /> : <pre className="sv-pre">{benchmarkResult}</pre>}
      </div>
    </section>}

  </div>;
}
