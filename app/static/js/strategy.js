document.addEventListener("DOMContentLoaded", () => {
  document.querySelectorAll("[data-strategy-open]").forEach((button) => {
    button.addEventListener("click", () => {
      const dialog = document.getElementById(button.dataset.strategyOpen);
      if (!dialog) return;
      dialog.addEventListener("close", () => button.focus(), {once: true});
      dialog.showModal();
    });
  });
  document.querySelectorAll("[data-strategy-close]").forEach((button) => {
    button.addEventListener("click", () => button.closest("dialog").close());
  });
});
