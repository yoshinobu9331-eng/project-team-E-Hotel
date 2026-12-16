import { post, setCsrfToken } from "./api.js";
import { describeError, showMessage } from "./ui.js";

const form = document.getElementById("login-form");
const message = document.getElementById("login-message");
const button = document.getElementById("login-button");
// The server names the page to open; accept only the two known dashboards.
const ALLOWED_TARGETS = new Set(["/chef", "/manager"]);

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  const loginId = form.elements.login_id.value.trim();
  const password = form.elements.password.value;
  if (!loginId || !password) {
    showMessage(message, "Enter your ID and password.", { error: true });
    return;
  }
  button.disabled = true;
  showMessage(message, "");
  try {
    const result = await post("/api/v1/auth/login", { login_id: loginId, password });
    setCsrfToken(result.csrf_token);
    form.elements.password.value = "";
    if (!ALLOWED_TARGETS.has(result.redirect)) {
      throw new Error("unexpected redirect");
    }
    globalThis.location.assign(result.redirect);
  } catch (error) {
    form.elements.password.value = "";
    showMessage(message, describeError(error), { error: true });
    button.disabled = false;
  }
});
