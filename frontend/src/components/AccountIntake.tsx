import { useMemo, useState } from "react";
import { ArrowLeft, ArrowRight, CheckCircle, Compass, FloppyDisk, SpinnerGap } from "@phosphor-icons/react";
import { post } from "../api";
import { useToast } from "./ui";
import type { OperatingAccount } from "../types";

const STEPS = [
  { key: "identity", title: "先说清楚是谁", hint: "账号服务的商家、产品和业务场景", fields: [{ key: "business", label: "商家或业务", placeholder: "例如：小城婚礼跟拍和宝宝宴记录" }, { key: "offer", label: "主要产品", placeholder: "例如：婚礼跟拍、短视频代运营" }] },
  { key: "positioning", title: "定下账号风格", hint: "让 Agent 知道这个账号应该像谁、怎么说话", fields: [{ key: "positioning", label: "账号定位", placeholder: "例如：给县城年轻夫妻看真实、有温度的婚礼记录" }, { key: "style", label: "表达风格", placeholder: "例如：具体、口语化，不端着，不夸大" }] },
  { key: "audience", title: "找到要服务的人", hint: "明确受众和希望发生的下一步动作", fields: [{ key: "audience", label: "目标受众", placeholder: "例如：小城及周边准备结婚的年轻人" }, { key: "conversion_path", label: "转化路径", placeholder: "例如：评论/私信 → 加微信 → 到店沟通 → 成交" }] },
  { key: "history", title: "补上已有经验", hint: "把旧内容和你已经知道的结果带进来", fields: [{ key: "history", label: "历史内容", placeholder: "例如：做过哪些主题，哪些内容播放或咨询更好" }, { key: "baseline", label: "当前基线", placeholder: "例如：平均播放、咨询量，未知可填‘暂时没有’" }] },
  { key: "benchmarks", title: "设置学习边界", hint: "告诉 Agent 参考谁，以及哪些事不能做", fields: [{ key: "benchmarks", label: "参考账号或案例", placeholder: "例如：同城婚礼跟拍账号、你认可的内容链接" }, { key: "constraints", label: "限制与禁区", placeholder: "例如：不编造案例，不保存客户隐私，不自动发布" }] },
] as const;

export function AccountIntake({ account, onComplete, onCancel }: { account: OperatingAccount; onComplete: (account: OperatingAccount) => void; onCancel?: () => void }) {
  const { notify } = useToast();
  const [step, setStep] = useState(Math.min(STEPS.length - 1, Number(account.intake?.completed_step || 0)));
  const [saving, setSaving] = useState(false);
  const [payload, setPayload] = useState<Record<string, any>>(() => ({ ...(account.intake?.payload || {}) }));
  const current = STEPS[step];
  const completeCount = useMemo(() => STEPS.filter((item) => item.fields.every((field) => String(payload[item.key]?.[field.key] || "").trim())).length, [payload]);
  const save = async (nextStep: number) => {
    setSaving(true);
    try {
      const updated = await post<OperatingAccount>(`/api/accounts/${encodeURIComponent(account.id)}/intake`, { payload, completed_step: Math.max(step + 1, nextStep) });
      setPayload({ ...(updated.intake?.payload || payload) });
      if (updated.intake?.status === "completed") {
        notify("账号资料已完整，现在可以开始创作");
        onComplete(updated);
      } else {
        setStep(Math.max(0, Math.min(STEPS.length - 1, nextStep)));
        notify("已保存，随时可以继续");
      }
    } catch (error) { notify(error instanceof Error ? error.message : "保存账号资料失败", "error"); }
    finally { setSaving(false); }
  };
  return <div className="account-intake panel">
    <div className="intake-head"><span className="intake-icon"><Compass weight="fill" /></span><div><span className="eyebrow">先介绍这个账号 · {completeCount}/{STEPS.length} 部分</span><h2>先把这个账号说清楚</h2><p>每个账号单独建立档案，换账号后不会混用定位、风格和历史。</p></div></div>
    <div className="intake-steps" role="tablist">{STEPS.map((item, index) => <button key={item.key} className={index === step ? "active" : index < Number(account.intake?.completed_step || 0) ? "done" : ""} onClick={() => setStep(index)} role="tab" aria-selected={index === step}><span>{index < Number(account.intake?.completed_step || 0) ? <CheckCircle weight="fill" /> : index + 1}</span><small>{item.title.replace("先说清楚", "").replace("定下", "").replace("找到", "").replace("补上", "").replace("设置", "")}</small></button>)}</div>
    <section className="intake-form"><div><span className="eyebrow">第 {step + 1} 步</span><h3>{current.title}</h3><p>{current.hint}</p></div>{current.fields.map((field) => <label className="field" key={field.key}><span>{field.label}</span><textarea value={String(payload[current.key]?.[field.key] || "")} onChange={(event) => setPayload({ ...payload, [current.key]: { ...(payload[current.key] || {}), [field.key]: event.target.value } })} placeholder={field.placeholder} rows={3} /></label>)}<div className="intake-actions">{onCancel && <button className="button" disabled={saving} onClick={onCancel}>取消修改</button>}<button className="button" disabled={saving || step === 0} onClick={() => setStep((value) => Math.max(0, value - 1))}><ArrowLeft />上一步</button><button className="button subtle" disabled={saving} onClick={() => save(step)}><FloppyDisk />保存草稿</button>{step < STEPS.length - 1 ? <button className="button primary" disabled={saving} onClick={() => save(step + 1)}>{saving ? <SpinnerGap className="spin" /> : <ArrowRight />}下一步</button> : <button className="button primary" disabled={saving} onClick={() => save(STEPS.length)}>{saving ? <SpinnerGap className="spin" /> : <CheckCircle />}完成账号资料</button>}</div></section>
  </div>;
}
