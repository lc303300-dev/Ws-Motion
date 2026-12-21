const $ = id => document.getElementById(id);

export function confirmDelete(prompt, remove, refreshOnError) {
  const dialog = $("confirm-dialog");
  const message = $("confirm-message");
  const errorBox = $("confirm-error");
  const cancel = $("confirm-cancel");
  const confirm = $("confirm-ok");
  message.textContent = prompt;
  errorBox.hidden = true;
  errorBox.textContent = "";
  cancel.disabled = false;
  confirm.disabled = false;
  confirm.textContent = "确认删除";
  const close = () => { if (dialog.open) dialog.close(); };
  cancel.onclick = close;
  dialog.onclick = event => { if (event.target === dialog && !confirm.disabled) close(); };
  dialog.oncancel = event => { if (confirm.disabled) event.preventDefault(); };
  confirm.onclick = async () => {
    cancel.disabled = true;
    confirm.disabled = true;
    confirm.textContent = "正在删除…";
    errorBox.hidden = true;
    try {
      await remove();
      close();
    } catch (error) {
      errorBox.textContent = error.message;
      errorBox.hidden = false;
      cancel.disabled = false;
      confirm.disabled = false;
      confirm.textContent = "确认删除";
      refreshOnError?.();
    }
  };
  dialog.showModal();
}
