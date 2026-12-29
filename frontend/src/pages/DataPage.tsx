import { useEffect, useMemo, useState } from "react";
import {
  ArrowRight, ChartBar, CheckCircle, FileArrowUp, Funnel, Lightbulb, LockKey, Plus,
  SpinnerGap, TrendDown, TrendUp, WarningCircle,
} from "@phosphor-icons/react";
import { motion } from "motion/react";
import { get, patch, post } from "../api";
import { EmptyState, Skeleton, useToast } from "../components/ui";
import { Modal } from "../components/Modal";

const FIELD_LABELS: Record<string, string> = { platform: "平台", published_at: "发布日期", title: "标题/内容", views: "播放", likes: "点赞", comments: "评论", favorites: "收藏", shares: "分享", messages: "私信", wechat: "加微", visits: "到店", orders: "成交", revenue: "金额" };
const EMPTY_ITEM = { platform: "douyin", title: "", body: "", status: "draft", published_url: "", published_at: "" };
const EMPTY_METRICS = { views: "", likes: "", comments: "", favorites: "", shares: "", messages: "", wechat: "", visits: "", orders: "", revenue: "" };

export function DataPage({ accountId }: { accountId: string }) {
  const { notify } = useToast();
  const [file, setFile] = useState<File | null>(null);
  const [analysis, setAnalysis] = useState<any>(null);
  const [mapping, setMapping] = useState<Record<string, string>>({});
  const [items, setItems] = useState<any[]>([]);
  const [itemsLoading, setItemsLoading] = useState(true);
  const [itemsError, setItemsError] = useState("");
  const [busy, setBusy] = useState("");
  const [manualOpen, setManualOpen] = useState(false);
  const [manualItem, setManualItem] = useState<any>(EMPTY_ITEM);
  const [detail, setDetail] = useState<any>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [metrics, setMetrics] = useState<any>(EMPTY_METRICS);
  const [retroText, setRetroText] = useState("");
  const accountQuery = accountId ? `?account_id=${encodeURIComponent(accountId)}` : "";

  const loadItems = async () => {
    setItemsLoading(true);
    setItemsError("");
    try { setItems((await get<{ items: any[] }>(`/api/content/items${accountQuery}`)).items || []); }
    catch (error: any) { setItems([]); setItemsError(error.message || "内容记录加载失败"); throw error; }
    finally { setItemsLoading(false); }
  };
  useEffect(() => {
    setFile(null);
    setAnalysis(null);
    setMapping({});
    setDetail(null);
    setMetrics(EMPTY_METRICS);
    setRetroText("");
    setItemsError("");
    loadItems().catch(() => undefined);
  }, [accountId]);

  const analyze = async (overrides?: Record<string, string>) => {
    if (!file) return;
    const form = new FormData();
    form.set("file", file);
    form.set("account_id", accountId);
    if (overrides) form.set("mapping", JSON.stringify(overrides));
    setBusy("analyze");
    try {
      const result = await post<any>("/api/content/import/analyze", form);
      setAnalysis(result);
      setMapping(result.field_mapping || {});
    } catch (error: any) { notify(error.message, "error"); }
    finally { setBusy(""); }
  };

  const commitImport = async () => {
    if (!file || analysis?.kind !== "operations_data") return;
    const form = new FormData();
    form.set("file", file);
    form.set("mapping", JSON.stringify(mapping));
    form.set("account_id", accountId);
    setBusy("commit");
    try {
      const result = await post<any>("/api/content/import/commit", form);
      await loadItems();
      notify(`已导入 ${result.created || 0} 条，更新 ${result.updated || 0} 条，跳过 ${result.skipped || 0} 条重复记录`);
      setFile(null);
      setAnalysis(null);
      setMapping({});
    } catch (error: any) { notify(error.message, "error"); }
    finally { setBusy(""); }
  };

  const saveManual = async () => {
    if (!manualItem.title.trim()) return;
    setBusy("manual");
    try {
      await post("/api/content/items", { ...manualItem, account_id: accountId });
      setManualOpen(false);
      setManualItem(EMPTY_ITEM);
      await loadItems();
      notify("内容记录已添加");
    } catch (error: any) { notify(error.message, "error"); }
    finally { setBusy(""); }
  };

  const openDetail = async (id: string) => {
    setDetailLoading(true);
    setDetail({ id });
    setMetrics(EMPTY_METRICS);
    setRetroText("");
    try { setDetail(await get(`/api/content/items/${encodeURIComponent(id)}${accountQuery}`)); }
    catch (error: any) { setDetail(null); notify(error.message, "error"); }
    finally { setDetailLoading(false); }
  };

  const saveMetrics = async () => {
    if (!detail?.id) return;
    const clean = Object.fromEntries(Object.entries(metrics).filter(([, value]) => value !== "").map(([key, value]) => [key, Number(value)]));
    if (!Object.keys(clean).length) return notify("请至少填写一个指标", "error");
    setBusy("metrics");
    try {
      await post(`/api/content/items/${encodeURIComponent(detail.id)}/metrics`, { account_id: accountId, metrics: clean, source: "manual" });
      setMetrics(EMPTY_METRICS);
      await openDetail(detail.id);
      await loadItems();
      notify("真实指标已补录");
    } catch (error: any) { notify(error.message, "error"); }
    finally { setBusy(""); }
  };

  const createRetro = async () => {
    if (!detail?.id || !retroText.trim()) return;
    setBusy("retro");
    try {
      await post(`/api/content/items/${encodeURIComponent(detail.id)}/retrospectives`, { account_id: accountId, result_text: retroText, learnings: retroText.split("\n").filter(Boolean).slice(0, 8) });
      setRetroText("");
      await openDetail(detail.id);
      await loadItems();
      notify("复盘已保存");
    } catch (error: any) { notify(error.message, "error"); }
    finally { setBusy(""); }
  };

  const uncertainFields = (analysis?.uncertain_fields || []).filter((field: string) => FIELD_LABELS[field]);
  const totals = analysis?.calculations?.totals || {};
  const funnel = useMemo(() => [{ label: "播放", key: "views" }, { label: "私信", key: "messages" }, { label: "加微", key: "wechat" }, { label: "到店", key: "visits" }, { label: "成交", key: "orders" }].filter((item) => totals[item.key] != null), [analysis]);
  const funnelNext: Record<string, string> = { views: "messages", messages: "wechat", wechat: "visits", visits: "orders" };
  const byPlatform = Object.entries(analysis?.calculations?.by_platform || {}) as [string, any][];
  const byDate = Object.entries(analysis?.calculations?.by_date || {}) as [string, any][];
  const missingFields = analysis?.data_quality?.missing_fields || [];

  return <div className="data-page data-v130 scroll-page">
    <header className="data-header"><div><h2>运营数据</h2><p>导入真实表现，补录发布指标，再对照预测做复盘。</p></div><div><button className="button" onClick={() => { setManualItem(EMPTY_ITEM); setManualOpen(true); }}><Plus />手动新增</button><label className="button primary"><FileArrowUp />导入文件<input type="file" accept=".csv,.xlsx,.json,.md,.txt,.pdf,.docx" onChange={(event) => { const next = event.target.files?.[0] || null; setFile(next); setAnalysis(null); setMapping({}); }} /></label></div></header>

    {file && !analysis && <section className="upload-ready panel"><FileArrowUp /><div><strong>{file.name}</strong><small>{formatSize(file.size)}，原文件不会被修改</small></div><button className="button primary" onClick={() => analyze()} disabled={busy === "analyze"}>{busy === "analyze" ? <SpinnerGap className="spin" /> : <ChartBar />}{busy === "analyze" ? "正在识别" : "开始分析"}</button></section>}
    {analysis?.needs_confirmation && <section className="mapping-card panel"><div className="section-head"><div><h2>确认不确定字段</h2><p>已确认的字段不会重复展示。</p></div><span className="result-badge warn">{uncertainFields.length} 项</span></div><div className="mapping-grid compact">{uncertainFields.map((field: string) => <label className="field" key={field}><span>{FIELD_LABELS[field]}</span><select value={mapping[field] || ""} onChange={(event) => setMapping((current) => ({ ...current, [field]: event.target.value }))}><option value="">不导入该字段</option>{analysis.source_headers.map((header: string) => <option value={header} key={header}>{header}</option>)}</select></label>)}</div><button className="button primary" onClick={() => analyze(mapping)} disabled={busy === "analyze"}><CheckCircle />确认并重新计算</button></section>}

    {analysis && !analysis.needs_confirmation && analysis.kind === "operations_data" && <section className="import-result-band">
      <div className="metric-grid"><Metric label="记录数量" value={analysis.row_count} hint="文件事实，已完整处理" /><Metric label="总播放" value={totals.views == null ? "未提供" : number(totals.views)} hint={totals.views == null ? "文件缺少播放字段" : "计算结果"} /><Metric label="总私信" value={totals.messages == null ? "未提供" : number(totals.messages)} hint={totals.messages == null ? "文件缺少私信字段" : "计算结果"} /><Metric label="成交金额" value={totals.revenue == null ? "未提供" : `¥${number(totals.revenue)}`} hint={totals.revenue == null ? "文件缺少金额字段" : "计算结果"} /></div>
      <section className="panel data-quality-note"><strong>数据口径</strong><span>本次读取 {analysis.data_quality?.input_row_count ?? analysis.row_count} 条，实际分析 {analysis.data_quality?.analyzed_row_count ?? analysis.row_count} 条。</span>{missingFields.length ? <span>未提供：{missingFields.map((field: string) => FIELD_LABELS[field] || field).join("、")}；缺失字段不会被估算。</span> : <span>字段齐全，可进行基础趋势与转化汇总。</span>}</section>
      {(byPlatform.length || byDate.length) ? <div className="data-two-col"><section className="panel"><div className="section-head"><div><h2>平台分布</h2><p>按文件中的平台字段汇总，不代表归因。</p></div><ChartBar /></div>{byPlatform.slice(0, 8).map(([key, value]) => <div className="funnel-row simple" key={key}><span>{platform(key)}</span><b>{value.views != null ? `${number(value.views)} 播放` : value.orders != null ? `${number(value.orders)} 成交` : "已记录"}</b><small>{value.orders != null ? `${number(value.orders)} 单` : "仅做描述汇总"}</small></div>)}</section><section className="panel"><div className="section-head"><div><h2>时间趋势</h2><p>按发布日期聚合，缺少日期的记录归入未标记。</p></div><TrendUp /></div>{byDate.sort(([a], [b]) => a.localeCompare(b)).slice(-8).map(([key, value]) => <div className="funnel-row simple" key={key}><span>{key === "unknown" ? "未标记" : key}</span><b>{value.views != null ? `${number(value.views)} 播放` : value.orders != null ? `${number(value.orders)} 成交` : "已记录"}</b><small>{value.orders != null ? `${number(value.orders)} 单` : "文件汇总"}</small></div>)}</section></div> : null}
      <div className="data-two-col"><section className="panel insight-card"><div className="section-head"><div><h2>表现对比</h2><p>依据文件内可用指标排序</p></div><TrendUp /></div><ContentRank title="表现最好" data={analysis.facts?.best_content} positive /><ContentRank title="表现最弱" data={analysis.facts?.worst_content} /></section><section className="panel funnel-card"><div className="section-head"><div><h2>转化漏斗</h2><p>仅对相邻且同时提供的环节计算比例</p></div><Funnel /></div>{funnel.length ? funnel.map(({ label, key }) => { const nextKey = funnelNext[key]; const numerator = totals[key]; const denominator = nextKey ? totals[nextKey] : null; const rate = denominator != null && Number(numerator) > 0 ? `${(Number(denominator) / Number(numerator) * 100).toFixed(1)}% 进入下一步` : ""; return <div className="funnel-row simple" key={key}><span>{label}</span><b>{number(numerator)}</b>{rate && <small>{rate}</small>}</div>; }) : <div className="mini-empty">当前文件缺少可用的播放、私信、加微、到店或成交字段。</div>}</section></div>
      <section className="panel inference-card"><div className="section-head"><div><h2>下一轮建议</h2><p>以下是推断，需要后续数据验证</p></div><Lightbulb /></div><div className="recommendations">{(analysis.inferences || []).map((item: string, index: number) => <div key={index}><span>{index + 1}</span><p>{item}</p></div>)}</div></section>
      <div className="import-commit-bar"><div><CheckCircle /><span><strong>分析完成，尚未写入运营记录</strong><small>确认后才会新增内容和指标，重复记录会自动跳过。</small></span></div><button className="button primary" onClick={commitImport} disabled={busy === "commit"}>{busy === "commit" ? <SpinnerGap className="spin" /> : <CheckCircle />}确认导入 {analysis.row_count} 条</button></div>
    </section>}
    {analysis?.kind === "reference" && <section className="panel reference-card"><div className="section-head"><div><h2>参考材料已提取</h2><p>{analysis.facts?.characters || 0} 字，不会作为当前账号真实数据</p></div><CheckCircle weight="fill" /></div><pre>{analysis.text}</pre></section>}

    <section className="panel content-board"><div className="section-head"><div><h2>内容记录</h2><p>预测、真实指标和复盘都归到同一条内容。</p></div><span className="result-badge">{items.length} 条</span></div>{itemsLoading ? <Skeleton lines={6} /> : itemsError ? <EmptyState icon={<WarningCircle />} title="内容记录暂时加载失败" description={itemsError} action={<button className="button primary" onClick={() => loadItems().catch(() => undefined)}>重新加载</button>} /> : items.length ? <div className="content-table-v130"><div className="content-table-head"><span>内容</span><span>平台</span><span>状态</span><span>预测</span><span>更新时间</span></div>{items.map((item) => <button className="content-row-v130" key={item.id} onClick={() => openDetail(item.id)}><span><strong>{item.title}</strong><small>{String(item.body || "").slice(0, 62) || "未填写正文"}</small></span><span>{platform(item.platform)}</span><span><i className={`state-tag ${item.status}`}>{status(item.status)}</i></span><span>{item.latest_prediction?.traffic_range || item.latest_prediction?.prediction?.traffic_range || "未预测"}</span><span>{date(item.updated_at)}<ArrowRight /></span></button>)}</div> : <EmptyState icon={<ChartBar />} title="还没有内容记录" description="从智能创作登记，手动新增，或导入运营数据。" action={<button className="button primary" onClick={() => setManualOpen(true)}>手动新增</button>} />}</section>

    {manualOpen && <Modal title="手动新增内容" onClose={() => setManualOpen(false)} footer={<><button className="button" onClick={() => setManualOpen(false)}>取消</button><button className="button primary" disabled={!manualItem.title.trim() || busy === "manual"} onClick={saveManual}>保存内容</button></>}><div className="two-fields"><label className="field"><span>平台</span><select value={manualItem.platform} onChange={(event) => setManualItem((current: any) => ({ ...current, platform: event.target.value }))}><option value="douyin">抖音</option><option value="xiaohongshu">小红书</option><option value="shipinhao">视频号</option><option value="kuaishou">快手</option></select></label><label className="field"><span>状态</span><select value={manualItem.status} onChange={(event) => setManualItem((current: any) => ({ ...current, status: event.target.value }))}><option value="draft">草稿</option><option value="shot">已拍摄</option><option value="published">已发布</option></select></label></div><label className="field"><span>标题</span><input autoFocus value={manualItem.title} onChange={(event) => setManualItem((current: any) => ({ ...current, title: event.target.value }))} /></label><label className="field"><span>正文</span><textarea value={manualItem.body} onChange={(event) => setManualItem((current: any) => ({ ...current, body: event.target.value }))} /></label>{manualItem.status === "published" && <div className="two-fields"><label className="field"><span>发布时间</span><input type="datetime-local" value={manualItem.published_at} onChange={(event) => setManualItem((current: any) => ({ ...current, published_at: event.target.value }))} /></label><label className="field"><span>发布链接</span><input value={manualItem.published_url} onChange={(event) => setManualItem((current: any) => ({ ...current, published_url: event.target.value }))} /></label></div>}</Modal>}

    {detail && <Modal title={detailLoading ? "正在读取内容" : detail.title || "内容详情"} onClose={() => setDetail(null)} footer={<button className="button" onClick={() => setDetail(null)}>关闭</button>}>{detailLoading ? <Skeleton lines={8} /> : <ContentDetail detail={detail} metrics={metrics} setMetrics={setMetrics} saveMetrics={saveMetrics} retroText={retroText} setRetroText={setRetroText} createRetro={createRetro} busy={busy} refresh={async (updates: Record<string, unknown>) => { setDetail(await patch(`/api/content/items/${encodeURIComponent(detail.id)}`, updates)); await loadItems(); notify("内容记录已更新"); }} />}</Modal>}
  </div>;
}

function ContentDetail({ detail, metrics, setMetrics, saveMetrics, retroText, setRetroText, createRetro, busy, refresh }: any) {
  const prediction = detail.predictions?.[0];
  const real = detail.metrics?.[0]?.metrics || {};
  const score = prediction?.scores?.prediction || prediction?.scores || {};
  const center = Number(score.center_estimate || score.center || 0);
  const views = Number(real.views || 0);
  const deviation = center && views ? Math.round((views - center) / center * 100) : null;
  return <div className="content-detail"><section className="content-detail-summary"><div><span>{platform(detail.platform)}</span><i className={`state-tag ${detail.status}`}>{status(detail.status)}</i></div><p>{detail.body || "未填写正文"}</p><div className="content-detail-edit"><label className="field"><span>发布状态</span><select value={detail.status} onChange={(event) => refresh({ status: event.target.value })}><option value="draft">草稿</option><option value="predicted">已预测</option><option value="shot">已拍摄</option><option value="published">已发布</option><option value="retrospected">已复盘</option></select></label><label className="field"><span>发布链接</span><input defaultValue={detail.published_url || ""} onBlur={(event) => event.target.value !== detail.published_url && refresh({ published_url: event.target.value })} /></label></div></section>
    <section className="detail-comparison"><article><span><LockKey />发布前预测</span>{prediction ? <><strong>{score.traffic_range || prediction.prediction_text?.split("\n")[0] || "已锁定"}</strong><small>规则版本 {prediction.rubric_version}，不可覆盖</small></> : <p>这条内容还没有发布前预测。</p>}</article><article><span><ChartBar />真实表现</span>{detail.metrics?.length ? <><strong>{number(real.views)} 播放</strong><small>点赞 {number(real.likes)}，评论 {number(real.comments)}，成交 {number(real.orders)}</small></> : <p>还没有补录真实指标。</p>}</article><article><span><TrendUp />预测偏差</span>{deviation !== null ? <><strong className={deviation >= 0 ? "positive-text" : "negative-text"}>{deviation >= 0 ? "+" : ""}{deviation}%</strong><small>{deviation > 20 ? "真实播放高于预测中枢" : deviation < -20 ? "真实播放低于预测中枢" : "落在预测中枢附近"}</small></> : <p>补齐预测中枢和真实播放后自动计算。</p>}</article></section>
    <details className="detail-action" open={!detail.metrics?.length}><summary>补录真实指标</summary><div className="metric-entry-grid">{Object.keys(EMPTY_METRICS).map((key) => <label className="field" key={key}><span>{FIELD_LABELS[key]}</span><input type="number" min="0" value={metrics[key]} onChange={(event) => setMetrics((current: any) => ({ ...current, [key]: event.target.value }))} /></label>)}</div><button className="button primary" disabled={busy === "metrics"} onClick={saveMetrics}>保存指标</button></details>
    <details className="detail-action" open={Boolean(detail.metrics?.length && !detail.retrospectives?.length)}><summary>创建发布复盘</summary><label className="field"><span>复盘结论和下一轮动作</span><textarea value={retroText} onChange={(event) => setRetroText(event.target.value)} placeholder="哪些判断被验证，哪些被推翻，下一条怎么试" /></label><button className="button primary" disabled={!retroText.trim() || busy === "retro"} onClick={createRetro}>保存复盘</button></details>
    {detail.retrospectives?.length ? <section className="retro-history"><span>最近复盘</span><p>{detail.retrospectives[0].result_text}</p></section> : null}
  </div>;
}

function Metric({ label, value, hint }: { label: string; value: any; hint: string }) { return <motion.div initial={{ opacity: 0, y: 6 }} animate={{ opacity: 1, y: 0 }} className="metric-card panel"><span>{label}</span><strong>{value || 0}</strong><small>{hint}</small></motion.div>; }
function ContentRank({ title, data, positive = false }: { title: string; data: any; positive?: boolean }) { return <div className={`rank-card ${positive ? "positive" : "negative"}`}><span>{positive ? <TrendUp /> : <TrendDown />}</span><div><small>{title}</small><strong>{data?.title || "数据不足"}</strong><p>{data?.views != null ? `${number(data.views)} 播放` : "没有可排序指标"}</p></div><ArrowRight /></div>; }
function number(value: any) { return new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 2 }).format(Number(value || 0)); }
function formatSize(value: number) { return value > 1024 * 1024 ? `${(value / 1024 / 1024).toFixed(1)} MB` : `${Math.ceil(value / 1024)} KB`; }
function platform(value: string) { return ({ douyin: "抖音", xiaohongshu: "小红书", shipinhao: "视频号", wechat: "视频号", kuaishou: "快手", bilibili: "哔哩哔哩", tiktok: "TikTok", unknown: "未识别平台" } as Record<string, string>)[value] || value || "未设置"; }
function status(value: string) { return ({ draft: "草稿", predicted: "已预测", shot: "已拍摄", published: "已发布", retrospected: "已复盘" } as Record<string, string>)[value] || value; }
function date(value: string) { const parsed = new Date(value); return Number.isNaN(parsed.getTime()) ? "" : parsed.toLocaleDateString("zh-CN"); }
