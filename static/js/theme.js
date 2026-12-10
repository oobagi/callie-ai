// Runs in the head before first paint. The server's theme (when the page sets one) wins;
// otherwise use the choice saved in this browser. Default: light.
(function () {
  var root = document.documentElement;
  if (root.hasAttribute("data-theme-locked")) return;
  try {
    var saved = localStorage.getItem("callie-theme");
    if (saved === "dark" || saved === "light") root.setAttribute("data-bs-theme", saved);
  } catch (error) {
    // Storage can be blocked; stay on the default.
  }
})();
