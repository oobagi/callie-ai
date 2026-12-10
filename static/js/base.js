// Shared page behavior: the theme toggle and toasts. Popups (dialog, sheet, menu) use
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

  syncThemeToggles();
  showToasts(document);
  // Toasts that arrive in an htmx swap show themselves too.
  document.addEventListener("htmx:afterSwap", function (event) {
    showToasts(event.target);
  });
})();
