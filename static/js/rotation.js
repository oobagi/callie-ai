// The Rotation page (#45): the switch, dragging rows (SortableJS), and the Add a plan picker.
(function () {
  // The switch posts its form; the page comes back with the new state.
  document.addEventListener("change", function (event) {
    if (!event.target.matches("#rotation-on")) return;
    var form = event.target.closest("form");
    if (form) form.requestSubmit();
  });

  // Drag a row by its handle; the server saves the order and sends the list back, since the
  // new order changes which week each row lands on.
  function sortable(root) {
    var rows = root.querySelector ? root.querySelector("[data-rotation-rows]") : null;
    if (!rows || !window.Sortable || rows.dataset.sortable) return;
    rows.dataset.sortable = "1";
    window.Sortable.create(rows, {
      handle: ".rotation-item__handle",
      draggable: ".rotation-rows__row",
      animation: 150,
      onEnd: function (event) {
        if (event.oldIndex === event.newIndex || !window.htmx) return;
        window.htmx.ajax("POST", event.item.dataset.moveUrl, {
          target: "#rotation-list",
          swap: "outerHTML",
          values: { position: event.newIndex },
        });
      },
    });
  }
  window.addEventListener("load", function () {
    sortable(document);
  });
  document.addEventListener("htmx:afterSettle", function () {
    sortable(document);
  });

  // "A new plan from Callie" swaps the picker for the prompt dialog.
  document.addEventListener("click", function (event) {
    if (!event.target.closest("[data-open-callie]") || !window.bootstrap) return;
    var picker = document.getElementById("rotation-picker");
    var callie = document.getElementById("rotation-callie");
    picker.addEventListener(
      "hidden.bs.modal",
      function () {
        window.bootstrap.Modal.getOrCreateInstance(callie).show();
      },
      { once: true }
    );
    window.bootstrap.Modal.getOrCreateInstance(picker).hide();
  });

  // Picker search and the All / Favorites chips filter the saved plans in place.
  var search = document.querySelector("[data-picker-search]");
  var favoritesOnly = false;
  function filter() {
    var query = search ? search.value.trim().toLowerCase() : "";
    var shown = 0;
    document.querySelectorAll("[data-picker-plan]").forEach(function (plan) {
      var match = plan.dataset.name.indexOf(query) !== -1 && (!favoritesOnly || plan.hasAttribute("data-favorite"));
      plan.hidden = !match;
      if (match) shown += 1;
    });
    var none = document.querySelector("[data-picker-none]");
    if (none) none.hidden = shown > 0;
  }
  if (search) search.addEventListener("input", filter);
  document.addEventListener("click", function (event) {
    var chip = event.target.closest("[data-picker-filter]");
    if (!chip) return;
    favoritesOnly = chip.dataset.pickerFilter === "favorites";
    document.querySelectorAll("[data-picker-filter]").forEach(function (other) {
      other.setAttribute("aria-pressed", other === chip ? "true" : "false");
    });
    filter();
  });
})();
