export function versionTime({mtime}) {
  if (!Number.isFinite(mtime)) return "";
  const date = new Date(mtime * 1000);
  const two = n => String(n).padStart(2, "0");
  return `${date.getFullYear()}-${two(date.getMonth()+1)}-${two(date.getDate())} ` +
    `${two(date.getHours())}:${two(date.getMinutes())}:${two(date.getSeconds())}`;
}
