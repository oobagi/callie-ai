// Shopping List: opens Edit amount once htmx loads its form, opens the Add an item sheet from the
// inline box on phones, asks before Clear bought, closes each on save, and puts focus back where
// it was. Shows the Remove toast, whose Undo adds the item back. Without
// JavaScript the amount links to a page of its own and the inline box adds directly.
// Errors keep focus on the field that has them.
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

  var addBody = document.getElementById("shopping-add-body");
  var blankAdd = addBody ? addBody.innerHTML : "";

  // An error swap replaces the focused field, so focus goes back to it, or Escape stops working.
  function focusField(root, name) {
    var input = root.querySelector("[aria-invalid=true]") || root.querySelector("[name=" + name + "]");
    if (!input) return;
    input.focus();
    if (input.select) input.select();
  }

  document.addEventListener("htmx:afterSwap", function (event) {
    var target = event.detail.target;
    var source = event.detail.requestConfig && event.detail.requestConfig.elt;
    if (target.id === "shopping-edit-body") {
      if (edit.classList.contains("show")) focusField(edit, "amount");
      else editModal.show();
    } else if (target.id === "shopping-add-body") {
      focusField(add, "name");
    } else if (target.id === "shopping-list" && !phone.matches && source && source.matches &&
               source.matches(".shop-add:not(.shop-add--sheet)")) {
      // Keep typing after an inline add, or fix the error it showed.
      focusField(document.getElementById("shopping-list"), "name");
    }
  });

  var clear = document.getElementById("shopping-clear");
  var clearModal = clear && window.bootstrap.Modal.getOrCreateInstance(clear);

  // Clear bought opens its confirm instead of submitting (it submits without JavaScript).
  document.addEventListener("click", function (event) {
    if (event.target.closest(".shop-clear")) event.preventDefault();
  });

  document.addEventListener("shoppingSaved", function () {
    editModal.hide();
    addModal.hide();
    if (clearModal) clearModal.hide();
  });

  // The Remove toast arrives out of band, which base.js's afterSwap doesn't see.
  document.addEventListener("htmx:oobAfterSwap", function (event) {
    var stack = event.detail.target;
    if (!stack.classList || !stack.classList.contains("toast-stack")) return;
    stack.querySelectorAll(".toast:not(.show):not(.hide)").forEach(function (toast) {
      window.bootstrap.Toast.getOrCreateInstance(toast).show();
    });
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

  // Closing the sheet clears what was typed and any error, so it opens fresh next time.
  add.addEventListener("hidden.bs.modal", function () {
    if (!addBody) return;
    addBody.innerHTML = blankAdd;
    if (window.htmx) window.htmx.process(addBody);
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
