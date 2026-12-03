(() => {
  "use strict";

  const panels = [...document.querySelectorAll("[data-panel]")];
  const modeButtons = [...document.querySelectorAll("[data-mode]")];
  const tabs = [...document.querySelectorAll('[role="tab"]')];
  const title = document.querySelector("#page-title");
  const subtitle = document.querySelector("#page-subtitle");
  const tabList = document.querySelector('[role="tablist"]');
  const vendorSection = document.querySelector("#vendor-section");
  const backLink = document.querySelector(".back-link");

  if (panels.length === 0) return;

  const customerText = {
    login: ["Welcome back", "Sign in to your workspace"],
    register: ["Create workspace", "Set up your lab in a few steps"],
  };
  const vendorText = {
    "vendor-login": ["Supplier Portal", "Sign in to your supplier account"],
    "vendor-register": ["Supplier registration", "Supplier accounts are invitation-only"],
  };

  function switchMode(mode, moveFocus = true) {
    const nextPanel = panels.find((panel) => panel.dataset.panel === mode);
    if (!nextPanel) return;

    panels.forEach((panel) => {
      panel.hidden = panel !== nextPanel;
      panel.classList.toggle("is-current", panel === nextPanel);
    });

    const isVendor = mode.startsWith("vendor-");
    const copy = isVendor ? vendorText[mode] : customerText[mode];
    title.textContent = copy[0];
    subtitle.textContent = copy[1];
    if (tabList) tabList.hidden = isVendor;
    if (vendorSection) vendorSection.hidden = isVendor;
    if (backLink) backLink.hidden = !isVendor;

    tabs.forEach((tab) => {
      const selected = tab.dataset.mode === mode;
      tab.classList.toggle("is-active", selected);
      tab.setAttribute("aria-selected", String(selected));
      tab.tabIndex = selected ? 0 : -1;
    });

    if (moveFocus) {
      const firstField = nextPanel.querySelector("input:not([type='hidden']), select");
      if (firstField) firstField.focus({ preventScroll: true });
    }
  }

  modeButtons.forEach((button) => {
    button.addEventListener("click", () => switchMode(button.dataset.mode));
  });

  tabs.forEach((tab, index) => {
    tab.addEventListener("keydown", (event) => {
      let nextIndex = index;
      if (event.key === "ArrowRight") nextIndex = (index + 1) % tabs.length;
      else if (event.key === "ArrowLeft") nextIndex = (index - 1 + tabs.length) % tabs.length;
      else if (event.key === "Home") nextIndex = 0;
      else if (event.key === "End") nextIndex = tabs.length - 1;
      else return;

      event.preventDefault();
      tabs[nextIndex].focus();
      switchMode(tabs[nextIndex].dataset.mode, false);
    });
  });

  document.querySelectorAll("[data-password-toggle]").forEach((toggle) => {
    toggle.addEventListener("click", () => {
      const input = document.getElementById(toggle.dataset.passwordToggle);
      if (!input) return;
      const showing = input.type === "password";
      input.type = showing ? "text" : "password";
      toggle.textContent = showing ? "Hide" : "Show";
      toggle.setAttribute("aria-label", `${showing ? "Hide" : "Show"} password`);
      toggle.setAttribute("aria-pressed", String(showing));
    });
  });

  function getError(input) {
    return document.getElementById(`${input.id}-error`);
  }

  function validateField(input) {
    const error = getError(input);
    if (!error) return true;

    let message = "";
    const value = input.type === "checkbox" ? input.checked : input.value.trim();
    const kind = input.dataset.validate;

    if (kind === "checked" && !input.checked) {
      message = "Please accept the terms and conditions.";
    } else if (kind === "select" && !input.value) {
      message = "Please select a business category.";
    } else if (kind !== "checked" && kind !== "select" && !value) {
      message = "This field is required.";
    } else if (kind === "identity" && input.value.includes("@") &&
               !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(input.value.trim())) {
      message = "Enter a valid email address or username.";
    } else if (kind === "email" &&
               !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(input.value.trim())) {
      message = "Enter a valid email address.";
    } else if (kind === "password" && input.value.length < 8) {
      message = "Password must be at least 8 characters.";
    } else if (kind === "confirm") {
      const password = document.getElementById(input.dataset.match);
      if (password && input.value !== password.value) {
        message = "Passwords do not match.";
      }
    }

    error.textContent = message;
    input.setAttribute("aria-invalid", String(Boolean(message)));
    return !message;
  }

  document.querySelectorAll("[data-validate]").forEach((input) => {
    input.addEventListener("blur", () => validateField(input));
    input.addEventListener("input", () => {
      if (input.getAttribute("aria-invalid") === "true") validateField(input);
      document.querySelectorAll(`[data-match="${input.id}"]`).forEach((confirm) => {
        if (confirm.value || confirm.getAttribute("aria-invalid") === "true") {
          validateField(confirm);
        }
      });
    });
    input.addEventListener("change", () => validateField(input));
  });

  document.querySelectorAll(".auth-panel form").forEach((form) => {
    form.addEventListener("submit", (event) => {
      const fields = [...form.querySelectorAll("[data-validate]")];
      const valid = fields.map(validateField).every(Boolean);
      if (!valid) {
        event.preventDefault();
        const invalidField = fields.find((field) => field.getAttribute("aria-invalid") === "true");
        if (invalidField) invalidField.focus();
        return;
      }

      const button = form.querySelector(".submit-button");
      if (button) {
        button.disabled = true;
        button.classList.add("is-loading");
        button.setAttribute("aria-busy", "true");
      }
    });
  });

  document.querySelectorAll(".alert-dismiss").forEach((button) => {
    button.addEventListener("click", () => {
      const alert = button.closest(".flash-alert");
      if (alert) alert.remove();
    });
  });
})();
