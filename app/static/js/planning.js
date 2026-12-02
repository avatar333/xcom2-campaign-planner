document.addEventListener("DOMContentLoaded", () => {
  document.querySelectorAll("[data-planning-add]").forEach((form) => {
    const selector = form.querySelector("[data-plan-choice]");
    selector.addEventListener("change", () => { form.action = selector.value; });
  });
  const params = new URLSearchParams(window.location.search);
  if (!params.has("target_type")) return;
  const dialog = document.querySelector("dialog[id^='add-']") || document.getElementById("new-plan");
  if (!dialog) return;
  const selector = dialog.querySelector("select[name='object_id']");
  if (selector && selector.value) selector.dispatchEvent(new Event("change"));
  if (typeof dialog.showModal === "function") dialog.showModal();
});
