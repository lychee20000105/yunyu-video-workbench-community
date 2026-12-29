// Resolve a platform account inside its authorized operating account. Renderer
// supplied IDs never grant access to another user's persisted browser profile.
async function publishingAccess(base, operatingAccountId, requestOptions, fetchJson) {
  if (!/^[A-Za-z0-9_-]{1,100}$/.test(String(operatingAccountId || ""))) {
    return { ok: false, message: "请先选择运营账号。" };
  }
  try {
    const result = await fetchJson(base + "/api/publishing/accounts?account_id=" + encodeURIComponent(operatingAccountId), 5000, requestOptions);
    if (!result.response.ok || !["admin", "operator"].includes(result.data?.publishing_role)) {
      return { ok: false, message: "当前登录状态无权管理这个运营账号的平台登录环境。" };
    }
    const accounts = (Array.isArray(result.data?.accounts) ? result.data.accounts : []).filter(
      (item) => item.operating_account_id === operatingAccountId && !item.archived,
    );
    return { ok: true, accounts, serverUrl: base };
  } catch { return { ok: false, message: "无法向服务端确认平台账号权限。" }; }
}

module.exports = { publishingAccess };
