// Shared page behavior: the theme toggle, toasts, Number Steppers, and the Ask Callie shortcut. Popups (dialog, sheet, menu) use
// Bootstrap's data attributes and need no code here.
(function () {
  var root = document.documentElement;

  // A toggle names what it will switch to: "Dark mode" in light, "Light mode" in dark.
  function syncThemeToggles() {
    var dark = root.getAttribute("data-bs-theme") === "dark";
    document.querySelectorAll("[data-theme-toggle]").forEach(function (toggle) {
      var icon = toggle.querySelector(".bi");
      var label = toggle.querySelector("span:not([aria-hidden])");
      if (icon) icon.className = dark ? "bi bi-sun" : "bi bi-moon";
      if (label) label.textContent = dark ? "Light mode" : "Dark mode";
    });
  }

  document.addEventListener("click", function (event) {
    var toggle = event.target.closest("[data-theme-toggle]");
    if (!toggle) return;
    var next = root.getAttribute("data-bs-theme") === "dark" ? "light" : "dark";
    root.setAttribute("data-bs-theme", next);
    try {
      localStorage.setItem("callie-theme", next);
    } catch (error) {
      // Storage can be blocked; the theme still changes for this page.
    }
    syncThemeToggles();
  });

  function showToasts(scope) {
    if (!window.bootstrap) return;
    scope.querySelectorAll(".toast:not(.show):not(.hide)").forEach(function (toast) {
      window.bootstrap.Toast.getOrCreateInstance(toast).show();
    });
  }

  var GLYPHS = { 0.25: "¼", 0.5: "½", 0.75: "¾" };

  function formatAmount(value) {
    var whole = Math.floor(value);
    var part = Math.round((value - whole) * 100) / 100;
    if (!part) return String(whole);
    if (GLYPHS[part]) return (whole || "") + GLYPHS[part];
    return String(value);
  }

  function parseAmount(text) {
    var total = 0;
    var parts = String(text)
      .replace(/¼/g, " 1/4")
      .replace(/½/g, " 1/2")
      .replace(/¾/g, " 3/4")
      .trim()
      .split(/\s+/);
    for (var i = 0; i < parts.length; i++) {
      var bits = parts[i].split("/");
      var n = bits.length === 2 ? Number(bits[0]) / Number(bits[1]) : Number(bits[0]);
      if (!isFinite(n)) return NaN;
      total += n;
    }
    return total;
  }

  // Number Steppers (<c-number-stepper>): minus and plus within the bounds; quarters show
  // as fractions.
  document.querySelectorAll("[data-stepper]").forEach(function (stepper) {
    var input = stepper.querySelector(".stepper__input");
    var down = stepper.querySelector("[data-stepper-down]");
    var up = stepper.querySelector("[data-stepper-up]");
    if (!input || !down || !up) return;
    var min = Number(stepper.dataset.min);
    var max = Number(stepper.dataset.max);
    var step = Number(stepper.dataset.step);
    var fraction = stepper.hasAttribute("data-fraction");
    var label = stepper.dataset.describes && document.getElementById(stepper.dataset.describes);
    stepper.classList.add("is-enhanced");

    function sync() {
      var value = parseAmount(input.value);
      down.disabled = !(value > min);
      up.disabled = !(value < max);
      if (label && value > 0) {
        label.textContent = formatAmount(value) + (value > 1 ? " servings" : " serving");
      }
    }

    function nudge(direction) {
      var value = parseAmount(input.value);
      if (isNaN(value)) value = direction > 0 ? min - step : max + step;
      value = Math.round((value + direction * step) / step) * step;
      value = Math.min(max, Math.max(min, value));
      input.value = fraction ? formatAmount(value) : String(value);
      sync();
    }

    down.addEventListener("click", function () { nudge(-1); });
    up.addEventListener("click", function () { nudge(1); });
    input.addEventListener("input", sync);
    sync();
  });

  syncThemeToggles();
  showToasts(document);
  // Toasts that arrive in an htmx swap show themselves too.
  document.addEventListener("htmx:afterSwap", function (event) {
    showToasts(event.target);
  });

  // Cmd+K (Ctrl+K elsewhere) puts the cursor in the Ask Callie dock (docs/experience.md).
  var isMac = /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent);
  if (!isMac) {
    document.querySelectorAll(".ask-dock__shortcut").forEach(function (hint) {
      hint.textContent = "Ctrl K";
    });
  }
  // Penpot words the dock's placeholder differently on desktop.
  var wide = window.matchMedia("(min-width: 992px)");
  function syncDockPlaceholder() {
    document.querySelectorAll("[data-ask-dock]").forEach(function (input) {
      if (!input.dataset.phonePlaceholder) input.dataset.phonePlaceholder = input.placeholder;
      input.placeholder = wide.matches ? input.dataset.desktopPlaceholder : input.dataset.phonePlaceholder;
    });
  }
  syncDockPlaceholder();
  wide.addEventListener("change", syncDockPlaceholder);
  // Signed in, callie.js opens the Callie panel instead.
  document.addEventListener("keydown", function (event) {
    if ((event.key || "").toLowerCase() !== "k" || !(isMac ? event.metaKey : event.ctrlKey)) return;
    if (document.getElementById("callie")) return;
    var input = document.querySelector("[data-ask-dock]");
    if (!input) return;
    event.preventDefault();
    input.focus();
  });
})();
