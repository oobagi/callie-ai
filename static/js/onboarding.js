// Onboarding (#33). Every step works without this script; it adds steppers, tabs, the
// detected time zone, and small live updates.
(function () {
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

  // Steppers: minus and plus within the bounds; quarters show as fractions.
  document.querySelectorAll("[data-stepper]").forEach(function (stepper) {
    var input = stepper.querySelector(".stepper__input");
    var down = stepper.querySelector("[data-stepper-down]");
    var up = stepper.querySelector("[data-stepper-up]");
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
    document.body.classList.add("js-tabs");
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
})();
