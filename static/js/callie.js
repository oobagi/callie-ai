// The Callie panel (docs/experience.md#callie-on-every-page): the dock and Cmd+K open it, Esc
// closes an open menu first and then the panel, the composer sends with the page context, and the
// thread loads the first time it opens. Turns poll themselves with htmx (ai/chat/_turn.html).
(function () {
  var panel = document.getElementById("callie");
  if (!panel || !window.htmx) return;
  var thread = document.getElementById("callie-thread");
  var composer = panel.querySelector("[data-callie-composer]");
  var input = panel.querySelector("[data-callie-input]");
  var contextInput = panel.querySelector("[data-callie-context-input]");
  var chip = panel.querySelector("[data-callie-chip]");
  var phone = window.matchMedia("(max-width: 991.98px)");
  var isMac = /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent);
  var requested = false;
  var ready = false;
  var queued = null;
  var opener = null;
  // The Callie page is only the panel, so closing it leaves the page.
  var leave = panel.dataset.leave;

  // What the page says the user is looking at. The chip's label and kind are only for show.
  function pageContext() {
    var data = document.getElementById("callie-context");
    var given = {};
    if (data) {
      try {
        given = JSON.parse(data.textContent) || {};
      } catch (error) {
        given = {};
      }
    }
    var context = {};
    Object.keys(given).forEach(function (key) {
      if (key !== "label" && key !== "kind") context[key] = given[key];
    });
    if (!context.page && panel.dataset.section) context.page = panel.dataset.section;
    return context;
  }

  function syncContext() {
    contextInput.value = chip && !chip.hidden ? JSON.stringify(pageContext()) : "{}";
  }

  function isOpen() {
    return !panel.hidden;
  }

  function scrollToEnd() {
    thread.scrollTop = thread.scrollHeight;
  }

  function open(focus) {
    if (!isOpen()) {
      opener = document.activeElement;
      panel.hidden = false;
      panel.classList.add("is-open");
      document.documentElement.classList.add("callie-open");
      // Phones: the browser's Back minimizes Callie, like the header's Back.
      if (phone.matches && !leave) history.pushState({ callie: true }, "");
    }
    if (!requested) {
      requested = true;
      htmx.trigger(thread, "callie:load");
    }
    if (focus !== false) input.focus({ preventScroll: true });
  }

  // Where closing the Callie page goes: the app page the user came from, else the Planner.
  function leavePage() {
    var from = null;
    try {
      from = document.referrer ? new URL(document.referrer) : null;
    } catch (error) {
      from = null;
    }
    // Sign-in and onboarding pages aren't a place to go back to (login would bounce here again).
    var auth = from && /^\/(login|logout|join|accounts|onboarding|authorize)\//.test(from.pathname);
    var back = from && !auth && from.origin === location.origin && from.pathname !== location.pathname;
    location.assign(back ? from.href : leave);
  }

  function close(fromHistory) {
    if (!isOpen()) return;
    if (leave) {
      leavePage();
      return;
    }
    panel.hidden = true;
    panel.classList.remove("is-open");
    document.documentElement.classList.remove("callie-open");
    if (!fromHistory && history.state && history.state.callie) history.back();
    // On phones the opener is the dock, and focusing it would open Callie again.
    if (!phone.matches && opener && opener.focus && document.contains(opener)) {
      opener.focus({ preventScroll: true });
    }
  }

  // Send `text` once the thread is there, so the new turn lands under the old ones.
  function send(text) {
    text = (text || "").trim();
    if (!text) return;
    input.value = text;
    if (ready) composer.requestSubmit();
    else queued = text;
  }

  thread.addEventListener("htmx:afterSwap", function (event) {
    if (event.detail.target !== thread) return;
    ready = true;
    scrollToEnd();
    if (queued) {
      queued = null;
      composer.requestSubmit();
    }
  });

  // htmx has read the form by now, so set the context on the request itself.
  composer.addEventListener("htmx:configRequest", function (event) {
    syncContext();
    event.detail.parameters.context = contextInput.value;
  });
  composer.addEventListener("htmx:beforeRequest", function () {
    composer.classList.add("is-sending");
  });
  composer.addEventListener("htmx:afterRequest", function (event) {
    composer.classList.remove("is-sending");
    if (event.detail.successful) input.value = "";
  });
  // A sent message scrolls into view; a turn that grows while polling keeps the view at the end.
  panel.addEventListener("htmx:beforeSwap", function (event) {
    event.detail.callieAtEnd = thread.scrollHeight - thread.scrollTop - thread.clientHeight < 48;
  });
  panel.addEventListener("htmx:afterSwap", function (event) {
    if (event.detail.elt === composer || event.detail.callieAtEnd) scrollToEnd();
  });

  panel.addEventListener("click", function (event) {
    if (event.target.closest("[data-callie-close]")) {
      close();
    } else if (event.target.closest("[data-callie-move]")) {
      var left = panel.classList.toggle("callie--left");
      panel.querySelectorAll("[data-callie-move-label]").forEach(function (label) {
        label.textContent = left ? "Move to right" : "Move to left";
      });
    } else if (event.target.closest("[data-callie-chip-remove]")) {
      chip.hidden = true;
      input.focus({ preventScroll: true });
    } else if (event.target.closest("[data-callie-suggest]")) {
      send(event.target.closest("[data-callie-suggest]").textContent);
    }
  });

  // The dock: on phones a tap opens Callie full screen; on desktop it sends what was typed.
  document.querySelectorAll("[data-callie-dock]").forEach(function (dock) {
    var field = dock.querySelector("[data-ask-dock]");
    dock.addEventListener("submit", function (event) {
      event.preventDefault();
      var text = field.value;
      field.value = "";
      open();
      send(text);
    });
    field.addEventListener("focus", function () {
      if (phone.matches) open();
    });
  });

  // On window, capturing: Bootstrap closes menus from a capturing listener on document, so this
  // has to look before it does.
  window.addEventListener("keydown", function (event) {
    var key = (event.key || "").toLowerCase();
    if (key === "k" && (isMac ? event.metaKey : event.ctrlKey)) {
      event.preventDefault();
      open();
      return;
    }
    if (key !== "escape" || !isOpen()) return;
    // An open menu, sheet, or dialog closes first (Bootstrap handles it).
    if (document.querySelector(".dropdown-menu.show, .modal.show, .offcanvas.show")) return;
    event.preventDefault();
    close();
  }, true);

  window.addEventListener("popstate", function () {
    if (isOpen() && !(history.state && history.state.callie)) close(true);
  });

  if (panel.classList.contains("is-open")) {
    document.documentElement.classList.add("callie-open");
    open(false);
    if (panel.dataset.ask) {
      send(panel.dataset.ask);
      // Drop ?q= so a reload or a sign-in redirect doesn't send the message again.
      var url = new URL(location.href);
      url.searchParams.delete("q");
      history.replaceState(history.state, "", url.pathname + url.search + url.hash);
    }
  }
})();
