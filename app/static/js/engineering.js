document.addEventListener("DOMContentLoaded", () => {
  document.querySelectorAll("[data-open-dialog]").forEach((button) => {
    button.addEventListener("click", () => document.getElementById(button.dataset.openDialog)?.showModal());
  });
  document.querySelectorAll("[data-close-dialog]").forEach((button) => {
    button.addEventListener("click", () => button.closest("dialog").close());
  });
  const dialog = document.getElementById("engineering-create");
  const type = document.getElementById("eng-work-type");
  const search = document.getElementById("eng-search");
  const itemType = document.getElementById("eng-item-type");
  const cell = dialog.querySelector("select[name='cell_id']");
  const select = document.getElementById("eng-target");
  function filterChoices() {
    for (const option of select.querySelectorAll("option[data-types]")) {
      const incompatibleUpgrade = type.value === "facility_upgrade" && cell.value &&
        (cell.selectedOptions[0].dataset.built !== "true" || !option.dataset.facilityKeys.split(",").includes(cell.selectedOptions[0].dataset.facilityKey));
      option.hidden = !option.dataset.types.split(",").includes(type.value) ||
        !option.dataset.search.includes(search.value.toLowerCase()) ||
        (itemType.value && option.dataset.itemType !== itemType.value) || incompatibleUpgrade;
    }
    if (select.selectedOptions[0]?.hidden) select.value = "";
    for (const item of dialog.querySelectorAll("[data-pick-id]")) item.hidden = item.dataset.pickId !== select.value;
  }
  type.addEventListener("change", filterChoices);
  search.addEventListener("input", filterChoices);
  itemType.addEventListener("change", filterChoices);
  cell.addEventListener("change", filterChoices);
  select.addEventListener("change", filterChoices);
  filterChoices();
  const params = new URLSearchParams(window.location.search);
  const open = params.get("open");
  if (open && /^\d+$/.test(open)) document.getElementById(`order-${open}`)?.showModal();
  else if ((params.has("object_id") || params.has("cell_id")) && !document.querySelector("[data-testid='engineering-order']")) dialog.showModal();
});
