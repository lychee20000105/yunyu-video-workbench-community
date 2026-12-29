(() => {
        const boot = document.getElementById("app-boot");
        const title = document.getElementById("boot-title");
        const detail = document.getElementById("boot-detail");
        const order = ["verify", "workspace", "ready"];
        const slowTimer = window.setTimeout(() => {
          if (!boot?.isConnected) return;
          boot.classList.add("is-slow");
          if (title) title.textContent = "仍在加载工作区";
          if (detail) detail.textContent = "网络响应较慢，服务连接恢复后会自动继续。";
        }, 15000);
        if (boot) boot.dataset.slowTimer = String(slowTimer);
        window.addEventListener("yunyu-boot-stage", (event) => {
          const stage = String(event.detail?.stage || "verify");
          if (title && event.detail?.title) title.textContent = event.detail.title;
          if (detail && event.detail?.detail) detail.textContent = event.detail.detail;
          const index = Math.max(0, order.indexOf(stage));
          document.querySelectorAll("[data-boot-step]").forEach((item) => {
            const itemIndex = order.indexOf(item.dataset.bootStep || "");
            item.classList.toggle("done", itemIndex < index);
            item.classList.toggle("active", itemIndex === index);
          });
        });
        window.addEventListener("yunyu-boot-ready", () => {
          window.clearTimeout(slowTimer);
          boot?.classList.add("is-ready");
          window.setTimeout(() => boot?.remove(), 220);
        }, { once: true });
      })();
