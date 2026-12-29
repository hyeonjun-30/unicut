/* unicut 준비 화면 — 엔진을 켜달라고 하고, 진행 상황을 보여주고, 다 되면 unicut 화면으로 넘깁니다 */
(function () {
  "use strict";
  var T = window.__TAURI__;
  var ORDER = ["python", "packages", "gpu", "ffmpeg", "start"];
  var $ = function (id) { return document.getElementById(id); };
  var firstTime = false;

  function mark(step) {
    var i = ORDER.indexOf(step);
    if (i < 0) return;
    Array.prototype.forEach.call(document.querySelectorAll("#steps li"), function (li, k) {
      li.classList.toggle("done", k < i);
      li.classList.toggle("now", k === i);
    });
  }

  function onProgress(p) {
    if (p.step === "ready") {
      $("title").textContent = "다 됐습니다";
      $("fill").style.width = "100%";
      location.replace("http://127.0.0.1:5530/");
      return;
    }
    if (p.step === "check") { $("title").textContent = "확인하는 중"; }
    else if (p.step !== "start") { firstTime = true; $("title").textContent = "처음 한 번 준비하는 중"; }
    else { $("title").textContent = firstTime ? "거의 다 됐습니다" : "켜는 중"; }
    $("note").classList.toggle("hidden", !firstTime);
    $("steps").classList.toggle("hidden", !firstTime);
    if (p.msg) $("msg").textContent = p.msg;
    $("fill").style.width = Math.round(Math.max(0, Math.min(1, p.frac || 0)) * 100) + "%";
    mark(p.step);
  }

  function onFailed(text) {
    $("title").textContent = "준비하다 멈췄습니다";
    $("error").classList.remove("hidden");
    $("error-text").textContent = String(text || "알 수 없는 문제");
  }

  async function start() {
    $("error").classList.add("hidden");
    $("steps").classList.add("hidden");
    $("note").classList.add("hidden");
    try { await T.core.invoke("start_backend"); }
    catch (e) { onFailed(e); }
  }

  if (!T || !T.core) {
    // 브라우저로 열었을 때 (개발용) — 바로 unicut 화면으로
    location.replace("http://127.0.0.1:5530/");
    return;
  }
  T.event.listen("unicut://progress", function (ev) { onProgress(ev.payload || {}); });
  T.event.listen("unicut://failed", function (ev) { onFailed(ev.payload); });
  $("retry").addEventListener("click", start);
  $("logs").addEventListener("click", function () { T.core.invoke("open_logs").catch(onFailed); });
  $("reset").addEventListener("click", function () {
    if (!confirm("받아둔 모듈을 지우고 처음부터 다시 받습니다. 프로젝트와 결과물은 그대로 남습니다. 할까요?")) return;
    T.core.invoke("reset_setup").then(start).catch(onFailed);
  });
  start();
})();
