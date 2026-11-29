(() => {
  document.querySelectorAll("[data-auto-submit]").forEach((field) => {
    field.addEventListener("change", () => field.form?.requestSubmit());
  });

  document.querySelectorAll("[data-notification-action]").forEach((form) => {
    form.addEventListener("submit", () => {
      const button = form.querySelector("button[type='submit']");
      if (!button) return;
      button.disabled = true;
      button.setAttribute("aria-busy", "true");
    });
  });
})();
