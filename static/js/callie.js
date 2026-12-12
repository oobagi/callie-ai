// The Callie panel (docs/experience.md#callie-on-every-page): the dock and Cmd+K open it, Esc
// closes an open menu first and then minimizes the panel, the composer sends with the page
// context, and the thread loads the first time it opens. Turns poll themselves with htmx
// (ai/chat/_turn.html).
//
// The desktop panel's side and open state are saved per browser, so they survive navigation and
// reloads; theme.js applies them before first paint. While minimized, the dock shows a running
// turn and a reply waiting. When a turn changes something, the page behind refreshes the parts it
// shows (`data-callie-refresh`) and tints the items that changed, unless a form there is being
// edited: then a banner offers Refresh instead.
(function () {
  var panel = document.getElementById("callie");
  if (!panel || !window.htmx) return;
  var root = document.documentElement;
  var thread = document.getElementById("callie-thread");
  var composer = panel.querySelector("[data-callie-composer]");
  var input = panel.querySelector("[data-callie-input]");
  var contextInput = panel.querySelector("[data-callie-context-input]");
  var chip = panel.querySelector("[data-callie-chip]");
  var phone = window.matchMedia("(max-width: 991.98px)");
  var still = window.matchMedia("(prefers-reduced-motion: reduce)");
  var isMac = /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent);
  var requested = false;
  // Whether Callie should be open. Minimizing applies it inside a view transition, which runs
  // later; reopening before then just keeps it open.
  var wanted = !panel.hidden || panel.classList.contains("is-open") || root.classList.contains("callie-open");
  var ready = false;
  var queued = null;
  var opener = null;
  // The Callie page is only the panel, so closing it leaves the page.
  var leave = panel.dataset.leave;
  var KEY = "callie-panel";

  // ---------- Saved state: {open, left, active (running turn id), unseen (finished turn id)} ----

  function saved() {
    try {
      return JSON.parse(localStorage.getItem(KEY)) || {};
    } catch (error) {
      return {};
    }
  }

  function save(patch) {
    if (leave) return;
    var state = saved();
    Object.keys(patch).forEach(function (key) {
      state[key] = patch[key];
    });
    try {
      localStorage.setItem(KEY, JSON.stringify(state));
    } catch (error) {
      // Storage can be blocked; the panel still works for this page.
    }
  }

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
    return wanted;
  }

  function render() {
    panel.hidden = !wanted;
    root.classList.toggle("callie-open", wanted);
    if (!wanted) panel.classList.remove("is-entering");
    updateStatus();
  }

  function scrollToEnd() {
    thread.scrollTop = thread.scrollHeight;
  }

  // Load the thread once. This script runs before htmx processes the page (on
  // DOMContentLoaded, its listener first), so a restored panel waits for that.
  var processed = document.readyState === "complete";
  var pending = false;
  document.addEventListener("DOMContentLoaded", function () {
    processed = true;
    if (pending) htmx.trigger(thread, "callie:load");
  });

  function loadThread() {
    if (requested) return;
    requested = true;
    if (processed) htmx.trigger(thread, "callie:load");
    else pending = true;
  }

  // Minimize and move morph the panel as a view transition (docs/design.md#motion). Names are
  // set only while one runs, and never with reduced motion: then the change is instant.
  function morph(change) {
    if (!document.startViewTransition || still.matches) {
      change();
      return;
    }
    root.classList.add("callie-morph");
    var transition = document.startViewTransition(change);
    transition.finished.finally(function () {
      root.classList.remove("callie-morph");
    });
  }

  function open(focus) {
    if (!isOpen()) {
      opener = document.activeElement;
      wanted = true;
      render();
      // Slides and fades in from its side (instant with reduced motion: the tokens are 0).
      panel.classList.remove("is-entering");
      void panel.offsetWidth;
      panel.classList.add("is-entering");
      // Phones: the browser's Back minimizes Callie, like the header's Back.
      if (phone.matches && !leave) history.pushState({ callie: true }, "");
      else save({ open: true });
    }
    save({ unseen: null });
    loadThread();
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
    if (!phone.matches) save({ open: false });
    wanted = false;
    morph(render);
    if (!fromHistory && history.state && history.state.callie) history.back();
    // On phones the opener is the dock, and focusing it would open Callie again.
    if (!phone.matches && opener && opener.focus && document.contains(opener)) {
      opener.focus({ preventScroll: true });
    }
  }

  function move() {
    var left = !root.classList.contains("callie-left");
    save({ left: left });
    morph(function () {
      root.classList.toggle("callie-left", left);
      moveLabels();
    });
  }

  function moveLabels() {
    var left = root.classList.contains("callie-left");
    panel.querySelectorAll("[data-callie-move-label]").forEach(function (label) {
      label.textContent = left ? "Move to right" : "Move to left";
    });
  }

  // Send `text` once the thread is there, so the new turn lands under the old ones.
  function send(text) {
    text = (text || "").trim();
    if (!text) return;
    input.value = text;
    if (ready) composer.requestSubmit();
    else queued = text;
  }

  // ---------- The minimized dock: working, needs an OK, or a reply waiting ----------

  var dock = document.querySelector("[data-callie-dock]");
  var status = dock && dock.querySelector("[data-callie-status]");

  function latestTurn() {
    var all = thread.querySelectorAll("article.chat-turn[id^='callie-turn-']");
    return all.length ? all[all.length - 1] : null;
  }

  function turnId(turn) {
    return turn ? turn.id.replace("callie-turn-", "") : null;
  }

  function text(node) {
    return node ? node.textContent.replace(/\s+/g, " ").trim() : "";
  }

  // Track the running turn and a reply that lands while the panel is minimized.
  function trackTurn() {
    var turn = latestTurn();
    if (!turn) return;
    var id = turnId(turn);
    var state = turn.dataset.turnState;
    var running = state === "queued" || state === "running";
    if (running) {
      save({ active: id });
    } else if (saved().active === id) {
      save({ active: null, unseen: isOpen() ? null : id });
    }
    updateStatus();
  }

  function updateStatus() {
    if (!status) return;
    var turn = isOpen() ? null : latestTurn();
    var state = turn && turn.dataset.turnState;
    var mode = "";
    var title = "";
    var detail = "";
    if (state === "queued" || state === "running") {
      mode = "working";
      var done = turn.querySelectorAll(".chat-step--done").length;
      title = "Callie is working...";
      detail = (done ? "Step " + (done + 1) + " · " : "") + "Keep browsing, I'll let you know";
    } else if (state === "waiting") {
      mode = "waiting";
      title = "Callie needs your OK";
      detail = text(turn.querySelector(".chat-confirm__question"));
    } else if (turn && saved().unseen === turnId(turn)) {
      mode = "replied";
      if (state === "failed") {
        title = "Callie stopped";
        detail = text(turn.querySelector(".banner__body, .banner__title"));
      } else {
        title = "Callie replied";
        detail =
          text(turn.querySelector(".chat-change__title")) ||
          text(turn.querySelector(".chat-reply")) ||
          "Open to see the reply";
      }
    }
    dock.classList.toggle("is-status", !!mode);
    dock.dataset.status = mode;
    status.hidden = !mode;
    status.querySelector("[data-callie-status-title]").textContent = title;
    status.querySelector("[data-callie-status-detail]").textContent = detail;
  }

  // ---------- Live page updates ----------

  var NOUNS = {
    plan: "this plan",
    calendar: "this week",
    shopping: "your shopping list",
    recipes: "this recipe",
    rotation: "your rotation",
    household: "your settings",
    account: "your account",
    library: "your saved plans",
    usage: "your usage",
  };
  var ITEMS = [
    "[data-callie-item]", "[data-meal-id]", ".shop-item", ".meal-row", ".settings-row", "li.step",
    "tbody > tr", ".macro-eater", ".recipe-header__title", ".recipe-header__summary", ".macro-bar",
    ".equipment-list > li", ".storage-row", ".usage-meter",
  ].join(", ");
  var waiting = [];

  // A region names the parts it shows, space separated ("household account").
  function keys(region) {
    return region.dataset.callieRefresh.split(/\s+/);
  }

  function regionsFor(parts) {
    return Array.prototype.filter.call(document.querySelectorAll("[data-callie-refresh]"), function (region) {
      return !panel.contains(region) && keys(region).some(function (key) {
        return parts.indexOf(key) !== -1;
      });
    });
  }

  function dirty(field) {
    if (/^(hidden|submit|button|reset|image)$/.test(field.type)) return false;
    if (field.type === "checkbox" || field.type === "radio") return field.checked !== field.defaultChecked;
    if (field.tagName === "SELECT") {
      return Array.prototype.some.call(field.options, function (option) {
        return option.selected !== option.defaultSelected;
      });
    }
    return field.value !== field.defaultValue;
  }

  function typing(node) {
    return node.matches("textarea, select, [contenteditable], input:not([type=hidden]):not([type=checkbox]):not([type=radio]):not([type=submit]):not([type=button])");
  }

  // A form there is being edited: a field changed, the cursor is in one, or a dialog's form is open.
  function editing(region) {
    var active = document.activeElement;
    if (active && region.contains(active) && typing(active)) return true;
    if (Array.prototype.some.call(region.querySelectorAll("input, textarea, select"), dirty)) return true;
    return !!document.querySelector(".modal.show form, .offcanvas.show form");
  }

  function key(item, index) {
    var named = item.querySelector("[id]");
    return item.dataset.callieItem || item.dataset.mealId || item.id || (named && named.id) || "i" + index;
  }

  function snapshot(region) {
    var seen = {};
    region.querySelectorAll(ITEMS).forEach(function (item, index) {
      seen[key(item, index)] = text(item);
    });
    return seen;
  }

  function tint(region, before) {
    region.querySelectorAll(ITEMS).forEach(function (item, index) {
      if (before[key(item, index)] === text(item)) return;
      item.classList.add("callie-changed");
      item.addEventListener("animationend", function () {
        item.classList.remove("callie-changed");
      }, { once: true });
    });
  }

  // `parts` is what the turn changed (Refresh asks for it again); `region` names the noun.
  function showBanner(parts, region) {
    waiting = parts;
    var stack = document.querySelector(".toast-stack");
    var template = document.getElementById("callie-live-banner");
    if (!stack || !template) return;
    var banner = stack.querySelector("[data-callie-banner]");
    if (!banner) {
      banner = template.content.firstElementChild.cloneNode(true);
      stack.appendChild(banner);
    }
    var noun = NOUNS[keys(region)[0]] || "this page";
    banner.querySelector(".banner__title").textContent = "Callie changed " + noun + " while you were editing.";
  }

  function hideBanner() {
    var banner = document.querySelector("[data-callie-banner]");
    if (banner) banner.remove();
    waiting = [];
  }

  function refresh(parts, force) {
    var regions = regionsFor(parts);
    if (!regions.length) return;
    // A page whose scripts are bound to its form (a Settings edit page) is never swapped in
    // place: it always gets the banner, and Refresh reloads the page.
    var bound = regions.filter(function (region) {
      return region.hasAttribute("data-callie-reload");
    });
    if (bound.length) {
      if (force) location.reload();
      else showBanner(parts, bound[0]);
      return;
    }
    var busy = regions.filter(editing);
    if (!force && busy.length) {
      showBanner(parts, busy[0]);
      return;
    }
    hideBanner();
    fetch(location.href, { credentials: "same-origin", headers: { "X-Callie-Refresh": "1" } })
      .then(function (response) {
        if (!response.ok || response.redirected) throw new Error("refresh");
        return response.text();
      })
      .then(function (html) {
        var page = new DOMParser().parseFromString(html, "text/html");
        var mine = document.querySelectorAll("[data-callie-refresh]");
        var fresh = page.querySelectorAll("[data-callie-refresh]");
        var main = document.getElementById("main");
        var newMain = page.getElementById("main");
        // The page's shape changed (a week went from empty to planned): take the whole page body.
        if (mine.length !== fresh.length && main && newMain) {
          // That swaps more than the parts checked above, so check it all for a form mid-edit.
          if (!force && editing(main)) {
            showBanner(parts, regions[0]);
            return;
          }
          var whole = snapshot(main);
          main.innerHTML = newMain.innerHTML;
          htmx.process(main);
          tint(main, whole);
          document.dispatchEvent(new CustomEvent("callie:refreshed"));
          return;
        }
        Array.prototype.forEach.call(mine, function (region, index) {
          var next = fresh[index];
          if (regions.indexOf(region) === -1 || !next || next.dataset.callieRefresh !== region.dataset.callieRefresh) return;
          var before = snapshot(region);
          var copy = document.importNode(next, true);
          region.replaceWith(copy);
          htmx.process(copy);
          tint(copy, before);
        });
        // Page scripts that set up on load or an htmx settle set up the new parts again.
        document.dispatchEvent(new CustomEvent("callie:refreshed"));
      })
      .catch(function () {
        // Leave the page as it is; the user can reload.
      });
  }

  document.addEventListener("callie:changed", function (event) {
    var parts = (event.detail && event.detail.changed) || [];
    if (parts.length) refresh(parts, false);
  });

  document.addEventListener("click", function (event) {
    if (event.target.closest("[data-callie-banner-refresh]")) refresh(waiting, true);
  });

  // ---------- Thread and composer ----------

  // Send what was queued while the thread loaded.
  function sendQueued() {
    ready = true;
    if (queued) {
      queued = null;
      composer.requestSubmit();
    }
  }

  thread.addEventListener("htmx:afterSwap", function (event) {
    if (event.detail.target !== thread) return;
    scrollToEnd();
    sendQueued();
    trackTurn();
  });
  // If the thread can't load, still send rather than hold the message forever.
  thread.addEventListener("htmx:afterRequest", function (event) {
    if (event.detail.elt === thread && !event.detail.successful) sendQueued();
  });

  // A message sent before the thread loads waits for it, kept in the box, so the thread landing
  // doesn't replace it.
  composer.addEventListener("htmx:confirm", function (event) {
    if (ready) return;
    event.preventDefault();
    queued = input.value;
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
    var elt = event.detail.elt;
    var sent = elt === composer || (elt.matches && elt.matches("[data-callie-retry]"));
    if (sent || event.detail.callieAtEnd) scrollToEnd();
    if (event.detail.target !== thread) trackTurn();
  });

  // The password in the delete-account card: Enter confirms (the form's first button is Cancel).
  panel.addEventListener("keydown", function (event) {
    if (event.key !== "Enter" || !event.target.closest(".chat-confirm [name=password]")) return;
    event.preventDefault();
    var yes = event.target.form.querySelector("[name=approve][value=yes]");
    if (yes) event.target.form.requestSubmit(yes);
  });

  panel.addEventListener("click", function (event) {
    if (event.target.closest("[data-callie-close]")) {
      close();
    } else if (event.target.closest("[data-callie-move]")) {
      move();
    } else if (event.target.closest("[data-callie-chip-remove]")) {
      chip.hidden = true;
      input.focus({ preventScroll: true });
    } else if (event.target.closest("[data-callie-suggest]")) {
      send(event.target.closest("[data-callie-suggest]").textContent);
    }
  });

  // The dock: on phones a tap opens Callie full screen; on desktop it sends what was typed. While
  // it shows a turn's status, pressing it opens Callie.
  document.querySelectorAll("[data-callie-dock]").forEach(function (form) {
    var field = form.querySelector("[data-ask-dock]");
    form.addEventListener("submit", function (event) {
      event.preventDefault();
      var typed = field.value;
      field.value = "";
      open();
      send(typed);
    });
    field.addEventListener("focus", function () {
      if (phone.matches) open();
    });
    var button = form.querySelector("[data-callie-status]");
    if (button) {
      button.addEventListener("click", function () {
        open();
      });
    }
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

  panel.addEventListener("animationend", function (event) {
    if (event.target === panel) panel.classList.remove("is-entering");
  });

  // ---------- Start ----------

  moveLabels();
  if (panel.classList.contains("is-open") || (root.classList.contains("callie-open") && !phone.matches)) {
    // Open from the server (the Callie page) or from the saved state: no entrance motion.
    wanted = true;
    render();
    loadThread();
    if (panel.dataset.ask) {
      send(panel.dataset.ask);
      // Drop ?q= so a reload or a sign-in redirect doesn't send the message again.
      var url = new URL(location.href);
      url.searchParams.delete("q");
      history.replaceState(history.state, "", url.pathname + url.search + url.hash);
    }
  } else {
    wanted = false;
    render();
    // A turn ran or a reply landed on another page: load the thread so the dock can show it.
    var state = saved();
    if (state.active || state.unseen) loadThread();
  }
})();
