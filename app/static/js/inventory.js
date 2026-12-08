document.addEventListener("DOMContentLoaded", () => {
  document.querySelectorAll("[data-open-inventory]").forEach((button) => {
    button.addEventListener("click", () => document.getElementById(button.dataset.openInventory)?.showModal());
  });
  document.querySelectorAll("[data-close-inventory]").forEach((button) => {
    button.addEventListener("click", () => button.closest("dialog").close());
  });
  document.querySelectorAll('[data-stock-action]').forEach((action) => {
    const form = action.closest('form');
    const quantity = form.querySelector('[data-stock-quantity]');
    const output = form.querySelector('[data-stock-preview]');
    const preview = () => {
      if (!quantity.value) { output.textContent = ''; return; }
      const amount = Number(quantity.value), available = Number(quantity.dataset.available);
      if (!Number.isFinite(amount) || !Number.isFinite(available)) { output.textContent = ''; return; }
      const change = action.value === 'consumption' || action.value === 'disposal' ? -amount : amount;
      output.textContent = `Approximate available after change: ${available + change}. The server validates exact quantities.`;
    };
    action.addEventListener('change', preview);
    quantity.addEventListener('input', preview);
  });
  const selected = new URLSearchParams(window.location.search).get("object_id");
  if (selected && /^\d+$/.test(selected) && document.querySelector(".inv-grid")) {
    document.getElementById(`inventory-${selected}`)?.showModal();
  }
});
