// Calendar placement (#60): a Place button loads the panel into the Place dialog with htmx, and
// the dialog shows once the panel is in, so it opens at its full size. Links and forms inside
// the panel swap the panel itself (hx-boost); a finished placement redirects with HX-Redirect.
// Also closes the Planner's Meal popups from their Cancel button.
(function () {
  document.addEventListener("htmx:afterSwap", function (event) {
    if (!event.detail.target || event.detail.target.id !== "place-dialog-body") return;
    var dialog = document.getElementById("place-dialog");
    if (dialog && window.bootstrap) window.bootstrap.Modal.getOrCreateInstance(dialog).show();
  });

  // Cancel in a Meal popup (the Planner's clash choices) closes it.
  document.addEventListener("click", function (event) {
    var close = event.target.closest("[data-popup-close]");
    if (!close || !window.bootstrap) return;
    var host = close.closest(".dropdown");
    var toggle = host && host.querySelector("[data-bs-toggle='dropdown']");
    if (toggle) window.bootstrap.Dropdown.getOrCreateInstance(toggle).hide();
  });
})();
