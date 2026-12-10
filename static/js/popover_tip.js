// Ingredient Tip popovers: place each one over the word (or chip) that opened it. The popover
// lives in the top layer (the `popover` attribute), so the page never moves; this only sets its
// spot and keeps the opener's aria-expanded and pressed look in step.
(function () {
  var GAP = 8;
  var EDGE = 16;

  function opener(tip) {
    return document.querySelector('[popovertarget="' + tip.id + '"]');
  }

  function place(tip, button) {
    var rect = button.getBoundingClientRect();
    var width = tip.offsetWidth;
    var height = tip.offsetHeight;
    var left = rect.left + rect.width / 2 - width / 2;
    left = Math.max(EDGE, Math.min(left, window.innerWidth - EDGE - width));
    var top = rect.top - GAP - height;
    if (top < EDGE) top = rect.bottom + GAP;
    tip.style.left = left + "px";
    tip.style.top = top + "px";
  }

  document.addEventListener(
    "toggle",
    function (event) {
      var tip = event.target;
      if (!tip.classList || !tip.classList.contains("ingredient-tip")) return;
      var button = opener(tip);
      if (!button) return;
      var open = event.newState === "open";
      button.setAttribute("aria-expanded", open ? "true" : "false");
      if (open) place(tip, button);
    },
    true
  );

  // A scrolled page leaves the tip behind; close it instead.
  window.addEventListener(
    "scroll",
    function () {
      document.querySelectorAll(".ingredient-tip:popover-open").forEach(function (tip) {
        tip.hidePopover();
      });
    },
    { passive: true }
  );
})();
