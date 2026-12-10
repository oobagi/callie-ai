// Runs in the head before first paint. The server's theme (when the page sets one) wins;
// otherwise use the choice saved in this browser. Default: light.
// It also marks <html> with "js" so CSS can lay out script-enhanced widgets in their final shape
// before first paint, instead of moving them when base.js runs.
(function () {
  var root = document.documentElement;
  root.classList.add("js");
  if (/Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent)) root.classList.add("is-mac");
  if (root.hasAttribute("data-theme-locked")) return;
  try {
    var saved = localStorage.getItem("callie-theme");
    if (saved === "dark" || saved === "light") root.setAttribute("data-bs-theme", saved);
  } catch (error) {
    // Storage can be blocked; stay on the default.
  }
})();
