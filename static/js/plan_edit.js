// Plan edits (#37). A meal menu item with data-plan-edit loads its form with htmx into #plan-edit
// and opens it as a dialog (desktop) or a sheet (phones); without script the link opens the form
// as its own page. A saved form answers with HX-Redirect; a refused one swaps back in with its
// error. Inside a popup: the servings stepper, the eaters' servings total, Move's clash bar, and
// Add a cook day's meal list. A warning's "Ask Callie" fix puts the cursor in the dock.
(function () {
  var host = document.getElementById("plan-edit");
  if (!host || !window.htmx || !window.bootstrap) return;
  var desktop = window.matchMedia("(min-width: 768px)");
  var GLYPHS = { 0.25: "¼", 0.5: "½", 0.75: "¾" };

  function format(value) {
    var whole = Math.floor(value);
    var part = Math.round((value - whole) * 100) / 100;
    if (!part) return String(whole);
    return GLYPHS[part] ? (whole || "") + GLYPHS[part] : String(value);
  }

  function parse(text) {
    var total = 0;
    var parts = String(text).replace(/¼/g, " 1/4").replace(/½/g, " 1/2").replace(/¾/g, " 3/4").trim().split(/\s+/);
    for (var i = 0; i < parts.length; i++) {
      var bits = parts[i].split("/");
      var n = bits.length === 2 ? Number(bits[0]) / Number(bits[1]) : Number(bits[0]);
      if (!isFinite(n)) return NaN;
      total += n;
    }
    return total;
  }

  function syncMove() {
    var picked = host.querySelector("input[name=cell]:checked");
    var clash = picked ? picked.dataset.clash : "";
    var choice = host.querySelector("[data-move-choice]");
    if (choice) choice.style.visibility = clash ? "visible" : "hidden";
    var day = host.querySelector("input[data-move-day]:checked");
    host.querySelectorAll("[data-move-panel]").forEach(function (panel) {
      panel.hidden = !day || panel.dataset.movePanel !== day.value;
    });
    var bar = host.querySelector("[data-move-bar]");
    if (!bar) return;
    bar.querySelector("[data-move-title]").textContent = !picked ? "Tap a slot" : clash ? "Clashes with " + clash : "Move here";
    bar.querySelector("[data-move-where]").textContent = picked ? picked.dataset.where : "";
  }

  function syncEaters() {
    var total = host.querySelector("[data-eaters-total]");
    if (!total) return;
    var sum = 0;
    host.querySelectorAll("input[name=eaters]:checked").forEach(function (box) {
      sum += Number(box.dataset.portion) || 0;
    });
    total.textContent = format(sum);
  }

  function syncCookDay() {
    var picked = host.querySelector("input[data-cook-day]:checked");
    host.querySelectorAll("[data-feeds]").forEach(function (list) {
      list.hidden = !picked || list.dataset.feeds !== picked.value;
    });
  }

  function sync() {
    host.querySelectorAll("[data-stepper]").forEach(function (stepper) {
      stepper.classList.add("is-enhanced");
    });
    syncMove();
    syncEaters();
    syncCookDay();
  }

  function show() {
    var popup = host.querySelector("#plan-edit-popup");
    if (!popup) return;
    var sheet = popup.classList.contains("offcanvas");
    popup.addEventListener(sheet ? "hidden.bs.offcanvas" : "hidden.bs.modal", function () {
      host.innerHTML = "";
    });
    sync();
    (sheet ? window.bootstrap.Offcanvas : window.bootstrap.Modal).getOrCreateInstance(popup).show();
  }

  document.addEventListener("click", function (event) {
    var link = event.target.closest("a[data-plan-edit]");
    if (link) {
      event.preventDefault();
      var url = new URL(link.href, window.location.href);
      url.searchParams.set("as", desktop.matches ? "dialog" : "sheet");
      window.htmx.ajax("GET", url.pathname + url.search, { target: host, swap: "innerHTML" }).then(show);
      return;
    }
    var ask = event.target.closest("[data-ask-callie]");
    if (ask) {
      var input = document.querySelector("[data-ask-dock]");
      if (input) input.focus();
    }
  });

  // Steppers in a popup arrive after base.js set up the page's own, so this handles them.
  host.addEventListener("click", function (event) {
    var button = event.target.closest("[data-stepper-down], [data-stepper-up]");
    if (!button) return;
    var stepper = button.closest("[data-stepper]");
    var input = stepper.querySelector(".stepper__input");
    var min = Number(stepper.dataset.min);
    var max = Number(stepper.dataset.max);
    var step = Number(stepper.dataset.step);
    var direction = button.hasAttribute("data-stepper-up") ? 1 : -1;
    var value = parse(input.value);
    if (isNaN(value)) value = direction > 0 ? min - step : max + step;
    value = Math.min(max, Math.max(min, Math.round((value + direction * step) / step) * step));
    input.value = stepper.hasAttribute("data-fraction") ? format(value) : String(value);
  });

  host.addEventListener("change", sync);
  // A refused form swaps back in: keep its state in step.
  host.addEventListener("htmx:afterSwap", sync);
})();
