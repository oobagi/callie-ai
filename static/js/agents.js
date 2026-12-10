// Use your own agent (#67): Copy puts the server URL on the clipboard and says so in a toast.
// Without this script the URL is still selectable in its read-only field.
(function () {
  var button = document.querySelector("[data-copy-target]");
  if (!button) return;
  var field = document.getElementById(button.getAttribute("data-copy-target"));
  var template = document.getElementById("copied-toast");
  var stack = document.querySelector(".toast-stack");

  function announce() {
    if (!template || !stack || !window.bootstrap) return;
    var toast = template.content.firstElementChild.cloneNode(true);
    stack.appendChild(toast);
    toast.addEventListener("hidden.bs.toast", function () { toast.remove(); });
    window.bootstrap.Toast.getOrCreateInstance(toast).show();
  }

  button.addEventListener("click", function () {
    if (!field) return;
    if (navigator.clipboard && window.isSecureContext) {
      navigator.clipboard.writeText(field.value).then(announce, function () { field.select(); });
    } else {
      field.select();
    }
  });
})();
