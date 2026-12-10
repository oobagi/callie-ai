// New plan (#36): the Dates range picker, and each setting row's value as choices change.
// The server prints every value first, so the page is right before this runs.
(function () {
  var form = document.getElementById("generate-form");
  if (!form) return;

  var MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August",
    "September", "October", "November", "December"];
  var SHORT_MONTHS = MONTHS.map(function (name) { return name.slice(0, 3); });
  var DAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];

  var startInput = form.querySelector("[data-generate-start]");
  var daysInput = form.querySelector("[data-generate-days]");

  function parse(iso) {
    var parts = iso.split("-").map(Number);
    return new Date(parts[0], parts[1] - 1, parts[2]);
  }
  function iso(date) {
    var m = String(date.getMonth() + 1).padStart(2, "0");
    var d = String(date.getDate()).padStart(2, "0");
    return date.getFullYear() + "-" + m + "-" + d;
  }
  function addDays(date, n) {
    var copy = new Date(date);
    copy.setDate(copy.getDate() + n);
    return copy;
  }
  function between(a, b) {
    return Math.round((b - a) / 86400000);
  }
  function weekday(date) { // 0 is Monday, like the server
    return (date.getDay() + 6) % 7;
  }
  function label(date) {
    return DAYS[date.getDay()] + ", " + SHORT_MONTHS[date.getMonth()] + " " + date.getDate();
  }
  function join(words) {
    if (words.length <= 2) return words.join(" and ");
    return words.slice(0, -1).join(", ") + ", and " + words[words.length - 1];
  }
  function setValue(name, text) {
    var node = document.querySelector("[data-generate-value='" + name + "']");
    if (node) node.textContent = text;
  }
  function labelFor(input) {
    var node = document.querySelector("label[for='" + input.id + "']");
    return node ? node.textContent.trim() : "";
  }

  var start = parse(startInput.value);
  var days = Number(daysInput.value) || 7;

  // ---------- Row values ----------

  function rangeText() {
    var end = addDays(start, days - 1);
    if (days === 1) return SHORT_MONTHS[start.getMonth()] + " " + start.getDate();
    if (start.getMonth() === end.getMonth()) {
      return SHORT_MONTHS[start.getMonth()] + " " + start.getDate() + "–" + end.getDate();
    }
    return SHORT_MONTHS[start.getMonth()] + " " + start.getDate() + "–" +
      SHORT_MONTHS[end.getMonth()] + " " + end.getDate();
  }

  function updateMeals() {
    var words = [];
    document.querySelectorAll("[data-generate-meal]").forEach(function (box) {
      if (box.checked) words.push(labelFor(box).toLowerCase());
    });
    var snack = document.querySelector("[data-generate-snacks]");
    if (snack && snack.checked) {
      var count = Number(snack.dataset.generateSnacks) || 1;
      words.push(count + " snack" + (count === 1 ? "" : "s"));
    }
    var text = words.join(", ") || "none";
    setValue("meals", text.charAt(0).toUpperCase() + text.slice(1));
  }

  function updateCook() {
    var picked = {};
    document.querySelectorAll("[data-generate-weekday]").forEach(function (chip) {
      var inside = false;
      for (var i = 0; i < days; i++) {
        if (weekday(addDays(start, i)) === Number(chip.value)) inside = true;
      }
      chip.disabled = !inside;
      if (chip.checked && inside) picked[chip.value] = true;
    });
    var dates = [];
    for (var i = 0; i < days; i++) {
      var day = addDays(start, i);
      if (picked[weekday(day)]) dates.push(day);
    }
    if (dates.length === 1) setValue("cook", label(dates[0]));
    else setValue("cook", join(dates.map(function (d) { return DAYS[d.getDay()]; })) || "Pick a day");
  }

  function updateEaters() {
    var boxes = Array.prototype.slice.call(document.querySelectorAll("[data-generate-eater]"));
    var names = boxes.filter(function (box) { return box.checked; }).map(labelFor);
    if (names.length === boxes.length && names.length > 2) setValue("eaters", "Everyone");
    else setValue("eaters", join(names) || "No one");
  }

  document.addEventListener("change", function (event) {
    var target = event.target;
    if (target.matches("[data-generate-meal], [data-generate-snacks]")) updateMeals();
    if (target.matches("[data-generate-weekday]")) updateCook();
    if (target.matches("[data-generate-eater]")) updateEaters();
  });

  // ---------- Range picker ----------

  var picker = document.querySelector("[data-range-picker]");
  if (!picker) return;
  var grid = picker.querySelector("[data-range-grid]");
  var monthTitle = picker.querySelector("[data-range-month]");
  var summary = picker.querySelector("[data-range-summary]");
  var today = parse(picker.dataset.today);
  var max = Number(picker.dataset.max) || 7;
  var shown = new Date(start.getFullYear(), start.getMonth(), 1);
  var picking = false; // after a first tap, the next tap sets the end

  function commit() {
    startInput.value = iso(start);
    daysInput.value = String(days);
    var end = addDays(start, days - 1);
    summary.textContent = label(start) + (days > 1 ? " to " + label(end) : "") + " · " +
      days + " day" + (days === 1 ? "" : "s");
    setValue("dates", rangeText());
    updateCook();
  }

  function render() {
    monthTitle.textContent = MONTHS[shown.getMonth()] + " " + shown.getFullYear();
    grid.textContent = "";
    var lead = weekday(shown);
    for (var i = 0; i < lead; i++) grid.appendChild(document.createElement("span"));
    var end = addDays(start, days - 1);
    var count = new Date(shown.getFullYear(), shown.getMonth() + 1, 0).getDate();
    for (var dayNumber = 1; dayNumber <= count; dayNumber++) {
      var date = new Date(shown.getFullYear(), shown.getMonth(), dayNumber);
      var button = document.createElement("button");
      button.type = "button";
      button.className = "range-picker__day";
      button.textContent = String(dayNumber);
      button.dataset.date = iso(date);
      button.setAttribute("aria-label", label(date));
      if (date < today) button.disabled = true;
      var offset = between(start, date);
      if (offset === 0 || offset === days - 1) button.classList.add("is-edge");
      else if (offset > 0 && date < end) button.classList.add("is-between");
      button.setAttribute("aria-pressed", offset >= 0 && offset < days ? "true" : "false");
      grid.appendChild(button);
    }
  }

  grid.addEventListener("click", function (event) {
    var button = event.target.closest(".range-picker__day");
    if (!button || button.disabled) return;
    var date = parse(button.dataset.date);
    var span = between(start, date) + 1;
    if (picking && span >= 1 && span <= max) {
      days = span;
      picking = false;
    } else {
      start = date;
      days = 1;
      picking = true;
    }
    commit();
    render();
  });

  picker.querySelector("[data-range-prev]").addEventListener("click", function () {
    shown = new Date(shown.getFullYear(), shown.getMonth() - 1, 1);
    render();
  });
  picker.querySelector("[data-range-next]").addEventListener("click", function () {
    shown = new Date(shown.getFullYear(), shown.getMonth() + 1, 1);
    render();
  });

  render();
  updateCook();
})();
