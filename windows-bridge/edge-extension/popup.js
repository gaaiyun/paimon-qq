const inputs = [...document.querySelectorAll("input")];
const statusLine = document.getElementById("status");
async function refresh() {
  const {enabled = {}} = await chrome.storage.local.get("enabled");
  for (const input of inputs) {
    input.disabled = !PAIMON_PAIR;
    input.checked = !!enabled[input.value] && await chrome.permissions.contains({origins: FEEDS[input.value].origins});
  }
  statusLine.textContent = !PAIMON_PAIR ? "请加载 Windows 桥安装时准备的配对扩展文件夹。"
    : inputs.some(i => i.checked) ? "已启用勾选的站点。取消勾选即可停用。" : "当前全部关闭。";
}
for (const input of inputs) {
  input.onchange = async () => {
    const site = input.value;
    try {
      const permission = {origins: FEEDS[site].origins};
      const on = input.checked ? await chrome.permissions.request(permission) : false;
      if (!on) await chrome.permissions.remove(permission);
      const {enabled = {}} = await chrome.storage.local.get("enabled");
      await chrome.storage.local.set({enabled: {...enabled, [site]: on}});
    } finally { await refresh(); }
  };
}
refresh();
