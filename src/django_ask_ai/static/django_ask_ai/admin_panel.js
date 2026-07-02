(function () {
  "use strict";

  function setup(panel) {
    var form = panel.querySelector("[data-ask-form]");
    var input = panel.querySelector("[data-ask-input]");
    var button = panel.querySelector("[data-ask-submit]");
    var explainBtn = panel.querySelector("[data-ask-explain]");
    var log = panel.querySelector("[data-ask-log]");
    var url = panel.getAttribute("data-ask-url");
    var explainUrl = panel.getAttribute("data-ask-explain-url");
    var objectId = panel.getAttribute("data-ask-object-id");
    var csrf = form.querySelector("[name=csrfmiddlewaretoken]").value;
    var busy = false;

    function append(text, cls) {
      var el = document.createElement("div");
      el.className = "ask-ai-msg " + cls;
      el.textContent = text;
      log.appendChild(el);
      log.scrollTop = log.scrollHeight;
      return el;
    }

    function setBusy(on) {
      busy = on;
      if (button) button.disabled = on;
      if (explainBtn) explainBtn.disabled = on;
      if (input) input.disabled = on;
    }

    function renderChart(container, chart) {
      if (!chart || !chart.labels || !chart.values) return;
      var wrap = document.createElement("div");
      wrap.className = "ask-ai-chart-wrap";
      var canvas = document.createElement("canvas");
      canvas.width = 360;
      canvas.height = 200;
      canvas.className = "ask-ai-chart";
      wrap.appendChild(canvas);
      container.appendChild(wrap);
      drawChart(canvas, chart);
    }

    function drawChart(canvas, chart) {
      var ctx = canvas.getContext("2d");
      if (!ctx) return;
      var labels = chart.labels || [];
      var values = (chart.values || []).map(Number);
      var w = canvas.width;
      var h = canvas.height;
      var pad = 28;
      ctx.clearRect(0, 0, w, h);
      ctx.fillStyle = "#f4f6f9";
      ctx.fillRect(0, 0, w, h);
      if (!values.length) return;

      if (chart.type === "pie" && values.length <= 8) {
        var total = values.reduce(function (a, b) { return a + (b || 0); }, 0) || 1;
        var cx = w / 2;
        var cy = h / 2;
        var r = Math.min(w, h) / 2 - 16;
        var angle = -Math.PI / 2;
        var colors = ["#2f6fed", "#34a853", "#f9ab00", "#ea4335", "#46bdc6", "#7e57c2", "#ef6c00", "#5f6368"];
        values.forEach(function (v, i) {
          var slice = ((v || 0) / total) * Math.PI * 2;
          ctx.beginPath();
          ctx.moveTo(cx, cy);
          ctx.arc(cx, cy, r, angle, angle + slice);
          ctx.closePath();
          ctx.fillStyle = colors[i % colors.length];
          ctx.fill();
          angle += slice;
        });
        return;
      }

      var max = Math.max.apply(null, values.concat([1]));
      var barW = Math.max(8, (w - pad * 2) / values.length - 6);
      values.forEach(function (v, i) {
        var bh = ((v || 0) / max) * (h - pad * 2);
        var x = pad + i * (barW + 6);
        var y = h - pad - bh;
        ctx.fillStyle = "#2f6fed";
        ctx.fillRect(x, y, barW, bh);
        ctx.fillStyle = "#5f6368";
        ctx.font = "10px system-ui,sans-serif";
        var lbl = String(labels[i] || "").slice(0, 8);
        ctx.fillText(lbl, x, h - 8);
      });
    }

    function postAsk(endpoint, question, label) {
      if (busy) return;
      if (label) append(label, "ask-ai-user");
      var pending = append("Thinking…", "ask-ai-bot ask-ai-pending");
      setBusy(true);
      var body = new URLSearchParams();
      if (question) body.set("question", question);
      if (objectId) body.set("object_id", objectId);

      fetch(endpoint, {
        method: "POST",
        headers: { "X-CSRFToken": csrf },
        body: body,
        credentials: "same-origin",
      })
        .then(function (response) {
          return response.text().then(function (raw) {
            var data = null;
            try { data = raw ? JSON.parse(raw) : null; } catch (e) { data = null; }
            if (!response.ok) {
              var msg = (data && (data.answer || data.detail)) ||
                ("Request failed (" + response.status + ")");
              throw new Error(msg);
            }
            if (!data) throw new Error("Empty or invalid response from server.");
            return data;
          });
        })
        .then(function (data) {
          pending.classList.remove("ask-ai-pending");
          var text = data.answer || "No answer.";
          if (data.certified) text = "[certified] " + text;
          if (data.cached) text = "[cached] " + text;
          pending.textContent = text;
          if (data.chart) renderChart(pending, data.chart);
          if (data.follow_ups && data.follow_ups.length) {
            var tips = document.createElement("div");
            tips.className = "ask-ai-followups";
            data.follow_ups.slice(0, 3).forEach(function (q) {
              var b = document.createElement("button");
              b.type = "button";
              b.className = "ask-ai-suggestion";
              b.textContent = q;
              b.addEventListener("click", function () {
                input.value = q;
                submit({ preventDefault: function () {} });
              });
              tips.appendChild(b);
            });
            pending.appendChild(tips);
          }
        })
        .catch(function (err) {
          pending.classList.remove("ask-ai-pending");
          pending.textContent = (err && err.message) || "Something went wrong.";
        })
        .then(function () { setBusy(false); });
    }

    function submit(event) {
      event.preventDefault();
      var question = input.value.trim();
      if (!question) return;
      input.value = "";
      postAsk(url, question, question);
    }

    button.addEventListener("click", submit);
    input.addEventListener("keydown", function (event) {
      if (event.key === "Enter") submit(event);
    });

    panel.querySelectorAll("[data-ask-suggestion]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        input.value = btn.textContent;
        submit({ preventDefault: function () {} });
      });
    });

    if (explainBtn && explainUrl) {
      explainBtn.addEventListener("click", function (event) {
        event.preventDefault();
        postAsk(explainUrl, "", "Explain this record");
      });
    }
  }

  function init() {
    document.querySelectorAll("[data-ask-admin]").forEach(setup);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
