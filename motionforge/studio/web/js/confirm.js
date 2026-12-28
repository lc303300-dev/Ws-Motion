const $ = id => document.getElementById(id);

export function confirmDelete(prompt, remove, refreshOnError, options = {}) {
  const dialog = $("confirm-dialog");
  const message = $("confirm-message");
  const errorBox = $("confirm-error");
  const cancel = $("confirm-cancel");
  const confirm = $("confirm-ok");
  const label = options.label ?? "确认删除";
  if (options.title) $("confirm-title").textContent = options.title;
  if (options.icon) confirm.dataset.icon = options.icon;
  if (options.style) confirm.className = options.style;
  message.textContent = prompt;
  errorBox.hidden = true;
  errorBox.textContent = "";
  cancel.disabled = false;
  confirm.disabled = false;
  confirm.textContent = label;
  const close = () => { if (dialog.open) dialog.close(); };
  cancel.onclick = close;
  dialog.onclick = event => { if (event.target === dialog && !confirm.disabled) close(); };
  dialog.oncancel = event => { if (confirm.disabled) event.preventDefault(); };
  confirm.onclick = async () => {
    cancel.disabled = true;
    confirm.disabled = true;
    confirm.textContent = options.busy ?? "正在删除…";
    errorBox.hidden = true;
    try {
      await remove();
      close();
    } catch (error) {
      errorBox.textContent = error.message;
      errorBox.hidden = false;
      cancel.disabled = false;
      confirm.disabled = false;
      confirm.textContent = label;
      refreshOnError?.();
    }
  };
  dialog.showModal();
}
