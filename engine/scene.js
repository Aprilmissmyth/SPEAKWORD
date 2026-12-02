"use strict";
// Story mode (《误会镇长》, see docs/story.md): people speak the target language, the player swipes a reply,
// three town meters move, a cat only the player can see explains less and less and teases bad choices.
// When a meter runs out (or over), or the day ends, the loop starts again from the town square.
// Data: window.SCENES from <lang>/data/scenes.json. Uses window.SPEAKWORD from app.js.
(function () {
  const D = window.SCENES, API = window.SPEAKWORD;
  if (!D || !API) return;
  const L = API.lang, esc = API.esc, ATTR = ' lang="' + L.code + '"';
  const $ = (id) => document.getElementById(id);
  const CARD = Object.fromEntries(D.cards.map((c) => [c.id, c]));
  const CJK = /[　-〿一-鿿＀-￯]/;
  const WORD = /[A-Za-zÄÖÜäöüß]+/g;
  const HESITATE_MS = 15000, SAME_SIDE = 4, REPLAYS = 3;
  const SWIPE_PX = 80, HOT_PX = 24;
  const reduceMotion = !!(window.matchMedia && matchMedia("(prefers-reduced-motion: reduce)").matches);
  const shuffle = (a) => { for (let i = a.length - 1; i > 0; i--) { const j = Math.floor(Math.random() * (i + 1)); [a[i], a[j]] = [a[j], a[i]]; } return a; };
  const tl = (text) => (CJK.test(text) ? esc(text) : "<span" + ATTR + ">" + esc(text) + "</span>");

  /* ------------------------------------------------------------ what survives the loop */
  const STORE = L.storageKey + ":story";
  const blank = () => ({ version: 1, gender: null, loops: 0, inLoop: false, endings: [], shown: [], visits: {}, taught: [], keep: [] });
  function load() {
    try {
      const p = JSON.parse(localStorage.getItem(STORE));
      if (p && p.version === 1) return Object.assign(blank(), p);
    } catch (e) { /* storage unavailable */ }
    return blank();
  }
  const save = () => { try { localStorage.setItem(STORE, JSON.stringify(G)); } catch (e) { /* ignore */ } };
  let G = load();
  const addOnce = (list, x) => { if (!list.includes(x)) list.push(x); };

  // "{der neue Bürgermeister|die neue Bürgermeisterin}": male form first.
  const g = (text) => (text == null ? text : String(text).replace(/\{([^{}|]*)\|([^{}|]*)\}/g, (_, m, f) => (G.gender === "f" ? f : m)));

  /* ------------------------------------------------------------ hints */
  const TABLE = {};
  for (const w of API.words) {
    if (!(w.word in TABLE)) TABLE[w.word] = { zh: w.zh, id: w.id };
    if (w.plural && !(w.plural in TABLE)) TABLE[w.plural] = { zh: w.zh + "（复数）", id: w.id };
  }
  // Same order as tools/build.py checks: card gloss, story glossary, word list, plurals.
  function gloss(token, card) {
    for (const key of [token, token.toLowerCase()]) {
      for (const src of [card.gloss || {}, D.glossary || {}]) {
        if (key in src) return { zh: src[key], id: TABLE[key] ? TABLE[key].id : TABLE[token] ? TABLE[token].id : null };
      }
    }
    return TABLE[token] || TABLE[token.toLowerCase()] || TABLE[token.charAt(0).toUpperCase() + token.slice(1)] || null;
  }

  /* ------------------------------------------------------------ audio: each speaker gets the voice of their sex */
  const audio = new Audio();
  const voiceIds = (L.voices || []).map((v) => v.id);
  const voiceFor = (sex) => { const v = D.voices && D.voices[sex]; return voiceIds.includes(v) ? v : voiceIds[0] || ""; };
  const clipUrl = (text, sex) => "audio/" + (voiceFor(sex) ? voiceFor(sex) + "/" : "") + "s-" + API.slugify(text) + ".mp3";
  // Plays [text, sex] pairs one after another; Chinese-only texts have no clip and are skipped.
  function playSeq(list) {
    const queue = list.filter(([t]) => t && !CJK.test(t));
    audio.onended = null;
    try { audio.pause(); } catch (e) { /* ignore */ }
    const next = () => {
      const item = queue.shift();
      if (!item) { audio.onended = null; return; }
      audio.onended = next;
      try { audio.src = clipUrl(item[0], item[1]); const p = audio.play(); if (p && p.catch) p.catch(() => {}); } catch (e) { /* ignore */ }
    };
    next();
  }
  const spoken = (c) => (c.line ? g(c.say || (CJK.test(c.line) ? "" : c.line)) : "");
  const speakLine = () => playSeq([[spoken(cur.c), cur.c.sex]]);

  /* ------------------------------------------------------------ a loop */
  let S = null;    // this loop
  let cur = null;  // this card
  let hesitate = 0;

  function startLoop() {
    const fled = G.inLoop;
    G.loops++;
    G.inLoop = true;
    save();
    // Later loops draw from a pool; cards not seen yet come first, so each loop brings new people.
    const pool = shuffle(D.loop.shuffle.slice()).sort((a, b) => G.shown.includes(a) - G.shown.includes(b));
    const middle = shuffle(D.loop.draw ? pool.slice(0, D.loop.draw) : pool);
    let queue = G.loops === 1 ? D.firstLoop.slice() : D.loop.head.concat(middle, D.loop.tail);
    if (G.gender) queue = queue.filter((id) => id !== "gender");
    else if (!queue.includes("gender")) queue.splice(1, 0, "gender");
    const meters = {};
    for (const m of D.meters) meters[m.id] = D.start[m.id];
    S = { loop: G.loops, queue, i: 0, meters, patience: D.start.patience, air: 0, flags: {}, log: [], asked: new Map(),
      oops: 0, dirs: [], meta: {}, fled, pendingEnd: null };
    API.show("scene");
    $("sceneEnd").hidden = true;
    $("sceneStage").hidden = false;
    $("sceneLoop").textContent = "第 " + S.loop + " 轮";
    renderMeters({});
    nextCard();
  }

  function nextCard() {
    clearTimeout(hesitate);
    const id = S.queue[S.i];
    if (!id) return showEnding("survived");
    const base = CARD[id];
    // A card met before plays a later version: "visits" lists them for the 2nd, 3rd ... meeting (the last one
    // repeats); "again" is the short form for a single one. The first-time guide line is never repeated.
    const met = (G.visits && G.visits[id]) || (G.shown.includes(id) ? 1 : 0);
    const later = base.visits || (base.again ? [base.again] : []);
    const v = met && later.length ? later[Math.min(met, later.length) - 1] : null;
    const c = v ? Object.assign({}, base, v) : base;
    let guide = met ? (v && v.guide) || "" : base.guide || "";
    if (id === "wake" && S.fled && D.meta.fled) guide = D.meta.fled;
    if (S.patience <= 0) guide = "";
    addOnce(G.shown, id);
    G.visits[id] = met + 1;
    save();
    const sides = {};
    if (c.choices && c.choices.length === 2) {
      const flip = Math.random() < 0.5;
      sides.left = flip ? 1 : 0;
      sides.right = flip ? 0 : 1;
    }
    cur = { id, c, phase: "ask", sides, replays: 0, asked: new Set(), guide };
    S.log.push({ c, chosen: null });
    render();
    if (API.autoplay()) speakLine();
    if (c.line && c.choices) hesitate = setTimeout(onHesitate, HESITATE_MS);
  }

  function onHesitate() {
    if (!cur || cur.phase !== "ask" || S.meta.hesitate || S.patience <= 0) return;
    S.meta.hesitate = true;
    showGuide(esc(D.meta.hesitate));
  }

  function choose(dir) {
    const idx = cur.sides[dir];
    if (idx == null) return resetCard(true);
    clearTimeout(hesitate);
    const ch = cur.c.choices[idx];
    const away = S.patience <= 0;
    cur.phase = "result";
    cur.chosen = ch;
    cur.dir = dir;
    S.log[S.log.length - 1].chosen = ch;
    const deltas = {};
    for (const [k, v] of Object.entries(ch.fx || {})) {
      if (k === "patience") S.patience = Math.max(0, Math.min(D.patienceMax, S.patience + v));
      else S.meters[k] += v;
      deltas[k] = v;
    }
    const set = ch.set || {};
    if (set.gender) G.gender = set.gender;
    if (set.flag) S.flags[set.flag] = true;
    if (set.air) S.air += set.air;
    if (set.keep) addOnce(G.keep, set.keep);
    if (ch.oops) S.oops++;
    // What the cat says: the choice's own line (teaching lines only once ever), then any meta remark.
    const key = cur.id + ":" + idx;
    let say = ch.guide && !(ch.teach && G.taught.includes(key)) ? esc(g(ch.guide)) : "";
    if (ch.teach) addOnce(G.taught, key);
    if (away && S.patience > 0) say = esc(D.meta.back) + (say ? "<br>" + say : "");
    else if (away) say = "";
    else if (S.patience <= 0) say = (say ? say + "<br>" : "") + esc(D.meta.patienceGone);
    if (!CJK.test(ch.text)) {
      S.dirs.push(dir);
      const last = S.dirs.slice(-SAME_SIDE);
      if (!S.meta.sameSide && last.length === SAME_SIDE && last.every((d) => d === dir) && S.patience > 0) {
        S.meta.sameSide = true;
        say = (say ? say + "<br>" : "") + esc(D.meta.sameSide.replace("{n}", SAME_SIDE));
      }
    }
    cur.guide = say;
    save();
    S.pendingEnd = endingNow();
    render();
    renderMeters(deltas);
    $("sceneLive").textContent = (cur.c.zh ? cur.c.zh + " " : "") + "你说：" + (ch.zh || ch.text);
    if (API.autoplay()) playSeq([[ch.text, G.gender || "m"], [ch.reply && ch.reply.text, cur.c.sex]]);
  }

  function endingNow() {
    const find = (f) => (D.endings.find(f) || {}).id;
    if (S.flags.poison) return find((e) => e.flag === "poison");
    if (S.air >= D.airLimit) return find((e) => e.flag === "air");
    for (const m of D.meters) {
      if (S.meters[m.id] <= 0) return find((e) => e.meter === m.id && e.side === "low");
      if (S.meters[m.id] >= D.max) return find((e) => e.meter === m.id && e.side === "high");
    }
    return null;
  }

  function advance(dir) {
    if (!cur || cur.leaving) return;
    if (cur.phase === "ending") return showDebrief();
    if (cur.phase === "ask" && cur.c.choices) return;
    cur.leaving = true;
    const go = () => {
      if (cur.phase === "ask" && cur.c.end) return showEnding(cur.c.end);
      if (S.pendingEnd) return showEnding(S.pendingEnd);
      if (cur.chosen && cur.chosen.next) S.queue.splice(S.i + 1, 0, cur.chosen.next);
      S.i++;
      nextCard();
    };
    if (reduceMotion) return go();
    const el = $("sceneCard"), d = dir === "left" ? -1 : 1;
    el.style.transition = "transform .22s ease-in, opacity .22s ease-in";
    el.style.transform = "translate(" + d * 140 + "%, 0) rotate(" + d * 18 + "deg)";
    el.style.opacity = "0";
    setTimeout(go, 220);
  }

  function showEnding(id) {
    clearTimeout(hesitate);
    const e = D.endings.find((x) => x.id === id);
    addOnce(G.endings, id);
    S.ending = e;
    G.inLoop = false;
    save();
    cur = { id: "ending", c: {}, phase: "ending", ending: e, guide: "" };
    render();
  }

  /* ------------------------------------------------------------ rendering */
  function lineHtml(text, card, clickable) {
    // Target-language words can be tapped for a hint; Chinese parts stay plain.
    let h = "", last = 0;
    text.replace(WORD, (m, at) => {
      h += esc(text.slice(last, at));
      h += clickable
        ? "<span" + ATTR + ' class="hw' + (cur.asked.has(m) ? " asked" : "") + '" role="button" tabindex="0" data-w="' + esc(m) + '">' + esc(m) + "</span>"
        : "<span" + ATTR + ">" + esc(m) + "</span>";
      last = at + m.length;
      return m;
    });
    return h + esc(text.slice(last));
  }
  const whoHtml = (c) => (c.who ? '<p class="who"><span' + ATTR + ">" + esc(c.who) + "</span> · " + esc(c.whoZh || "") + "</p>" : "");
  const arrows = (v) => (v > 0 ? "↑" : "↓").repeat(Math.min(3, Math.abs(v)));

  function render() {
    const el = $("sceneCard"), c = cur.c;
    el.style.transition = "none";
    el.style.transform = "";
    el.style.opacity = "";
    void el.offsetWidth;
    el.style.transition = "";
    el.className = "card story" + (cur.phase === "ending" ? " ending" : "");
    let h = "";
    if (cur.phase === "ending") {
      const e = cur.ending;
      h = '<span class="badge">结局 · ' + G.endings.length + " / " + D.endings.length + '</span><h2 class="endtitle">' + esc(e.title) +
        '</h2><p class="endtext">' + esc(e.text) + '</p><button class="primary" data-act="next">看看这一轮</button>';
    } else if (cur.phase === "ask") {
      if (c.scene) h += '<p class="narr">【' + esc(c.scene) + "】</p>";
      h += whoHtml(c);
      if (c.line) h += '<p class="line">' + lineHtml(g(c.line), c, true) + "</p>";
      if (spoken(c)) h += '<button class="replay" data-act="replay">再听一遍</button>';
      if (!c.choices) h += '<button class="primary" data-act="next">继续</button>';
    } else {
      const ch = cur.chosen;
      if (!c.line && c.scene) h += '<p class="narr">【' + esc(c.scene) + "】</p>";
      h += whoHtml(c);
      if (c.line) h += '<p class="line small">' + lineHtml(g(c.line), c, false) + '</p><p class="zh">' + esc(g(c.zh)) + "</p>";
      if (!CJK.test(ch.text)) {
        h += '<div class="turn"><span class="tag">你</span><p class="line small">' + tl(g(ch.text)) + '</p><p class="zh">' + esc(g(ch.zh || "")) + "</p></div>";
      }
      if (ch.reply) {
        h += '<div class="turn"><span class="tag"><span' + ATTR + ">" + esc(c.who) + '</span></span><p class="line small">' + tl(g(ch.reply.text)) +
          '</p><p class="zh">' + esc(g(ch.reply.zh)) + "</p></div>";
      }
      if (ch.after) h += '<p class="narr">【' + esc(g(ch.after)) + "】</p>";
      const fx = Object.entries(ch.fx || {}).filter(([k]) => k !== "patience");
      if (fx.length) h += '<p class="fx">' + fx.map(([k, v]) => esc(meterLabel(k)) + ' <b class="' + (v > 0 ? "up" : "down") + '">' + arrows(v) + "</b>").join("　") + "</p>";
      if (spoken(c) || !CJK.test(ch.text)) h += '<button class="replay" data-act="replay">再听一遍</button>';
      h += '<button class="primary" data-act="next">继续</button>';
    }
    el.innerHTML = h;
    el.scrollTop = 0;
    showGuide(cur.guide);
    renderTargets();
  }
  const meterLabel = (id) => (D.meters.find((m) => m.id === id) || {}).label || id;

  function showGuide(html) {
    const box = $("guide");
    box.hidden = !html;
    if (html) box.innerHTML = '<span class="cat" aria-hidden="true">' + esc(D.guide.avatar) + '</span><p><b>' + esc(D.guide.name) + "：</b>" + g(html) + "</p>";
  }

  function renderTargets() {
    const asking = cur.phase === "ask" && !!cur.c.choices;
    for (const [dir, id] of [["left", "sLeft"], ["right", "sRight"]]) {
      const b = $(id), ch = asking ? cur.c.choices[cur.sides[dir]] : null;
      b.disabled = !ch;
      b.classList.toggle("off", !ch);
      b.classList.remove("hot");
      const arrow = dir === "left" ? "← " : "", tail = dir === "right" ? " →" : "";
      b.innerHTML = ch ? arrow + tl(g(ch.text)) + tail + (ch.note ? '<small class="gloss">' + esc(ch.note) + "</small>" : "") : "&nbsp;";
    }
    $("sceneStage").classList.toggle("free", !asking);
    $("sceneHint").textContent = asking ? (cur.c.line ? "点一下看不懂的词，可以问嘀咕（会扣它的耐心）" : "") :
      cur.phase === "ending" ? "" : "划走卡片，或点「继续」";
  }

  function renderMeters(deltas) {
    const bar = (label, v, max, d, cls) => {
      const warn = v <= 2 || v >= max - 2;
      return '<div class="meter' + (warn && cls !== "cat" ? " warn" : "") + (cls ? " " + cls : "") + '" title="' + esc(label) + '"><span>' + esc(label) +
        (d ? '<em class="' + (d > 0 ? "up" : "down") + '">' + (d > 0 ? "↑" : "↓") + "</em>" : "") +
        '</span><i style="--v:' + Math.max(0, Math.min(1, v / max)) + '"></i></div>';
    };
    $("meters").innerHTML = D.meters.map((m) => bar(m.label, S.meters[m.id], D.max, deltas[m.id])).join("") +
      bar(D.guide.avatar + " 耐心", S.patience, D.patienceMax, deltas.patience, "cat");
  }

  /* ------------------------------------------------------------ the cat explains a word */
  function askWord(word) {
    if (!cur || cur.phase === "ending") return;
    const gl = gloss(word, cur.c);
    const text = "<b" + ATTR + ">" + esc(word) + "</b>：" + esc(gl ? gl.zh : "？");
    if (cur.phase !== "ask" || cur.asked.has(word)) return showGuide(text);
    if (S.patience <= 0) return showGuide(esc(D.meta.away));
    S.patience--;
    cur.asked.add(word);
    if (!S.asked.has(word)) S.asked.set(word, gl);
    renderMeters({ patience: -1 });
    const tag = $("sceneCard").querySelectorAll('.hw[data-w="' + CSS.escape(word) + '"]');
    tag.forEach((t) => t.classList.add("asked"));
    showGuide(text + (S.patience <= 0 ? "<br>" + esc(D.meta.patienceGone) : ""));
  }

  /* ------------------------------------------------------------ the end of a loop */
  function showDebrief() {
    audio.pause();
    cur = null;
    $("sceneStage").hidden = true;
    const box = $("sceneEnd");
    const e = S.ending || {};
    const asked = [...S.asked.entries()];
    const ids = asked.map(([, gl]) => gl && gl.id).filter(Boolean);
    const queued = API.reviewSoon([...new Set(ids)]);
    const stat = (label, value) => '<div class="stat"><b>' + esc(value) + "</b><span>" + esc(label) + "</span></div>";
    const play = (text, sex) => (text && !CJK.test(text) ? '<button class="play" data-say="' + esc(text) + '" data-sex="' + esc(sex || "") + '" aria-label="播放">▶</button>' : '<span class="play-gap"></span>');
    let h = '<h2 class="title">结局：' + esc(e.title || "") + '</h2><p class="endtext">' + esc(e.text || "") + "</p>";
    h += '<div class="stats four">' + stat("第几轮", S.loop) + stat("问了嘀咕", S.asked.size + " 个词") + stat("误会", S.oops + " 次") +
      stat("结局图鉴", G.endings.length + " / " + D.endings.length) + "</div>";
    if (asked.length) {
      h += "<h3>你问过的词</h3><ul class=\"words\">" + asked.map(([w, gl]) => "<li><span" + ATTR + ' class="de">' + esc(w) + '</span><span class="zh">' +
        esc(gl ? gl.zh : "") + "</span></li>").join("") + "</ul>";
      if (queued) h += '<p class="sub">其中 ' + queued + " 个词在你的词表里，已经排进每日练习，很快会再考你。</p>";
    }
    h += "<h3>这一轮的对话</h3><ul class=\"words talk\">";
    for (const { c, chosen } of S.log) {
      if (c.line) h += "<li>" + play(spoken(c), c.sex) + '<div><p class="line small">' + lineHtml(g(c.line), c, false) + '</p><p class="sub">' + esc(g(c.zh)) + "</p></div></li>";
      if (chosen && !CJK.test(chosen.text)) {
        h += '<li class="mine">' + play(g(chosen.text), G.gender || "m") + '<div><p class="line small">' + tl(g(chosen.text)) + '</p><p class="sub">你：' +
          esc(g(chosen.zh || "")) + (chosen.oops ? ' <b class="oops">误会</b>' : "") + "</p></div></li>";
      }
      if (chosen && chosen.reply) h += "<li>" + play(g(chosen.reply.text), c.sex) + '<div><p class="line small">' + tl(g(chosen.reply.text)) + '</p><p class="sub">' + esc(g(chosen.reply.zh)) + "</p></div></li>";
    }
    h += "</ul><h3>结局图鉴</h3><ul class=\"gallery\">" + D.endings.map((x) => G.endings.includes(x.id)
      ? "<li>" + esc(x.title) + "</li>" : '<li class="locked">？？？</li>').join("") + "</ul>";
    h += '<div class="actions"><button class="primary big" data-act="again">醒来（第 ' + (G.loops + 1) + ' 轮）</button>' +
      '<button class="big" data-act="home">返回首页</button></div>';
    box.innerHTML = h;
    box.hidden = false;
    window.scrollTo(0, 0);
  }

  /* ------------------------------------------------------------ home */
  function renderEntry() {
    const box = $("sceneEntry");
    if (!box) return;
    box.innerHTML = '<section class="story-entry"><div class="story-card"><span class="story-icon" aria-hidden="true">' +
      esc((D.guide && D.guide.avatar) || "📖") + '</span><div class="story-text"><small>情景故事</small><b>《' + esc(D.title) + '》</b><p class="sub">' +
      esc(D.intro) + '</p><p class="sub">' + (G.loops ? "已经醒来 " + G.loops + " 次 · 结局 " + G.endings.length + " / " + D.endings.length : "还没去过") +
      '</p></div><button class="primary big" data-act="story">' + (G.loops ? "回到小镇" : "开始") + "</button></div></section>";
  }

  /* ------------------------------------------------------------ input */
  const cardEl = $("sceneCard");
  let drag = null;
  function resetCard(animated) {
    cardEl.style.transition = animated ? "" : "none";
    cardEl.style.transform = "";
    cardEl.style.opacity = "";
  }
  const dirOf = (dx, limit) => (dx > limit ? "right" : dx < -limit ? "left" : null);
  const hot = (dir) => { $("sLeft").classList.toggle("hot", dir === "left"); $("sRight").classList.toggle("hot", dir === "right"); };
  function commit(dir) {
    if (!cur || cur.leaving) return;
    if (cur.phase === "ask" && cur.c.choices) return choose(dir);
    advance(dir);
  }
  cardEl.addEventListener("pointerdown", (e) => {
    if (!cur || cur.leaving || e.target.closest("button, .hw")) return;
    drag = { x: e.clientX, y: e.clientY, id: e.pointerId, dx: 0, moved: false };
    try { cardEl.setPointerCapture(e.pointerId); } catch (err) { /* ignore */ }
    cardEl.style.transition = "none";
  });
  cardEl.addEventListener("pointermove", (e) => {
    if (!drag || e.pointerId !== drag.id) return;
    drag.dx = e.clientX - drag.x;
    if (Math.abs(drag.dx) > 6) drag.moved = true;
    cardEl.style.transform = "translate(" + drag.dx + "px, 0) rotate(" + drag.dx / 18 + "deg)";
    if (cur.phase === "ask") hot(dirOf(drag.dx, HOT_PX));
  });
  function endDrag(e, cancelled) {
    if (!drag || e.pointerId !== drag.id) return;
    const d = drag;
    drag = null;
    hot(null);
    cardEl.style.transition = "";
    const dir = cancelled || !d.moved ? null : dirOf(d.dx, SWIPE_PX);
    if (dir) commit(dir); else resetCard(true);
  }
  cardEl.addEventListener("pointerup", (e) => endDrag(e, false));
  cardEl.addEventListener("pointercancel", (e) => endDrag(e, true));

  function replay() {
    if (!cur) return;
    cur.replays++;
    if (cur.phase === "ask") speakLine();
    else playSeq([[spoken(cur.c), cur.c.sex], [cur.chosen.text, G.gender || "m"], [cur.chosen.reply && cur.chosen.reply.text, cur.c.sex]]);
    if (cur.replays >= REPLAYS && !S.meta.replay && S.patience > 0) {
      S.meta.replay = true;
      showGuide(esc(D.meta.replay.replace("{n}", cur.replays)));
    }
  }
  cardEl.addEventListener("click", (e) => {
    const w = e.target.closest(".hw");
    if (w) return askWord(w.dataset.w);
    const b = e.target.closest("button[data-act]");
    if (!b || !cur) return;
    if (b.dataset.act === "replay") replay();
    else if (b.dataset.act === "next") advance(cur.dir);
  });
  cardEl.addEventListener("keydown", (e) => {
    const w = e.target.closest(".hw");
    if (w && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); askWord(w.dataset.w); }
  });
  for (const id of ["sLeft", "sRight"]) $(id).addEventListener("click", (e) => commit(e.currentTarget.dataset.dir));
  document.addEventListener("keydown", (e) => {
    if ($("scene").hidden || $("sceneStage").hidden || !cur) return;
    const tag = e.target.tagName;
    if (tag === "INPUT" || tag === "SELECT" || tag === "TEXTAREA" || e.target.closest(".hw")) return;
    const dir = { ArrowLeft: "left", ArrowRight: "right" }[e.key];
    if (dir) { e.preventDefault(); commit(dir); return; }
    if (tag === "BUTTON" && (e.key === " " || e.key === "Enter")) return;
    if (e.key === " ") { e.preventDefault(); replay(); }
    else if (e.key === "Enter" && !(cur.phase === "ask" && cur.c.choices)) { e.preventDefault(); advance(cur.dir); }
  });
  document.addEventListener("click", (e) => {
    const s = e.target.closest("[data-say]");
    if (s) return playSeq([[s.dataset.say, s.dataset.sex]]);
    const b = e.target.closest("[data-act]");
    if (!b || b.closest("#sceneCard")) return;
    if (b.dataset.act === "story" || b.dataset.act === "again") startLoop();
    else if (b.dataset.act === "home") API.toHome();
  });
  $("sceneQuit").addEventListener("click", () => {
    clearTimeout(hesitate);
    audio.pause();
    cur = null;
    API.toHome();
  });

  API.onHome = renderEntry;
  renderEntry();
})();
