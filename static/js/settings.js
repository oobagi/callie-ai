// Settings (#58). Every page works without this script; it asks before leaving with unsaved
// edits and before removing a diet that was a must.
(function () {
  var form = document.querySelector("[data-settings-form]");
  if (!form) return;
  var dirty = form.hasAttribute("data-unsaved");
  var leaving = false;

  function modal(id) {
    var el = document.getElementById(id);
    return el && window.bootstrap ? window.bootstrap.Modal.getOrCreateInstance(el) : null;
  }

  form.addEventListener("input", function () { dirty = true; });
  form.addEventListener("change", function () { dirty = true; });

  // Cancel, Back, and the breadcrumb ask first when there are unsaved edits.
  var discard = modal("discard-dialog");
  var confirmLink = document.querySelector("[data-discard-confirm]");
  document.addEventListener("click", function (event) {
    var link = event.target.closest("[data-settings-leave]");
    if (!link || !dirty || !discard || !confirmLink) return;
    event.preventDefault();
    confirmLink.href = link.getAttribute("href");
    discard.show();
  });
  window.addEventListener("beforeunload", function (event) {
    if (dirty && !leaving) event.preventDefault();
  });
  if (confirmLink) confirmLink.addEventListener("click", function () { leaving = true; });

  // Diet: removing a must asks first.
  var firmData = document.getElementById("firm-diets");
  var firm = firmData ? JSON.parse(firmData.textContent) : [];
  var removeRule = modal("remove-rule-dialog");
  var confirmed = false;
  var pendingSubmitter = null;

  function removedMust() {
    var picked = Array.prototype.map.call(
      form.querySelectorAll('input[name="diet"]:checked'),
      function (box) { return box.value.toLowerCase(); }
    );
    return firm.find(function (name) { return picked.indexOf(name.toLowerCase()) === -1; });
  }

  form.addEventListener("submit", function (event) {
    var submitter = event.submitter;
    var saving = !submitter || submitter.value === "save";
    var removed = saving && removeRule && !confirmed && removedMust();
    if (removed) {
      event.preventDefault();
      pendingSubmitter = submitter;
      document.getElementById("remove-rule-dialog_title").textContent = "Remove " + removed + "?";
      document.querySelector("[data-remove-rule-text]").textContent =
        removed + " is a must. Without it, new plans can include food that isn't " +
        removed.toLowerCase() + ". Meals already planned don't change.";
      removeRule.show();
      return;
    }
    leaving = true;
  });

  var confirmRemove = document.querySelector("[data-remove-rule-confirm]");
  if (confirmRemove) {
    confirmRemove.addEventListener("click", function () {
      confirmed = true;
      removeRule.hide();
      form.requestSubmit(pendingSubmitter || undefined);
    });
  }
})();
