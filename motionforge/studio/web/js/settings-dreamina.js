const $ = id => document.getElementById(id);

export function dreaminaDialog(request, button, onChange) {
  const dialog = $("dreamina-dialog");
  const controls = $("dreamina-controls");
  const profile = $("dreamina-profile");
  const preview = $("dreamina-preview");
  const browser = $("dreamina-browser");
  const status = $("dreamina-status");
  const authorize = $("dreamina-authorize");
  let session = 0;

  function report(message = "", error = false) {
    status.hidden = !message;
    status.textContent = message;
    status.dataset.error = String(error);
  }

  function reset() {
    preview.replaceChildren();
    report();
  }

  function change({profile, key, browser}, remove = false) {
    if (remove && !confirm("从设置移除此账号？移除当前账号会暂停 Agent 调用。即梦 CLI 会保留登录。")) return;
    controls.disabled = $("dreamina-close").disabled = true;
    for (const item of preview.querySelectorAll("button")) item.disabled = true;
    report(remove ? "正在移除…" : "正在核验指定账号…");
    request({action: remove ? "dreamina_remove" : "dreamina_select", profile, key, browser})
      .then(updated => {
        dialog.close();
        onChange(updated, remove ? "已移除即梦账号。" : "已指定即梦账号，Agent 只能使用该账号。");
      })
      .catch(error => report(error.message, true))
      .finally(() => {
        controls.disabled = $("dreamina-close").disabled = false;
        for (const item of preview.querySelectorAll("button")) item.disabled = false;
      });
  }

  function accountRow(account, active, candidate = false) {
    const row = document.createElement("div");
    row.className = "dreamina-account";
    const info = document.createElement("div");
    info.className = "dreamina-identity";
    info.title = `${account.label}（CLI 配置 ${account.profile}）`;
    const title = document.createElement("strong");
    const suffix = account.label.match(/ · (尾号 \d+)$/);
    title.textContent = suffix ? account.label.slice(0, suffix.index) : account.label;
    info.append(title);
    if (suffix) {
      const tail = document.createElement("span");
      tail.className = "minor";
      tail.textContent = suffix[1];
      info.append(tail);
    }
    row.append(info);
    if (candidate) {
      const confirm = button("确认指定", () => change(account));
      confirm.classList.add("primary");
      row.append(confirm);
      return row;
    }
    const choice = browser.cloneNode(true);
    choice.removeAttribute("id");
    choice.value = account.browser || "default";
    choice.setAttribute("aria-label", account.label + " 的登录和画布浏览器");
    const action = document.createElement("div");
    action.className = "dreamina-action";
    const select = button(active ? "保存" : "切换至此", () => change({...account, browser: choice.value}));
    select.setAttribute("aria-label", active ? "保存浏览器" : "切换至 " + account.label);
    action.append(select);
    if (active) {
      const badge = document.createElement("span");
      badge.textContent = "已指定";
      badge.dataset.icon = "check";
      badge.className = "dreamina-active";
      action.append(badge);
      select.hidden = true;
      choice.addEventListener("change", () => {
        select.hidden = choice.value === (account.browser || "default");
        badge.hidden = !select.hidden;
      });
    }
    const remove = button("移除", () => change(account, true));
    remove.classList.add("dreamina-remove");
    remove.dataset.iconOnly = "";
    remove.title = "移除 " + account.label;
    remove.setAttribute("aria-label", remove.title);
    row.append(choice, action, remove);
    return row;
  }

  async function login(name, viaBrowser) {
    reset();
    if (!/^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$/.test(name)) {
      return report("配置名请以字母或数字开头，可包含英文句点、短横线和下划线。", true);
    }
    const current = session;
    controls.disabled = true;
    const target = browser.selectedOptions[0].textContent;
    report(viaBrowser ? `正在用${target}打开即梦授权页…` : "正在读取即梦 CLI 登录状态…");
    try {
      let result = await request({action: "dreamina_login", profile: name, browser: browser.value});
      if (session !== current) return;
      if (result.ticket) {
        report(`请在${target}中核对即梦账号并授权，完成后回到这里。请保持此窗口打开。`
          + (result.userCode ? ` 验证码 ${result.userCode}` : ""));
        const ticket = result.ticket;
        do {
          result = await request({action: "dreamina_wait", ticket});
          if (session !== current) return;
        } while (result.pending);
      } else if (viaBrowser) {
        throw new Error("未收到新的浏览器授权请求，请重试。");
      }
      profile.value = name;
      report(viaBrowser ? "已收到浏览器授权，请核对账号后确认。" : "这是 CLI 登录的账号。若与你的网页账号不符，请点「用浏览器授权」。");
      preview.append(accountRow({...result.account, browser: browser.value}, false, true));
    } catch (error) {
      if (session === current) report(error.message, true);
    } finally {
      if (session === current) controls.disabled = false;
    }
  }

  authorize.addEventListener("click", () => {
    // A previously authenticated profile would skip the browser entirely.
    // A fresh profile requests device approval without logging anyone out.
    const id = Array.from(crypto.getRandomValues(new Uint8Array(8)),
      byte => byte.toString(16).padStart(2, "0")).join("");
    $("dreamina-existing").open = false;
    void login("studio-" + id, true);
  });
  $("dreamina-import").addEventListener("submit", event => {
    event.preventDefault();
    void login(profile.value.trim(), false);
  });

  profile.addEventListener("input", reset);
  browser.addEventListener("change", reset);
  $("dreamina-close").addEventListener("click", () => dialog.close());
  dialog.addEventListener("cancel", event => {
    if ($("dreamina-close").disabled) event.preventDefault();
  });
  dialog.addEventListener("close", () => { session++; reset(); });
  return row => {
    controls.disabled = false;
    const accounts = row.accounts || [];
    browser.value = "default";
    browser.options[1].disabled = !row.chromeInstalled;
    browser.options[1].textContent = row.chromeInstalled ? "Google Chrome" : "Google Chrome（未检测到）";
    $("dreamina-accounts").replaceChildren(...accounts.map(a => accountRow(a, a.profile === row.profile)));
    $("dreamina-existing").open = false;
    profile.value = "default";
    dialog.showModal();
  };
}
