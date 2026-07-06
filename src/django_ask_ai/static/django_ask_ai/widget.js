(function () {
  "use strict";

  function setup(widget) {
    var form = widget.querySelector("[data-ask-form]");
    var input = widget.querySelector("[data-ask-input]");
    var log = widget.querySelector("[data-ask-log]");
    var url = widget.getAttribute("data-ask-url");
    var csrf = form.querySelector("[name=csrfmiddlewaretoken]").value;

    function append(text, cls) {
      var el = document.createElement("div");
      el.className = "ask-ai-msg " + cls;
      el.textContent = text;
      log.appendChild(el);
      log.scrollTop = log.scrollHeight;
      return el;
    }

    form.addEventListener("submit", function (event) {
      event.preventDefault();
      var question = input.value.trim();
      if (!question) return;
      append(question, "ask-ai-user");
      input.value = "";
      var pending = append("Thinking…", "ask-ai-bot ask-ai-pending");
      var button = form.querySelector("button");
      button.disabled = true;

      fetch(url, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-CSRFToken": csrf,
          Accept: "application/json",
        },
        body: JSON.stringify({ question: question }),
        credentials: "same-origin",
        redirect: "manual",
      })
        .then(function (response) {
          // login_required redirects unauthenticated POSTs to the login page
          if (
            response.type === "opaqueredirect" ||
            response.status === 0 ||
            response.status === 301 ||
            response.status === 302 ||
            response.status === 401 ||
            response.status === 403
          ) {
            throw new Error("Please sign in to ask questions.");
          }
          var ct = response.headers.get("content-type") || "";
          if (!response.ok) {
            throw new Error("Something went wrong. Please try again.");
          }
          if (ct.indexOf("application/json") === -1) {
            throw new Error("Please sign in to ask questions.");
          }
          return response.json();
        })
        .then(function (data) {
          pending.classList.remove("ask-ai-pending");
          pending.textContent = data.answer || "No answer.";
        })
        .catch(function (err) {
          pending.classList.remove("ask-ai-pending");
          pending.textContent =
            (err && err.message) || "Something went wrong. Please try again.";
        })
        .finally(function () {
          button.disabled = false;
          input.focus();
        });
    });
  }

  function init() {
    document.querySelectorAll(".ask-ai-widget").forEach(setup);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
