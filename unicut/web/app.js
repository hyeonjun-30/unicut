/* unicut 화면 — 프로젝트 목록 · 새 프로젝트 · 후보 검토(키보드) · 결과 모양 미리보기 · 자막 고치기 · 내보내기 · 대기열 · 사양 */
(function () {
  "use strict";

  var view = document.getElementById("view");
  var timer = null;
  var SIG_HEX = { audio: "#d9a441", speech: "#8fb4e8", chat: "#5fae84", donation: "#e5482f", laugh: "#f0b44c", excite: "#ef7a5c", visual: "#66c2a5", taste: "#a48ce6" };
  var STATE = { new: "대기", downloading: "받는 중", analyzing: "분석 중", ready: "검토할 차례", rendering: "내보내는 중", done: "내보내기 끝", failed: "문제 있음",
                queued: "대기", running: "진행 중", cancelling: "멈추는 중", cancelled: "멈춤" };
  var SPEECH = { auto: "이 PC 에 맞게", fast: "후보 구간만 (빠름)", full: "전체 (정확)", off: "건너뛰기" };

  /* ---------- 도구 ---------- */
  function $(s, r) { return (r || document).querySelector(s); }
  function $$(s, r) { return Array.prototype.slice.call((r || document).querySelectorAll(s)); }
  function esc(v) {
    return String(v == null ? "" : v).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  }
  function clock(t) {
    t = Math.max(0, Math.floor(t || 0));
    var h = Math.floor(t / 3600), m = Math.floor(t % 3600 / 60), s = t % 60;
    return (h ? h + ":" + String(m).padStart(2, "0") : m) + ":" + String(s).padStart(2, "0");
  }
  function clockMs(t) {
    var base = clock(t);
    return base + "." + Math.floor(((t || 0) % 1) * 10);
  }
  function pct(x) { return Math.round((x || 0) * 100) + "%"; }

  var toastTimer;
  function toast(msg, err) {
    var t = $("#toast");
    t.textContent = msg;
    t.classList.toggle("err", !!err);
    t.classList.add("show");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { t.classList.remove("show"); }, err ? 6000 : 2200);
  }

  /* 서버 호출은 전부 여기로 — 실패하면 화면에 "무엇이 / 어떻게" 를 보여줍니다 */
  async function api(method, url, body) {
    var res;
    try {
      res = await fetch(url, {
        method: method,
        headers: body ? { "Content-Type": "application/json" } : {},
        body: body ? JSON.stringify(body) : undefined
      });
    } catch (e) {
      toast("unicut 과 연결이 끊겼습니다. 검은 창(실행하기.bat)이 켜져 있는지 확인해주세요.", true);
      e.shown = true;
      throw e;
    }
    var data = await res.json().catch(function () { return { ok: false, error: { what: "응답을 읽지 못했습니다." } }; });
    if (!data.ok) {
      var er = data.error || {};
      toast((er.stage ? "[" + er.stage + "] " : "") + (er.what || "오류") + (er.fix ? " — " + er.fix : ""), true);
      var ex = new Error(er.what);
      ex.shown = true;
      throw ex;
    }
    return data;
  }

  async function busy(btn, fn) {
    if (btn && btn.disabled) return;
    if (btn) btn.disabled = true;
    try { await fn(); }
    catch (e) { if (!e.shown) { console.error(e); toast(String(e.message || e), true); } }
    finally { if (btn) btn.disabled = false; }
  }
  function quiet(p) { return p.catch(function (e) { if (!e.shown) console.error(e); }); }

  function poll(fn, ms) {
    clearInterval(timer);
    timer = setInterval(function () { quiet(fn()); }, ms);
  }

  async function pickInto(input, kind) {
    var r = await api("POST", "/api/pick", { kind: kind });
    if (r.path) { input.value = r.path; input.dispatchEvent(new Event("change")); }
  }

  function bindPickers(root) {
    $$("[data-pick]", root).forEach(function (b) {
      b.addEventListener("click", function () {
        busy(b, function () { return pickInto(document.getElementById(b.getAttribute("data-pick")), b.getAttribute("data-kind")); });
      });
    });
  }

  function typing(ev) {
    var t = ev.target;
    return t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.tagName === "SELECT" || t.isContentEditable);
  }

  /* ---------- 첫 화면 ---------- */
  async function home() {
    view.innerHTML =
      '<div class="head"><div><h1>프로젝트</h1><p>다시보기 영상 하나가 프로젝트 하나입니다. 분석이 끝나면 후보를 보고 골라서 내보냅니다.</p></div></div>' +
      '<div class="home">' +
        '<div class="panel"><div class="ph"><h2>최근 프로젝트</h2></div><ul class="plist" id="plist"><li class="empty">불러오는 중…</li></ul></div>' +
        '<div class="panel"><div class="ph"><h2>새 프로젝트</h2>' +
          '<div class="seg" id="src-tabs"><button data-src="url" class="on">주소로</button><button data-src="file">파일로</button></div></div>' +
          '<div class="pb"><div id="src-url">' + urlForm() + '</div><div id="src-file" class="hidden">' + newForm() + "</div></div></div>" +
      "</div>";
    bindPickers(view);
    bindNew();
    bindUrl();
    $$("#src-tabs button").forEach(function (b) {
      b.addEventListener("click", function () {
        $$("#src-tabs button").forEach(function (x) { x.classList.toggle("on", x === b); });
        $("#src-url").classList.toggle("hidden", b.getAttribute("data-src") !== "url");
        $("#src-file").classList.toggle("hidden", b.getAttribute("data-src") !== "file");
      });
    });
    await drawList();
    poll(drawList, 2000);
  }

  function newForm() {
    return (
      '<form id="new" autocomplete="off">' +
        '<div class="field"><label>다시보기 영상</label><div class="pathrow">' +
          '<input class="input" id="n-video" placeholder="D:\\다운로드\\킥다운로더\\... .mp4"><button class="btn" type="button" data-pick="n-video" data-kind="video">찾아보기</button></div></div>' +
        '<div class="field"><label>채팅 기록 <span class="dim">(있으면)</span></label><div class="pathrow">' +
          '<input class="input" id="n-chat" placeholder="json · csv · txt"><button class="btn" type="button" data-pick="n-chat" data-kind="log">찾아보기</button></div></div>' +
        '<div class="field"><label>후원 기록 <span class="dim">(있으면 — 우니우니 정산 CSV 그대로)</span></label><div class="pathrow">' +
          '<input class="input" id="n-don" placeholder="csv · json"><button class="btn" type="button" data-pick="n-don" data-kind="log">찾아보기</button></div></div>' +
        '<div class="field"><label>방송 시작 시각 <span class="dim">(기록이 날짜·시간으로 되어 있을 때만)</span></label>' +
          '<input class="input" id="n-start" type="datetime-local" step="1">' +
          '<div class="hint">이 시각을 영상 0초로 맞춥니다.</div></div>' +
        '<div class="field"><label>이 방송에서 잘 나오는 말 <span class="dim">(쉼표로 구분)</span></label>' +
          '<input class="input" id="n-kw" placeholder="예) 우니, 레전드, 합방"></div>' +
        '<div class="grid2"><div class="field"><label>말 알아듣기</label>' + speechSelect("n-speech") + "</div>" +
        '<div class="field"><label>방송 언어</label>' + langSelect("n-lang") + "</div></div>" +
        '<div class="hint">"후보 구간만" 은 소리·채팅·후원으로 먼저 고른 뒤 그 부분만 알아듣습니다. 외국어가 섞인 현지 야방이면 "혼용" 을 고르세요.</div>' +
        '<button class="btn main mt-s" type="submit" id="n-go">분석 시작</button>' +
      "</form>"
    );
  }

  function langSelect(id) {
    return '<select class="input" id="' + id + '">' +
      '<option value="ko">한국어 전용</option>' +
      '<option value="auto">한국어 + 외국어 혼용 (베트남어·영어 등)</option></select>';
  }

  function speechSelect(id) {
    return '<select class="input" id="' + id + '">' +
      '<option value="auto">이 PC 에 맞게 (추천)</option>' +
      '<option value="fast">후보 구간만 — 빠름, 저사양 PC</option>' +
      '<option value="full">방송 전체 — 정확, 오래 걸림</option>' +
      '<option value="off">건너뛰기 — 자막 없음</option></select>';
  }

  function urlForm() {
    return (
      '<div class="field"><label>다시보기 주소 또는 채널 주소</label><div class="pathrow">' +
        '<input class="input" id="u-url" placeholder="https://kick.com/채널/videos/…  ·  https://vod.sooplive.com/player/…">' +
        '<button class="btn" type="button" id="u-check">확인</button></div>' +
        '<div class="hint">채널 주소(kick.com/채널, sooplive.com/station/아이디)를 넣으면 최근 다시보기 목록이 나옵니다.</div></div>' +
      '<div class="chan" id="u-chan"></div>' +
      '<div id="u-list"></div>' +
      '<div class="field"><label>후원 기록 <span class="dim">(있으면 — 우니우니 정산 CSV 그대로)</span></label><div class="pathrow">' +
        '<input class="input" id="u-don" placeholder="csv · json"><button class="btn" type="button" data-pick="u-don" data-kind="log">찾아보기</button></div>' +
        '<div class="hint">방송 시작 시각은 다시보기에서 자동으로 가져와서 맞춥니다.</div></div>' +
      '<div class="field"><label>이 방송에서 잘 나오는 말 <span class="dim">(쉼표)</span></label><input class="input" id="u-kw" placeholder="예) 우니, 레전드, 합방"></div>' +
      '<div class="grid2"><div class="field"><label>말 알아듣기</label>' + speechSelect("u-speech") + "</div>" +
      '<div class="field"><label>방송 언어</label>' + langSelect("u-lang") + "</div></div>" +
      '<div class="field"><label class="check small"><input type="checkbox" id="u-autorender"> 분석 끝나면 상위 쇼츠 + 시네마 썸네일 자동 완성 (원클릭 풀코스)</label></div>' +
      '<button class="btn main" type="button" id="u-go" disabled>받아서 분석</button> <span class="small dim" id="u-pick"></span>'
    );
  }

  var picked = null; // 받을 다시보기 주소

  function setPick(url, title) {
    picked = url ? { url: url, title: title || "" } : null;
    $("#u-go").disabled = !picked;
    $("#u-pick").textContent = picked ? (title ? "고른 영상: " + title : "") : "";
    $$(".vod").forEach(function (el) { el.classList.toggle("sel", picked && el.getAttribute("data-url") === picked.url); });
  }

  function drawVods(items) {
    var box = $("#u-list");
    if (!items.length) { box.innerHTML = '<div class="empty small">다시보기가 없거나 목록을 받지 못했습니다.</div>'; return; }
    box.innerHTML = '<div class="vods">' + items.map(function (it) {
      return '<button type="button" class="vod" data-url="' + esc(it.url) + '" data-title="' + esc(it.title) + '">' +
        '<span class="vt">' + esc(it.title) + "</span>" +
        '<span class="vm">' + esc(it.started_at ? it.started_at.slice(0, 16) : "") +
        (it.duration ? " · " + clock(it.duration) : "") +
        (it.views ? " · 조회 " + Number(it.views).toLocaleString() : "") +
        (it.project_id ? ' · <b>이미 있음</b>' : "") + "</span></button>";
    }).join("") + "</div>";
    $$(".vod", box).forEach(function (b) {
      b.addEventListener("click", function () { setPick(b.getAttribute("data-url"), b.getAttribute("data-title")); });
    });
  }

  async function checkUrl(url) {
    $("#u-list").innerHTML = '<div class="empty small">알아보는 중… (채널 목록은 몇 초 걸립니다)</div>';
    setPick(null);
    var r = await api("POST", "/api/import/check", { url: url });
    if (r.kind.slice(-5) === "_list") drawVods(r.items);
    else { $("#u-list").innerHTML = ""; setPick(r.url, ""); $("#u-pick").textContent = "다시보기 주소를 확인했습니다."; }
  }

  async function bindUrl() {
    $("#u-check").addEventListener("click", function () {
      busy($("#u-check"), async function () {
        try { await checkUrl($("#u-url").value); }
        catch (e) { $("#u-list").innerHTML = ""; throw e; }
      });
    });
    $("#u-url").addEventListener("keydown", function (ev) { if (ev.key === "Enter") { ev.preventDefault(); $("#u-check").click(); } });
    $("#u-go").addEventListener("click", function () {
      busy($("#u-go"), async function () {
        var r = await api("POST", "/api/import", { url: picked.url, title: picked.title, donation_path: $("#u-don").value,
          keywords: $("#u-kw").value, speech_mode: $("#u-speech").value, lang_mode: $("#u-lang").value,
          auto_render: $("#u-autorender") ? $("#u-autorender").checked : false });
        if (r.existing) toast("이미 받은 다시보기라 그 프로젝트로 갑니다.");
        location.hash = "#/p/" + r.id;
      });
    });
    // 자주 보는 채널 버튼
    try {
      var st = await api("GET", "/api/settings");
      var ch = st.channels || {}, html = "";
      if (ch.kick) html += '<button type="button" class="btn sm" data-ch="kick">킥 · ' + esc(ch.kick) + "</button>";
      if (ch.soop) html += '<button type="button" class="btn sm" data-ch="soop">숲 · ' + esc(ch.soop) + "</button>";
      $("#u-chan").innerHTML = html ? '<span class="small dim">최근 채널</span> ' + html : "";
      $$("[data-ch]", $("#u-chan")).forEach(function (b) {
        b.addEventListener("click", function () {
          var p = b.getAttribute("data-ch");
          $("#u-url").value = p === "kick" ? "https://kick.com/" + ch.kick : "https://www.sooplive.com/station/" + ch.soop;
          busy(b, function () { return checkUrl($("#u-url").value); });
        });
      });
    } catch (e) { /* api() 가 이미 알렸습니다 */ }
  }

  function bindNew() {
    $("#new").addEventListener("submit", function (ev) {
      ev.preventDefault();
      busy($("#n-go"), async function () {
        var r = await api("POST", "/api/projects", {
          video_path: $("#n-video").value, chat_path: $("#n-chat").value, donation_path: $("#n-don").value,
          started_at: $("#n-start").value, keywords: $("#n-kw").value,
          speech_mode: $("#n-speech").value, lang_mode: $("#n-lang").value
        });
        location.hash = "#/p/" + r.id;
      });
    });
  }

  async function drawList() {
    var r = await api("GET", "/api/projects");
    var box = $("#plist");
    if (!box) return;
    if (!r.projects.length) { box.innerHTML = '<li class="empty">아직 프로젝트가 없습니다. 오른쪽에서 영상을 골라 시작하세요.</li>'; return; }
    box.innerHTML = r.projects.map(function (p) {
      var j = p.job, live = j && (j.status === "running" || j.status === "queued");
      return '<li><a href="#/p/' + p.id + '"><div><div class="t">' + esc(p.name) + '</div><div class="s">' + esc(p.video_path) + "</div></div>" +
        '<div class="muted">' + (p.duration ? clock(p.duration) : "—") + "</div>" +
        "<div>" + '<span class="state ' + esc(p.status) + '">' + esc(STATE[p.status] || p.status) + "</span>" +
          (live ? '<div class="small dim">' + esc(j.stage || "대기열에서 기다리는 중") + " · " + pct(j.progress) + '</div><div class="progress"><i style="width:' + pct(j.progress) + '"></i></div>' : "") +
        "</div></a></li>";
    }).join("");
  }

  /* ---------- 프로젝트 ---------- */
  var P = null;          // 지금 보는 프로젝트 데이터
  var ASSETS = { fonts: [], sfx: [], bgm: [] };
  var PRESETS = [];
  var cutMark = null;    // 중간 자르기 시작점 임시 표시
  var previewAudio = null;
  var tab = "short";
  var selected = null;   // 고른 후보 id
  var lastJobKey = "";
  var lines = [];        // 고른 후보의 자막 줄 (원본 영상 기준 초)
  var linesEdited = false;
  var resultView = false; // 결과 모양으로 보기
  var rafId = 0;

  async function project(id) {
    view.innerHTML = '<div class="empty">불러오는 중…</div>';
    selected = null;
    lastJobKey = "";
    lines = [];
    await loadProject(id, true);
    try {
      var a = await api("GET", "/api/assets");
      ASSETS = { fonts: a.fonts || [], sfx: a.sfx || [], bgm: a.bgm || [] };
      var pr = await api("GET", "/api/presets");
      PRESETS = pr.presets || [];
      fillAssetSelects();
      drawCands();
    } catch (e) { /* 오프라인/초기화 중 무시 */ }
    poll(function () { return loadProject(id, false); }, 1500);
  }

  async function loadProject(id, first) {
    var r = await api("GET", "/api/projects/" + id);
    var job = r.jobs[0] || null;
    var key = job ? job.id + ":" + job.status : "";
    var jobChanged = key !== lastJobKey;
    lastJobKey = key;
    if (P && !P.project.video_path && r.project.video_path) { P = r; drawProject(); return; }
    if (!first && !jobChanged && P) {
      // 검토 중에 화면이 바뀌지 않게 — 진행 상황과 결과물만 새로
      P.jobs = r.jobs; P.outputs = r.outputs; P.project = r.project;
      drawStatus();
      drawOutputs();
      return;
    }
    if (!first && P && job && job.kind === "render") {
      // 내보내기가 끝나도 검토하던 화면은 그대로 둡니다
      P.jobs = r.jobs; P.outputs = r.outputs; P.project = r.project;
      drawStatus();
      drawOutputs();
      return;
    }
    P = r;
    if (first || (job && (job.status === "done" || job.status === "failed" || job.status === "cancelled"))) drawProject();
    else drawStatus();
  }

  function vertical() { return P && P.project.height > P.project.width; }
  function cands() { return P.candidates.filter(function (c) { return c.kind === tab; }); }
  function cand(id) { return P.candidates.filter(function (c) { return c.id === id; })[0]; }

  function drawProject() {
    var p = P.project;
    var mode = P.timeline && P.timeline.speech_mode;
    if (!p.video_path) {
      // 아직 받는 중 — 고칠 것이 없으니 진행 상황만 보여줍니다
      view.innerHTML = '<div class="head"><div><h1>' + esc(p.name) + '</h1><p class="small">' + esc(p.source_url || "") + "</p></div>" +
        '<div><button class="btn ghost sm" id="del">프로젝트 지우기</button></div></div><div id="status"></div>' +
        '<div class="panel"><div class="empty">다시보기를 받고 있습니다. 다 받으면 분석이 자동으로 시작되고, 끝나면 후보가 여기에 나옵니다.<br>' +
        '<span class="small">이 화면을 닫아도 받기는 계속됩니다. 3시간 방송이면 인터넷 속도에 따라 수십 분 걸릴 수 있습니다.</span></div></div>';
      $("#del").addEventListener("click", function () {
        if (!confirm("이 프로젝트를 지울까요? 받던 영상 조각은 받은영상 폴더에 남습니다.")) return;
        busy($("#del"), async function () { await api("DELETE", "/api/projects/" + p.id); location.hash = "#/"; });
      });
      drawStatus();
      return;
    }
    view.innerHTML =
      '<div class="head"><div><h1>' + esc(p.name) + '</h1><p class="small">' +
        (p.duration ? clock(p.duration) + " · " + p.width + "×" + p.height + " · " + (vertical() ? "세로 원본 (자르지 않음)" : "가로 원본 (쇼츠는 9:16 으로 자름)") : "영상 확인 전") +
        (mode ? " · 말 알아듣기: " + esc(SPEECH[mode] || mode) : "") +
      '</p></div><div><button class="btn ghost sm" id="del">프로젝트 지우기</button></div></div>' +
      '<div id="status"></div>' +
      '<div class="work">' +
        "<div>" +
          '<div class="stage-box" id="stagebox"><div class="frame" id="frame">' +
            '<video id="vid" preload="metadata" src="/api/video/' + p.id + '"></video>' +
            '<div class="cap hidden" id="cap"></div>' +
            '<div class="crop hidden" id="crop"></div>' +
          '</div><div class="cliprange hidden" id="cliprange"></div></div>' +
          '<div class="controls">' +
            '<button class="btn sm" id="c-play" title="스페이스">▶ 재생</button>' +
            '<span class="tc" id="tc">0:00</span>' +
            '<input type="range" id="seek" min="0" max="' + (p.duration || 1) + '" step="0.1" value="0">' +
            '<button class="btn sm" id="c-result" title="V">결과 모양으로 보기</button>' +
          "</div>" +
          '<div class="keys"><b>단축키</b> 스페이스 재생 · ←/→ 0.5초 (Shift 5초) · ↑/↓ 후보 이동 · <b>Y</b> 넣기 · <b>N</b> 빼기 · <b>[</b> 시작 · <b>]</b> 끝 · P 처음부터 · V 결과 모양</div>' +
          '<div class="timeline"><canvas id="tl" height="86"></canvas><div class="legend" id="legend"></div></div>' +
          kwBox() +
        "</div>" +
        "<div>" +
          '<div class="panel"><div class="tabs"><button data-tab="short">세로 쇼츠</button><button data-tab="highlight">가로 하이라이트</button></div>' +
            '<div class="cands" id="cands"></div></div>' +
          '<div class="panel subs hidden" id="subs"></div>' +
          exportBox() +
        "</div>" +
      "</div>";

    $("#del").addEventListener("click", function () {
      if (!confirm("이 프로젝트를 지울까요? 원본 영상과 이미 내보낸 결과물은 지우지 않습니다.")) return;
      busy($("#del"), async function () { await api("DELETE", "/api/projects/" + p.id); location.hash = "#/"; });
    });
    $$(".tabs button").forEach(function (b) {
      b.addEventListener("click", function () { switchTab(b.getAttribute("data-tab")); });
    });
    var vid = $("#vid");
    vid.addEventListener("timeupdate", function () { drawTimeline(); stopAtEnd(); syncControls(); });
    vid.addEventListener("loadedmetadata", layout);
    vid.addEventListener("play", function () { $("#c-play").textContent = "❚❚ 멈춤"; loop(); });
    vid.addEventListener("pause", function () { $("#c-play").textContent = "▶ 재생"; });
    vid.addEventListener("click", togglePlay);
    vid.addEventListener("error", function () {
      if (vid.getAttribute("src")) toast("영상을 화면에 띄우지 못했습니다. 분석이 끝나면 미리보기 영상이 만들어집니다.", true);
    });
    $("#c-play").addEventListener("click", togglePlay);
    $("#c-result").addEventListener("click", toggleResult);
    $("#seek").addEventListener("input", function () { vid.currentTime = Number(this.value); });
    window.onresize = function () { drawTimeline(); layout(); };
    $("#tl").addEventListener("click", function (ev) {
      var rect = ev.target.getBoundingClientRect();
      vid.currentTime = (ev.clientX - rect.left) / rect.width * (p.duration || 0);
    });
    bindKw();
    bindExport();
    drawStatus();
    drawCands();
    drawTimeline();
    layout();
  }

  function switchTab(t) {
    tab = t;
    selected = null;
    lines = [];
    drawCands();
    drawSubs();
    drawTimeline();
    layout();
  }

  function togglePlay() {
    var v = $("#vid");
    if (!v) return;
    if (v.paused) quiet(v.play()); else v.pause();
  }

  function toggleResult() {
    resultView = !resultView;
    $("#c-result").classList.toggle("on", resultView);
    layout();
  }

  function syncControls() {
    var v = $("#vid");
    if (!v || !P || !$("#tc")) return;
    $("#tc").textContent = clockMs(v.currentTime) + " / " + clock(P.project.duration);
    if (document.activeElement !== $("#seek")) $("#seek").value = v.currentTime;
  }

  /* 재생 중에는 화면 주사율로 자막을 맞춥니다 (timeupdate 는 1초에 4번뿐이라 자막이 늦게 바뀜) */
  function loop() {
    cancelAnimationFrame(rafId);
    var v = $("#vid");
    function tick() {
      if (!v || !document.body.contains(v)) return;
      drawCaption();
      if (!v.paused) rafId = requestAnimationFrame(tick);
    }
    tick();
  }

  function drawStatus() {
    var box = $("#status");
    if (!box) return;
    var job = P.jobs[0];
    if (!job || job.status === "done" || job.status === "cancelled") { box.innerHTML = ""; return; }
    if (job.status === "failed") {
      var e = job.error || {};
      box.innerHTML = '<div class="status-line error-box"><div class="grow"><b>' + esc(e.stage || "작업") + "에서 멈췄습니다</b> — " + esc(e.what || "") +
        '<div class="small muted">' + esc(e.fix || "") + '</div></div><button class="btn sm" id="retry">다시 하기</button></div>';
      $("#retry").addEventListener("click", function () {
        busy($("#retry"), async function () {
          await api("POST", "/api/projects/" + P.project.id + (job.kind === "render" ? "/render" : "/analyze"), job.payload || {});
          toast("대기열에 다시 넣었습니다.");
        });
      });
      return;
    }
    var what = job.kind === "render" ? "내보내는 중" : job.kind === "download" ? "받는 중" : "분석 중";
    box.innerHTML = '<div class="status-line"><div class="grow"><b>' + what + "</b> · " +
      esc(job.status === "queued" ? "대기열에서 차례를 기다리는 중" : job.status === "cancelling" ? "멈추는 중…" : (job.stage || "")) +
      ' <span class="dim">' + pct(job.progress) + '</span><div class="progress"><i style="width:' + pct(job.progress) + '"></i></div></div>' +
      '<button class="btn sm" id="stop">멈추기</button></div>';
    $("#stop").addEventListener("click", function () {
      busy($("#stop"), function () { return api("POST", "/api/jobs/" + job.id + "/cancel"); });
    });
  }

  /* ---------- 후보 목록 ---------- */
  function drawCands() {
    $$(".tabs button").forEach(function (b) { b.classList.toggle("on", b.getAttribute("data-tab") === tab); });
    var list = cands();
    var box = $("#cands");
    if (!box) return;
    if (!list.length) {
      var job = P.jobs[0];
      box.innerHTML = '<div class="empty">' + (job && (job.status === "running" || job.status === "queued") ?
        "분석이 끝나면 후보가 여기에 나옵니다." : "후보가 없습니다.") + "</div>";
      updateExportCounts();
      return;
    }
    box.innerHTML = list.map(function (c) {
      var sel = c.id === selected;
      var bars = Object.keys(c.reasons || {}).map(function (k) {
        if (k === "bgm_warn" || k === "face_crop") return "";
        return "<div>" + esc(P.labels[k] || k) + '<i><b style="width:' + pct(c.reasons[k]) + ";background:" + (SIG_HEX[k] || "#9aa0a6") + '"></b></i></div>';
      }).join("");
      var ops = (c.edit_ops && typeof c.edit_ops === "object") ? c.edit_ops : {};
      var cuts = ops.cuts || [], sfxList = ops.sfx || [], spd = Number(ops.speed || 1);
      var sfxOpts = (ASSETS.sfx || []).map(function (x) { return '<option value="' + esc(x.id) + '">' + esc(x.name) + "</option>"; }).join("") || '<option value="pop">팝</option>';
      var cutChips = cuts.map(function (ct, i) {
        return '<button type="button" class="btn sm ghost" data-act="del-cut" data-idx="' + i + '" title="눌러서 복구">✕ ' + clockMs(ct[0]) + "–" + clockMs(ct[1]) + "</button>";
      }).join("");
      var sfxChips = sfxList.map(function (sx, i) {
        return '<button type="button" class="btn sm ghost" data-act="del-sfx" data-idx="' + i + '" title="눌러서 제거">✕ ' + esc(sx.id) + "@" + clockMs(sx.t) + "</button>";
      }).join("");
      var edit = sel ? (
        '<div class="cand-edit">' +
          '<button class="btn sm" data-act="play">▶ 처음부터</button>' +
          '<span class="sep"></span>' +
          '<button class="btn sm" data-act="in" title="[">지금을 시작으로</button>' +
          '<button class="btn sm" data-act="out" title="]">지금을 끝으로</button>' +
          '<button class="btn sm ghost" data-act="s-">시작 −1초</button><button class="btn sm ghost" data-act="s+">+1초</button>' +
          '<button class="btn sm ghost" data-act="e-">끝 −1초</button><button class="btn sm ghost" data-act="e+">+1초</button>' +
          (c.kind === "short" && !vertical() ? '<span class="sep"></span><label class="small muted">자를 위치 <input type="range" min="0" max="1" step="0.01" value="' + c.crop_x + '" data-act="crop"></label>' : "") +
          (c.kind === "short" ? '<div class="pathrow mt-s" style="width:100%"><input class="input" data-act="title" value="' + esc(c.title || "") + '" placeholder="상단 제목 띠 · 썸네일 문구 (비우면 자동 추천)"><button class="btn sm" type="button" data-act="aititle">AI 제목 추천</button><button class="btn sm" type="button" data-act="thumb">썸네일 만들기</button></div><div class="inline mt-s" id="ait-' + c.id + '"></div><div class="mt-s" id="thb-' + c.id + '"></div>' : '<div class="inline mt-s" style="width:100%"><button class="btn sm" type="button" data-act="thumb">가로 썸네일 만들기</button></div><div class="mt-s" id="thb-' + c.id + '"></div>') +
          '<div class="pathrow mt-s" style="width:100%"><input class="input" id="nl-' + c.id + '" placeholder="말로 편집: 예) 앞 2초 잘라, 1.15배속, 잡음 제거, NG 삭제, 배너 \'호치민 1군\', 아웃트로"><button class="btn sm" type="button" data-act="nledit">말로 적용</button></div>' +
          '<div class="inline mt-s" style="width:100%;flex-wrap:wrap">' +
            '<label class="small muted">배속 <select class="input" style="width:auto;display:inline-block" data-act="speed">' +
              '<option value="1"' + (spd === 1 ? " selected" : "") + '>1.0x</option>' +
              '<option value="1.15"' + (spd === 1.15 ? " selected" : "") + '>1.15x</option>' +
              '<option value="1.25"' + (spd === 1.25 ? " selected" : "") + '>1.25x</option>' +
              '<option value="1.5"' + (spd === 1.5 ? " selected" : "") + '>1.5x</option></select></label>' +
            '<button class="btn sm ghost" type="button" data-act="cut-in">' + (cutMark && cutMark.cid === c.id ? "자르기 시작 " + clockMs(cutMark.t) : "중간 자르기 시작") + "</button>" +
            '<button class="btn sm ghost" type="button" data-act="cut-out">여기까지 빼기</button>' +
          "</div>" +
          (cutChips ? '<div class="inline mt-s" style="width:100%;flex-wrap:wrap"><span class="small dim">뺀 구간:</span>' + cutChips + "</div>" : "") +
          '<div class="pathrow mt-s" style="width:100%"><input class="input" id="nl-' + c.id + '" placeholder="말로 편집: 예) 앞 2초 잘라, 1.15배속, 잡음 제거, NG 삭제, 배너 \'호치민 1군\', 아웃트로"><button class="btn sm" type="button" data-act="nledit">말로 적용</button></div>' +
          '<div class="inline mt-s" style="width:100%;flex-wrap:wrap">' +
            '<select class="input" style="width:auto;display:inline-block" id="sfx-sel-' + c.id + '">' + sfxOpts + "</select>" +
            '<button class="btn sm ghost" type="button" data-act="sfx-play">▶ 미리듣기</button>' +
            '<button class="btn sm" type="button" data-act="sfx-add">지금 위치에 효과음 꽂기</button>' +
          "</div>" +
          (sfxChips ? '<div class="inline mt-s" style="width:100%;flex-wrap:wrap"><span class="small dim">효과음:</span>' + sfxChips + "</div>" : "") +
        "</div>") : "";
      var aiTags = (c.reasons && c.reasons.face_crop ? '<span class="tag">얼굴 맞춤</span>' : "") +
        (c.reasons && c.reasons.laugh >= 0.35 ? '<span class="tag">웃음</span>' : "") +
        (c.reasons && c.reasons.excite >= 0.35 ? '<span class="tag">환호</span>' : "") +
        (c.reasons && c.reasons.bgm_warn ? '<span class="tag">BGM 주의</span>' : "") +
        (ops.denoise ? '<span class="tag">잡음제거</span>' : "") +
        (ops.ng_cut ? '<span class="tag">NG삭제</span>' : "") +
        (ops.lower_third ? '<span class="tag">배너</span>' : "") +
        (ops.outro ? '<span class="tag">아웃트로</span>' : "");
      return '<div class="cand' + (sel ? " sel" : "") + (c.picked ? " picked" : "") + '" data-id="' + c.id + '">' +
        '<div class="cand-top"><span class="rank">' + c.rank + '</span><span class="time">' + clock(c.start) + " – " + clock(c.end) +
          '</span><span class="len">' + Math.round(c.end - c.start) + "초</span>" +
          (c.edited ? '<span class="tag">자막 고침</span>' : "") + aiTags +
          '<label class="pick small muted check" title="Y 넣기 / N 빼기"><input type="checkbox" class="pickbox" data-act="pick"' + (c.picked ? " checked" : "") + "> 넣기</label></div>" +
        (c.text ? '<div class="cand-text">' + esc(c.text) + "</div>" : "") +
        '<div class="bars">' + bars + "</div>" + edit + "</div>";
    }).join("");

    $$(".cand", box).forEach(function (el) {
      var id = Number(el.getAttribute("data-id"));
      el.addEventListener("click", function (ev) {
        if (ev.target.closest("[data-act]") || ev.target.closest("label")) return;
        if (selected !== id) select(id, false);
      });
      $$("[data-act]", el).forEach(function (b) {
        var act = b.getAttribute("data-act");
        var evName = (act === "crop" || act === "title") ? "input" : (act === "pick" || act === "speed") ? "change" : "click";
        b.addEventListener(evName, function (ev) { ev.stopPropagation(); onAct(id, act, b); });
      });
    });
    var selEl = $(".cand.sel", box);
    if (selEl) selEl.scrollIntoView({ block: "nearest" });
    updateExportCounts();
  }

  async function select(id, play) {
    selected = id;
    drawCands();
    var c = cand(id), vid = $("#vid");
    if (c && vid) {
      vid.currentTime = c.start;
      if (play) quiet(vid.play());
    }
    drawTimeline();
    layout();
    await loadLines(id);
  }

  async function loadLines(id) {
    if (!P) return;
    var r = await api("GET", "/api/candidates/" + id + "/captions");
    if (!P || selected !== id) return;
    lines = r.lines;
    linesEdited = r.edited;
    drawSubs();
    drawCaption();
  }

  var saveTimer = {};
  function saveCand(c, fields) {
    clearTimeout(saveTimer[c.id]);
    saveTimer[c.id] = setTimeout(function () { quiet(api("PATCH", "/api/candidates/" + c.id, fields)); }, 250);
  }

  function setPicked(c, v) {
    c.picked = v ? 1 : 0;
    saveCand(c, { picked: c.picked });
  }

  function onAct(id, act, el) {
    var c = cand(id), vid = $("#vid");
    var now = vid ? vid.currentTime : 0;
    if (act === "play") { vid.currentTime = c.start; quiet(vid.play()); return; }
    if (act === "pick") { setPicked(c, el.checked); drawCands(); drawTimeline(); return; }
    if (act === "crop") { c.crop_x = Number(el.value); layout(); saveCand(c, { crop_x: c.crop_x }); return; }
    if (act === "title") { c.title = el.value.slice(0, 40); saveCand(c, { title: c.title }); return; }
    if (act === "nledit") {
      var inp = $("#nl-" + c.id);
      var cmd = inp ? inp.value.trim() : "";
      if (!cmd) { toast("편집 명령을 적어주세요. 예) 1.15배속, 잡음 제거, NG 삭제, 아웃트로", true); return; }
      busy(el, async function () {
        var r = await api("POST", "/api/candidates/" + c.id + "/nl-edit", { command: cmd });
        if (r.candidate) {
          Object.assign(c, r.candidate);
          drawCands(); drawTimeline(); layout();
        }
        toast("적용됨: " + (r.notes || []).join(" · "));
      });
      return;
    }
    if (act === "thumb") {
      busy(el, async function () {
        var fontId = $("#x-font") ? $("#x-font").value : "blackhansans";
        var r = await api("POST", "/api/candidates/" + c.id + "/thumbnail", {
          title: c.title || "", vertical: c.kind === "short", font_id: fontId
        });
        var box = $("#thb-" + c.id);
        if (box && r.url) {
          box.innerHTML = '<div class="inline" style="align-items:flex-start;gap:10px">' +
            '<img src="' + esc(r.url) + '" style="max-height:220px;border-radius:8px;border:1px solid #333">' +
            '<div class="small dim">썸네일 생성 완료!<br>위 제목을 바꾸고 다시 누르면 바로 바뀝니다.<br><a href="' + esc(r.url) + '" target="_blank" class="link">크게 보기 / 저장</a></div></div>';
        }
        toast("썸네일을 만들었습니다.");
      });
      return;
    }
    if (act === "speed") {
      c.edit_ops = Object.assign({ cuts: [], speed: 1, sfx: [] }, c.edit_ops || {}, { speed: Number(el.value) || 1 });
      saveCand(c, { edit_ops: c.edit_ops });
      toast("배속을 " + c.edit_ops.speed + "x 로 맞췄습니다.");
      return;
    }
    if (act === "cut-in") {
      cutMark = { cid: c.id, t: Math.max(c.start, Math.min(c.end, Math.round(now * 10) / 10)) };
      drawCands();
      toast("자르기 시작점(" + clockMs(cutMark.t) + ")을 찍었습니다. 끝 위치에서 '여기까지 빼기'를 누르세요.");
      return;
    }
    if (act === "cut-out") {
      if (!cutMark || cutMark.cid !== c.id) { toast("먼저 '중간 자르기 시작'을 눌러주세요.", true); return; }
      var cs = Math.min(cutMark.t, now), ce = Math.max(cutMark.t, now);
      if (ce - cs < 0.3) { toast("0.3초 이상 구간을 골라주세요.", true); return; }
      c.edit_ops = Object.assign({ cuts: [], speed: 1, sfx: [] }, c.edit_ops || {});
      c.edit_ops.cuts = (c.edit_ops.cuts || []).concat([[Math.round(cs * 10) / 10, Math.round(ce * 10) / 10]]);
      cutMark = null;
      saveCand(c, { edit_ops: c.edit_ops });
      drawCands();
      toast("중간 구간을 뺐습니다. 내보낼 때 자동으로 잘립니다.");
      return;
    }
    if (act === "del-cut") {
      var ci = Number(el.getAttribute("data-idx"));
      c.edit_ops = Object.assign({ cuts: [], speed: 1, sfx: [] }, c.edit_ops || {});
      c.edit_ops.cuts.splice(ci, 1);
      saveCand(c, { edit_ops: c.edit_ops });
      drawCands();
      return;
    }
    if (act === "sfx-play") {
      var sel = $("#sfx-sel-" + c.id);
      playAudioUrl("/api/assets/sfx/" + encodeURIComponent(sel ? sel.value : "pop"));
      return;
    }
    if (act === "sfx-add") {
      var sel2 = $("#sfx-sel-" + c.id);
      var sid = sel2 ? sel2.value : "pop";
      var tAt = Math.max(c.start, Math.min(c.end, Math.round(now * 10) / 10));
      c.edit_ops = Object.assign({ cuts: [], speed: 1, sfx: [] }, c.edit_ops || {});
      c.edit_ops.sfx = (c.edit_ops.sfx || []).concat([{ t: tAt, id: sid, vol: 0.45 }]);
      saveCand(c, { edit_ops: c.edit_ops });
      drawCands();
      toast(sid + " 효과음을 " + clockMs(tAt) + " 위치에 꽂았습니다.");
      return;
    }
    if (act === "del-sfx") {
      var si = Number(el.getAttribute("data-idx"));
      c.edit_ops = Object.assign({ cuts: [], speed: 1, sfx: [] }, c.edit_ops || {});
      c.edit_ops.sfx.splice(si, 1);
      saveCand(c, { edit_ops: c.edit_ops });
      drawCands();
      return;
    }
    if (act === "aititle") {
      busy(el, async function () {
        var r = await api("POST", "/api/candidates/" + c.id + "/ai-title", {});
        var box = $("#ait-" + c.id);
        if (!box) return;
        box.innerHTML = '<span class="small dim">' + (r.source === "ollama" ? "Ollama(" + esc(r.model) + "):" : "추천:") + "</span>" +
          (r.titles || []).map(function (t) { return '<button type="button" class="btn sm ghost" data-pick-title="' + esc(t) + '">' + esc(t) + "</button>"; }).join("");
        $$("[data-pick-title]", box).forEach(function (tb) {
          tb.addEventListener("click", function (ev) {
            ev.stopPropagation();
            var t = tb.getAttribute("data-pick-title");
            c.title = t;
            var inp = $('.cand[data-id="' + c.id + '"] [data-act="title"]');
            if (inp) inp.value = t;
            saveCand(c, { title: t });
            toast("제목을 바꿨습니다.");
          });
        });
      });
      return;
    }
    var s = c.start, e = c.end;
    if (act === "in") s = now;
    if (act === "out") e = now;
    if (act === "s-") s -= 1;
    if (act === "s+") s += 1;
    if (act === "e-") e -= 1;
    if (act === "e+") e += 1;
    setRange(c, s, e);
    if (act === "s-" || act === "s+" || act === "in") vid.currentTime = c.start;
  }

  function setRange(c, s, e) {
    s = Math.max(0, Math.round(s * 10) / 10);
    e = Math.min(P.project.duration, Math.round(e * 10) / 10);
    if (e - s < 3) { toast("구간은 3초 이상이어야 합니다.", true); return false; }
    if (c.kind === "short" && e - s > 60) { toast("쇼츠는 60초를 넘을 수 없습니다.", true); return false; }
    c.start = s; c.end = e;
    saveCand(c, { start: s, end: e });
    drawCands();
    drawTimeline();
    layout();
    // 구간이 바뀌면 자동 자막도 바뀝니다 (저장이 끝난 뒤에 다시 받기)
    clearTimeout(saveTimer["lines"]);
    saveTimer["lines"] = setTimeout(function () { if (selected === c.id) quiet(loadLines(c.id)); }, 500);
    return true;
  }

  function stopAtEnd() {
    if (!P) return;
    var c = selected && cand(selected), vid = $("#vid");
    if (c && vid && !vid.paused && vid.currentTime >= c.end && vid.currentTime < c.end + 0.6) vid.pause();
  }

  /* ---------- 결과 모양 미리보기 ---------- */
  function layout() {
    var frame = $("#frame"), vid = $("#vid"), crop = $("#crop"), rng = $("#cliprange"), box = $("#stagebox");
    if (!frame || !vid || !P) return;
    var c = selected && cand(selected);
    rng.classList.toggle("hidden", !c);
    if (c) rng.textContent = clock(c.start) + " – " + clock(c.end) + " · " + Math.round(c.end - c.start) + "초" + (resultView ? " · 결과 모양" : "");

    var vw = vid.videoWidth || P.project.width || 16, vh = vid.videoHeight || P.project.height || 9;
    var maxH = Math.min(window.innerHeight * 0.62, 760), maxW = box.clientWidth;
    frame.className = "frame";
    vid.removeAttribute("style");
    frame.removeAttribute("style");

    if (resultView && c) {
      var shortish = c.kind === "short";
      var fw, fh;
      if (shortish) { fh = maxH; fw = fh * 9 / 16; } else { fw = Math.min(maxW, maxH * 16 / 9); fh = fw * 9 / 16; }
      frame.classList.add("result");
      frame.style.width = fw + "px";
      frame.style.height = fh + "px";
      if (shortish && vw > vh) {
        // 가로 원본을 9:16 으로 — 높이를 맞추고 crop_x 만큼 옆으로
        var dispW = fh * vw / vh;
        vid.style.height = fh + "px";
        vid.style.width = dispW + "px";
        vid.style.maxHeight = "none";
        vid.style.left = (-(dispW - fw) * c.crop_x) + "px";
      } else {
        vid.style.width = "100%";
        vid.style.height = "100%";
        vid.style.objectFit = "contain";
        vid.style.left = "0";
      }
      crop.classList.add("hidden");
      var cap = $("#cap");
      var sub = shortish ? $("#x-sub") && $("#x-sub").checked : $("#x-hsub") && $("#x-hsub").checked;
      cap.classList.toggle("hidden", !sub);
      // 실제 영상의 자막 크기·위치와 같은 비율 (render.write_ass)
      cap.style.fontSize = (shortish ? fh * 92 / 1920 : fh * 58 / 1080) + "px";
      var col = $("#x-color") ? $("#x-color").value : "none";
      vid.style.filter = col === "warm" ? "contrast(1.06) saturate(1.18)" : col === "night" ? "brightness(1.08) contrast(1.09) saturate(1.16)" : "";
      cap.style.bottom = (shortish ? fh * 520 / 1920 : fh * 70 / 1080) + "px";
      cap.style.setProperty("--ow", (shortish ? fh * 7 / 1920 : fh * 4 / 1080) + "px");
      drawCaption();
      return;
    }

    $("#cap").classList.add("hidden");
    frame.style.width = "100%";
    vid.style.maxHeight = maxH + "px";
    if (vh > vw) { vid.style.width = "auto"; vid.style.height = maxH + "px"; }
    // 일반 보기: 가로 원본 + 쇼츠 후보면 자를 곳을 빨간 네모로
    if (!c || c.kind !== "short" || vh > vw || !vid.videoWidth) { crop.classList.add("hidden"); return; }
    var dispH = vid.getBoundingClientRect().height, dispW2 = dispH * vw / vh;
    var left0 = (frame.clientWidth - dispW2) / 2;
    var cw = dispH * 9 / 16;
    crop.style.width = cw + "px";
    crop.style.height = dispH + "px";
    crop.style.left = (left0 + (dispW2 - cw) * c.crop_x) + "px";
    crop.classList.remove("hidden");
  }

  function drawCaption() {
    var cap = $("#cap"), vid = $("#vid");
    if (!cap || !vid || !P || cap.classList.contains("hidden")) return;
    var t = vid.currentTime, txt = "";
    for (var i = 0; i < lines.length; i++) {
      if (lines[i].start <= t && t < lines[i].end) { txt = lines[i].text; break; }
    }
    if (cap.textContent !== txt) cap.textContent = txt;
    cap.style.visibility = txt ? "visible" : "hidden";
    var cur = $$(".sub-line.now");
    cur.forEach(function (x) { x.classList.remove("now"); });
    if (txt) {
      var el = $('.sub-line[data-i="' + i + '"]');
      if (el) el.classList.add("now");
    }
  }

  /* ---------- 자막 고치기 ---------- */
  function drawSubs() {
    var box = $("#subs");
    if (!box) return;
    var c = selected && cand(selected);
    if (!c) { box.classList.add("hidden"); return; }
    box.classList.remove("hidden");
    box.innerHTML =
      '<div class="ph"><h2>자막 <span class="small dim">' + clock(c.start) + " – " + clock(c.end) + "</span></h2>" +
        (linesEdited ? '<button class="link small" id="sub-reset">자동으로 되돌리기</button>' : '<span class="small dim">고치면 자동 저장됩니다</span>') + "</div>" +
      '<div class="sub-list" id="sub-list">' +
        (lines.length ? lines.map(function (ln, i) {
          return '<div class="sub-line" data-i="' + i + '">' +
            '<button class="tbtn" data-seek="' + i + '" title="이 줄로 가기">' + clockMs(ln.start) + "</button>" +
            '<input class="input" data-text="' + i + '" value="' + esc(ln.text) + '">' +
            '<button class="ibtn" data-ts="' + i + '" title="시작을 지금으로">⇤</button>' +
            '<button class="ibtn" data-te="' + i + '" title="끝을 지금으로">⇥</button>' +
            '<button class="ibtn" data-del="' + i + '" title="이 줄 지우기">✕</button></div>';
        }).join("") : '<div class="empty small">이 구간에 알아들은 말이 없습니다.' + (P.timeline && P.timeline.speech_mode === "off" ? " (말 알아듣기를 건너뛴 프로젝트)" : "") + "</div>") +
      "</div>" +
      '<div class="sub-acts"><button class="btn sm" id="sub-add">+ 지금 위치에 줄 넣기</button></div>' +
      '<div class="dict"><div class="small muted">자주 틀리는 말 고치기 — 이 PC 의 모든 방송에 적용되고, 다음 음성 인식부터 덜 틀립니다</div>' +
        '<div class="inline"><input class="input" id="d-wrong" placeholder="틀린 말 (예: 유니쿤)"><span class="dim">→</span>' +
        '<input class="input" id="d-right" placeholder="맞는 말 (예: 우니쿤)"><button class="btn sm" id="d-add">사전에 넣기</button></div></div>';

    var listEl = $("#sub-list");
    $$("[data-seek]", listEl).forEach(function (b) {
      b.addEventListener("click", function () { $("#vid").currentTime = lines[Number(b.getAttribute("data-seek"))].start + 0.01; drawCaption(); });
    });
    $$("[data-text]", listEl).forEach(function (inp) {
      inp.addEventListener("input", function () { lines[Number(inp.getAttribute("data-text"))].text = inp.value; drawCaption(); saveLines(false); });
      inp.addEventListener("keydown", function (ev) { if (ev.key === "Enter") { ev.preventDefault(); inp.blur(); } });
      inp.addEventListener("focus", function () {
        // 글자를 고치기 시작하면 그 줄을 다시 들어볼 수 있게 그 위치로 이동
        var v = $("#vid"), ln = lines[Number(inp.getAttribute("data-text"))];
        if (v && v.paused) v.currentTime = ln.start + 0.01;
      });
      inp.addEventListener("select", function () {
        var sel = inp.value.substring(inp.selectionStart, inp.selectionEnd).trim();
        if (sel) $("#d-wrong").value = sel; // 고를 말을 드래그하면 사전 칸에 들어감
      });
    });
    $$("[data-ts]", listEl).forEach(function (b) {
      b.addEventListener("click", function () { var ln = lines[Number(b.getAttribute("data-ts"))]; var t = $("#vid").currentTime; if (t < ln.end - 0.2) { ln.start = t; saveLines(true); } });
    });
    $$("[data-te]", listEl).forEach(function (b) {
      b.addEventListener("click", function () { var ln = lines[Number(b.getAttribute("data-te"))]; var t = $("#vid").currentTime; if (t > ln.start + 0.2) { ln.end = t; saveLines(true); } });
    });
    $$("[data-del]", listEl).forEach(function (b) {
      b.addEventListener("click", function () { lines.splice(Number(b.getAttribute("data-del")), 1); saveLines(true); });
    });
    $("#sub-add").addEventListener("click", function () {
      var t = $("#vid").currentTime;
      if (t < c.start || t > c.end - 0.5) { toast("구간 안으로 이동한 뒤에 넣어주세요.", true); return; }
      lines.push({ start: t, end: Math.min(c.end, t + 1.5), text: "새 자막" });
      lines.sort(function (a, b) { return a.start - b.start; });
      saveLines(true);
    });
    var reset = $("#sub-reset");
    if (reset) reset.addEventListener("click", function () {
      busy(reset, async function () {
        var r = await api("DELETE", "/api/candidates/" + c.id + "/captions");
        lines = r.lines; linesEdited = false; c.edited = false;
        drawSubs(); drawCands(); drawCaption();
      });
    });
    $("#d-add").addEventListener("click", function () {
      busy($("#d-add"), async function () {
        await api("POST", "/api/dictionary", { wrong: $("#d-wrong").value, right: $("#d-right").value });
        toast("사전에 넣었습니다. 모든 자막에 바로 적용됩니다.");
        await loadLines(c.id);
      });
    });
  }

  var linesTimer;
  function saveLines(redraw) {
    if (!P) return;
    var c = cand(selected);
    if (!c) return;
    linesEdited = true;
    c.edited = true;
    if (redraw) { drawSubs(); drawCaption(); }
    clearTimeout(linesTimer);
    var id = c.id, snapshot = lines.map(function (l) { return { start: l.start, end: l.end, text: l.text }; });
    linesTimer = setTimeout(function () {
      quiet(api("PUT", "/api/candidates/" + id + "/captions", { lines: snapshot }).then(function () {
        var tagged = $('.cand[data-id="' + id + '"] .tag');
        if (!tagged && selected === id) drawCands();
      }));
    }, 500);
  }

  /* ---------- 타임라인 ---------- */
  function drawTimeline() {
    var cv = $("#tl");
    if (!cv || !P) return;
    var w = cv.clientWidth, h = 86, dpr = window.devicePixelRatio || 1;
    cv.width = w * dpr; cv.height = h * dpr;
    var g = cv.getContext("2d");
    g.scale(dpr, dpr);
    g.clearRect(0, 0, w, h);
    var dur = P.project.duration || 1, tl = P.timeline;
    var leg = $("#legend");
    if (tl) {
      (tl.windows || []).forEach(function (wd) { // 빠른 모드에서 말을 알아들은 구간
        g.fillStyle = "rgba(143,180,232,.07)";
        g.fillRect(wd[0] / dur * w, h - 4, Math.max(1, (wd[1] - wd[0]) / dur * w), 4);
      });
      var keys = Object.keys(tl.signals);
      keys.forEach(function (k) {
        var arr = tl.signals[k];
        g.strokeStyle = SIG_HEX[k]; g.globalAlpha = 0.55; g.lineWidth = 1; g.beginPath();
        arr.forEach(function (v, i) { var x = (i * tl.step) / dur * w, y = h - 6 - v * (h - 20); if (i) g.lineTo(x, y); else g.moveTo(x, y); });
        g.stroke();
      });
      g.globalAlpha = 1; g.strokeStyle = "#e9e6df"; g.lineWidth = 1.5; g.beginPath();
      tl.total.forEach(function (v, i) { var x = (i * tl.step) / dur * w, y = h - 6 - v * (h - 20); if (i) g.lineTo(x, y); else g.moveTo(x, y); });
      g.stroke();
      if (leg) leg.innerHTML = '<span style="--c:#e9e6df">합친 점수</span>' + keys.map(function (k) {
        return '<span style="--c:' + SIG_HEX[k] + '">' + esc(P.labels[k] || k) + "</span>";
      }).join("") + '<span class="dim">· 눌러서 그 위치로</span>';
    }
    cands().forEach(function (c) {
      var x0 = c.start / dur * w, x1 = c.end / dur * w;
      g.fillStyle = c.id === selected ? "rgba(229,72,47,.45)" : c.picked ? "rgba(229,72,47,.22)" : "rgba(233,230,223,.08)";
      g.fillRect(x0, 0, Math.max(2, x1 - x0), h);
    });
    var vid = $("#vid");
    if (vid) { var x = vid.currentTime / dur * w; g.fillStyle = "#fff"; g.fillRect(x - 0.5, 0, 1.5, h); }
  }

  /* ---------- 다시 고르기 ---------- */
  function kwBox() {
    var p = P.project;
    var mode = (P.timeline && P.timeline.speech_mode) || "auto";
    return '<div class="panel kw"><div class="ph"><h2>다시 고르기</h2><span class="small dim">이미 한 분석은 다시 하지 않아서 금방 끝납니다</span></div><div class="pb">' +
      '<div class="grid2"><div class="field"><label>채팅 기록</label><div class="pathrow"><input class="input" id="k-chat" value="' + esc(p.chat_path || "") + '"><button class="btn" type="button" data-pick="k-chat" data-kind="log">찾아보기</button></div></div>' +
      '<div class="field"><label>후원 기록</label><div class="pathrow"><input class="input" id="k-don" value="' + esc(p.donation_path || "") + '"><button class="btn" type="button" data-pick="k-don" data-kind="log">찾아보기</button></div></div></div>' +
      '<div class="grid2"><div class="field"><label>방송 시작 시각</label><input class="input" id="k-start" type="datetime-local" step="1" value="' + esc((p.started_at || "").replace(" ", "T")) + '"></div>' +
      '<div class="field"><label>잘 나오는 말 (쉼표)</label><input class="input" id="k-kw" value="' + esc(p.keywords || "") + '"></div></div>' +
      '<div class="grid2"><div class="field"><label>말 알아듣기</label><select class="input" id="k-speech">' +
        Object.keys(SPEECH).filter(function (k) { return k !== "auto"; }).map(function (k) {
          return '<option value="' + k + '"' + (k === mode ? " selected" : "") + ">" + SPEECH[k] + "</option>";
        }).join("") + "</select></div>" +
      '<div class="field"><label>방송 언어</label>' + langSelect("k-lang") + "</div></div>" +
      '<div class="field"><label>재미 타겟 장르 <span class="dim">(AI 재미 심사위원 기준)</span></label><select class="input" id="k-genre">' +
        '<option value="nightlife" selected>야방 · 유흥 · 텐션 (여자·술·헌팅·충격 썰 우선)</option>' +
        '<option value="vlog">여행 · 일상 · 브이로그 (맛집·야시장·귀여운 반전 우선)</option>' +
        '<option value="talk">토크 · 썰 · 게임 (레전드·역전·리액션 우선)</option></select></div>' +
      '<button class="btn" id="k-go">이 설정으로 다시 고르기</button> <span class="small dim">고친 구간·자막·체크는 새 후보로 바뀝니다</span>' +
      "</div></div>";
  }

  function bindKw() {
    bindPickers($(".kw"));
    $("#k-go").addEventListener("click", function () {
      if (P.candidates.some(function (c) { return c.edited; }) && !confirm("고친 자막이 있는 후보도 새 후보로 바뀝니다. 다시 고를까요?")) return;
      busy($("#k-go"), async function () {
        await api("PATCH", "/api/projects/" + P.project.id, {
          chat_path: $("#k-chat").value, donation_path: $("#k-don").value, started_at: $("#k-start").value, keywords: $("#k-kw").value
        });
        await api("POST", "/api/projects/" + P.project.id + "/analyze", {
          speech_mode: $("#k-speech").value, lang_mode: $("#k-lang").value, genre: $("#k-genre") ? $("#k-genre").value : "nightlife"
        });
        toast("다시 고르는 중입니다.");
        await loadProject(P.project.id, false);
      });
    });
  }

  function playAudioUrl(url) {
    if (previewAudio) { previewAudio.pause(); previewAudio = null; }
    previewAudio = new Audio(url);
    previewAudio.play().catch(function () {});
  }

  function currentExportOptions() {
    return {
      short_style: $("#x-style") ? $("#x-style").value : "variety",
      short_font: $("#x-font") ? $("#x-font").value : "system",
      short_layout: $("#x-layout") ? $("#x-layout").value : "blur",
      short_color: $("#x-color") ? $("#x-color").value : "warm",
      short_title_bar: $("#x-title") ? $("#x-title").checked : true,
      short_callout: $("#x-callout") ? $("#x-callout").checked : true,
      short_zoom: $("#x-zoom") ? $("#x-zoom").checked : false,
      short_sfx: $("#x-sfx") ? $("#x-sfx").checked : false,
      short_hook: $("#x-hook") ? $("#x-hook").checked : false,
      short_jumpcut: $("#x-jump") ? $("#x-jump").checked : false,
      short_bgm_id: $("#x-bgmid") ? $("#x-bgmid").value : ""
    };
  }

  function applyPresetOptions(opts) {
    if (!opts) return;
    if (opts.short_style && $("#x-style")) $("#x-style").value = opts.short_style;
    if (opts.short_font && $("#x-font")) $("#x-font").value = opts.short_font;
    if (opts.short_layout && $("#x-layout")) $("#x-layout").value = opts.short_layout;
    if (opts.short_color && $("#x-color")) $("#x-color").value = opts.short_color;
    if ($("#x-title") && opts.short_title_bar != null) $("#x-title").checked = !!opts.short_title_bar;
    if ($("#x-callout") && opts.short_callout != null) $("#x-callout").checked = !!opts.short_callout;
    if ($("#x-zoom") && opts.short_zoom != null) $("#x-zoom").checked = !!opts.short_zoom;
    if ($("#x-sfx") && opts.short_sfx != null) $("#x-sfx").checked = !!opts.short_sfx;
    if ($("#x-hook") && opts.short_hook != null) $("#x-hook").checked = !!opts.short_hook;
    if ($("#x-jump") && opts.short_jumpcut != null) $("#x-jump").checked = !!opts.short_jumpcut;
    if ($("#x-bgmid") && opts.short_bgm_id != null) $("#x-bgmid").value = opts.short_bgm_id;
    layout();
  }

  function fillAssetSelects() {
    var fs = $("#x-font");
    if (fs && ASSETS.fonts.length) {
      var curF = fs.value || "blackhansans";
      fs.innerHTML = ASSETS.fonts.map(function (f) {
        return '<option value="' + esc(f.id) + '">' + esc(f.name) + (f.installed ? "" : " (자동 받기)") + "</option>";
      }).join("");
      fs.value = curF;
    }
    var bs = $("#x-bgmid");
    if (bs && ASSETS.bgm.length) {
      var curB = bs.value || "";
      bs.innerHTML = '<option value="">사용 안 함 (실제 BGM은 오른쪽 MP3 파일 추천)</option>' + ASSETS.bgm.map(function (b) {
        return '<option value="' + esc(b.id) + '">' + esc(b.name) + " · " + esc(b.mood) + " (테스트용 신스)</option>";
      }).join("");
      bs.value = curB;
    }
    var ps = $("#x-preset");
    if (ps && PRESETS.length) {
      ps.innerHTML = '<option value="">— 편집 스타일 프리셋 불러오기 —</option>' + PRESETS.map(function (p) {
        return '<option value="' + esc(p.id) + '">' + esc(p.name) + (p.builtin ? "" : " (내 프리셋)") + "</option>";
      }).join("");
    }
  }

  /* ---------- 내보내기 ---------- */
  function exportBox() {
    return '<div class="panel export"><div class="ph"><h2>내보내기 · 스타일 프리셋</h2><button class="link small" id="open-dir">결과물 폴더 열기</button></div><div class="pb">' +
      '<div class="opts">' +
        '<div class="inline" style="flex-wrap:wrap">' +
          '<select class="input" style="flex:1;min-width:180px" id="x-preset"><option value="">— 편집 스타일 프리셋 불러오기 —</option></select>' +
          '<button class="btn sm" type="button" id="x-psave">내 스타일 저장</button>' +
          '<button class="btn sm ghost" type="button" id="x-pexp">JSON 내보내기</button>' +
          '<button class="btn sm ghost" type="button" id="x-pimp">JSON 불러오기</button>' +
          '<input type="file" id="x-pfile" accept=".json" class="hidden">' +
        "</div>" +
        '<div class="row mt-s"><label class="check"><input type="checkbox" id="x-shorts" checked> 세로 쇼츠 <span class="dim" id="x-sc"></span></label>' +
          '<label class="check small muted"><input type="checkbox" id="x-sub" checked> 자막 넣기</label></div>' +
        '<div class="grid2">' +
          '<div class="field"><label>쇼츠 자막 스타일</label><select class="input" id="x-style">' +
            '<option value="variety" selected>예능 · 실시간 강조 (단어 팝업 · 추천)</option>' +
            '<option value="pop">도파민 팝 · 호르모지 (큰 탄성 강조)</option>' +
            '<option value="vlog">감성 브이로그 (어두운 박스)</option>' +
            '<option value="clean">심플 (기본 흰 자막)</option></select></div>' +
          '<div class="field"><label>무료 한글 폰트 <span class="dim">(상업용 OFL)</span></label><select class="input" id="x-font">' +
            '<option value="system">기본 고딕 (맑은 고딕)</option></select></div>' +
        "</div>" +
        '<div class="grid2">' +
          '<div class="field"><label>가로 영상 배치</label><select class="input" id="x-layout">' +
            '<option value="crop" selected>꽉 찬 세로 (얼굴 자동 추적 · 도파민 추천)</option>' +
            '<option value="blur">흐린 배경 + 풀화면 (풍경·야방 유지)</option>' +
            '<option value="split">위 얼굴 줌 + 아래 전체 (2분할)</option></select></div>' +
          '<div class="field"><label>현지 감성 색보정</label><select class="input" id="x-color">' +
            '<option value="warm" selected>베트남 웜톤 (여행·일상 추천)</option>' +
            '<option value="night">야방 밤거리 선명 (어두운 화면 보정)</option>' +
            '<option value="none">원본 색감 그대로</option></select></div>' +
        "</div>" +
        '<div class="grid2">' +
          '<div class="field"><label>무료 내장 BGM <span class="dim">(CC0 · 오토 덕킹)</span></label>' +
            '<div class="pathrow"><select class="input" id="x-bgmid"><option value="">사용 안 함</option></select>' +
            '<button class="btn sm ghost" type="button" id="x-bgm-play">▶</button></div></div>' +
          '<div class="field"><label>내 PC BGM 파일/폴더 <span class="dim">(폴더 지정 시 자동 랜덤 매칭)</span></label>' +
            '<div class="pathrow"><input class="input" id="x-bgm" placeholder="mp3 파일 또는 BGM 폴더 경로"><button class="btn" type="button" data-pick="x-bgm" data-kind="audio">찾아보기</button></div></div>' +
        "</div>" +
        '<div class="inline" style="flex-wrap:wrap">' +
          '<label class="check small"><input type="checkbox" id="x-title" checked> 상단 제목 띠</label>' +
          '<label class="check small"><input type="checkbox" id="x-callout" checked> 편집자 드립 자막</label>' +
          '<label class="check small"><input type="checkbox" id="x-zoom" checked> 피크·컷 줌인</label>' +
          '<label class="check small"><input type="checkbox" id="x-sfx" checked> 팝·전환 효과음</label>' +
          '<label class="check small"><input type="checkbox" id="x-hook"> 맨 앞 1.5초 훅</label>' +
          '<label class="check small"><input type="checkbox" id="x-jump" checked> 자동 공백 컷</label>' +
          '<label class="check small"><input type="checkbox" id="x-thumbs" checked> 썸네일 자동 생성</label>' +
        "</div>" +
        '<div class="row mt-s"><label class="check"><input type="checkbox" id="x-hl" checked> 가로 하이라이트 모음 <span class="dim" id="x-hc"></span></label>' +
          '<label class="check small muted"><input type="checkbox" id="x-hsub"> 자막 넣기</label></div>' +
        '<div class="inline"><button class="btn rec" id="x-go">내보내기</button><button class="btn" id="x-xml" type="button">프리미어·다빈치 XML 저장</button></div>' +
        '<div class="small dim">소리는 쇼츠 기준 음량(-14 LUFS)으로 맞추고, 자막(.srt)과 편집용 타임라인(.xml)도 같이 저장합니다.</div>' +
        '<div class="small dim" id="x-where"></div>' +
      '</div><ul class="outs" id="outs"></ul></div></div>';
  }

  function updateExportCounts() {
    if (!P) return;
    var s = P.candidates.filter(function (c) { return c.kind === "short" && c.picked; });
    var h = P.candidates.filter(function (c) { return c.kind === "highlight" && c.picked; });
    var hl = h.reduce(function (a, c) { return a + (c.end - c.start); }, 0);
    if ($("#x-sc")) $("#x-sc").textContent = s.length + "개";
    if ($("#x-hc")) $("#x-hc").textContent = h.length + "구간 · " + clock(hl);
  }

  function bindExport() {
    bindPickers($(".export"));
    $("#x-where").textContent = "저장 위치: " + P.out_dir;
    $("#open-dir").addEventListener("click", function () {
      busy($("#open-dir"), function () { return api("POST", "/api/open", { project_id: P.project.id }); });
    });
    ["#x-sub", "#x-hsub", "#x-color", "#x-layout", "#x-style"].forEach(function (s) {
      if ($(s)) $(s).addEventListener("change", layout);
    });
    fillAssetSelects();
    $("#x-preset").addEventListener("change", function () {
      var id = $("#x-preset").value;
      var found = PRESETS.find(function (x) { return x.id === id; });
      if (found) { applyPresetOptions(found.options); toast("프리셋 '" + found.name + "' 을 적용했습니다."); }
    });
    $("#x-psave").addEventListener("click", function () {
      var name = prompt("저장할 스타일 프리셋 이름을 적어주세요 (예: 내 야방 쇼츠)");
      if (!name || !name.trim()) return;
      busy($("#x-psave"), async function () {
        var r = await api("POST", "/api/presets", { name: name.trim(), options: currentExportOptions() });
        PRESETS = r.presets || PRESETS;
        fillAssetSelects();
        toast("프리셋을 저장했습니다.");
      });
    });
    $("#x-pexp").addEventListener("click", function () {
      var data = JSON.stringify({ format: "unicut-preset", version: 1, options: currentExportOptions() }, null, 2);
      var blob = new Blob([data], { type: "application/json" });
      var a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = "my-style.unicut-preset.json";
      a.click();
      toast("프리셋 JSON 파일을 내려받았습니다.");
    });
    $("#x-pimp").addEventListener("click", function () { $("#x-pfile").click(); });
    $("#x-pfile").addEventListener("change", function () {
      var f = $("#x-pfile").files[0];
      if (!f) return;
      var rd = new FileReader();
      rd.onload = function () {
        try {
          var obj = JSON.parse(String(rd.result || "{}"));
          applyPresetOptions(obj.options || obj);
          toast("프리셋 파일을 불러왔습니다.");
        } catch (e) { toast("프리셋 JSON 형식이 올바르지 않습니다.", true); }
      };
      rd.readAsText(f, "utf-8");
    });
    $("#x-bgm-play").addEventListener("click", function () {
      var bid = $("#x-bgmid").value;
      if (!bid) { toast("먼저 내장 BGM 을 골라주세요."); return; }
      playAudioUrl("/api/assets/bgm/" + encodeURIComponent(bid));
    });
    $("#x-go").addEventListener("click", function () {
      busy($("#x-go"), async function () {
        await api("POST", "/api/projects/" + P.project.id + "/render", Object.assign({
          shorts: $("#x-shorts").checked, highlight: $("#x-hl").checked,
          subtitles_short: $("#x-sub").checked, subtitles_highlight: $("#x-hsub").checked,
          short_bgm: $("#x-bgm").value, thumbnails: $("#x-thumbs") ? $("#x-thumbs").checked : true
        }, currentExportOptions()));
        toast("대기열에 넣었습니다.");
        await loadProject(P.project.id, false);
      });
    });
    $("#x-xml").addEventListener("click", function () {
      busy($("#x-xml"), async function () {
        var r = await api("POST", "/api/projects/" + P.project.id + "/export-xml");
        P.outputs = r.outputs || P.outputs;
        drawOutputs();
        toast("프리미어·다빈치용 XML 을 저장했습니다.");
      });
    });
    drawOutputs();
  }

  function drawOutputs() {
    var box = $("#outs");
    if (!box) return;
    box.innerHTML = P.outputs.map(function (o) {
      var name = o.path.split(/[\\/]/).pop();
      return "<li><span>" + esc(name) + '</span><a href="/api/output/' + o.id + "?pid=" + P.project.id + '" target="_blank">보기</a></li>';
    }).join("");
  }

  /* ---------- 키보드 검수 ---------- */
  document.addEventListener("keydown", function (ev) {
    if (!P || !$("#vid") || typing(ev) || ev.ctrlKey || ev.metaKey || ev.altKey) return;
    var vid = $("#vid"), list = cands(), idx = list.findIndex(function (c) { return c.id === selected; });
    var c = idx >= 0 ? list[idx] : null;
    var k = ev.key;
    function next() { if (idx + 1 < list.length) quiet(select(list[idx + 1].id, true)); }
    var handled = true;
    if (k === " ") togglePlay();
    else if (k === "ArrowLeft") vid.currentTime = Math.max(0, vid.currentTime - (ev.shiftKey ? 5 : 0.5));
    else if (k === "ArrowRight") vid.currentTime = Math.min(P.project.duration, vid.currentTime + (ev.shiftKey ? 5 : 0.5));
    else if (k === "ArrowDown") { if (list.length) quiet(select(list[Math.min(list.length - 1, idx + 1)].id, true)); }
    else if (k === "ArrowUp") { if (list.length) quiet(select(list[Math.max(0, idx - 1)].id, true)); }
    else if ((k === "y" || k === "Y" || k === "ㅛ") && c) { setPicked(c, true); drawCands(); drawTimeline(); toast("넣었습니다 · 다음 후보"); next(); }
    else if ((k === "n" || k === "N" || k === "ㅜ") && c) { setPicked(c, false); drawCands(); drawTimeline(); toast("뺐습니다 · 다음 후보"); next(); }
    else if (k === "[" && c) { setRange(c, vid.currentTime, c.end); }
    else if (k === "]" && c) { setRange(c, c.start, vid.currentTime); }
    else if ((k === "p" || k === "P" || k === "ㅔ") && c) { vid.currentTime = c.start; quiet(vid.play()); }
    else if (k === "v" || k === "V" || k === "ㅍ") toggleResult();
    else handled = false;
    if (handled) ev.preventDefault();
  });

  /* ---------- 대기열 ---------- */
  async function queue() {
    view.innerHTML = '<div class="head"><div><h1>대기열</h1><p>한 번에 하나씩 처리합니다. 여러 개 넣어두고 다른 일을 하셔도 됩니다.</p></div></div>' +
      '<div class="panel" id="q"></div>';
    async function draw() {
      var r = await api("GET", "/api/queue");
      var box = $("#q");
      if (!box) return;
      if (!r.jobs.length) { box.innerHTML = '<div class="empty">기다리는 작업이 없습니다.</div>'; return; }
      box.innerHTML = '<table class="t"><thead><tr><th>프로젝트</th><th>작업</th><th>상태</th><th>진행</th><th></th></tr></thead><tbody>' +
        r.jobs.map(function (j) {
          return '<tr><td><a href="#/p/' + j.project_id + '">' + esc(j.project_name) + "</a></td><td>" + (j.kind === "render" ? "내보내기" : "분석") + "</td>" +
            '<td><span class="state ' + esc(j.status) + '">' + esc(STATE[j.status] || j.status) + '</span> <span class="small dim">' + esc(j.stage) + "</span></td>" +
            '<td class="w160">' + pct(j.progress) + '<div class="progress"><i style="width:' + pct(j.progress) + '"></i></div></td>' +
            '<td><button class="btn sm" data-cancel="' + j.id + '">멈추기</button></td></tr>';
        }).join("") + "</tbody></table>";
      $$("[data-cancel]", box).forEach(function (b) {
        b.addEventListener("click", function () { busy(b, function () { return api("POST", "/api/jobs/" + b.getAttribute("data-cancel") + "/cancel"); }); });
      });
    }
    await draw();
    poll(draw, 1500);
  }

  /* ---------- 사양 · 학습 · 사전 ---------- */
  async function settings() {
    clearInterval(timer);
    view.innerHTML = '<div class="head"><div><h1>이 PC 사양</h1><p>사양을 보고 영상 만드는 방법과 AI 등급·음성 인식 모델을 정했습니다. 느리거나 실패하면 여기서 낮춰보세요.</p></div>' +
      '<button class="btn" id="redetect">다시 확인</button></div><div class="panel"><div class="pb" id="hw">확인하는 중…</div></div>' +
      '<div class="panel mt"><div class="ph"><h2>내 취향 학습 · 요구 설정</h2><span class="small dim">넣기/빼기·구간 조절·요구 문장을 이 PC 안에서만 학습합니다</span></div><div class="pb" id="learn"></div></div>' +
      '<div class="panel mt"><div class="ph"><h2>교정 사전</h2><span class="small dim">음성 인식이 자주 틀리는 별명·고유명사</span></div><div class="pb" id="dict"></div></div>' +
      '<div class="panel mt"><div class="ph"><h2>폴더 감시 · 받기</h2></div><div class="pb" id="watch"></div></div>';
    $("#redetect").addEventListener("click", function () {
      busy($("#redetect"), async function () { var r = await api("POST", "/api/hardware/detect"); drawHw(r.profile); toast("다시 확인했습니다."); });
    });
    var r = await api("GET", "/api/hardware");
    drawHw(r.profile);
    var lr = await api("GET", "/api/learning");
    drawLearning(lr.learning, lr.ollama);
    var d = await api("GET", "/api/dictionary");
    drawDict(d.items);
    var st = await api("GET", "/api/settings");
    drawWatch(st);
  }

  function drawLearning(L, ollama) {
    var box = $("#learn");
    if (!box || !L) return;
    var w = L.weights || {}, pr = L.prefs || {}, b = L.boundaries || {};
    var boundTxt = b.short ? ("쇼츠 앞 " + b.short.before + "초 · 뒤 " + b.short.after + "초 (" + b.short.samples + "건)") : "기본값 (앞 22초 · 뒤 13초)";
    var llmTxt = (ollama && ollama.available)
      ? ("연결됨 · " + esc(ollama.recommended || "") + (ollama.vision_model ? " (화면 이해 비전 AI 활성)" : "") + " · 총 " + (ollama.models || []).length + "개 모델")
      : '미연결 (없어도 기본 추천 동작 · <a href="https://ollama.com" target="_blank">Ollama + qwen2.5vl:3b</a> 설치 시 화면·자막 동시 이해)';
    box.innerHTML =
      '<div class="spec">' +
        "<div>학습 상태</div><div>" + (L.active ? "자동 적용 중 (표본 " + (L.pairs || 0) + "쌍 · 프로젝트 " + (L.projects || 0) + "개" + (L.audio_proto_samples ? " · 소리 취향 " + L.audio_proto_samples + "건" : "") + (L.visual_proto_samples ? " · 화면 취향 " + L.visual_proto_samples + "건" : "") + ")" : "분석·내보내기 시 자동 학습 대기 (현재 선택 쌍 " + (L.available_pairs || 0) + "개)") + "</div>" +
        "<div>신호 가중치</div><div>소리 " + (w.audio || 1) + " · 말 " + (w.speech || 1) + " · 채팅 " + (w.chat || 1.2) + " · 후원 " + (w.donation || 1.5) + "</div>" +
        "<div>컷 호흡</div><div>" + esc(boundTxt) + "</div>" +
        "<div>로컬 LLM</div><div>" + llmTxt + "</div>" +
      "</div>" +
      '<div class="inline mt-s"><button class="btn main sm" id="l-fit">내 선택으로 지금 학습</button><button class="btn sm ghost" id="l-reset">학습 초기화</button></div>' +
      '<div class="field mt"><label>원하는 스타일 요구 <span class="dim">(문장으로 적으면 아래 설정에 자동 반영)</span></label>' +
        '<input class="input" id="l-note" value="' + esc(pr.note || "") + '" placeholder="예) 30초 이하로 짧게, 웃음·텐션 위주, BGM 빼줘"></div>' +
      '<div class="grid2">' +
        '<div class="field"><label>오디오 이벤트 AI (웃음·환호·BGM 경고)</label><select class="input" id="l-aiai">' +
          opt("auto", "자동 (모든 PC 최대 성능 ON)", pr.audio_ai) +
          opt("on", "항상 켜기 (15MB 모델)", pr.audio_ai) +
          opt("off", "끄기", pr.audio_ai) + "</select></div>" +
        '<div class="field"><label>비주얼 AI (얼굴 자동 크롭 · 화면 움직임)</label><select class="input" id="l-visai">' +
          opt("auto", "자동 (모든 PC 최대 성능 ON)", pr.vision_ai) +
          opt("on", "항상 켜기 (232KB 모델)", pr.vision_ai) +
          opt("off", "끄기 (가운데 고정)", pr.vision_ai) + "</select></div>" +
      "</div>" +
      '<div class="grid2">' +
        '<div class="field"><label>시각 의미 AI (CLIP 84MB · 화면 취향·다양성)</label><select class="input" id="l-clipai">' +
          opt("auto", "자동 (모든 PC 최대 성능 ON)", pr.clip_ai) +
          opt("on", "항상 켜기 (84MB MIT 모델)", pr.clip_ai) +
          opt("off", "끄기", pr.clip_ai) + "</select></div>" +
        '<div class="field"><label>쇼츠 최대 길이 (초)</label><input class="input" id="l-maxs" type="number" min="15" max="59" value="' + esc(pr.max_short_sec || 59) + '"></div>' +
      "</div>" +
      '<div class="inline mt-s">' +
        '<label class="check small"><input type="checkbox" id="l-bgm"' + (pr.bgm_penalty ? " checked" : "") + "> BGM 저작권 구간 감점</label>" +
        '<label class="check small"><input type="checkbox" id="l-laugh"' + (pr.laugh_boost ? " checked" : "") + "> 웃음·환호 가점</label>" +
        '<label class="check small"><input type="checkbox" id="l-div"' + (pr.diversity ? " checked" : "") + "> 다양한 장면 골고루(MMR)</label>" +
      "</div>" +
      '<button class="btn mt-s" id="l-save">요구 설정 저장</button>';

    $("#l-fit").addEventListener("click", function () {
      busy($("#l-fit"), async function () {
        var r = await api("POST", "/api/learning/fit");
        drawLearning(r.learning);
        toast(r.learning.active ? "선택 기록으로 취향을 학습했습니다. 다음 분석부터 반영됩니다." : "넣기/빼기 기록이 5쌍 이상 모이면 학습이 켜집니다.");
      });
    });
    $("#l-reset").addEventListener("click", function () {
      busy($("#l-reset"), async function () {
        var r = await api("DELETE", "/api/learning");
        drawLearning(r.learning);
        toast("학습을 기본값으로 되돌렸습니다.");
      });
    });
    $("#l-save").addEventListener("click", function () {
      busy($("#l-save"), async function () {
        var note = $("#l-note").value;
        var body = {
          note: note,
          audio_ai: $("#l-aiai").value,
          vision_ai: $("#l-visai").value,
          clip_ai: $("#l-clipai").value,
          bgm_penalty: $("#l-bgm").checked,
          laugh_boost: $("#l-laugh").checked,
          diversity: $("#l-div").checked
        };
        // 요구 문장에 길이가 안 적혀 있을 때만 숫자 칸 값 전송 (문장 요구 우선 반영)
        if (!/\d{2}\s*초/.test(note) && !/짧게|숏폼|빠르게/.test(note)) body.max_short_sec = Number($("#l-maxs").value) || 59;
        var r = await api("PUT", "/api/learning/prefs", body);
        drawLearning(r.learning);
        toast("요구 설정을 저장했습니다. 다음 분석부터 적용됩니다.");
      });
    });
  }

  function drawWatch(st) {
    var w = st.watch || {};
    var box = $("#watch");
    box.innerHTML =
      '<div class="field"><label class="check"><input type="checkbox" id="w-on"' + (w.on ? " checked" : "") + '> 이 폴더에 새 영상이 생기면 자동으로 분석</label>' +
        '<div class="pathrow mt-s"><input class="input" id="w-dir" value="' + esc(w.dir || "") + '" placeholder="예) D:\다운로드\킥다운로더\영상">' +
        '<button class="btn" type="button" data-pick="w-dir" data-kind="folder">찾아보기</button></div>' +
        '<div class="hint">켠 뒤에 생긴 영상만 봅니다. 받는 중인 파일은 크기가 멈출 때까지 기다립니다. 30초마다 확인합니다.</div></div>' +
      '<div class="grid2"><div class="field"><label>말 알아듣기</label>' + speechSelect("w-speech") + "</div>" +
        '<div class="field"><label>잘 나오는 말</label><input class="input" id="w-kw" value="' + esc(w.keywords || "") + '"></div></div>' +
      '<div class="field"><label>주소로 받은 영상을 저장할 곳</label><div class="pathrow"><input class="input" id="w-dl" value="' + esc(st.download_dir || "") + '">' +
        '<button class="btn" type="button" data-pick="w-dl" data-kind="folder">찾아보기</button></div>' +
        '<div class="hint">3시간 방송은 5~10GB 쯤 됩니다. 남은 공간이 넉넉한 드라이브로 정해주세요.</div></div>' +
      '<div class="row-between"><button class="btn main" id="w-save">저장</button>' +
        '<span class="small dim">받기 기능 ' + esc(st.downloader || "없음") + ' · 킥·숲이 바뀌어 받기가 안 되면 ' +
        '<button class="link small" id="w-update">받기 기능 업데이트</button></span></div>';
    $("#w-speech").value = w.speech_mode || "auto";
    bindPickers(box);
    $("#w-save").addEventListener("click", function () {
      busy($("#w-save"), async function () {
        var r = await api("PUT", "/api/settings", {
          watch: { on: $("#w-on").checked, dir: $("#w-dir").value, speech_mode: $("#w-speech").value, keywords: $("#w-kw").value },
          download_dir: $("#w-dl").value
        });
        drawWatch(r);
        toast("저장했습니다.");
      });
    });
    $("#w-update").addEventListener("click", function () {
      var b = $("#w-update");
      b.textContent = "업데이트하는 중… (1분쯤)";
      busy(b, async function () {
        try { var r = await api("POST", "/api/tools/update-downloader"); toast("받기 기능을 " + r.version + " 로 올렸습니다. unicut 을 껐다 켜주세요."); }
        finally { b.textContent = "받기 기능 업데이트"; }
      });
    });
  }

  function drawDict(items) {
    var box = $("#dict");
    box.innerHTML = '<div class="inline"><input class="input" id="s-wrong" placeholder="틀린 말"><span class="dim">→</span><input class="input" id="s-right" placeholder="맞는 말"><button class="btn sm" id="s-add">넣기</button></div>' +
      (items.length ? '<table class="t"><tbody>' + items.map(function (it) {
        return "<tr><td>" + esc(it.wrong) + '</td><td class="dim">→</td><td>' + esc(it.right) + '</td><td class="r"><button class="btn sm ghost" data-del="' + it.id + '">지우기</button></td></tr>';
      }).join("") + "</tbody></table>" : '<div class="empty small">아직 없습니다. 자막을 고치다가 자주 틀리는 말이 보이면 넣어주세요.</div>');
    $("#s-add").addEventListener("click", function () {
      busy($("#s-add"), async function () { var r = await api("POST", "/api/dictionary", { wrong: $("#s-wrong").value, right: $("#s-right").value }); drawDict(r.items); });
    });
    $$("[data-del]", box).forEach(function (b) {
      b.addEventListener("click", function () { busy(b, async function () { var r = await api("DELETE", "/api/dictionary/" + b.getAttribute("data-del")); drawDict(r.items); }); });
    });
  }

  function opt(v, label, cur) { return '<option value="' + v + '"' + (v === cur ? " selected" : "") + ">" + label + "</option>"; }

  function drawHw(p) {
    var gpus = (p.gpus || []).map(function (g) { return esc(g.name) + " · " + Math.round(g.vram_mb / 1024 * 10) / 10 + "GB"; }).join("<br>") || "NVIDIA 그래픽카드 없음";
    var feats = (p.ai_features || []).map(function (f) { return "<li>" + esc(f) + "</li>"; }).join("");
    $("#hw").innerHTML =
      '<div class="spec">' +
        "<div>운영체제</div><div>" + esc(p.os) + "</div>" +
        "<div>CPU</div><div>" + esc(p.cpu) + " · " + p.cores + "스레드</div>" +
        "<div>메모리</div><div>" + p.ram_gb + "GB</div>" +
        "<div>그래픽카드</div><div>" + gpus + "</div>" +
        "<div>AI 등급</div><div><strong>" + esc(p.ai_tier_label || ("Tier " + (p.ai_tier || 0))) + "</strong></div>" +
      "</div>" +
      '<ul class="notes">' + (p.notes || []).map(function (n) { return "<li>" + esc(n) + "</li>"; }).join("") + "</ul>" +
      (feats ? '<div class="small muted mt-s">이 사양에서 자동으로 켜지는 AI 기능</div><ul class="notes">' + feats + "</ul>" : "") +
      '<div class="grid2 mt">' +
        '<div class="field"><label>영상 만들기</label><select class="input" id="h-enc">' +
          opt("h264_nvenc", "NVIDIA 그래픽카드 (빠름)", p.encoder) + opt("h264_qsv", "인텔 내장 그래픽", p.encoder) +
          opt("h264_amf", "AMD 그래픽카드", p.encoder) + opt("libx264", "CPU (느리지만 어디서나)", p.encoder) + "</select></div>" +
        '<div class="field"><label>음성 인식 모델</label><select class="input" id="h-model">' +
          opt("tiny", "tiny — 가장 빠름, 정확도 낮음", p.whisper_model) + opt("base", "base", p.whisper_model) +
          opt("small", "small — 보통 (그래픽카드 3GB 권장)", p.whisper_model) + opt("medium", "medium (그래픽카드 5GB 이상)", p.whisper_model) +
          opt("large-v3", "large-v3 — 가장 정확 (그래픽카드 10GB 이상)", p.whisper_model) + "</select></div>" +
        '<div class="field"><label>음성 인식 장치</label><select class="input" id="h-dev">' +
          opt("cuda", "그래픽카드", p.whisper_device) + opt("cpu", "CPU", p.whisper_device) + "</select></div>" +
      "</div>" +
      '<button class="btn main" id="h-save">저장</button>';
    $("#h-save").addEventListener("click", function () {
      busy($("#h-save"), async function () {
        var dev = $("#h-dev").value;
        var r = await api("POST", "/api/hardware", { encoder: $("#h-enc").value, whisper_model: $("#h-model").value, whisper_device: dev,
          whisper_compute: dev === "cpu" ? "int8" : p.whisper_compute === "int8_float16" ? "int8_float16" : "int8" });
        drawHw(r.profile);
        toast("저장했습니다. 다음 작업부터 적용됩니다.");
      });
    });
  }

  /* ---------- 길잡이 ---------- */
  function route() {
    clearInterval(timer);
    cancelAnimationFrame(rafId);
    var oldVid = $("#vid");
    if (oldVid) { oldVid.pause(); oldVid.removeAttribute("src"); oldVid.load(); }
    P = null;
    var h = location.hash || "#/";
    var m = h.match(/^#\/p\/(\d+)/);
    $$(".bar nav a").forEach(function (a) {
      var n = a.getAttribute("data-nav");
      a.classList.toggle("on", (n === "home" && (h === "#/" || m)) || h === "#/" + n);
    });
    if (m) return project(Number(m[1]));
    if (h === "#/queue") return queue();
    if (h === "#/settings") return settings();
    return home();
  }

  async function queueBadge() {
    try {
      var r = await fetch("/api/queue").then(function (x) { return x.json(); });
      $("#queue-count").textContent = r.ok && r.jobs.length ? r.jobs.length : "";
    } catch (e) { $("#queue-count").textContent = ""; }
  }

  /* ---------- 버전 · 업데이트 (데스크톱 앱일 때만 — 셀러킷과 같은 방식) ---------- */
  async function versionAndUpdate() {
    try {
      var v = await api("GET", "/api/version");
      $("#ver").textContent = "v" + v.version;
    } catch (e) { /* api() 가 이미 알렸습니다 */ }
    var T = window.__TAURI__;
    if (!T || !T.updater || !T.updater.check) return; // 실행하기.bat(브라우저)로 켠 경우엔 업데이트 없음
    var upd;
    try { upd = await T.updater.check(); }
    catch (e) { console.warn("업데이트 확인 실패 (인터넷이 없으면 정상)", e); return; }
    if (!upd) return;
    $("#update-text").textContent = "unicut 새 버전(v" + upd.version + ")이 나왔습니다. 지금 업데이트할까요?";
    $("#update").classList.remove("hidden");
    $("#update-later").onclick = function () { $("#update").classList.add("hidden"); };
    $("#update-go").onclick = function () {
      busy($("#update-go"), async function () {
        var q = await api("GET", "/api/queue");
        if (q.jobs.length && !confirm("돌고 있는 작업이 " + q.jobs.length + "개 있습니다. 업데이트하면 멈췄다가, 다시 켤 때 끝난 단계 다음부터 이어서 합니다. 업데이트할까요?")) return;
        var got = 0, total = 0;
        $("#update-text").textContent = "새 버전 받는 중…";
        await upd.downloadAndInstall(function (ev) {
          if (ev.event === "Started") total = ev.data.contentLength || 0;
          if (ev.event === "Progress") { got += ev.data.chunkLength; if (total) $("#update-text").textContent = "새 버전 받는 중… " + Math.round(got / total * 100) + "%"; }
          if (ev.event === "Finished") $("#update-text").textContent = "설치하는 중… 잠시 뒤 다시 켜집니다.";
        });
        if (T.process && T.process.relaunch) await T.process.relaunch();
      });
    };
  }

  window.addEventListener("hashchange", function () { quiet(route()); });
  quiet(versionAndUpdate());
  quiet(route());
  queueBadge();
  setInterval(queueBadge, 3000);
})();
