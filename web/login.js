(() => {
  const username = document.getElementById("username");
  const remember = document.getElementById("remember");
  if (!username || !remember) return;
  try {
    if (!username.value || username.value.trim().toLowerCase() === "admin") username.value = localStorage.getItem("yunyu-login-username") || username.value;
    remember.checked = Boolean(window.YunyuClient) || localStorage.getItem("yunyu-login-remember") === "1";
  } catch {}
  if (window.YunyuClient) {
    const download = document.querySelector(".download-cta");
    if (download) download.style.display = "none";
  }
  const form = document.querySelector("form");
  if (form) form.addEventListener("submit", () => {
    try {
      localStorage.setItem("yunyu-login-remember", remember.checked ? "1" : "0");
      if (remember.checked) localStorage.setItem("yunyu-login-username", username.value.trim());
      else localStorage.removeItem("yunyu-login-username");
    } catch {}
  });
})();
