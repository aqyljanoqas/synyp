// «Сынып» пультінің сабақ құралдары: қол көтеру, чат, таймер, сауалнама, тіркеу, бағдарламалар,
// дыбыс, интернет режимдері, оқушы экранын көрсету, белсенділік журналы, кабинет картасы, үзілісте бұғаттау.
(() => {
  "use strict";
  const el = (tag, attrs = {}, ...kids) => {
    const e = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) {
      if (k === "on") for (const [ev, fn] of Object.entries(v)) e.addEventListener(ev, fn);
      else if (k === "text") e.textContent = v;
      else if (v !== false && v != null) e.setAttribute(k, v === true ? "" : v);
    }
    for (const k of kids) if (k != null) e.append(k);
    return e;
  };
  const cmd = (action, extra = {}) => send({ t: "cmd", room, action, hosts: selected.size ? [...selected] : null, ...extra });
  const targetText = () => selected.size ? `${selected.size} компьютер` : "барлық компьютер";

  // ---------------- стильдер ----------------
  document.head.append(el("style", {}, `
    .pc .hand { position: absolute; left: 50%; top: 40px; transform: translateX(-50%); z-index: 3; font: 700 15px var(--body); background: var(--yellow);
      color: #2b1f00; border-radius: 999px; padding: 6px 14px; white-space: nowrap; box-shadow: 0 4px 14px rgba(10,74,78,.3); animation: blink 1.2s infinite; }
    .pc .msgdot { position: absolute; right: 14px; bottom: 74px; z-index: 3; background: var(--teal); color: #fff; border-radius: 10px; padding: 5px 8px; }
    .pc.handup { border-color: var(--yellow) !important; box-shadow: 0 0 0 2px var(--yellow) !important; }
    @keyframes blink { 50% { opacity: .55; } }
    .xdlg h2 { margin: 0 0 12px; }
    .xdlg .opts { display: flex; flex-wrap: wrap; gap: 8px; margin: 8px 0; }
    .xdlg .opts label { display: inline-flex; gap: 6px; align-items: center; background: var(--desk-2); padding: 7px 10px;
      border-radius: 9px; color: var(--ink); margin: 0; font-size: 15px; }
    .xdlg .opts input { width: auto; }
    .xdlg .hint { color: var(--muted); font-size: 13px; margin: 6px 0; }
    .bars .bar { margin: 8px 0; }
    .bars .track { background: var(--desk-2); border-radius: 8px; height: 28px; position: relative; overflow: hidden; }
    .bars .fill { background: var(--teal); height: 100%; }
    .bars .lbl { position: absolute; inset: 0; display: flex; justify-content: space-between; align-items: center;
      padding: 0 10px; font-weight: 700; }
    .chatlog { background: var(--screen); border: 1px solid var(--line); border-radius: 10px; height: 260px; overflow-y: auto;
      padding: 10px; margin-bottom: 10px; }
    .chatlog .m { margin: 6px 0; } .chatlog .t { color: var(--sky); } .chatlog .s { color: var(--gold-ink); }
    .chatlog .tm { color: var(--muted); font-size: 12px; margin-right: 6px; }
    .hist { max-height: 55vh; overflow-y: auto; font-size: 14px; }
    .hist div { padding: 4px 0; border-bottom: 1px solid var(--line); }
    .hist b { color: var(--sky); margin-right: 6px; }
    body.arrange .pc { cursor: grab; outline: 2px dashed var(--chalk-faint); }
    body.arrange .pc.dragover { outline: 3px solid var(--yellow); }
    #arrangeBar { position: fixed; top: 70px; font-family: var(--body); left: 50%; transform: translateX(-50%); z-index: 9; background: var(--yellow);
      color: #2b1f00; padding: 8px 14px; border-radius: 12px; font-weight: 700; display: flex; gap: 10px; align-items: center; }
    #arrangeBar input { width: 64px; padding: 4px 6px; background: #fff; color: #16302f; }
    #arrangeBar button { background: var(--teal-d); color: #fff; padding: 6px 10px; }
  `));

  // ---------------- жалпы диалог ----------------
  function dialog(title, body, buttons) {
    return new Promise((resolve) => {
      const d = el("dialog", { class: "xdlg" }, el("h2", { text: title }), body);
      const row = el("div", { class: "row" });
      for (const [label, cls, value] of buttons) {
        row.append(el("button", { class: cls, type: "button", text: label, on: { click: () => { d.close(); resolve(value); } } }));
      }
      d.append(row);
      d.addEventListener("close", () => { resolve(null); setTimeout(() => d.remove(), 0); });
      document.body.append(d);
      d.showModal();
    });
  }

  // ---------------- қосымша батырмалар ----------------
  const btn = (group, id, tone, text, fn) => {
    const b = el("button", { id, type: "button", text, "data-tone": tone, on: { click: fn } });
    $("g-" + group).append(b); return b;
  };
  btn("lesson", "timerBtn", null, "⏱ Таймер", timerDialog);
  btn("lesson", "pollBtn", null, "📊 Сауалнама", pollDialog);
  btn("lesson", "regBtn", null, "📋 Тіркеу (аты-жөні)", register);
  btn("lesson", "handsBtn", null, "✋ Қолдарды түсіру", () => send({ t: "cmd", room, action: "hand_down", hosts: pcs.filter(p => p.hand).map(p => p.host) }));
  $("handsBtn").classList.add("hidden");
  btn("send", "runBtn", null, "▶ Бағдарлама ашу", runDialog);
  btn("limit", "appsBtn", null, "🧩 Бағдарламалар", appsDialog);
  btn("limit", "muteBtn", null, "🔇 Дыбысты өшіру", () => cmd("mute", { on: !flags.muted, hosts: null }));
  const head = $("viewBtn");
  for (const [id, text, fn] of [["arrangeBtn", "✥ Орналастыру", startArrange], ["breakBtn", "⏰ Үзілісте бұғаттау", breakDialog],
                                ["logsBtn", "📜 Журналдар", openLogs]]) {
    head.before(el("button", { id, type: "button", text, on: { click: fn } }));
  }
  $("netBtn").onclick = internetDialog;
  Object.assign(NAMES, { timer: "Таймер", poll: "Сауалнама", poll_close: "Сауалнама жабылды", register: "Тіркеу сұралды",
    run: "Бағдарлама ашылды", mute: "Дыбыс", apps: "Бағдарламалар", hand_down: "Қол түсірілді", exhibit: "Оқушы экраны",
    breaklock: "Үзіліс кестесі" });

  hooks.render.push(() => {
    $("muteBtn").textContent = flags.muted ? "🔇 Дыбыс өшірулі" : "🔈 Дыбысты өшіру";
    $("muteBtn").setAttribute("aria-pressed", String(!!flags.muted));
    $("appsBtn").setAttribute("aria-pressed", String(!!flags.apps_on));
    $("appsBtn").textContent = flags.apps_on ? `🧩 Тек ${(flags.apps_allow || []).length} бағдарлама ашық` : "🧩 Бағдарламаларды шектеу";
    $("breakBtn").textContent = flags.breaklock ? "⏰ Үзіліс: бұғатталады" : "⏰ Үзілісте бұғаттау";
    const hands = pcs.filter(p => p.hand).length;
    $("handsBtn").classList.toggle("hidden", !hands);
    $("handsBtn").textContent = `✋ Қолдарды түсіру (${hands})`;
    if (hands) chips.push({ cls: "warn", html: `✋ ${hands}` });
    if (flags.muted) chips.push({ html: "🔇 дыбыс өшірулі" });
    if (flags.apps_on) chips.push({ html: "🧩 бағдарламалар шектеулі" });
    if (flags.exhibit) chips.push({ cls: "warn", html: `📺 ${esc(nameOf(flags.exhibit))} экраны көрсетілуде` });
    if (flags.timer_end) chips.push({ html: `⏱ <b id="timerLeft"></b>` });
    setTimeout(tickTimer, 0);
    tickTimer();
  });
  const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const nameOf = (host) => (pcs.find(p => p.host === host) || {}).student || host;
  function tickTimer() {
    const t = $("timerLeft"); if (!t || !flags.timer_end) return;
    const left = Math.max(0, Math.round(flags.timer_end - Date.now() / 1000));
    t.textContent = `${String(Math.floor(left / 60)).padStart(2, "0")}:${String(left % 60).padStart(2, "0")}`;
  }
  setInterval(tickTimer, 1000);

  // ---------------- тақтадағы белгілер: қол, хабар ----------------
  const unread = new Set();
  hooks.card.push((card, p) => {
    if (p.hand) {
      card.classList.add("handup");
      card.append(el("button", { class: "hand", type: "button", title: "Қолын түсіру", text: "✋ Сұрағы бар",
        on: { click: (e) => { e.stopPropagation(); send({ t: "cmd", room, action: "hand_down", hosts: [p.host] }); } } }));
    }
    if (unread.has(p.host)) {
      card.append(el("button", { class: "msgdot", type: "button", title: "Жаңа хабар", text: "💬",
        on: { click: () => openChat(p.host) } }));
    }
  });

  // ---------------- хабарлар ----------------
  let lastPoll = null;
  hooks.msg.push((d) => {
    if (d.t === "hand" && d.up) { beep(); toast(`✋ ${d.student || d.host} сұрақ қойғысы келеді`); }
    if (d.t === "chat") {
      chatLog[d.host] = chatLog[d.host] || []; chatLog[d.host].push(d);
      if (chatHost === d.host) drawChat();
      else if (d.from === "student") { unread.add(d.host); beep(); toast(`💬 ${nameOf(d.host)}: ${d.text}`); render(); }
    }
    if (d.t === "chat_history" && d.host === chatHost) { chatLog[d.host] = d.items.map(x => ({ ...x, host: d.host })); drawChat(); }
    if (d.t === "poll_result") { lastPoll = d; drawPoll(); }
    if (d.t === "history" && d.host === histHost) drawHistory(d.items);
  });
  function beep() {
    try { const a = new AudioContext(), o = a.createOscillator(), g = a.createGain();
      o.frequency.value = 880; g.gain.value = .08; o.connect(g).connect(a.destination); o.start(); o.stop(a.currentTime + .15);
    } catch (e) {}
  }

  // ---------------- таймер ----------------
  async function timerDialog() {
    const mins = el("input", { type: "number", min: "1", max: "240", value: "10" });
    const text = el("input", { type: "text", maxlength: "80", placeholder: "мысалы: 1-тапсырма" });
    const body = el("div", {}, el("label", { text: "Неше минут?" }), mins, el("label", { text: "Жазу (міндетті емес)" }), text,
      el("p", { class: "hint", text: `Оқушы экранының оң жақ жоғарғы бұрышында кері санақ тұрады (${targetText()}).` }));
    const buttons = [["Бас тарту", "ghost", null], ["Бастау", "c-blue", "go"]];
    if (flags.timer_end) buttons.splice(1, 0, ["Таймерді тоқтату", "c-red", "stop"]);
    const r = await dialog("⏱ Сабақ таймері", body, buttons);
    if (r === "stop") cmd("timer", { seconds: 0, hosts: null });
    if (r === "go") cmd("timer", { seconds: Math.round(Number(mins.value) * 60), text: text.value.trim() });
  }

  // ---------------- сауалнама ----------------
  async function pollDialog() {
    if (flags.poll && lastPoll) return showPoll();
    const q = el("textarea", { maxlength: "200", placeholder: "мысалы: Тақырыпты түсіндіңдер ме?" });
    const opts = el("textarea", { maxlength: "400" }); opts.value = "Иә\nЖоқ\nТолық емес";
    const body = el("div", {}, el("label", { text: "Сұрақ" }), q, el("label", { text: "Жауап нұсқалары (әр жолға біреу, 2–6)" }), opts,
      el("div", { class: "opts" },
        el("button", { type: "button", class: "ghost", text: "Иә / Жоқ", on: { click: () => { opts.value = "Иә\nЖоқ"; } } }),
        el("button", { type: "button", class: "ghost", text: "A B C D", on: { click: () => { opts.value = "A\nB\nC\nD"; } } }),
        el("button", { type: "button", class: "ghost", text: "😀 😐 😟", on: { click: () => { opts.value = "😀 Түсіндім\n😐 Аздап\n😟 Түсінбедім"; } } })));
    const r = await dialog("📊 Сауалнама", body, [["Бас тарту", "ghost", null], ["Жіберу", "c-blue", "go"]]);
    if (r !== "go") return;
    const options = opts.value.split("\n").map(s => s.trim()).filter(Boolean).slice(0, 6);
    if (!q.value.trim() || options.length < 2) return toast("Сұрақ пен кемінде 2 жауап нұсқасын жазыңыз");
    lastPoll = null;
    cmd("poll", { text: q.value.trim(), options });
    setTimeout(showPoll, 300);
  }
  let pollDlg = null;
  function showPoll() {
    if (pollDlg) return;
    const body = el("div", { class: "bars", id: "pollBars" });
    pollDlg = dialog("📊 Сауалнама нәтижесі", body, [["Терезені жабу", "ghost", null], ["Сауалнаманы аяқтау", "c-red", "close"]])
      .then((r) => { pollDlg = null; if (r === "close") send({ t: "cmd", room, action: "poll_close" }); });
    drawPoll();
  }
  function drawPoll() {
    const box = $("pollBars"); if (!box || !lastPoll) return;
    const p = lastPoll, answered = Object.keys(p.answers).length;
    box.innerHTML = "";
    box.append(el("p", { text: p.question, style: "font-size:18px;font-weight:700;margin:0 0 6px" }),
      el("p", { class: "hint", text: `Жауап берді: ${answered} / ${p.total}` }));
    p.options.forEach((o, i) => {
      const n = p.counts[i], pct = answered ? Math.round(n / answered * 100) : 0;
      const who = Object.entries(p.answers).filter(([, c]) => c === i).map(([h]) => nameOf(h)).join(", ");
      box.append(el("div", { class: "bar" },
        el("div", { class: "track" }, el("div", { class: "fill", style: `width:${pct}%` }),
          el("div", { class: "lbl" }, el("span", { text: o }), el("span", { text: `${n} (${pct}%)` }))),
        who ? el("div", { class: "hint", text: who }) : null));
    });
  }

  // ---------------- тіркеу ----------------
  function register() {
    cmd("register");
    toast("Оқушылардың экранында аты-жөнін жазатын терезе ашылды. Қатысу журналға сақталады.");
  }

  // ---------------- бағдарлама ашу ----------------
  const PRESETS = [["Thonny", "thonny"], ["Scratch 3", "scratch"], ["Блокнот", "notepad.exe"], ["Paint", "mspaint.exe"],
    ["Inkscape", "inkscape"], ["Paint.NET", "paintnet"], ["SketchUp", "sketchup"], ["LEGO EV3", "ev3"], ["Word", "winword.exe"],
    ["Excel", "excel.exe"], ["PowerPoint", "powerpnt.exe"], ["LibreOffice", "libreoffice"], ["Chrome", "chrome.exe"]];
  async function runDialog() {
    let chosen = null;
    const custom = el("input", { type: "text", maxlength: "260", placeholder: "файл аты (Сынып папкасындағы), сайт не C:\\…\\app.exe" });
    const opts = el("div", { class: "opts" }, ...PRESETS.map(([label, key]) => el("label", {},
      el("input", { type: "radio", name: "app", value: key, on: { change: () => { chosen = key; custom.value = ""; } } }), label)));
    const body = el("div", {}, el("p", { class: "hint", text: `Бағдарлама ${targetText()} экранында ашылады.` }), opts,
      el("label", { text: "Немесе өзіңіз жазыңыз" }), custom);
    const r = await dialog("▶ Бағдарламаны ашу", body, [["Бас тарту", "ghost", null], ["Ашу", "c-blue", "go"]]);
    const target = custom.value.trim() || chosen;
    if (r === "go" && target) cmd("run", { text: target });
  }

  // ---------------- тек рұқсат етілген бағдарламалар ----------------
  const APP_SETS = [["Thonny + Python", ["thonny.exe", "python.exe", "pythonw.exe"]], ["Scratch 3", ["Scratch 3.exe", "Scratch Desktop.exe"]],
    ["Браузер (Chrome/Edge)", ["chrome.exe", "msedge.exe", "firefox.exe"]], ["Word, Excel, PowerPoint", ["winword.exe", "excel.exe", "powerpnt.exe"]],
    ["LibreOffice", ["soffice.exe", "soffice.bin"]], ["Блокнот, Paint", ["notepad.exe", "mspaint.exe"]], ["Inkscape", ["inkscape.exe"]],
    ["Paint.NET", ["paintdotnet.exe"]], ["SketchUp", ["SketchUp.exe"]], ["Файлдар терезесі, PDF", ["AcroRd32.exe", "Acrobat.exe"]]];
  async function appsDialog() {
    const cur = new Set((flags.apps_allow || []).map(s => s.toLowerCase()));
    const boxes = APP_SETS.map(([label, exes]) => {
      const cb = el("input", { type: "checkbox", checked: exes.some(x => cur.has(x.toLowerCase())) });
      return [cb, exes, el("label", {}, cb, label)];
    });
    const known = new Set(APP_SETS.flatMap(([, e]) => e.map(x => x.toLowerCase())));
    const extra = el("input", { type: "text", placeholder: "басқа .exe атаулары, үтір арқылы" });
    extra.value = (flags.apps_allow || []).filter(x => !known.has(x.toLowerCase())).join(", ");
    const body = el("div", {}, el("p", { class: "hint", text: "Қосулы кезде оқушыда тек белгіленген бағдарламалар ашылады, қалғаны бірден жабылады (барлық компьютерге)." }),
      el("div", { class: "opts" }, ...boxes.map(b => b[2])), el("label", { text: "Басқа бағдарламалар" }), extra);
    const buttons = [["Бас тарту", "ghost", null], ["Қосу", "c-amber", "on"]];
    if (flags.apps_on) buttons.splice(1, 0, ["Шектеуді алу", "c-green", "off"]);
    const r = await dialog("🧩 Тек рұқсат етілген бағдарламалар", body, buttons);
    if (!r) return;
    const allow = [...boxes.filter(b => b[0].checked).flatMap(b => b[1]),
      ...extra.value.split(/[,\s]+/).map(s => s.trim()).filter(Boolean).map(s => /\.(exe|bin)$/i.test(s) ? s : s + ".exe")];
    if (r === "on" && !allow.length) return toast("Кемінде бір бағдарламаны белгілеңіз");
    send({ t: "cmd", room, action: "apps", on: r === "on", allow, hosts: null });
  }

  // ---------------- интернет режимдері ----------------
  async function internetDialog() {
    const mode = !internetOff ? "on" : (flags.net_allow || []).length ? "allow" : "off";
    const radio = (v, label) => el("label", {}, el("input", { type: "radio", name: "net", value: v, checked: mode === v }), label);
    const sites = el("textarea", { placeholder: "bilimclass.kz\nbilimland.kz" });
    sites.value = (flags.net_allow || []).join("\n") || "bilimclass.kz\nbilimland.kz";
    const body = el("div", {}, el("div", { class: "opts" }, radio("on", "🌐 Ашық"), radio("off", "⛔ Толық жабық"), radio("allow", "✅ Тек рұқсат етілген сайттар")),
      el("label", { text: "Рұқсат етілген сайттар (әр жолға біреу)" }), sites,
      el("p", { class: "hint", text: "Жергілікті желі (пульт, принтер) әрқашан жұмыс істейді. Барлық компьютерге қолданылады." }));
    const r = await dialog("🌐 Интернет", body, [["Бас тарту", "ghost", null], ["Сақтау", "c-blue", "go"]]);
    if (r !== "go") return;
    const v = body.querySelector("input[name=net]:checked").value;
    const allow = v === "allow" ? sites.value.split(/[\n,\s]+/).map(s => s.trim()).filter(Boolean) : [];
    if (v === "allow" && !allow.length) return toast("Кемінде бір сайт жазыңыз");
    send({ t: "cmd", room, action: "internet", on: v === "on", allow, hosts: null });
  }

  // ---------------- үзілісте бұғаттау ----------------
  async function breakDialog() {
    const on = el("input", { type: "checkbox", checked: !!flags.breaklock });
    const lessons = el("textarea", { placeholder: "08:00-08:45\n08:50-09:35\n09:45-10:30" });
    lessons.value = (flags.lessons || []).map(([a, b]) => `${a}-${b}`).join("\n") || "08:00-08:45\n08:50-09:35\n09:45-10:30\n10:40-11:25\n11:30-12:15\n12:20-13:05";
    const body = el("div", {}, el("div", { class: "opts" }, el("label", {}, on, "Үзілісте компьютерлер өзі бұғатталсын")),
      el("label", { text: "Сабақ кестесі (әр сабақ бір жолда)" }), lessons,
      el("p", { class: "hint", text: "Сабақтар арасындағы үзілісте барлық компьютер бұғатталады, сабақ басталғанда өзі ашылады. Жексенбіде және сабақтан тыс уақытта қосылмайды." }));
    const r = await dialog("⏰ Үзілісте бұғаттау", body, [["Бас тарту", "ghost", null], ["Сақтау", "c-blue", "go"]]);
    if (r === "go") send({ t: "cmd", room, action: "breaklock", on: on.checked, text: lessons.value, hosts: null });
  }

  // ---------------- журналдар ----------------
  async function openLogs() {
    const r = await api("/api/open-logs", {});
    if (!r.ok) toast("Журналдар мұғалім компьютерінде: Құжаттар → Сынып журналы");
    else toast("Журналдар папкасы ашылды: қатысу және белсенділік (Excel-де ашылады)");
  }

  // ---------------- бір компьютер: чат, тарих, бәріне көрсету ----------------
  const chatLog = {};
  let chatHost = null, histHost = null;
  const liveRow = document.querySelector("#liveDlg .row");
  liveRow.prepend(
    el("button", { class: "ghost", type: "button", text: "📺 Бәріне көрсету", on: { click: () => {
      if (!liveHost) return;
      if (flags.exhibit === liveHost) send({ t: "cmd", room, action: "exhibit", on: false });
      else send({ t: "cmd", room, action: "exhibit", on: true, host: liveHost });
    } } }),
    el("button", { class: "ghost", type: "button", text: "💬 Чат", on: { click: () => liveHost && openChat(liveHost) } }),
    el("button", { class: "ghost", type: "button", text: "📜 Тарих", on: { click: () => liveHost && openHistory(liveHost) } }));

  function openChat(host) {
    chatHost = host; unread.delete(host); render();
    const log = el("div", { class: "chatlog", id: "chatLog" });
    const input = el("input", { type: "text", maxlength: "500", placeholder: "Хабарлама…" });
    const sendMsg = () => { const t = input.value.trim(); if (t) { send({ t: "chat", host, text: t }); input.value = ""; } input.focus(); };
    input.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); sendMsg(); } });
    const body = el("div", {}, log, el("div", { style: "display:flex;gap:8px" }, input,
      el("button", { class: "c-blue", type: "button", text: "Жіберу", on: { click: sendMsg } })));
    dialog(`💬 ${nameOf(host)}`, body, [["Жабу", "ghost", null]]).then(() => { chatHost = null; });
    send({ t: "chat_history", host });
    drawChat(); input.focus();
  }
  function drawChat() {
    const box = $("chatLog"); if (!box) return;
    box.innerHTML = "";
    for (const m of chatLog[chatHost] || []) {
      box.append(el("div", { class: "m" }, el("span", { class: "tm", text: m.time || "" }),
        el("b", { class: m.from === "teacher" ? "t" : "s", text: m.from === "teacher" ? "Мұғалім: " : "Оқушы: " }), m.text));
    }
    box.scrollTop = box.scrollHeight;
  }
  function openHistory(host) {
    histHost = host;
    dialog(`📜 ${nameOf(host)}: бүгінгі белсенділік`, el("div", { class: "hist", id: "histBox", text: "Жүктелуде…" }), [["Жабу", "ghost", null]])
      .then(() => { histHost = null; });
    send({ t: "history", host });
  }
  function drawHistory(items) {
    const box = $("histBox"); if (!box) return;
    box.innerHTML = "";
    if (!items.length) box.textContent = "Әзірге жазба жоқ.";
    for (const it of items.slice().reverse()) box.append(el("div", {}, el("b", { text: it.time }), `${it.exe} — ${it.title}`));
  }

  // ---------------- кабинет картасы (орналастыру) ----------------
  let dragHost = null;
  function startArrange() {
    if (document.body.classList.contains("arrange")) return;
    document.body.classList.add("arrange");
    const cols = el("input", { type: "number", min: "0", max: "12", value: String(flags.cols || 0), title: "0 — автоматты" });
    const barEl = el("div", { id: "arrangeBar" }, "Тақталарды сүйреп, кабинеттегідей орналастырыңыз · Бағандар:", cols,
      el("button", { type: "button", text: "Сақтау", on: { click: () => {
        send({ t: "order", hosts: pcs.map(p => p.host), cols: Number(cols.value) || 0 });
        document.body.classList.remove("arrange"); barEl.remove(); render();
      } } }));
    cols.addEventListener("input", () => { flags.cols = Number(cols.value) || 0; applyCols(); });
    document.body.append(barEl);
    render();
  }
  function applyCols() {
    $("grid").style.gridTemplateColumns = flags.cols ? `repeat(${flags.cols}, minmax(0, 1fr))` : "";
  }
  hooks.render.push(applyCols);
  hooks.card.push((card, p) => {
    if (!document.body.classList.contains("arrange")) return;
    card.draggable = true;
    card.addEventListener("dragstart", () => { dragHost = p.host; });
    card.addEventListener("dragover", (e) => { e.preventDefault(); card.classList.add("dragover"); });
    card.addEventListener("dragleave", () => card.classList.remove("dragover"));
    card.addEventListener("drop", (e) => {
      e.preventDefault();
      const from = pcs.findIndex(x => x.host === dragHost), to = pcs.findIndex(x => x.host === p.host);
      if (from < 0 || to < 0 || from === to) return;
      const [m] = pcs.splice(from, 1); pcs.splice(to, 0, m); render();
    });
  });
})();
