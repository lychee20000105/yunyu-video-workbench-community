(() => {
  const form = document.querySelector("#register-form");
  const emailInput = document.querySelector("#email");
  const codeInput = document.querySelector("#code");
  const passwordInput = document.querySelector("#password");
  const confirmationInput = document.querySelector("#password-confirmation");
  const sendButton = document.querySelector("#send-code");
  const submitButton = document.querySelector("#submit-registration");
  const feedback = document.querySelector("#form-feedback");
  const fallback = document.querySelector("#registration-fallback");

  let cooldown = 0;
  let cooldownTimer = 0;
  let sendingCode = false;
  let submitting = false;

  const showFeedback = (message, kind = "error") => {
    feedback.textContent = message;
    feedback.classList.toggle("success", kind === "success");
    feedback.hidden = !message;
    if (fallback) fallback.classList.toggle("highlight", kind === "service-unavailable");
  };

  const normalizedEmail = () => emailInput.value.trim();
  const validEmail = (email) => /^[^\s@]{1,64}@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$/.test(email) && email.length <= 254;

  const readError = async (response) => {
    const contentType = response.headers.get("content-type") || "";
    if (contentType.includes("application/json")) {
      const payload = await response.json().catch(() => ({}));
      return typeof payload.detail === "string" ? payload.detail : (payload.message || "请求没有完成，请检查填写内容后重试。");
    }
    const message = await response.text().catch(() => "");
    return message || `请求没有完成（${response.status}），请稍后重试。`;
  };

  const request = async (url, payload) => {
    const response = await fetch(url, {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json", "Accept": "application/json" },
      body: JSON.stringify(payload),
    });
    if (!response.ok) throw new Error(await readError(response));
    return response.json().catch(() => ({}));
  };

  const renderCooldown = () => {
    sendButton.disabled = sendingCode || cooldown > 0;
    sendButton.textContent = sendingCode ? "发送中…" : cooldown > 0 ? `${cooldown} 秒后重试` : "获取验证码";
  };

  const startCooldown = (seconds = 60) => {
    window.clearInterval(cooldownTimer);
    cooldown = seconds;
    renderCooldown();
    cooldownTimer = window.setInterval(() => {
      cooldown = Math.max(0, cooldown - 1);
      renderCooldown();
      if (cooldown === 0) window.clearInterval(cooldownTimer);
    }, 1000);
  };

  sendButton.addEventListener("click", async () => {
    if (sendingCode || cooldown > 0) return;
    const email = normalizedEmail();
    if (!validEmail(email)) {
      showFeedback("请先填写有效的邮箱地址。", "error");
      emailInput.focus();
      return;
    }

    sendingCode = true;
    renderCooldown();
    showFeedback("");
    try {
      const result = await request("/api/auth/email-verification/send", { email });
      startCooldown(60);
      showFeedback(result.message || "请求已处理。请检查收件箱和垃圾邮件；如果还未收到，请在倒计时结束后重试。", "success");
      codeInput.focus();
    } catch (error) {
      const message = error instanceof Error ? error.message : "验证码发送失败，请稍后重试。";
      const unavailable = /暂未开通|未配置邮件|邮箱服务暂不可用/.test(message);
      showFeedback(unavailable ? `${message} 请返回登录页，或联系管理员开通账号。` : message, unavailable ? "service-unavailable" : "error");
    } finally {
      sendingCode = false;
      renderCooldown();
    }
  });

  emailInput.addEventListener("input", () => {
    showFeedback("");
  });

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (submitting) return;

    const email = normalizedEmail();
    const code = codeInput.value.trim();
    const password = passwordInput.value;
    const passwordConfirmation = confirmationInput.value;

    if (!validEmail(email)) {
      showFeedback("请填写有效的邮箱地址。", "error");
      emailInput.focus();
      return;
    }
    if (!/^\d{6}$/.test(code)) {
      showFeedback("请输入邮箱收到的 6 位数字验证码。", "error");
      codeInput.focus();
      return;
    }
    if (password.length < 12) {
      showFeedback("密码至少需要 12 位。", "error");
      passwordInput.focus();
      return;
    }
    if (password !== passwordConfirmation) {
      showFeedback("两次输入的密码不一致，请重新确认。", "error");
      confirmationInput.focus();
      return;
    }

    submitting = true;
    submitButton.disabled = true;
    submitButton.textContent = "正在验证并创建…";
    showFeedback("");
    try {
      const result = await request("/api/auth/register-email", {
        email,
        code,
        password,
        password_confirmation: passwordConfirmation,
      });
      // Do not retain credentials in the page after a successful registration.
      passwordInput.value = "";
      confirmationInput.value = "";
      codeInput.value = "";
      showFeedback(result.message || "邮箱验证通过，账号已创建。现在可以使用邮箱和刚设置的密码登录。", "success");
      submitButton.type = "button";
      submitButton.textContent = "前往登录";
      submitButton.disabled = false;
      submitButton.onclick = () => window.location.assign("/login");
    } catch (error) {
      showFeedback(error instanceof Error ? error.message : "注册失败，请检查验证码和密码要求后重试。", "error");
      submitButton.textContent = "验证邮箱并创建账号";
    } finally {
      submitting = false;
      if (submitButton.textContent !== "前往登录") submitButton.disabled = false;
    }
  });
})();
