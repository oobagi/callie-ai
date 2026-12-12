// Onboarding (#33). Every step works without this script; it adds tabs, the detected time
// zone, and small live updates. Number Steppers are set up in base.js.
(function () {
  // Time zone: preselect the browser's zone until the household step is saved once.
  var zone = document.querySelector("[data-detect-timezone='true']");
  if (zone && window.Intl) {
    var detected = Intl.DateTimeFormat().resolvedOptions().timeZone;
    var option = detected && zone.querySelector('option[value="' + detected + '"]');
    if (option) {
      zone.value = detected;
      option.textContent = detected.replace(/_/g, " ") + " · detected";
    }
  }

  // Allergen tabs: one panel at a time.
  var tabs = document.querySelector("[data-tabs]");
  if (tabs) {
    tabs.addEventListener("change", function (event) {
      document.querySelectorAll("[data-panel]").forEach(function (panel) {
        panel.classList.toggle("is-active", panel.dataset.panel === event.target.value);
      });
    });
  }

  // "No allergies" and specific allergens rule each other out within a panel.
  document.addEventListener("change", function (event) {
    var input = event.target;
    var panel = input.closest("[data-panel]");
    if (!panel || !input.checked) return;
    var isNone = input.closest("[data-none-chip]") || input.hasAttribute("data-none-chip");
    var others = isNone
      ? panel.querySelectorAll("[data-allergen-chip]")
      : panel.querySelectorAll("[data-none-chip]");
    others.forEach(function (other) {
      var box = other.matches("input") ? other : other.querySelector("input");
      if (box) box.checked = false;
    });
  });

  // Diet: show a strictness row only for picked patterns.
  document.querySelectorAll("[data-strict-toggle]").forEach(function (chip) {
    var box = chip.matches("input") ? chip : chip.querySelector("input");
    var row = document.querySelector('[data-strict-row="' + chip.dataset.strictToggle + '"]');
    if (!box || !row) return;
    box.addEventListener("change", function () {
      row.toggleAttribute("data-unselected", !box.checked);
    });
  });

  // Effort: the line under the control describes the picked level.
  document.querySelectorAll("[data-describe]").forEach(function (group) {
    var help = document.getElementById(group.dataset.describe);
    group.addEventListener("change", function (event) {
      if (help && event.target.dataset.help) help.textContent = event.target.dataset.help;
    });
  });

  // Leftovers: the servings line mentions lunch only when it's on.
  var leftovers = document.querySelector("[data-leftovers]");
  var note = document.querySelector("[data-leftovers-note]");
  if (leftovers && note) {
    leftovers.addEventListener("change", function () {
      note.hidden = !leftovers.checked;
    });
  }

  // Character count under the cuisine notes.
  document.querySelectorAll("[data-count]").forEach(function (field) {
    var count = document.getElementById(field.dataset.count);
    field.addEventListener("input", function () {
      count.textContent = field.value.length + " / " + field.maxLength;
    });
  });

  // Enter in an "Add your own" box adds that entry instead of continuing.
  document.addEventListener("keydown", function (event) {
    var input = event.target;
    if (event.key !== "Enter" || !input.matches("[data-add-input]") || !input.value.trim()) return;
    var add = input.parentElement.querySelector('button[name="action"]');
    if (add) {
      event.preventDefault();
      add.click();
    }
  });

  // After a failed Continue, move focus to the first problem so it is announced and in view.
  var firstError = document.querySelector('[aria-invalid="true"], .onboarding-error');
  if (firstError) {
    if (!firstError.matches("input, select, textarea, button")) firstError.tabIndex = -1;
    firstError.focus();
  }
})();
