/* RoboChess dashboard — live game + robot monitor.
 * Data arrives over Server-Sent Events from the Go app (/events):
 *   game · backend · robot · camera
 * Commands go to /api/* (proxied to the Python game server).
 */
(() => {
  "use strict";

  // ---------------------------------------------------------------- helpers
  const $ = (id) => document.getElementById(id);
  const FILES = "abcdefgh";
  const VALUES = { p: 1, n: 3, b: 3, r: 5, q: 9, k: 0 };
  const START_COUNT = { p: 8, n: 2, b: 2, r: 2, q: 1, k: 1 };
  const JOINT_RANGE = [270, 180, 155, 180, 180, 270];
  const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const store = {
    get(k, d) { try { const v = localStorage.getItem("rc." + k); return v === null ? d : JSON.parse(v); } catch { return d; } },
    set(k, v) { try { localStorage.setItem("rc." + k, JSON.stringify(v)); } catch { /* private mode */ } },
  };
  function ago(ms) {
    const s = Math.max(0, Math.round((Date.now() - ms) / 1000));
    if (s < 5) return "just now";
    if (s < 60) return `${s}s ago`;
    if (s < 3600) return `${Math.floor(s / 60)} min ago`;
    if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
    return `${Math.floor(s / 86400)} d ago`;
  }
  function fenToSquares(fen) {
    const out = {};
    const rows = fen.split(" ")[0].split("/");
    rows.forEach((row, i) => {
      let f = 0;
      for (const ch of row) {
        if (/\d/.test(ch)) f += +ch;
        else { out[FILES[f] + (8 - i)] = ch; f++; }
      }
    });
    return out;
  }
  const cleanSquares = (sq) => Object.fromEntries(Object.entries(sq || {}).filter(([, v]) => v));

  // ---------------------------------------------------------------- state
  const S = {
    game: null, backend: null, robot: null, camera: null, vision: null,
    camMode: store.get("camMode", "live"), calib: null, liveTimer: null, lastSeenT: 0,
    esUp: false,
    viewPly: null,            // null = live, else index into game.fens
    flipped: store.get("flipped", false),
    selected: null,
    drag: null,
    rendered: {},             // square -> {sym, el}
    lastGameId: null,
    lastMoveCount: 0,
    lastSaid: "",
    dismissedOver: null,
    skillDirty: false,
    tab: store.get("tab", "moves"),
    logFilter: "all",
    seenLog: 0,
    camUrl: "",
    confirm: {},
  };

  // ---------------------------------------------------------------- theme / prefs
  const ICONS = {
    sun: '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="4"/><path d="M12 2v2m0 16v2M4.9 4.9l1.4 1.4m11.4 11.4 1.4 1.4M2 12h2m16 0h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></svg>',
    moon: '<svg viewBox="0 0 24 24"><path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8Z"/></svg>',
    sound: '<svg viewBox="0 0 24 24"><path d="M11 5 6 9H2v6h4l5 4V5Zm4.5 3.5a5 5 0 0 1 0 7M19 5a10 10 0 0 1 0 14"/></svg>',
    mute: '<svg viewBox="0 0 24 24"><path d="M11 5 6 9H2v6h4l5 4V5Zm11 4-6 6m0-6 6 6"/></svg>',
    mic: '<svg viewBox="0 0 24 24"><rect x="9" y="2" width="6" height="12" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v4"/></svg>',
    first: '<svg viewBox="0 0 24 24"><path d="M6 5v14M18 6l-8 6 8 6V6Z"/></svg>',
    prev: '<svg viewBox="0 0 24 24"><path d="m15 6-6 6 6 6"/></svg>',
    next: '<svg viewBox="0 0 24 24"><path d="m9 6 6 6-6 6"/></svg>',
    last: '<svg viewBox="0 0 24 24"><path d="M18 5v14M6 6l8 6-8 6V6Z"/></svg>',
    hint: '<svg viewBox="0 0 24 24"><path d="M9 18h6M10 21h4M12 3a6 6 0 0 0-3.5 10.9c.6.5 1 1.2 1 2V16h5v-.1c0-.8.4-1.5 1-2A6 6 0 0 0 12 3Z"/></svg>',
    undo: '<svg viewBox="0 0 24 24"><path d="M9 14 4 9l5-5"/><path d="M4 9h11a5 5 0 0 1 0 10h-3"/></svg>',
    flip: '<svg viewBox="0 0 24 24"><path d="M7 4v16m0 0-3-3m3 3 3-3M17 20V4m0 0-3 3m3-3 3 3"/></svg>',
    flag: '<svg viewBox="0 0 24 24"><path d="M5 21V4m0 0h11l-2 4 2 4H5"/></svg>',
    pause: '<svg viewBox="0 0 24 24"><path d="M9 5v14M15 5v14"/></svg>',
    play: '<svg viewBox="0 0 24 24"><path d="M7 5v14l11-7L7 5Z"/></svg>',
    copy: '<svg viewBox="0 0 24 24"><rect x="9" y="9" width="11" height="11" rx="2"/><path d="M5 15V5a2 2 0 0 1 2-2h8"/></svg>',
    download: '<svg viewBox="0 0 24 24"><path d="M12 4v11m0 0-4-4m4 4 4-4M5 20h14"/></svg>',
  };
  const iconBtn = (id, icon, text) => { $(id).innerHTML = ICONS[icon] + (text ? `<span>${text}</span>` : ""); };
  iconBtn("navFirst", "first"); iconBtn("navPrev", "prev"); iconBtn("navNext", "next"); iconBtn("navLast", "last");
  iconBtn("hintBtn", "hint", "Hint"); iconBtn("undoBtn", "undo", "Takeback"); iconBtn("flipBtn", "flip", "Flip");
  iconBtn("resignBtn", "flag", "Resign"); iconBtn("copyPgn", "copy", "Copy PGN"); iconBtn("dlPgn", "download", "Download");
  function applyTheme(t) {
    document.documentElement.dataset.theme = t;
    $("themeBtn").innerHTML = t === "light" ? ICONS.moon : ICONS.sun;
    store.set("theme", t);
  }
  applyTheme(store.get("theme", "dark"));
  $("themeBtn").onclick = () => applyTheme(document.documentElement.dataset.theme === "light" ? "dark" : "light");

  let soundOn = store.get("sound", true);
  const paintSound = () => { $("soundBtn").innerHTML = soundOn ? ICONS.sound : ICONS.mute; };
  paintSound();
  $("soundBtn").onclick = () => { soundOn = !soundOn; store.set("sound", soundOn); paintSound(); if (soundOn) sfx("move"); };
  $("speakToggle").checked = store.get("speak", true);
  $("speakToggle").onchange = (e) => {
    store.set("speak", e.target.checked);
    if (e.target.checked) speak("Voice on. I will announce my moves.");
    else stopSpeaking();
  };

  // ---------------------------------------------------------------- robot voice
  // Piper neural TTS from the game server (/api/tts); the browser voice is only a fallback.
  let voiceAudio = null;
  function stopSpeaking() {
    if (voiceAudio) { voiceAudio.pause(); voiceAudio = null; }
    if ("speechSynthesis" in window) speechSynthesis.cancel();
  }
  function browserSpeak(text) {
    if (!("speechSynthesis" in window)) return;
    speechSynthesis.cancel();
    speechSynthesis.speak(new SpeechSynthesisUtterance(text));
  }
  function speak(text) {
    if (!text) return;
    stopSpeaking();
    const g = S.game;
    if (!g || !g.tts) return browserSpeak(text);
    const a = new Audio("/api/tts?text=" + encodeURIComponent(text));
    voiceAudio = a;
    $("speech").classList.add("speaking");
    const done = () => { if (voiceAudio === a) $("speech").classList.remove("speaking"); };
    a.onended = done;
    a.onerror = () => { done(); browserSpeak(text); };
    a.play().catch((err) => {
      done();
      if (err && err.name === "NotAllowedError") toast("Click anywhere once to allow the robot's voice", "");
      else browserSpeak(text);
    });
  }

  // ---------------------------------------------------------------- sound (synthesised, no assets)
  let actx = null;
  function sfx(kind) {
    if (!soundOn) return;
    try {
      actx = actx || new (window.AudioContext || window.webkitAudioContext)();
      const now = actx.currentTime;
      const notes = { move: [[520, 0, .05]], capture: [[260, 0, .08], [180, .04, .09]], check: [[660, 0, .06], [880, .07, .08]], end: [[523, 0, .12], [659, .12, .12], [784, .24, .2]] }[kind] || [];
      for (const [f, t, d] of notes) {
        const o = actx.createOscillator(), g = actx.createGain();
        o.type = kind === "capture" ? "triangle" : "sine";
        o.frequency.value = f;
        g.gain.setValueAtTime(0.0001, now + t);
        g.gain.exponentialRampToValueAtTime(0.18, now + t + 0.008);
        g.gain.exponentialRampToValueAtTime(0.0001, now + t + d);
        o.connect(g).connect(actx.destination);
        o.start(now + t); o.stop(now + t + d + 0.02);
      }
    } catch { /* audio unavailable */ }
  }

  // ---------------------------------------------------------------- toasts
  function toast(msg, kind = "") {
    const el = document.createElement("div");
    el.className = "toast " + kind;
    el.textContent = msg;
    $("toasts").appendChild(el);
    setTimeout(() => { el.style.transition = "opacity .3s"; el.style.opacity = "0"; }, 2600);
    setTimeout(() => el.remove(), 3000);
  }

  // ---------------------------------------------------------------- API
  async function api(path, body) {
    try {
      const r = await fetch(path, {
        method: body === undefined ? "GET" : "POST",
        headers: { "Content-Type": "application/json" },
        body: body === undefined ? undefined : JSON.stringify(body),
      });
      const data = await r.json().catch(() => ({}));
      return { ok: r.ok && data.ok !== false, data };
    } catch (e) {
      return { ok: false, data: { message: "Dashboard unreachable" } };
    }
  }

  // ---------------------------------------------------------------- board geometry
  const boardWrap = $("boardWrap");
  function sqToCR(sq) {
    const f = FILES.indexOf(sq[0]), r = +sq[1] - 1;
    return S.flipped ? [7 - f, r] : [f, 7 - r];
  }
  function crToSq(c, r) {
    return S.flipped ? FILES[7 - c] + (r + 1) : FILES[c] + (8 - r);
  }
  function squareAt(ev) {
    const b = boardWrap.getBoundingClientRect();
    const c = Math.floor(((ev.clientX - b.left) / b.width) * 8);
    const r = Math.floor(((ev.clientY - b.top) / b.height) * 8);
    if (c < 0 || c > 7 || r < 0 || r > 7) return null;
    return crToSq(c, r);
  }

  function buildBoard() {
    const board = $("board");
    board.innerHTML = "";
    for (let r = 0; r < 8; r++) {
      for (let c = 0; c < 8; c++) {
        const sq = crToSq(c, r);
        const fileIdx = FILES.indexOf(sq[0]), rank = +sq[1];
        const el = document.createElement("div");
        el.className = "sq " + ((fileIdx + rank) % 2 === 0 ? "d" : "l");
        el.dataset.sq = sq;
        if (r === 7) el.insertAdjacentHTML("beforeend", `<span class="coord file">${sq[0]}</span>`);
        if (c === 0) el.insertAdjacentHTML("beforeend", `<span class="coord rank">${rank}</span>`);
        board.appendChild(el);
      }
    }
    $("evalbar").classList.toggle("flipped", S.flipped);
    for (const [sq, p] of Object.entries(S.rendered)) placePiece(p.el, sq);
  }
  const sqEl = (sq) => $("board").querySelector(`[data-sq="${sq}"]`);

  // ---------------------------------------------------------------- pieces
  function placePiece(el, sq) {
    const [c, r] = sqToCR(sq);
    el.style.transform = `translate(${c * 100}%, ${r * 100}%)`;
  }
  function makePiece(sym, sq) {
    const el = document.createElement("div");
    el.className = "piece fade-in";
    el.dataset.sym = sym;              // what this element draws (also used by the self-check)
    el.innerHTML = pieceSVG(sym);
    el.style.transition = "none";
    placePiece(el, sq);
    $("pieces").appendChild(el);
    el.getBoundingClientRect(); // commit position before re-enabling transitions
    el.style.transition = "";
    setTimeout(() => el.classList.remove("fade-in"), 300); // never leave a piece mid-animation
    return el;
  }

  // Diff old vs new position; pieces that moved slide, captured ones fade.
  function renderPieces(squares) {
    const dragEl = S.drag && S.drag.moved ? S.drag.el : null;
    const next = {}, vacated = [], arrived = [];
    for (const [sq, p] of Object.entries(S.rendered)) {
      if (squares[sq] === p.sym) next[sq] = p;
      else vacated.push({ sq, ...p });
    }
    for (const [sq, sym] of Object.entries(squares)) if (!next[sq]) arrived.push({ sq, sym });
    const dist = (a, b) => Math.hypot(FILES.indexOf(a[0]) - FILES.indexOf(b[0]), a[1] - b[1]);
    for (const a of arrived) {
      let best = -1;
      vacated.forEach((v, i) => {
        if (v.sym === a.sym && (best < 0 || dist(v.sq, a.sq) < dist(vacated[best].sq, a.sq))) best = i;
      });
      if (best >= 0) {
        const [v] = vacated.splice(best, 1);
        v.el.style.zIndex = 5;
        placePiece(v.el, a.sq);
        setTimeout(() => { v.el.style.zIndex = ""; }, 260);
        next[a.sq] = { sym: a.sym, el: v.el };
      } else {
        next[a.sq] = { sym: a.sym, el: makePiece(a.sym, a.sq) };
      }
    }
    for (const v of vacated) {
      v.el.classList.add("fade-out");
      v.el.style.zIndex = 1;
      setTimeout(() => v.el.remove(), 220);
    }
    S.rendered = next;
    // Self-heal: the piece layer must show exactly `squares`, whatever happened before
    // (lost pointer events, interrupted animations, ...). Cheap: at most 32 pieces.
    const tracked = new Set();
    for (const [sq, p] of Object.entries(next)) {
      tracked.add(p.el);
      if (p.el.dataset.sym !== p.sym) { p.el.innerHTML = pieceSVG(p.sym); p.el.dataset.sym = p.sym; }
      if (p.el !== dragEl) {
        const [c, r] = sqToCR(sq);
        const want = `translate(${c * 100}%, ${r * 100}%)`;
        if (p.el.style.transform !== want) p.el.style.transform = want;
      }
      if (!p.el.isConnected) $("pieces").appendChild(p.el);
      const mine = isMine(p.sym);
      p.el.classList.toggle("movable", mine && canMove());
      p.el.dataset.sq = sq;
    }
    for (const el of [...$("pieces").children]) {
      if (!tracked.has(el) && !el.classList.contains("fade-out")) el.remove();
    }
  }

  // ---------------------------------------------------------------- view helpers
  const G = () => S.game;
  const live = () => S.viewPly === null;
  const plyCount = () => (G() ? G().moves.length : 0);
  function viewSquares() {
    const g = G();
    if (!g) return {};
    if (live()) return cleanSquares(g.squares);
    return fenToSquares(g.fens[S.viewPly] || g.fens[g.fens.length - 1]);
  }
  function canMove() {
    const g = G();
    return !!(g && S.esUp && S.backend && S.backend.up && live() && g.phase === "human_turn");
  }
  const legalFrom = (sq) => (G() ? G().legal_moves.filter((m) => m.startsWith(sq)) : []);
  function parseAction(a) {
    const m = /^(\w):\s+(\S+)\s+->\s+(\S+)(?:\s+\((.+)\))?/.exec(a || "");
    return m ? { piece: m[1], from: m[2], to: m[3], note: m[4] || "" } : null;
  }

  // ---------------------------------------------------------------- board render
  function renderBoard() {
    const g = G();
    // a drag can't outlive the game moving on (undo, new game, the piece no longer movable)
    if (S.drag && (!canMove() || !legalFrom(S.drag.from).length || performance.now() - S.drag.t > 20000)) cancelDrag();
    const squares = viewSquares();
    renderPieces(squares);

    document.querySelectorAll(".sq").forEach((el) => {
      el.classList.remove("last", "sel", "check", "robot-target", "drop-hover", "illegal");
      el.querySelector(".dot-target")?.remove();
    });
    const lm = live() ? g?.last_move : S.viewPly > 0 ? g.uci_moves[S.viewPly - 1] : "";
    if (lm) { sqEl(lm.slice(0, 2))?.classList.add("last"); sqEl(lm.slice(2, 4))?.classList.add("last"); }
    if (live() && g?.check_square) sqEl(g.check_square)?.classList.add("check");
    if (g?.alert) for (const q of g.alert.squares || []) sqEl(q)?.classList.add("illegal");
    if (S.selected) {
      sqEl(S.selected)?.classList.add("sel");
      for (const m of legalFrom(S.selected)) {
        const to = m.slice(2, 4);
        const el = sqEl(to);
        if (el && !el.querySelector(".dot-target")) {
          el.insertAdjacentHTML("beforeend", `<div class="dot-target ${squares[to] ? "capture" : ""}"></div>`);
        }
      }
    }
    if (live() && g?.phase === "robot_moving") {
      const a = parseAction(g.actions[g.action_index]);
      if (a) for (const s of [a.from, a.to]) if (/^[a-h][1-8]$/.test(s)) sqEl(s)?.classList.add("robot-target");
    }
    renderArrows();

    const n = plyCount();
    $("historyBanner").hidden = live();
    if (!live()) $("historyText").textContent = S.viewPly === 0 ? "Start position" : `Viewing move ${Math.ceil(S.viewPly / 2)}${S.viewPly % 2 ? "" : "…"} · ${S.viewPly}/${n}`;
  }

  function renderArrows() {
    const svg = $("arrows");
    const g = G();
    let html = "";
    if (g && live() && g.hint && g.phase === "human_turn") html += arrow(g.hint.uci.slice(0, 2), g.hint.uci.slice(2, 4), "var(--accent)");
    svg.innerHTML = html;
  }
  function arrow(from, to, color) {
    const [c1, r1] = sqToCR(from), [c2, r2] = sqToCR(to);
    const x1 = c1 * 100 + 50, y1 = r1 * 100 + 50, x2 = c2 * 100 + 50, y2 = r2 * 100 + 50;
    const ang = Math.atan2(y2 - y1, x2 - x1), len = Math.hypot(x2 - x1, y2 - y1);
    const head = 36, ex = x1 + Math.cos(ang) * (len - head), ey = y1 + Math.sin(ang) * (len - head);
    const px = Math.cos(ang + Math.PI / 2) * 22, py = Math.sin(ang + Math.PI / 2) * 22;
    return `<g opacity=".82" fill="${color}" stroke="${color}">
      <line x1="${x1}" y1="${y1}" x2="${ex}" y2="${ey}" stroke-width="16" stroke-linecap="round"/>
      <polygon stroke="none" points="${x2 - Math.cos(ang) * 6},${y2 - Math.sin(ang) * 6} ${ex + px},${ey + py} ${ex - px},${ey - py}"/></g>`;
  }

  // ---------------------------------------------------------------- interaction
  boardWrap.addEventListener("pointerdown", (e) => {
    if (e.button !== 0 || !$("promo").hidden) return;
    const sq = squareAt(e);
    if (!sq) return;
    if (!canMove()) {
      if (G() && !live()) toast("You're reviewing history — press End or “Back to live” to play");
      return;
    }
    if (S.selected && legalFrom(S.selected).some((m) => m.slice(2, 4) === sq)) {
      tryMove(S.selected, sq);
      return;
    }
    const p = S.rendered[sq];
    if (S.drag) cancelDrag();            // a previous drag never got its release event
    if (p && isMine(p.sym) && legalFrom(sq).length) {
      const wasSelected = S.selected === sq;
      S.selected = sq;
      S.drag = { from: sq, el: p.el, x0: e.clientX, y0: e.clientY, moved: false, wasSelected, t: performance.now() };
      try { boardWrap.setPointerCapture(e.pointerId); } catch { /* synthetic or already-released pointer */ }
      renderBoard();
    } else {
      S.selected = null;
      renderBoard();
    }
  });
  boardWrap.addEventListener("pointermove", (e) => {
    const d = S.drag;
    if (!d) return;
    if (!d.moved && Math.hypot(e.clientX - d.x0, e.clientY - d.y0) > 4) {
      d.moved = true;
      d.el.classList.add("dragging");
    }
    if (d.moved) {
      const b = boardWrap.getBoundingClientRect();
      const s = b.width / 8;
      d.el.style.transform = `translate(${e.clientX - b.left - s / 2}px, ${e.clientY - b.top - s / 2}px)`;
      const over = squareAt(e);
      document.querySelectorAll(".sq.drop-hover").forEach((x) => x.classList.remove("drop-hover"));
      if (over && legalFrom(d.from).some((m) => m.slice(2, 4) === over)) sqEl(over)?.classList.add("drop-hover");
    }
  });
  const endDrag = (e, cancelled) => {
    const d = S.drag;
    if (!d) return;
    S.drag = null;
    d.el.classList.remove("dragging");
    document.querySelectorAll(".sq.drop-hover").forEach((x) => x.classList.remove("drop-hover"));
    if (d.moved) {
      const to = cancelled ? null : squareAt(e);
      if (to && to !== d.from && legalFrom(d.from).some((m) => m.slice(2, 4) === to)) {
        if (tryMove(d.from, to)) return;
      }
      placePiece(d.el, d.from);
    } else if (d.wasSelected) {
      S.selected = null;
    }
    renderBoard();
  };
  function cancelDrag() {
    const d = S.drag;
    if (!d) return;
    S.drag = null;
    d.el.classList.remove("dragging");
    document.querySelectorAll(".sq.drop-hover").forEach((x) => x.classList.remove("drop-hover"));
    const home = Object.entries(S.rendered).find(([, p]) => p.el === d.el);
    if (home) placePiece(d.el, home[0]);
  }
  // releases are caught anywhere in the window, so letting go off the board can't strand a drag
  window.addEventListener("pointerup", (e) => endDrag(e, false));
  window.addEventListener("pointercancel", (e) => endDrag(e, true));
  boardWrap.addEventListener("lostpointercapture", (e) => { if (S.drag && S.drag.moved) endDrag(e, false); });
  window.addEventListener("blur", () => cancelDrag());

  function tryMove(from, to) {
    const cands = legalFrom(from).filter((m) => m.slice(2, 4) === to);
    if (!cands.length) return false;
    if (cands.some((m) => m.length === 5)) { showPromo(from, to); return true; }
    commitMove(cands[0]);
    return true;
  }
  function showPromo(from, to) {
    const promo = $("promo");
    const [c, r] = sqToCR(to);
    promo.innerHTML = ["q", "r", "b", "n"].map((p) =>
      `<button data-p="${p}" title="${PIECE_NAMES[p]}">${pieceSVG(p.toUpperCase())}</button>`).join("");
    promo.style.left = `${c * 12.5}%`;
    promo.style.top = r < 4 ? `${r * 12.5}%` : "";
    promo.style.bottom = r >= 4 ? `${(7 - r) * 12.5}%` : "";
    promo.hidden = false;
    promo.onclick = (e) => {
      const b = e.target.closest("button");
      if (!b) return;
      promo.hidden = true;
      commitMove(from + to + b.dataset.p);
    };
  }
  async function commitMove(uci) {
    const from = uci.slice(0, 2), to = uci.slice(2, 4);
    const optimistic = { ...cleanSquares(G().squares) };
    const captured = !!optimistic[to];
    optimistic[to] = uci.length === 5 ? uci[4].toUpperCase() : optimistic[from];
    delete optimistic[from];
    S.selected = null;
    renderPieces(optimistic);
    document.querySelectorAll(".dot-target").forEach((x) => x.remove());
    document.querySelectorAll(".sq.sel").forEach((x) => x.classList.remove("sel"));
    sfx(captured ? "capture" : "move");
    S.lastMoveCount = plyCount() + 1; // suppress duplicate sound when the server confirms
    await sendMove(uci, "dashboard");
  }
  async function sendMove(text, source) {
    const voice = G() && G().voice && G().voice.on;                      // Voice mode: the arm plays your move too
    const r = await api(voice ? "/api/say" : "/api/move", { text, source });
    if (!r.ok) {
      toast(r.data.message || "Move rejected", "err");
      S.lastMoveCount = plyCount();
      renderBoard(); // revert optimistic move
      return false;
    }
    return true;
  }

  // move bar
  $("moveForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const text = $("moveInput").value.trim();
    if (!text) return;
    if (!live()) setView(null);
    if (await sendMove(text, "dashboard")) $("moveInput").value = "";
  });

  // voice (Chrome / Edge Web Speech API; hidden where unsupported)
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (SR) {
    const mic = $("micBtn");
    mic.hidden = false;
    mic.innerHTML = ICONS.mic;
    let rec = null;
    mic.onclick = () => {
      if (rec) { rec.stop(); return; }
      rec = new SR();
      rec.lang = "en-US";
      rec.interimResults = true;
      rec.maxAlternatives = 1;
      mic.classList.add("listening");
      rec.onresult = (ev) => {
        const res = ev.results[ev.results.length - 1];
        $("moveInput").value = res[0].transcript;
        if (res.isFinal) sendMove(res[0].transcript, "voice").then((ok) => ok && ($("moveInput").value = ""));
      };
      rec.onerror = (ev) => toast("Voice: " + ev.error, "err");
      rec.onend = () => { mic.classList.remove("listening"); rec = null; };
      rec.start();
    };
  }

  // ---------------------------------------------------------------- history navigation
  function setView(ply) {
    const n = plyCount();
    if (ply !== null) ply = Math.max(0, Math.min(n, ply));
    S.viewPly = ply === n ? null : ply;
    S.selected = null;
    renderBoard(); renderMoves(); renderCaptures(); renderEval(); renderOverlays();
  }
  const cur = () => (live() ? plyCount() : S.viewPly);
  $("navFirst").onclick = () => setView(0);
  $("navPrev").onclick = () => setView(cur() - 1);
  $("navNext").onclick = () => setView(cur() + 1);
  $("navLast").onclick = () => setView(null);
  $("liveBtn").onclick = () => setView(null);

  // ---------------------------------------------------------------- panels
  function renderMoves() {
    const g = G();
    const moves = g ? g.moves : [];
    const current = cur();
    let html = "";
    for (let i = 0; i < moves.length; i += 2) {
      html += `<span class="no">${i / 2 + 1}.</span>`;
      for (const j of [i, i + 1]) {
        if (j < moves.length) html += `<span class="mv ${j % 2 ? "robot" : ""} ${current === j + 1 ? "current" : ""}" data-ply="${j + 1}">${esc(moves[j])}</span>`;
        else html += "<span></span>";
      }
    }
    const el = $("moves");
    const atBottom = el.scrollTop + el.clientHeight >= el.scrollHeight - 30;
    el.innerHTML = html;
    $("movesEmpty").hidden = moves.length > 0;
    if (live() && atBottom) el.scrollTop = el.scrollHeight;
    else el.querySelector(".mv.current")?.scrollIntoView({ block: "nearest" });
    $("navFirst").disabled = $("navPrev").disabled = current === 0;
    $("navNext").disabled = $("navLast").disabled = live();
  }
  $("moves").addEventListener("click", (e) => {
    const m = e.target.closest(".mv");
    if (m) setView(+m.dataset.ply);
  });

  const humanWhite = () => !G() || G().human_color !== "black";
  const isMine = (sym) => (sym === sym.toUpperCase()) === humanWhite();

  function renderCaptures() {
    const sq = viewSquares();
    const count = {};
    for (const s of Object.values(sq)) count[s] = (count[s] || 0) + 1;
    const missing = (white) => {
      const out = [];
      for (const t of ["q", "r", "b", "n", "p"]) {
        const sym = white ? t.toUpperCase() : t;
        for (let i = (count[sym] || 0); i < START_COUNT[t]; i++) out.push(sym);
      }
      return out;
    };
    const lostWhite = missing(true), lostBlack = missing(false);
    const val = (arr) => arr.reduce((a, s) => a + VALUES[s.toLowerCase()], 0);
    const hw = humanWhite(), lostRobot = hw ? lostBlack : lostWhite, lostHuman = hw ? lostWhite : lostBlack;
    const diff = val(lostRobot) - val(lostHuman); // >0: human ahead
    const draw = (arr, d) => arr.map((s) => `<span class="cap">${pieceSVG(s)}</span>`).join("") + (d > 0 ? `<span class="diff">+${d}</span>` : "");
    $("capHuman").innerHTML = draw(lostRobot, diff);
    $("capRobot").innerHTML = draw(lostHuman, -diff);
  }

  function renderEval() {
    const g = G();
    const ev = g && live() ? g.eval : null;
    let pct = 50, label = "–";
    if (ev) {
      if (ev.mate !== null && ev.mate !== undefined) {
        pct = ev.mate > 0 ? 100 : ev.mate < 0 ? 0 : (g.turn === "white" ? 0 : 100);
        label = "M" + Math.abs(ev.mate);
      } else if (ev.cp !== null && ev.cp !== undefined) {
        pct = 50 + 50 * (2 / (1 + Math.exp(-0.00368 * ev.cp)) - 1);
        label = (ev.cp > 0 ? "+" : "") + (ev.cp / 100).toFixed(1);
      }
    }
    $("evalFill").style.height = pct + "%";
    const lab = $("evalLabel");
    lab.textContent = label;
    const whiteAhead = pct >= 50;
    lab.classList.toggle("top", whiteAhead === S.flipped);
    $("evalbar").title = ev ? `Evaluation ${label} (White's view)` : "Evaluation appears after the robot's first move";
  }

  function renderRobotCard() {
    const g = G();
    const up = S.esUp && S.backend && S.backend.up;
    const steps = { human_turn: "perceive", robot_thinking: "decide", robot_moving: "act" };
    const active = up && g ? steps[g.phase] : null;
    const order = ["perceive", "decide", "act"];
    document.querySelectorAll(".step").forEach((el) => {
      const i = order.indexOf(el.dataset.step), ai = order.indexOf(active);
      el.classList.toggle("active", el.dataset.step === active);
      el.classList.toggle("done", ai > i);
    });

    let head = "Connecting…", sub = "", chip = ["", "—"];
    if (!S.esUp) { head = "Dashboard disconnected"; sub = "Is the Go app still running?"; chip = ["paused", "Offline"]; }
    else if (!up && S.backend && S.backend.detail === "starting") { head = "Starting up…"; sub = "Loading the chess engine and voice"; chip = ["thinking", "Starting"]; }
    else if (!up) { head = "Game server offline"; sub = "Start it with: make server"; chip = ["paused", "Offline"]; }
    else if (g) {
      switch (g.phase) {
        case "human_turn":
          head = g.in_check ? "You're in check!" : "Your move";
          sub = visionUp() ? (S.vision.message || "Watching the board") : "Play it here — the camera isn't running";
          chip = ["waiting", "Waiting for you"]; break;
        case "robot_thinking":
          head = "Thinking…"; sub = `${g.engine} · skill ${g.skill}`; chip = ["thinking", "Thinking"]; break;
        case "robot_moving": {
          const a = parseAction(g.actions[g.action_index]);
          head = "Moving the piece";
          sub = a ? `Pick ${a.from} → place ${a.to}${a.note ? " · " + a.note : ""}` : "";
          chip = ["moving", "Moving arm"]; break;
        }
        case "paused":
          head = "Robot paused"; sub = g.can_finish_by_hand ? "Finish the move by hand, then press Done by hand (or fix the board and press Resume)" : "Fix the board, then press Resume"; chip = ["paused", "Paused"]; break;
        case "game_over":
          head = g.result || g.status; sub = "Start a new game when you're ready"; chip = ["", "Game over"]; break;
      }
    }
    $("headline").textContent = head;
    $("subline").textContent = sub;
    const pc = $("phaseChip");
    pc.className = "phase-chip " + chip[0];
    pc.querySelector("span").textContent = chip[1];

    $("speech").hidden = !(g && g.robot_say);
    $("voiceName").textContent = g ? (g.tts ? g.tts : "browser voice") : "";
    if (g) $("speechText").textContent = g.robot_say ? `“${g.robot_say}”` : "";

    $("actions").innerHTML = g && g.actions.length ? g.actions.map((a, i) => {
      const p = parseAction(a);
      const st = i < g.action_index ? "done" : i === g.action_index && g.phase === "robot_moving" && up ? "doing" : "";
      const label = p ? `${PIECE_NAMES[p.piece.toLowerCase()] || p.piece} ${p.from} → ${p.to}${p.note ? ` · ${p.note}` : ""}` : a;
      return `<li class="${st}"><span class="ico"></span>${esc(label)}</li>`;
    }).join("") : "";

    $("robotSub").textContent = g ? `TM5-900 · ${g.engine.split(" (")[0]} · skill ${g.skill} · arm ${g.arm}` : "TM5-900 arm";
    $("humanSub").textContent = !g ? "" : g.phase === "human_turn" && live()
      ? (g.in_check ? "You're in check — get out of it!"
        : visionUp() ? "Your move — just play it on the real board" : "Your move — drag a piece, type it, or say it")
      : g.phase === "game_over" ? (g.result || g.status) : "Waiting for the robot…";
  }

  function renderLog() {
    const g = G();
    const log = g ? g.log : [];
    const cat = (s) => (["dashboard", "voice", "camera"].includes(s) ? "you" : s);
    const items = log.filter((e) => S.logFilter === "all" || cat(e.source) === S.logFilter);
    const el = $("log");
    const atBottom = el.scrollTop + el.clientHeight >= el.scrollHeight - 30;
    el.innerHTML = items.map((e) => {
      const c = cat(e.source);
      const name = c === "you" ? (e.source === "dashboard" ? "you" : e.source) : e.source;
      return `<div class="ev"><span class="t">${esc(e.t)}</span><span class="src src-${esc(c)}">${esc(name)}</span><span>${esc(e.text)}</span></div>`;
    }).join("") || '<div class="muted small" style="padding:16px 4px">No events yet.</div>';
    if (atBottom) el.scrollTop = el.scrollHeight;
    const unseen = S.tab === "log" ? 0 : Math.max(0, log.length - S.seenLog);
    if (S.tab === "log") S.seenLog = log.length;
    $("logBadge").hidden = !unseen;
    $("logBadge").textContent = unseen > 99 ? "99+" : unseen;
  }
  $("logFilters").addEventListener("click", (e) => {
    const b = e.target.closest(".chip");
    if (!b) return;
    S.logFilter = b.dataset.f;
    document.querySelectorAll("#logFilters .chip").forEach((c) => c.classList.toggle("active", c === b));
    renderLog();
  });

  function skillName(v) {
    return v <= 3 ? "Beginner" : v <= 8 ? "Casual" : v <= 13 ? "Club player" : v <= 17 ? "Expert" : "Master";
  }
  function renderControls() {
    const g = G();
    const up = S.esUp && S.backend && S.backend.up;
    if (g && !S.skillDirty) $("skill").value = g.skill;
    $("skillVal").textContent = $("skill").value;
    $("skillName").textContent = "· " + skillName(+$("skill").value);
    const busy = g && (g.phase === "robot_thinking" || g.phase === "robot_moving");
    $("alertBar").hidden = !(g && g.alert);
    if (g && g.alert) $("alertBar").textContent = g.alert.text;
    $("hintBtn").disabled = !(up && g && g.phase === "human_turn" && live());
    $("doneBtn").hidden = !(g && g.arm === "real");
    $("calBtn").hidden = !(g && g.arm === "real");
    $("voiceBtn").hidden = !(g && g.arm === "real");
    const vo = !!(g && g.voice && g.voice.on);
    $("voiceBtn").textContent = vo ? "Voice mode: ON" : "Voice mode";
    $("voiceBtn").classList.toggle("on", vo);
    $("moveInput").placeholder = vo
      ? (g.voice.error ? "Voice mode (no microphone: " + g.voice.error + ") - type your move" : "Voice mode: say your move" + (g.voice.heard ? " - heard: “" + g.voice.heard + "”" : ""))
      : "Type a move — e4, Nf3, “knight to f3”, “castle kingside”";
    $("calBtn").disabled = !(g && !["robot_thinking", "robot_moving"].includes(g.phase));              // only with the camera arm
    $("doneBtn").disabled = !(up && g && g.phase === "human_turn" && live()) || S.scanning;
    $("undoBtn").disabled = !(up && g && g.moves.length && !busy);
    $("resignBtn").disabled = !(up && g && g.phase !== "game_over" && g.moves.length);
    $("newBtn").disabled = !up;
    $("handBtn").hidden = !(up && g && g.can_finish_by_hand);
    $("pauseBtn").disabled = !up || !g || g.phase === "game_over";
    const paused = !!(g && g.paused);
    if ($("pauseBtn").dataset.state !== String(paused)) {
      $("pauseBtn").dataset.state = String(paused);
      iconBtn("pauseBtn", paused ? "play" : "pause", paused ? "Resume robot" : "Pause robot");
    }
    $("playBtn").disabled = !canMove() && live();
    $("moveInput").disabled = !up;
  }

  function renderOverlays() {
    $("offline").hidden = S.esUp && !!(S.backend && S.backend.up);
    const starting = S.esUp && S.backend && S.backend.detail === "starting";
    $("offlineTitle").textContent = starting ? "Starting RoboChess…" : "Game server offline";
    $("offlineIcon").textContent = "";
    $("offlineIcon").classList.toggle("spinning", !!starting);
    $("offlineHelp").hidden = !!starting;
    $("offlineDetail").textContent = !S.esUp ? "The dashboard itself isn't reachable — is the app still running?"
      : starting ? "Loading the chess engine and the robot's voice" : (S.backend && S.backend.detail) || "";
    const g = G();
    const over = g && g.phase === "game_over" && live() && S.dismissedOver !== g.game_id && $("offline").hidden;
    $("gameover").hidden = !over;
    if (over) {
      const r = g.result || g.status;
      const hw = humanWhite(), win = (hw ? /White wins/ : /Black wins/).test(r), lose = (hw ? /Black wins/ : /White wins/).test(r) || /resigned/.test(r);
      $("goIcon").textContent = "";
      $("goTitle").textContent = win ? "You win!" : lose ? "RoboChess wins" : "Draw";
      $("goText").textContent = r;
    }
  }
  $("replayBtn").onclick = () => G() && G().robot_say && speak(G().robot_say);
  $("goReview").onclick = () => { S.dismissedOver = G()?.game_id; renderOverlays(); };
  $("goNew").onclick = () => newGame(true);

  // ---------------------------------------------------------------- status pills
  function pill(id, cls, text, title) {
    const el = $(id);
    el.className = "pill " + cls;
    el.querySelector("span").textContent = text;
    el.title = title || "";
  }
  function renderPills() {
    const be = S.backend;
    if (!S.esUp) pill("pillServer", "bad", "Dashboard offline");
    else if (be && be.detail === "starting") pill("pillServer", "warn", "Starting…");
    else if (!be || !be.up) pill("pillServer", "bad", "Game server offline", be && be.detail);
    else pill("pillServer", "ok", "Game server", be.url);

    const r = S.robot;
    const st = r ? r.status : "disabled";
    const armMap = {
      live: ["ok live", "Arm live"], sim: ["sim live", "Arm · simulated"], stale: ["warn", "Arm stale"],
      connecting: ["warn", "Arm connecting…"], offline: ["bad", "Arm offline"], disabled: ["", "Arm telemetry off"],
    };
    const [cls, txt] = armMap[st] || ["", "Arm"];
    pill("pillArm", cls, txt, r ? [r.source, r.detail].filter(Boolean).join(" — ") : "");

    const c = S.camera;
    if (!c || !c.available) pill("pillCam", "", "No camera frames", c ? `Waiting for frames in ${c.dir}` : "");
    else {
      const age = Date.now() - c.updated_ms;
      pill("pillCam", age < 60000 ? "ok" : "", age < 60000 ? `Camera · ${ago(c.updated_ms)}` : `Camera idle · ${ago(c.updated_ms)}`, "Wrist camera (TMvision)");
    }
    const v = S.vision;
    if (!v || !v.up) pill("pillVision", "", "Vision off", "Start the app with a camera to detect moves automatically");
    else {
      const [cls, label] = VSTATE[v.state] || ["", v.state];
      pill("pillVision", { ok: "ok live", warn: "warn", bad: "bad", robot: "warn", accent: "ok" }[cls] || "", `Vision · ${label.toLowerCase()}`, v.message);
    }
    const g = G();
    $("pillEngine").querySelector("span").textContent = g ? `${g.engine.split(" (")[0]} · lvl ${g.skill}` : "Engine";
  }

  // ---------------------------------------------------------------- arm panel
  function renderArm() {
    if (S.tab !== "arm") return;
    const r = S.robot;
    const el = $("armPanel");
    if (!r || r.status === "disabled") {
      el.innerHTML = `<div class="empty"><h4>Arm telemetry is off</h4>
        <p>Start the dashboard with the robot's IP to see live joints, pose and gripper:</p>
        <code>make dashboard ROBOT=&lt;robot-ip&gt;</code>
        <p class="muted small" style="margin-top:12px">No arm nearby? Try the simulator:</p><code>make dashboard ROBOT=sim</code></div>`;
      return;
    }
    if (r.status === "offline" || r.status === "connecting" || !r.joints) {
      el.innerHTML = `<div class="empty">
        <h4>${r.status === "connecting" ? "Connecting to the arm…" : "Can't reach the arm"}</h4>
        <p class="muted">${esc(r.source || "")}</p>${r.detail ? `<p class="small muted">${esc(r.detail)}</p>` : ""}
        <p class="small">Check the ethernet cable, that the robot is on, and that Ethernet Slave is enabled in TMflow.</p></div>`;
      return;
    }
    const flag = (k, v, cls) => `<div class="flag ${cls || ""}"><div class="k">${k}</div><div class="v">${v}</div></div>`;
    const joints = (r.joints || []).map((v, i) => {
      const R = JOINT_RANGE[i] || 180, w = Math.min(50, (Math.abs(v) / R) * 50);
      const left = v >= 0 ? 50 : 50 - w;
      return `<div class="joint"><span class="jn">J${i + 1}</span><div class="jbar"><i style="left:${left}%;width:${w}%"></i></div><span class="jv">${v.toFixed(2)}°</span></div>`;
    }).join("");
    const pose = r.tcp || [];
    const pl = ["X", "Y", "Z", "RX", "RY", "RZ"];
    const poseHtml = pose.map((v, i) => `<div><span>${pl[i]}</span>${v.toFixed(1)}${i < 3 ? "" : "°"}</div>`).join("");
    const io = (arr, p) => (arr || []).map((v, i) => `<span class="${v ? "on" : ""}">${p}${i}</span>`).join("");
    el.innerHTML = `
      ${r.simulated ? '<div class="sim-banner">Simulated telemetry — not a real robot. Start with <b>ROBOT=&lt;robot-ip&gt;</b> in the lab.</div>' : ""}
      <div class="arm-flags">
        ${flag("Link", r.link ? "Connected" : "No link", r.link ? "good" : "bad")}
        ${flag("Mode", r.mode ? r.mode[0].toUpperCase() + r.mode.slice(1) : "—")}
        ${flag("Speed", r.speed_pct + "%")}
        ${flag("Project", r.project_paused ? "Paused" : r.project_running ? "Running" : "Stopped", r.project_running && !r.project_paused ? "good" : "warn")}
        ${flag("E-stop", r.estop ? "PRESSED" : "Released", r.estop ? "bad" : "good")}
        ${flag("Errors", r.error ? "0x" + r.error_code.toString(16).toUpperCase() : "None", r.error ? "bad" : "good")}
      </div>
      <div class="gripper ${r.gripper_closed ? "closed" : ""}">
        <svg viewBox="0 0 46 40" aria-hidden="true"><rect class="body" x="9" y="2" width="28" height="12" rx="3"/>
          <rect class="jaw jaw-l" x="9" y="14" width="7" height="22" rx="2"/><rect class="jaw jaw-r" x="30" y="14" width="7" height="22" rx="2"/></svg>
        <div><div class="section-title" style="margin:0">Gripper</div><div style="font-weight:700;font-size:15px">${r.gripper_closed ? "Closed" : "Open"}</div></div>
        <div class="io">${io(r.end_do, "DO")}${io(r.end_di, "DI")}</div>
      </div>
      <div class="section-title">Joints</div>
      <div class="joints">${joints}</div>
      <div class="section-title">Tool (fingertips) · mm / deg</div>
      <div class="pose">${poseHtml}</div>
      <div class="arm-foot"><span>${r.simulated ? "simulator" : esc(r.source)}</span><span>${r.rate_hz} Hz · ${r.frames} frames${r.checksum_errors ? ` · ${r.checksum_errors} bad` : ""}</span></div>`;
  }

  // ---------------------------------------------------------------- camera panel
  const VSTATE = {
    watching: ["ok", "Watching the board"], motion: ["warn", "Hand over the board"],
    thinking: ["accent", "Reading your move…"], robot: ["robot", "Watching the arm"],
    mismatch: ["bad", "Board doesn't match"], uncertain: ["bad", "Not sure"],
    calibrate: ["warn", "Needs calibration"], offline: ["", "No picture"], starting: ["", "Starting"],
  };
  const visionUp = () => !!(S.vision && S.vision.up);

  function renderCamera() {
    if (S.tab !== "camera") { stopLive(); return; }
    const el = $("camPanel");
    const mode = visionUp() ? S.camMode : "snapshot";
    const head = `<div class="seg" id="camSeg">
        <button data-m="live" class="${mode === "live" ? "on" : ""}">Live board camera</button>
        <button data-m="snapshot" class="${mode === "snapshot" ? "on" : ""}">Wrist snapshot</button></div>`;
    if (el.dataset.mode !== mode || !el.querySelector("#camSeg")) {
      el.dataset.mode = mode;
      el.innerHTML = head + `<div id="camBody"></div>`;
      el.querySelector("#camSeg").onclick = (e) => {
        const b = e.target.closest("button");
        if (!b) return;
        if (b.dataset.m === "live" && !visionUp()) { toast("Vision isn't running — start the app with a camera", "err"); return; }
        S.camMode = b.dataset.m; store.set("camMode", S.camMode); renderCamera();
      };
      $("camBody").dataset.built = "";
    }
    if (mode === "live") renderLive(); else { stopLive(); renderSnapshot(); }
  }

  function renderLive() {
    const v = S.vision, body = $("camBody");
    if (body.dataset.built !== "live") {
      body.dataset.built = "live";
      body.innerHTML = `
        <div class="cam-frame live" id="liveWrap"><img id="liveImg" alt="Live view of the board"><div id="calibLayer"></div>
          <div class="calib-help" id="calibHelp" hidden></div></div>
        <div class="vstatus" id="vStatus"><i></i><b></b><span></span></div>
        <div class="row wrap">
          <button class="btn btn-sm" id="calibBtn">Calibrate corners</button>
          <button class="btn btn-sm" id="resyncBtn" title="Use the current board as the reference">Re-sync board</button>
          <label class="switch small" id="autoWrap" hidden><input type="checkbox" id="autoToggle"><span class="track"></span>
            <span class="switch-text">Virtual human plays White</span></label>
        </div>
        <div class="cam-meta"><span id="liveMeta"></span></div>`;
      $("calibBtn").onclick = () => startCalibration();
      $("resyncBtn").onclick = async () => { const r = await api("/vision/resync", {}); toast(r.data.message || "", r.ok ? "ok" : "err"); };
      $("autoToggle").onchange = (e) => api("/vision/sim", { autoplay: e.target.checked });
      $("liveImg").addEventListener("click", onCalibClick);
      startLive();
    }
    const [cls, label] = VSTATE[v.state] || ["", v.state];
    $("vStatus").className = "vstatus " + cls;
    $("vStatus").querySelector("b").textContent = label;
    $("vStatus").querySelector("span").textContent = v.message || "";
    if (v.frame && v.frame.w) $("liveWrap").style.aspectRatio = `${v.frame.w} / ${v.frame.h}`;
    $("autoWrap").hidden = !v.sim;
    if (v.sim) $("autoToggle").checked = !!v.sim.autoplay;
    const last = v.last ? ` · last seen ${v.last.san} ${ago(v.last.t * 1000)}` : "";
    $("liveMeta").textContent = `${v.camera} · ${v.fps} fps${last}${v.sim ? ` · ${v.sim.status}` : ""}`;
    if (!v.calibrated && !S.calib) startCalibration(true);
  }

  function startLive() {
    stopLive();
    const img = $("liveImg");
    const next = () => {
      if (S.tab !== "camera" || !visionUp() || !document.body.contains(img)) { S.liveTimer = null; return; }
      img.onload = img.onerror = () => { S.liveTimer = setTimeout(next, 70); };
      img.src = "/vision/frame.jpg?t=" + Date.now();
    };
    next();
  }
  function stopLive() { if (S.liveTimer) { clearTimeout(S.liveTimer); S.liveTimer = null; } }

  const CORNERS = ["a1", "h1", "h8", "a8"];
  const CORNER_HELP = {
    a1: "a1 — White's left corner (nearest the human, white rook side of the queen)",
    h1: "h1 — White's right corner (nearest the human)",
    h8: "h8 — far right corner (robot side)",
    a8: "a8 — far left corner (robot side)",
  };
  function startCalibration(auto) {
    if (S.calib) return;
    S.calib = [];
    if (!auto) toast("Click the 4 OUTER corners of the playing area, in order", "");
    paintCalib();
  }
  function paintCalib() {
    const layer = $("calibLayer"), help = $("calibHelp");
    if (!layer) return;
    if (!S.calib) { layer.innerHTML = ""; help.hidden = true; $("liveWrap").classList.remove("calibrating"); return; }
    $("liveWrap").classList.add("calibrating");
    const v = S.vision;
    layer.innerHTML = S.calib.map((p, i) =>
      `<span class="cdot" style="left:${(p[0] / v.frame.w) * 100}%;top:${(p[1] / v.frame.h) * 100}%">${CORNERS[i]}</span>`).join("");
    help.hidden = false;
    help.innerHTML = `<b>Calibrate ${S.calib.length + 1}/4:</b> click ${CORNER_HELP[CORNERS[S.calib.length]]}
      <button class="btn btn-sm" id="calibCancel">Cancel</button>`;
    $("calibCancel").onclick = (e) => { e.stopPropagation(); S.calib = null; paintCalib(); };
  }
  async function onCalibClick(e) {
    if (!S.calib || !S.vision || !S.vision.frame) return;
    const r = e.target.getBoundingClientRect();
    S.calib.push([((e.clientX - r.left) / r.width) * S.vision.frame.w, ((e.clientY - r.top) / r.height) * S.vision.frame.h]);
    if (S.calib.length < 4) { paintCalib(); return; }
    const corners = S.calib;
    S.calib = null;
    paintCalib();
    const res = await api("/vision/calibrate", { corners });
    toast(res.data.message || "Saved", res.ok ? "ok" : "err");
  }

  function renderSnapshot() {
    const c = S.camera, body = $("camBody");
    if (!c || !c.available) {
      S.camUrl = "";
      body.dataset.built = "empty";
      body.innerHTML = `<div class="empty"><h4>No wrist-camera frames yet</h4>
        <p>Start the receiver on this laptop:</p><code>python3 -m robochess.tm_camera_server</code>
        <p class="small muted" style="margin-top:10px">Then press Play on the TMflow project with the Vision node. Frames appear here automatically.</p></div>`;
      return;
    }
    if (body.dataset.built !== "snap" || S.camUrl !== c.url) {
      body.dataset.built = "snap";
      S.camUrl = c.url;
      body.innerHTML = `<div class="cam-frame"><img id="camImg" src="${esc(c.url)}" alt="Wrist camera view of the board"></div>
        <div class="cam-meta"><span id="camMeta"></span><a class="btn btn-sm" href="${esc(c.url)}" target="_blank" rel="noopener">Full size ↗</a></div>`;
      $("camImg").onclick = () => {
        const lb = document.createElement("div");
        lb.className = "lightbox";
        lb.innerHTML = `<img src="${esc(c.url)}" alt="">`;
        lb.onclick = () => lb.remove();
        document.body.appendChild(lb);
      };
    }
    const t = new Date(c.updated_ms);
    $("camMeta").textContent = `TM wrist camera · ${t.toLocaleTimeString()} · ${ago(c.updated_ms)} · ${(c.bytes / 1e6).toFixed(1)} MB`;
  }

  function onVision(v) {
    const was = visionUp();
    S.vision = v;
    if (v.up && v.last && v.last.t !== S.lastSeenT) {
      if (S.lastSeenT) toast(`Camera saw ${v.last.san}`, "ok");
      S.lastSeenT = v.last.t;
    }
    if (was !== visionUp()) { const el = $("camPanel"); el.dataset.mode = ""; }
    renderPills(); renderCamera(); renderRobotCard();
  }

  // ---------------------------------------------------------------- tabs
  function setTab(name) {
    S.tab = name;
    store.set("tab", name);
    document.querySelectorAll(".tab").forEach((t) => t.classList.toggle("active", t.dataset.tab === name));
    document.querySelectorAll(".tab-panel").forEach((p) => { p.hidden = p.dataset.panel !== name; });
    renderArm(); renderCamera(); renderLog(); renderMoves();
  }
  document.querySelector(".tabs").addEventListener("click", (e) => {
    const t = e.target.closest(".tab");
    if (t) setTab(t.dataset.tab);
  });

  // ---------------------------------------------------------------- buttons
  function confirmClick(btn, key, label, fn) {
    const restore = () => { btn.innerHTML = S.confirm[key].orig; btn.classList.remove("confirming"); delete S.confirm[key]; };
    if (S.confirm[key]) { clearTimeout(S.confirm[key].t); restore(); fn(); return; }
    S.confirm[key] = { orig: btn.innerHTML, t: setTimeout(restore, 3000) };
    btn.classList.add("confirming");
    btn.textContent = label;
  }
  async function newGame(force) {
    const g = G();
    const run = async () => {
      const r = await api("/api/new", { skill: +$("skill").value, human_color: $("sideSel").value });
      S.skillDirty = false;
      if (r.ok) toast(`New game · ${skillName(+$("skill").value)} (skill ${$("skill").value})`, "ok");
    };
    if (force || !g || !g.moves.length || g.phase === "game_over") return run();
    confirmClick($("newBtn"), "new", "Click again to abandon game", run);
  }
  $("sideSel").onchange = () => { S.sideDirty = true; };
  $("newBtn").onclick = () => { newGame(false); S.sideDirty = false; };
  $("skill").oninput = () => { S.skillDirty = true; renderControls(); };
  $("handBtn").onclick = async () => {
    if (!confirm("Only press OK once you have finished the move on the board yourself (every piece where it belongs). The arm will not move. The game then records the move and carries on.")) return;
    const r = await api("/api/handdone", {});
    toast(r.data.message || (r.ok ? "Done" : "Failed"), r.ok ? "ok" : "err");
  };
  $("pauseBtn").onclick = () => api("/api/pause", { paused: !(G() && G().paused) });
  $("doneBtn").onclick = async () => {
    S.scanning = true; $("doneBtn").disabled = true; $("doneBtn").textContent = "Looking…";
    const r = await api("/api/scan", {});
    S.scanning = false; $("doneBtn").textContent = "I've moved";
    toast(r.data.message || "", r.ok ? "ok" : "err");
    renderControls();
  };
  // ---- calibration screen ----
  const calState = { res: null };
  function calRender(res) {
    const li = (cls, t) => `<li class="${cls}">${t}</li>`;
    const b = res.board, rows = [];
    rows.push(li(b.shift_mm > 15 ? "warn" : "ok", `Board moved ${b.shift_mm.toFixed(1)} mm, rotated ${b.rot_deg.toFixed(1)}° since the last save`));
    rows.push(li(b.corners >= 30 ? "ok" : "warn", `${b.corners} grid corners found (fit error ${b.rms_px.toFixed(2)} px)`));
    rows.push(li(Math.abs(b.square_mm - 31.5) < 1 ? "ok" : "warn", `Square size ${b.square_mm.toFixed(2)} mm`));
    for (const k of ["graveyard", "reserve"]) {
      const p = res.plates[k];
      rows.push(p ? li(p.moved_mm > 6 ? "warn" : "ok", `${k} plate ${p.moved_mm > 6 ? `moved ${p.moved_mm.toFixed(0)} mm` : "in place"} (r ${p.r_mm.toFixed(0)} mm)`)
                  : li("warn", `${k} plate not found - the saved position is kept`));
    }
    $("calList").innerHTML = rows.join("");
    $("calImg").src = "/api/calibration.jpg?t=" + Date.now(); $("calImg").hidden = false;
  }
  async function calRun(apply) {
    $("calMsg").className = "small"; $("calMsg").textContent = apply ? "Saving…" : "Photographing the table…";
    $("calCheck").disabled = $("calSave").disabled = true;
    const r = await api("/api/calibrate", { apply });
    $("calCheck").disabled = false;
    $("calMsg").textContent = r.data.message || "";
    $("calMsg").className = "small" + (r.ok ? "" : " err");
    if (r.data.result && r.data.result.board) { calState.res = r.data.result; calRender(r.data.result); }
    $("calSave").disabled = !(r.ok && !apply);
    if (r.ok && apply) toast("Calibration saved", "ok");
  }
  $("voiceBtn").onclick = async () => {
    const on = !(G() && G().voice && G().voice.on);
    const r = await api("/api/voice", { on });
    if (!r.ok) toast(r.data.message || "Voice mode failed", "err");
  };
  $("calBtn").onclick = () => { $("calDlg").showModal(); $("calList").innerHTML = ""; $("calImg").hidden = true; $("calSave").disabled = true; calRun(false); };
  $("calCheck").onclick = () => calRun(false);
  $("calSave").onclick = () => calRun(true);
  $("calClose").onclick = () => $("calDlg").close();
  $("hintBtn").onclick = async () => {
    const r = await api("/api/hint", {});
    toast(r.data.message || "No hint", r.ok ? "ok" : "err");
  };
  $("undoBtn").onclick = async () => {
    const r = await api("/api/undo", {});
    toast(r.data.message || "", r.ok ? "ok" : "err");
  };
  $("resignBtn").onclick = () => confirmClick($("resignBtn"), "resign", "Click again to resign", () => api("/api/resign", {}));
  $("flipBtn").onclick = () => { S.flipped = !S.flipped; store.set("flipped", S.flipped); buildBoard(); renderBoard(); renderEval(); };
  $("copyPgn").onclick = async () => {
    try {
      const txt = await (await fetch("/api/pgn")).text();
      await navigator.clipboard.writeText(txt);
      toast("PGN copied to clipboard", "ok");
    } catch { toast("Couldn't copy — use Download instead", "err"); }
  };

  // keyboard
  document.addEventListener("keydown", (e) => {
    const t = e.target;
    const typing = !!(t && typeof t.matches === "function" && t.matches("input, textarea"));
    if (e.key === "Escape") { $("promo").hidden = true; S.selected = null; document.querySelector(".lightbox")?.remove(); renderBoard(); if (typing) e.target.blur(); return; }
    if (typing || e.ctrlKey || e.metaKey || e.altKey) return;
    const k = e.key;
    if (k === "ArrowLeft") { setView(cur() - 1); e.preventDefault(); }
    else if (k === "ArrowRight") { setView(cur() + 1); e.preventDefault(); }
    else if (k === "Home") setView(0);
    else if (k === "End") setView(null);
    else if (k === "f") $("flipBtn").click();
    else if (k === "h") $("hintBtn").click();
    else if (k === "u") $("undoBtn").click();
    else if (k === "s") $("soundBtn").click();
    else if (k === "/" || k === "Enter") { $("moveInput").focus(); e.preventDefault(); }
  });

  // ---------------------------------------------------------------- loading screen
  const LOADER = { start: performance.now(), done: false, minMs: 1400, hold: false, status: "" };
  function setStatus(text) {
    if (text === LOADER.status) return;
    LOADER.status = text;
    const el = $("ldStatus");
    el.classList.add("swap");
    setTimeout(() => { el.textContent = text; el.classList.remove("swap"); }, 180);
  }
  function finishLoader() {
    LOADER.done = true;
    $("loader").classList.add("ready");
    $("ldFill").style.width = "100%";
    setTimeout(() => $("loader").classList.add("done"), 350);
    setTimeout(() => { $("loader").remove(); document.documentElement.classList.remove("loading"); }, 1000);
  }
  function renderLoader() {
    if (LOADER.done) return;
    const be = S.backend, g = S.game, v = S.vision;
    const engineOk = !!(S.esUp && be && be.up && g);
    const voice = g ? (g.tts ? "ok" : "off") : "";
    const vision = v ? (v.up ? "ok" : engineOk ? "off" : "") : "";
    const set = (k, cls) => { $("ldParts").querySelector(`[data-k="${k}"]`).className = cls; };
    set("engine", engineOk ? "ok" : "");
    set("voice", voice);
    set("vision", vision);
    // progress: app link, engine, voice, camera ("off" counts as settled: not every setup has a camera)
    const settled = [S.esUp, engineOk, voice !== "", vision !== ""].filter(Boolean).length;
    $("ldFill").style.width = `${Math.max(6, settled * 25 - (settled < 4 ? 6 : 0))}%`;
    setStatus(!S.esUp ? "Connecting"
      : !engineOk ? (be && be.detail === "starting" ? "Starting the chess engine" : "Waiting for the game server")
      : "Ready");
    const elapsed = performance.now() - LOADER.start;
    if (engineOk && !LOADER.hold) {
      if (elapsed < LOADER.minMs) { setTimeout(renderLoader, LOADER.minMs - elapsed + 20); return; }
      finishLoader();
    } else if (!LOADER.hold && elapsed > 8000 && !engineOk) {
      finishLoader();   // don't trap the user behind the start screen if the server is down
    }
  }

  // ---------------------------------------------------------------- your-move splash
  let splashTimer = null;
  const SPLASH_DEMO = new URLSearchParams(location.search).get("splash") === "demo";
  function showTurnSplash(g) {
    const n = g.moves.length;
    if (!n) return;
    const uci = g.uci_moves[n - 1];
    const piece = cleanSquares(g.squares)[uci.slice(2, 4)] || "p";
    const check = g.in_check;
    $("tsKicker").textContent = "Robot played";
    $("tsMove").innerHTML = pieceSVG(piece) + `<span>${esc(g.moves[n - 1])}</span>`;
    $("tsTitle").textContent = check ? "Check! Your move" : "Your move";
    const sp = $("turnSplash");
    sp.classList.toggle("check", check);
    sp.hidden = false;
    const card = sp.querySelector(".ts-card");
    card.style.animation = "none"; card.getBoundingClientRect(); card.style.animation = "";   // restart animation
    const bw = $("boardWrap");
    bw.classList.remove("your-turn", "check"); bw.getBoundingClientRect();
    bw.classList.add("your-turn"); bw.classList.toggle("check", check);
    clearTimeout(splashTimer);
    if (SPLASH_DEMO) return;
    splashTimer = setTimeout(() => { sp.hidden = true; bw.classList.remove("your-turn", "check"); }, 2200);
  }

  // ---------------------------------------------------------------- incoming data
  function onGame(g) {
    const prevPhase = S.game ? S.game.phase : null;
    const sameGame = S.lastGameId === g.game_id;
    if (S.lastGameId !== g.game_id) {
      S.viewPly = null; S.selected = null; S.lastSaid = g.robot_say; S.lastMoveCount = g.moves.length;
      if (S.lastGameId !== null) S.dismissedOver = null;
      S.lastGameId = g.game_id;
      const wantFlip = g.human_color === "black";            // your pieces at the bottom, whichever side you play
      if (S.flipped !== wantFlip) { S.flipped = wantFlip; store.set("flipped", wantFlip); buildBoard(); renderBoard(); renderEval(); }
    }
    S.game = g;
    $("humanTag").textContent = g.human_color === "black" ? "Black" : "White";
    $("humanTag").className = "tag " + (g.human_color === "black" ? "tag-black" : "tag-white");
    $("robotTag").textContent = g.human_color === "black" ? "White" : "Black";
    $("robotTag").className = "tag " + (g.human_color === "black" ? "tag-white" : "tag-black");
    if (document.activeElement !== $("sideSel") && !S.sideDirty) $("sideSel").value = g.human_color || "white";
    if (S.viewPly !== null && S.viewPly > g.moves.length) S.viewPly = null;
    if (SPLASH_DEMO && !S.splashShown && g.moves.length) { S.splashShown = true; setTimeout(() => showTurnSplash(S.game), 50); }
    if (sameGame && prevPhase && prevPhase !== "human_turn" && g.phase === "human_turn"
        && g.moves.length && g.moves.length % 2 === (humanWhite() ? 0 : 1) && live()) showTurnSplash(g);

    // sounds + speech for new moves
    if (g.moves.length > S.lastMoveCount) {
      const last = g.moves[g.moves.length - 1];
      sfx(g.phase === "game_over" ? "end" : last.includes("+") ? "check" : last.includes("x") ? "capture" : "move");
    }
    S.lastMoveCount = g.moves.length;
    if (g.robot_say && g.robot_say !== S.lastSaid && g.action_index >= g.actions.length) {
      if ($("speakToggle").checked && !g.voice_local) speak(g.robot_say);   // with the real arm the server speaks
      S.lastSaid = g.robot_say;
    }
    if (S.selected && !legalFrom(S.selected).length) S.selected = null;
    renderAll();
  }
  function renderAll(withBoard = true) {
    renderLoader();
    if (withBoard) renderBoard();
    renderCaptures(); renderEval(); renderRobotCard(); renderMoves(); renderLog();
    renderControls(); renderOverlays(); renderPills();
  }

  function connect() {
    const es = new EventSource("/events");
    es.onopen = () => { S.esUp = true; renderAll(); };
    es.onerror = () => { S.esUp = false; renderAll(); };
    es.addEventListener("game", (e) => onGame(JSON.parse(e.data)));
    es.addEventListener("backend", (e) => { S.backend = JSON.parse(e.data); renderAll(); });
    es.addEventListener("robot", (e) => { S.robot = JSON.parse(e.data); renderPills(); renderArm(); });
    es.addEventListener("camera", (e) => { S.camera = JSON.parse(e.data); renderPills(); renderCamera(); });
    es.addEventListener("vision", (e) => { onVision(JSON.parse(e.data)); renderLoader(); });
  }

  window.__robochess = S;   // read-only debugging hook (used by the UI self-check)

  // ---------------------------------------------------------------- boot
  // URL overrides, e.g. /?theme=light&tab=arm (handy for links and screenshots)
  const qs = new URLSearchParams(location.search);
  if (qs.get("theme") === "light" || qs.get("theme") === "dark") applyTheme(qs.get("theme"));
  if (["moves", "arm", "camera", "log"].includes(qs.get("tab"))) S.tab = qs.get("tab");
  if (qs.get("static") === "1") document.documentElement.classList.add("static");
  if (qs.get("loader") === "hold") LOADER.hold = true;            // keep the loading screen up (design/screenshots)
  if (qs.get("loader") === "skip") LOADER.minMs = 0;
  buildBoard();
  setTab(S.tab);
  renderAll();
  connect();
  setInterval(() => { renderPills(); renderCamera(); }, 1000);
})();
