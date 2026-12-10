// Shopping List: opens Edit amount once htmx loads its form, opens the Add an item sheet from the
// inline box on phones, closes both on save, and puts focus back where it was. Without
// JavaScript the amount links to a page of its own and the inline box adds directly.
(function () {
  if (!window.bootstrap) return;
  var edit = document.getElementById("shopping-edit");
  var add = document.getElementById("shopping-add");
  if (!edit || !add) return;
  var editModal = window.bootstrap.Modal.getOrCreateInstance(edit);
  var addModal = window.bootstrap.Modal.getOrCreateInstance(add);
  var phone = window.matchMedia("(max-width: 991.98px)");
  var opener = null;

  document.addEventListener("htmx:beforeRequest", function (event) {
    var elt = event.detail.elt;
    if (elt.classList && elt.classList.contains("shop-item__amount")) opener = elt.id;
  });

  document.addEventListener("htmx:afterSwap", function (event) {
    if (event.detail.target.id === "shopping-edit-body") editModal.show();
  });

  document.addEventListener("shoppingSaved", function () {
    editModal.hide();
    addModal.hide();
  });

  // On phones the inline box opens the sheet (Penpot "Mobile · Shopping · Add item").
  function openAdd(event) {
    if (!phone.matches || !event.target.closest(".shop-add:not(.shop-add--sheet)")) return;
    event.preventDefault();
    if (event.target.blur) event.target.blur();
    addModal.show();
  }
  document.addEventListener("pointerdown", openAdd);
  document.addEventListener("click", openAdd);
  document.addEventListener("focusin", function (event) {
    if (event.target.matches("[data-shop-add]")) openAdd(event);
  });

  add.addEventListener("shown.bs.modal", function () {
    var input = add.querySelector("input[name=name]");
    if (input) input.focus();
  });

  add.addEventListener("hidden.bs.modal", function () {
    var form = add.querySelector("form");
    if (form) form.reset();
  });

  edit.addEventListener("shown.bs.modal", function () {
    var input = edit.querySelector("input[name=amount]");
    if (input) {
      input.focus();
      input.select();
    }
  });

  edit.addEventListener("hidden.bs.modal", function () {
    var back = opener && document.getElementById(opener);
    if (back) back.focus();
    opener = null;
  });
})();
