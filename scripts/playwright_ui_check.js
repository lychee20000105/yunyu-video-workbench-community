async (page) => {
  await page.screenshot({ path: "output/playwright/workflow.png", fullPage: true });
  const copyAgent = await page.evaluate(() => ({
    hasAgentThread: !!document.querySelector("#copyAgentThread"),
    hasComposer: !!document.querySelector("#copyAgentInput"),
    hasDouyinV2: Array.from(document.querySelectorAll("#copyAgentAction option")).some(option => option.value === "douyin_script_v2"),
    hasApplyToVoice: Array.from(document.querySelectorAll("button")).some(button => button.textContent.includes("采用并进入配音")),
    hasDoubaoEngine: Array.from(document.querySelectorAll("#voiceEngine option")).some(option => option.value === "doubao"),
    canonicalFrontend: document.body.textContent.includes("智能文案 → 云端配音 → 素材匹配 → 成片导出"),
  }));
  await page.locator('[data-step="4"]').click();
  const step = await page.evaluate(() => ({
    step4Visible: getComputedStyle(document.querySelector("#step-4")).display !== "none",
    hasHookControl: document.querySelector("#step-4")?.innerText.includes("开头单镜头最长"),
    hasAsrControl: document.querySelector("#step-4")?.innerText.includes("声音时间轴识别"),
  }));
  await page.locator("#tab-settings").click();
  const settings = await page.evaluate(() => ({
    settingsVisible: document.querySelector("#screen-settings").classList.contains("active"),
    hasVoice: document.body.textContent.includes("声音配置"),
    hasMaterial: document.body.textContent.includes("素材库配置"),
    hasApi: document.body.textContent.includes("API 与提示词"),
    hasLlmCategory: document.body.textContent.includes("AI 素材分类"),
    hasOllama: document.body.textContent.includes("Ollama 模型"),
    hasDoubaoApi: !!document.querySelector("#doubaoSpeechApiKey"),
    hasDoubaoClone: !!document.querySelector("#doubaoCloneProfile") && !!document.querySelector("#doubaoVoiceStatus"),
    hasDoubaoModel: !!document.querySelector("#doubaoVoiceModel"),
    hasAsrDefault: document.body.textContent.includes("默认声音时间轴识别"),
    hasCategorySelect: document.querySelector("#categorySelect")?.tagName === "SELECT",
    hasCreditBadge: !!document.querySelector("#creditBadge"),
    hasUserBadge: !!document.querySelector("#userBadge"),
    hasCreditPanel: !!document.querySelector('[data-config-panel="credits"]'),
    hasUserPanel: !!document.querySelector('[data-config-panel="users"]'),
    hasUserCreate: !!document.querySelector("#newUsername") && !!document.querySelector("#newDisplayName"),
    hasCreditTarget: !!document.querySelector("#creditTargetAccount"),
    hasCustomCategory: document.body.textContent.includes("自定义分类"),
  }));
  await page.screenshot({ path: "output/playwright/settings.png", fullPage: true });
  await page.locator("#tab-publishing").click();
  const publishing = await page.evaluate(() => ({
    publishingVisible: document.querySelector("#screen-publishing")?.classList.contains("active"),
    hasVideoSelect: document.querySelector("#publishVideoFile")?.tagName === "SELECT",
    hasPlatformChecks: !!document.querySelector("#publishPlatformChecks"),
    hasAccountChecks: !!document.querySelector("#publishAccountChecks"),
    hasAccountForm: !!document.querySelector("#publishAccountName") && !!document.querySelector("#publishAccountPlatform"),
    hasPosts: !!document.querySelector("#publishPosts"),
    hasMotionLoader: document.documentElement.innerHTML.includes(".motion-loader"),
  }));
  await page.screenshot({ path: "output/playwright/publishing.png", fullPage: true });
  await page.locator("#tab-monitor").click();
  await page.waitForFunction(() => {
    const text = (document.querySelector("#monitorService")?.textContent || "").trim();
    return text && text !== "加载中";
  }, null, { timeout: 10000 });
  const monitor = await page.evaluate(() => ({
    monitorVisible: document.querySelector("#screen-monitor")?.classList.contains("active"),
    hasService: !!document.querySelector("#monitorService"),
    hasClients: !!document.querySelector("#monitorClients"),
    hasQueue: !!document.querySelector("#monitorQueue"),
    hasThreads: !!document.querySelector("#monitorThreads"),
    hasVersion: !!document.querySelector("#monitorVersion"),
    hasJobs: !!document.querySelector("#monitorJobs"),
    hasClientList: !!document.querySelector("#monitorClientList"),
    hasProcess: !!document.querySelector("#monitorProcess"),
    hasRelease: !!document.querySelector("#monitorRelease"),
    hasThreadList: !!document.querySelector("#monitorThreadList"),
    serviceLoaded: (document.querySelector("#monitorService")?.textContent || "").trim() !== "加载中",
  }));
  await page.screenshot({ path: "output/playwright/monitor.png", fullPage: true });
  return { copyAgent, step, settings, publishing, monitor };
}
