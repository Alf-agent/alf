(function () {
  "use strict";

  var AUTO_MS = 7000;          // autoplay dwell time per step
  var CHAR_MS = 24;            // typing speed for the command
  var TYPE_CAP_MS = 1800;      // long commands type faster, never longer than this
  var REVEAL_MS = 1400;        // must match .reveal transition
  var CAPTION_AT_MS = 1000;    // caption fades in after the reveal starts

  var DATA = JSON.parse(document.getElementById("tutorial-data").textContent);
  var TRACKS = (DATA.tracks || []).filter(function (t) { return t.steps && t.steps.length; });

  var $ = function (id) { return document.getElementById(id); };
  var mq = window.matchMedia ? window.matchMedia("(prefers-reduced-motion: reduce)") : null;
  function reduced() { return !!(mq && mq.matches); }

  var el = {
    ui: $("ui"), empty: $("empty"), tabs: $("tabs"), steps: $("steps"),
    stage: $("stage"), title: $("title"), count: $("count"), win: $("window"),
    typed: $("typed"), caret: $("caret"), shot: $("shot"), autobar: $("autobar"),
    caption: $("caption"), tryBox: $("try"), cmd: $("cmd"), copy: $("copy"),
    prev: $("prev"), next: $("next"), play: $("play"), bar: $("bar")
  };

  var ti = 0, si = 0;
  var runId = 0;            // bumps on every render; stale timers check it and stop
  var builtFor = -1;
  var playing = false, hovering = false;
  var timer = null, remaining = AUTO_MS, startedAt = 0;
  var seen = {};
  var copyTimer = null;

  if (!TRACKS.length) {
    el.ui.hidden = true;
    el.empty.hidden = false;
    return;
  }

  function later(id, ms, fn) {
    setTimeout(function () { if (id === runId) fn(); }, ms);
  }

  function hashFor() { return "#" + TRACKS[ti].key + "-" + (si + 1); }

  function fromHash() {
    var h = decodeURIComponent(location.hash.replace(/^#/, ""));
    var m = /^([a-z]+)(?:-(\d+))?$/i.exec(h);
    if (!m) return null;
    var t = -1;
    for (var i = 0; i < TRACKS.length; i++) {
      if (TRACKS[i].key === m[1].toLowerCase()) { t = i; break; }
    }
    if (t < 0) return null;
    var s = m[2] ? parseInt(m[2], 10) - 1 : 0;
    if (isNaN(s)) s = 0;
    return { t: t, s: Math.max(0, Math.min(TRACKS[t].steps.length - 1, s)) };
  }

  /* ---------- tabs and sidebar ---------- */
  function buildTabs() {
    el.tabs.innerHTML = "";
    TRACKS.forEach(function (track, i) {
      var b = document.createElement("button");
      b.type = "button";
      b.id = "tab-" + track.key;
      b.setAttribute("role", "tab");
      b.textContent = track.label;
      b.addEventListener("click", function () { go(i, 0); });
      b.addEventListener("keydown", function (e) {
        if (e.key !== "ArrowRight" && e.key !== "ArrowLeft") return;
        e.preventDefault();
        var n = (i + (e.key === "ArrowRight" ? 1 : TRACKS.length - 1)) % TRACKS.length;
        el.tabs.children[n].focus();
        go(n, 0);
      });
      el.tabs.appendChild(b);
    });
  }

  function updateTabs() {
    Array.prototype.forEach.call(el.tabs.children, function (b, i) {
      var on = i === ti;
      b.setAttribute("aria-selected", on ? "true" : "false");
      b.tabIndex = on ? 0 : -1;
    });
  }

  function buildSteps() {
    el.steps.innerHTML = "";
    TRACKS[ti].steps.forEach(function (s, i) {
      var li = document.createElement("li");
      var b = document.createElement("button");
      var n = document.createElement("span");
      var t = document.createElement("span");
      b.type = "button";
      b.className = "step";
      n.className = "n";
      n.textContent = String(i + 1).padStart(2, "0");
      t.className = "t";
      t.dir = "auto";
      t.textContent = s.title;
      b.append(n, t);
      b.addEventListener("click", function () { go(ti, i); });
      li.appendChild(b);
      el.steps.appendChild(li);
    });
    builtFor = ti;
  }

  function updateSidebar() {
    var track = TRACKS[ti];
    Array.prototype.forEach.call(el.steps.querySelectorAll(".step"), function (b, i) {
      var current = i === si;
      if (current) b.setAttribute("aria-current", "step");
      else b.removeAttribute("aria-current");
      b.classList.toggle("seen", !!seen[track.key + ":" + i]);
    });
    var current = el.steps.querySelectorAll(".step")[si];
    if (current && current.scrollIntoView && el.steps.offsetParent) {
      current.scrollIntoView({ block: "nearest", inline: "nearest" });
    }
  }

  /* ---------- playback pieces ---------- */
  function setShot(step) {
    el.shot.innerHTML = "";
    if (step.svg) {
      // step.svg is sanitized by build.py and comes from our own captures
      el.shot.innerHTML = step.svg;
    } else {
      var p = document.createElement("p");
      p.className = "missing";
      p.textContent = "Screenshot not captured yet: " + step.shot;
      el.shot.appendChild(p);
    }
  }

  function showInstant(step) {
    el.typed.textContent = step.try || "";
    el.caret.hidden = true;
    el.caret.classList.remove("blink");
    el.shot.classList.remove("is-shut", "no-anim");
    el.caption.classList.remove("is-hidden");
  }

  function animateStep(id, step) {
    var text = step.try || "";
    el.typed.textContent = "";
    el.caret.hidden = false;
    el.caret.classList.add("blink");
    el.shot.classList.add("no-anim", "is-shut");
    void el.shot.offsetWidth;            // commit the shut state before transitions resume
    el.shot.classList.remove("no-anim");
    el.caption.classList.add("is-hidden");

    var per = Math.min(CHAR_MS, TYPE_CAP_MS / Math.max(text.length, 1));
    var i = 0;
    (function typeNext() {
      if (id !== runId) return;
      if (i <= text.length) {
        el.typed.textContent = text.slice(0, i);
        i++;
        setTimeout(typeNext, per);
        return;
      }
      el.caret.classList.remove("blink");
      el.caret.hidden = true;
      later(id, 200, function () { el.shot.classList.remove("is-shut"); });
      later(id, 200 + CAPTION_AT_MS, function () { el.caption.classList.remove("is-hidden"); });
    })();
  }

  /* ---------- autoplay ---------- */
  function resumeAuto() {
    if (!playing || hovering || timer) return;
    startedAt = performance.now();
    timer = setTimeout(onAutoTick, remaining);
  }

  function pauseAuto() {
    if (!timer) return;
    clearTimeout(timer);
    timer = null;
    remaining = Math.max(300, remaining - (performance.now() - startedAt));
  }

  function restartAuto() {
    clearTimeout(timer);
    timer = null;
    remaining = AUTO_MS;
    el.autobar.classList.remove("run");
    void el.autobar.offsetWidth;
    if (playing) el.autobar.classList.add("run");
    resumeAuto();
  }

  function onAutoTick() {
    timer = null;
    if (si < TRACKS[ti].steps.length - 1) {
      go(ti, si + 1);
    } else {
      setPlaying(false);
    }
  }

  function setPlaying(v) {
    playing = v;
    el.play.textContent = v ? "Pause" : "Play";
    el.play.setAttribute("aria-pressed", v ? "true" : "false");
    el.win.classList.toggle("playing", v);
    restartAuto();
  }

  function togglePlay() {
    if (!playing && si === TRACKS[ti].steps.length - 1) {
      go(ti, 0);
    }
    setPlaying(!playing);
  }

  /* ---------- render ---------- */
  function render(animate) {
    var id = ++runId;
    var track = TRACKS[ti];
    var step = track.steps[si];
    var n = track.steps.length;

    seen[track.key + ":" + si] = true;
    try { history.replaceState(null, "", hashFor()); } catch (e) { /* file:// may refuse; hash is cosmetic */ }

    if (builtFor !== ti) buildSteps();
    updateTabs();

    el.title.textContent = step.title;
    el.count.textContent = (si + 1) + " / " + n;
    el.caption.textContent = step.caption || "";
    el.cmd.textContent = step.try || "";
    el.tryBox.hidden = !step.try;
    el.prev.disabled = si === 0;
    el.next.disabled = si === n - 1;
    el.bar.style.width = ((si + 1) / n * 100) + "%";
    el.bar.parentNode.setAttribute("aria-valuenow", String(Math.round((si + 1) / n * 100)));
    el.stage.classList.toggle("paused", hovering);

    setShot(step);
    updateSidebar();

    if (animate && !reduced()) {
      animateStep(id, step);
    } else {
      showInstant(step);
    }
    restartAuto();
  }

  function go(t, s) {
    var n = TRACKS[t].steps.length;
    ti = t;
    si = Math.max(0, Math.min(n - 1, s));
    render(true);
  }

  function step(d) {
    var t = si + d;
    if (t < 0 || t >= TRACKS[ti].steps.length) return;
    go(ti, t);
  }

  /* ---------- copy ---------- */
  function fallbackCopy(text) {
    var ta = document.createElement("textarea");
    ta.value = text;
    ta.setAttribute("readonly", "");
    ta.style.position = "fixed";
    ta.style.opacity = "0";
    document.body.appendChild(ta);
    ta.select();
    var ok = false;
    try { ok = document.execCommand("copy"); } catch (e) { ok = false; }
    ta.remove();
    return ok;
  }

  function copyText(text) {
    if (navigator.clipboard && window.isSecureContext) {
      return navigator.clipboard.writeText(text).then(function () { return true; }, function () {
        return fallbackCopy(text);
      });
    }
    return Promise.resolve(fallbackCopy(text));
  }

  el.copy.addEventListener("click", function () {
    copyText(el.cmd.textContent).then(function (ok) {
      el.copy.textContent = ok ? "Copied" : "Copy failed";
      clearTimeout(copyTimer);
      copyTimer = setTimeout(function () { el.copy.textContent = "Copy"; }, 1600);
    });
  });

  /* ---------- controls ---------- */
  el.prev.addEventListener("click", function () { step(-1); });
  el.next.addEventListener("click", function () { step(1); });
  el.play.addEventListener("click", togglePlay);

  el.stage.addEventListener("pointerenter", function () {
    hovering = true;
    el.stage.classList.add("paused");
    pauseAuto();
  });
  el.stage.addEventListener("pointerleave", function () {
    hovering = false;
    el.stage.classList.remove("paused");
    resumeAuto();
  });

  document.addEventListener("keydown", function (e) {
    if (e.altKey || e.ctrlKey || e.metaKey) return;
    var t = e.target;
    if (t.closest && t.closest("input, textarea, select, [contenteditable], [role=tablist]")) return;
    if (e.key === "ArrowRight") { e.preventDefault(); step(1); }
    else if (e.key === "ArrowLeft") { e.preventDefault(); step(-1); }
    else if (e.key === " ") {
      if (t.closest && t.closest("button, a")) return;   // keep native button activation
      e.preventDefault();
      togglePlay();
    }
  });

  window.addEventListener("hashchange", function () {
    var h = fromHash();
    if (h && (h.t !== ti || h.s !== si)) go(h.t, h.s);
  });

  /* ---------- start ---------- */
  buildTabs();
  var start = fromHash();
  if (start) { ti = start.t; si = start.s; }
  render(true);
})();
