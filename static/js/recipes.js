// Recipe edit form: add and remove ingredient and step rows (Django formsets), and the
// servings stepper. Without this script the form still saves the rows it shows.
(function () {
  document.querySelectorAll("[data-formset]").forEach(function (group) {
    var prefix = group.getAttribute("data-formset");
    var total = group.querySelector("input[name='" + prefix + "-TOTAL_FORMS']");
    var list = group.querySelector("[data-formset-list]");
    var template = group.querySelector("template[data-formset-template]");
    var add = group.querySelector("[data-formset-add]");

    add.addEventListener("click", function () {
      var index = parseInt(total.value, 10);
      var html = template.innerHTML.replace(/__prefix__/g, String(index));
      add.closest("li").insertAdjacentHTML("beforebegin", html);
      total.value = String(index + 1);
      var rows = list.querySelectorAll("[data-formset-row]");
      var focus = rows[rows.length - 1].querySelector("select, textarea, input:not([type=hidden])");
      if (focus) focus.focus();
    });

    list.addEventListener("click", function (event) {
      var remove = event.target.closest("[data-formset-remove]");
      if (!remove) return;
      var row = remove.closest("[data-formset-row]");
      var box = row.querySelector("input[type=checkbox][name$='-DELETE']");
      if (box) box.checked = true;
      row.hidden = true;
      add.focus();
    });
  });

  document.querySelectorAll("[data-stepper]").forEach(function (stepper) {
    var input = stepper.querySelector("input");
    stepper.addEventListener("click", function (event) {
      var button = event.target.closest("[data-step]");
      if (!button) return;
      // Whole steps from whatever is there; a fractional yield like 2.5 steps to 3.5.
      var max = parseFloat(input.max || "50");
      var step = parseInt(button.getAttribute("data-step"), 10);
      var next = (parseFloat(input.value) || 1) + step;
      input.value = String(Math.min(max, Math.max(1, next)));
    });
  });
})();
