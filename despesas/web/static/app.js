"use strict";

document.addEventListener("DOMContentLoaded", () => {
  document.querySelectorAll("select[data-auto-submit]").forEach((select) => {
    select.addEventListener("change", () => select.form.submit());
  });

  // Migration review: show only the inputs that apply to the chosen decision.
  document.querySelectorAll("select[data-choice]").forEach((select) => {
    const fields = select.form.querySelectorAll("[data-choices]");
    const update = () => {
      fields.forEach((field) => {
        field.hidden = !field.dataset.choices.split(" ").includes(select.value);
      });
    };
    select.addEventListener("change", update);
    update();
  });
});
