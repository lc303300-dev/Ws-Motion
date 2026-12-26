export function composeSize(field) {
  // Measure wrapped lines independently of the animated textarea and its scroll position.
  const box = field.parentElement;
  const measure = document.createElement("div");
  measure.className = "motion-measure";
  measure.setAttribute("aria-hidden", "true");
  box.append(measure);
  const panel = box.closest(".cut-panel, .inspector, .review-panel");
  const sizes = new ResizeObserver(entries => {
    for (const {target, contentRect} of entries) {
      if (target === measure) box.style.setProperty("--lines", Math.max(44, contentRect.height) + "px");
      else box.style.setProperty("--limit", Math.min(272, Math.floor(contentRect.height * .52)) + "px");
    }
  });
  sizes.observe(measure);
  if (panel) sizes.observe(panel);
  box.addEventListener("click", event => {
    if (event.target === box) field.focus({preventScroll:true});
  });
  box.addEventListener("focusout", () => {
    queueMicrotask(() => { if (!box.matches(":focus-within")) field.scrollTop = 0; });
  });
  return () => {
    const text = field.value + "\u200b";
    if (measure.textContent !== text) measure.textContent = text;
  };
}
