// Shopping List: opens Edit amount in the dialog once htmx loads its form, closes it on save,
// and puts focus back on the amount that opened it. Without JavaScript the amount links to a
// page of its own, so nothing here is required.
(function () {
  var dialog = document.getElementById("shopping-edit");
  if (!dialog || !window.bootstrap) return;
  var modal = window.bootstrap.Modal.getOrCreateInstance(dialog);
  var opener = null;

  document.addEventListener("htmx:beforeRequest", function (event) {
    var elt = event.detail.elt;
    if (elt.classList && elt.classList.contains("shop-row__amount")) opener = elt.id;
  });

  document.addEventListener("htmx:afterSwap", function (event) {
    if (event.detail.target.id === "shopping-edit-body") modal.show();
  });

  document.addEventListener("shoppingSaved", function () {
    modal.hide();
  });

  dialog.addEventListener("shown.bs.modal", function () {
    var input = dialog.querySelector("input[name=amount]");
    if (input) {
      input.focus();
      input.select();
    }
  });

  dialog.addEventListener("hidden.bs.modal", function () {
    var back = opener && document.getElementById(opener);
    if (back) back.focus();
    opener = null;
  });
})();
