"use strict";

document.addEventListener("DOMContentLoaded", () => {
  document.querySelectorAll("[data-password-toggle]").forEach((toggle) => {
    toggle.addEventListener("click", () => {
      const input = toggle.closest(".input-group")?.querySelector("input");
      if (!input) return;
      const showing = input.type === "text";
      input.type = showing ? "password" : "text";
      toggle.setAttribute("aria-pressed", String(!showing));
      toggle.setAttribute("aria-label", showing ? "Show password" : "Hide password");
      const icon = toggle.querySelector("i");
      if (icon) icon.className = showing ? "bi bi-eye" : "bi bi-eye-slash";
    });
  });

  const confirmModal = document.getElementById("confirm-modal");
  const confirmAccept = confirmModal?.querySelector("[data-confirm-accept]");
  let confirmedForm = null;
  confirmAccept?.addEventListener("click", () => {
    confirmAccept.disabled = true;
    confirmedForm?.submit();
  });
  // Re-enable the button when the browser restores this page with "back".
  window.addEventListener("pageshow", () => { if (confirmAccept) confirmAccept.disabled = false; });
  document.querySelectorAll("form[data-confirm]").forEach((form) => {
    form.addEventListener("submit", (event) => {
      // Without Bootstrap (CDN blocked) fall back to the browser's own dialog.
      if (!window.bootstrap || !confirmAccept) {
        if (!window.confirm(form.dataset.confirm)) event.preventDefault();
        return;
      }
      event.preventDefault();
      confirmedForm = form;
      confirmModal.querySelector("#confirm-title").textContent = form.dataset.confirmTitle || "Please confirm";
      confirmModal.querySelector("#confirm-text").textContent = form.dataset.confirm;
      confirmAccept.textContent = event.submitter?.textContent.trim() || "Continue";
      window.bootstrap.Modal.getOrCreateInstance(confirmModal).show();
    });
  });

  document.querySelectorAll("[data-context-menu]").forEach((row) => {
    const toggle = row.querySelector('[data-bs-toggle="dropdown"]');
    if (!toggle || !window.bootstrap) return;
    let pointer = null;
    const dropdown = new window.bootstrap.Dropdown(toggle, {
      // Opens at the pointer after a right-click, otherwise at the button.
      reference: { getBoundingClientRect: () => pointer || toggle.getBoundingClientRect() },
      // Fixed, so the scrollable table does not clip the menu.
      popperConfig: (config) => ({ ...config, strategy: "fixed" }),
    });
    toggle.addEventListener("hidden.bs.dropdown", () => { pointer = null; });
    row.addEventListener("contextmenu", (event) => {
      if (event.target.closest(".dropdown-menu")) return;
      event.preventDefault();
      document.querySelectorAll('[data-context-menu] [data-bs-toggle="dropdown"].show').forEach((open) => {
        window.bootstrap.Dropdown.getInstance(open)?.hide();
      });
      pointer = new DOMRect(event.clientX, event.clientY, 0, 0);
      dropdown.show();
    });
  });

  // Clicking anywhere in the row follows its first link; the link itself stays for keyboards and new tabs.
  document.querySelectorAll("[data-row-link]").forEach((row) => {
    row.addEventListener("click", (event) => {
      if (event.target.closest("a, button, .dropdown-menu")) return;
      // This click only closes an open menu, or ends a text selection.
      if (document.querySelector(".dropdown-menu.show") || String(window.getSelection())) return;
      const link = row.querySelector("a");
      if (event.ctrlKey || event.metaKey) window.open(link.href, "_blank", "noopener");
      else link.click();
    });
  });

  document.querySelectorAll("[data-countdown]").forEach((element) => {
    const expiresAt = Date.parse(element.dataset.countdown || "");
    if (!Number.isFinite(expiresAt)) {
      element.textContent = "Expiry unavailable";
      return;
    }
    const update = () => {
      const secondsLeft = Math.max(0, Math.floor((expiresAt - Date.now()) / 1000));
      const minutes = Math.floor(secondsLeft / 60);
      const seconds = secondsLeft % 60;
      element.textContent = secondsLeft === 0
        ? "Session expired"
        : `${minutes}:${String(seconds).padStart(2, "0")} remaining`;
      if (secondsLeft === 0) element.setAttribute("aria-label", "Session expired");
    };
    update();
    window.setInterval(update, 1000);
  });

  document.querySelectorAll("[data-location-form]").forEach((form) => {
    form.addEventListener("submit", (event) => {
      const status = form.querySelector("[data-location-status]");
      const submit = form.querySelector("[data-location-submit]");
      if (!navigator.geolocation) {
        event.preventDefault();
        if (status) status.textContent = "Location is unavailable in this browser. Ask your instructor for help.";
        return;
      }
      if (form.dataset.locationReady === "true") return;
      event.preventDefault();
      if (submit) submit.disabled = true;
      if (status) status.textContent = "Requesting your device location…";
      navigator.geolocation.getCurrentPosition(
        (position) => {
          const latitude = form.querySelector("[data-latitude]");
          const longitude = form.querySelector("[data-longitude]");
          if (!latitude || !longitude) {
            if (status) status.textContent = "Location fields are unavailable. Ask your instructor for help.";
            if (submit) submit.disabled = false;
            return;
          }
          latitude.value = String(position.coords.latitude);
          longitude.value = String(position.coords.longitude);
          form.dataset.locationReady = "true";
          if (status) status.textContent = "Location captured. Submitting your check-in for server verification…";
          form.requestSubmit();
        },
        () => {
          if (status) status.textContent = "Location permission was not granted or location could not be determined. Your check-in was not submitted.";
          if (submit) submit.disabled = false;
        },
        { enableHighAccuracy: false, timeout: 10000, maximumAge: 30000 },
      );
    });
  });

  document.querySelectorAll("[data-live-refresh]").forEach((element) => {
    const timer = window.setInterval(async () => {
      try {
        const response = await fetch(window.location.href, { credentials: "same-origin" });
        if (!response.ok) return;
        const page = new DOMParser().parseFromString(await response.text(), "text/html");
        const fresh = page.getElementById(element.id);
        if (fresh?.hasAttribute("data-live-refresh")) {
          element.innerHTML = fresh.innerHTML;
        } else {
          window.clearInterval(timer);
          window.location.reload();
        }
      } catch {
        // Offline for a moment; the next tick tries again.
      }
    }, 5000);
  });

  document.querySelectorAll("form.needs-validation").forEach((form) => {
    form.addEventListener("submit", (event) => {
      if (!form.checkValidity()) {
        event.preventDefault();
        event.stopPropagation();
      }
      form.classList.add("was-validated");
    });
  });

  document.querySelectorAll("[data-assistant-form]").forEach((form) => {
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      const result = document.querySelector("[data-assistant-result]");
      const button = form.querySelector('button[type="submit"]');
      if (button) button.disabled = true;
      if (result) result.textContent = "Preparing an advisory summary…";
      try {
        const response = await fetch(form.action, {
          method: "POST",
          body: new FormData(form),
          headers: { "X-Requested-With": "XMLHttpRequest" },
          credentials: "same-origin",
        });
        const payload = await response.json();
        if (!response.ok) throw new Error(payload.detail || "The assistant is unavailable.");
        if (result) result.textContent = payload.summary;
      } catch {
        if (result) result.textContent = "The assistant is unavailable right now. Please use the attendance totals shown above.";
      } finally {
        if (button) button.disabled = false;
      }
    });
  });
});
