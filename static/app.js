/* MedNotice — 画面用の小さなスクリプト（外部ライブラリ不要） */
(function () {
  "use strict";
  var MN = (window.MN = {});

  function esc(s) {
    return s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  }
  function inline(s) {
    return esc(s).replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>").replace(/\n/g, "<br>");
  }

  // サーバ側 mednotice/markup.py と同じ簡易記法をブラウザで描画（プレビュー用）
  MN.render = function (text) {
    var out = [], para = [], ul = null, table = null;
    function fp() { if (para.length) { out.push('<p class="mn-p">' + inline(para.join("\n")) + "</p>"); para = []; } }
    function fu() { if (ul) { out.push('<ul class="mn-ul">' + ul.map(function (x) { return "<li>" + inline(x) + "</li>"; }).join("") + "</ul>"); } ul = null; }
    function ft() {
      if (!table) return;
      var h = "";
      if (table.header) h += "<thead><tr>" + table.header.map(function (c) { return "<th>" + inline(c) + "</th>"; }).join("") + "</tr></thead>";
      h += "<tbody>" + table.rows.map(function (r) { return "<tr>" + r.map(function (c) { return "<td>" + inline(c) + "</td>"; }).join("") + "</tr>"; }).join("") + "</tbody>";
      out.push('<div class="mn-table-wrap"><table class="mn-table">' + h + "</table></div>");
      table = null;
    }
    (text || "").replace(/\r\n/g, "\n").split("\n").forEach(function (raw) {
      var s = raw.trim();
      if (s.length > 1 && s.charAt(0) === "|" && s.charAt(s.length - 1) === "|") {
        fp(); fu();
        var cells = s.slice(1, -1).split("|").map(function (c) { return c.trim(); });
        table = table || { header: null, rows: [] };
        var sep = cells.every(function (c) { return !c || /^:?-{2,}:?$/.test(c); });
        if (sep && table.rows.length && !table.header) table.header = table.rows.pop();
        else table.rows.push(cells);
        return;
      }
      ft();
      if (!s) { fp(); fu(); return; }
      if (s.indexOf("## ") === 0) { fp(); fu(); out.push('<h4 class="mn-h2">' + inline(s.slice(3)) + "</h4>"); return; }
      if (s.indexOf("# ") === 0) { fp(); fu(); out.push('<h3 class="mn-h1">' + inline(s.slice(2)) + "</h3>"); return; }
      if (s.indexOf("!!") === 0) { fp(); fu(); out.push('<p class="mn-note">' + inline(s.slice(2).trim()) + "</p>"); return; }
      if (s.indexOf("- ") === 0 || s.charAt(0) === "・") { fp(); ul = ul || []; ul.push(s.indexOf("- ") === 0 ? s.slice(2).trim() : s.slice(1).trim()); return; }
      fu(); para.push(s);
    });
    fp(); fu(); ft();
    return out.join("\n");
  };

  MN.livePreview = function (titleId, bodyId, outTitleId, outBodyId) {
    var t = document.getElementById(titleId), b = document.getElementById(bodyId);
    var ot = document.getElementById(outTitleId), ob = document.getElementById(outBodyId);
    function upd() { ot.textContent = t.value; ob.innerHTML = MN.render(b.value); }
    t.addEventListener("input", upd); b.addEventListener("input", upd); upd();
  };

  // コピー用ボタン（data-copy="#id"）
  document.addEventListener("click", function (e) {
    var btn = e.target.closest("[data-copy]");
    if (!btn) return;
    var el = document.querySelector(btn.getAttribute("data-copy"));
    if (!el) return;
    el.select();
    var ok = false;
    try { ok = document.execCommand("copy"); } catch (err) { ok = false; }
    if (!ok && navigator.clipboard) navigator.clipboard.writeText(el.value);
    var old = btn.textContent; btn.textContent = "コピーしました"; setTimeout(function () { btn.textContent = old; }, 1500);
  });

  // インラインのイベントハンドラを使わない（CSP で script-src 'self' にするため）。
  // data-print: 印刷 / data-select: クリックで全選択 / data-confirm: 確認ダイアログ
  document.addEventListener("click", function (e) {
    if (e.target.closest("[data-print]")) { window.print(); return; }
    var sel = e.target.closest("[data-select]");
    if (sel && sel.select) { sel.select(); return; }
    var btn = e.target.closest("button[data-confirm], a[data-confirm]");
    if (btn && !window.confirm(btn.getAttribute("data-confirm"))) { e.preventDefault(); }
  });

  // data-autosubmit: 値を変えたらフォームを送信（絞り込み用）
  document.addEventListener("change", function (e) {
    var el = e.target.closest("[data-autosubmit]");
    if (el && el.form) el.form.submit();
  });

  // フォーム送信時の確認（form[data-confirm]）と二重送信防止
  document.addEventListener("submit", function (e) {
    var f = e.target;
    if (f.hasAttribute("data-confirm") && !window.confirm(f.getAttribute("data-confirm"))) {
      e.preventDefault(); return;
    }
    if (f.dataset.submitted) { e.preventDefault(); return; }
    f.dataset.submitted = "1";
    setTimeout(function () { delete f.dataset.submitted; }, 4000);
  });

  // 版の作成・編集画面のプレビュー
  document.addEventListener("DOMContentLoaded", function () {
    if (document.getElementById("vBody") && document.getElementById("pvBody")) {
      MN.livePreview("vTitle", "vBody", "pvTitle", "pvBody");
    }
  });
})();
