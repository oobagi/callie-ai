// Saved plans and the plan page (#59, #37): the filter chips, and popups that open as a dialog on
// desktop and a sheet on phones. The Meals, Prep, and Groceries tabs are CSS only (plans.css).
(function () {
  // On phones the filter chips scroll sideways; keep the picked one in view once fonts settle.
  var chips = document.querySelector(".plans-filters");
  var chip = chips && chips.querySelector("input:checked");
  if (chip) {
    window.addEventListener("load", function () {
      var over = chip.closest("label").getBoundingClientRect().right - chips.getBoundingClientRect().right;
      if (over > 0) chips.scrollLeft += over;
    });
  }

  var desktop = window.matchMedia("(min-width: 768px)");

  function open(kind) {
    if (!window.bootstrap) return;
    if (desktop.matches) {
      // History opens as a drawer from the right (an offcanvas); the rest are dialogs.
      var dialog = document.getElementById("plan-" + kind + "-dialog");
      if (!dialog) return;
      var Popup = dialog.classList.contains("offcanvas") ? window.bootstrap.Offcanvas : window.bootstrap.Modal;
      Popup.getOrCreateInstance(dialog).show();
    } else {
      var sheet = document.getElementById("plan-" + kind + "-sheet");
      if (sheet) window.bootstrap.Offcanvas.getOrCreateInstance(sheet).show();
    }
  }

  document.addEventListener("click", function (event) {
    var trigger = event.target.closest("[data-plan-popup]");
    if (!trigger) return;
    event.preventDefault();
    open(trigger.dataset.planPopup);
  });

  // An archive submitted without script lands back here asking to confirm.
  if (document.querySelector("[data-plan-open='1']")) {
    window.addEventListener("load", function () {
      open("archive");
    });
  }
})();
